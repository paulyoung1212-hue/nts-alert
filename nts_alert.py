# -*- coding: utf-8 -*-
"""
국세청 게시판(보도자료 등) 새 글 → 텔레그램 알림

사용법
  python nts_alert.py --setup   : 텔레그램 chat_id 확인 (봇에게 아무 메시지나 보낸 뒤 실행)
  python nts_alert.py --test    : 각 게시판 최신 글 1건을 텔레그램으로 시험 발송
  python nts_alert.py           : 새 글 확인 후 알림 (작업 스케줄러가 주기적으로 실행)

외부 라이브러리 없이 파이썬 기본 기능만 사용합니다.
"""
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "seen.json"
LOG_FILE = BASE / "nts_alert.log"

NTS = "https://www.nts.go.kr"
LIST_URL = NTS + "/nts/na/ntt/selectNttList.do?mi={mi}&bbsId={bbsId}"
VIEW_URL = NTS + "/nts/na/ntt/selectNttInfo.do?mi={mi}&nttSn={id}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
FAIL_ALERT_AFTER = 6   # 연속 실패가 이 횟수가 되면 텔레그램으로 경고 1회


def log(msg):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        # 로그가 1MB를 넘으면 뒤쪽 절반만 남김
        if LOG_FILE.stat().st_size > 1_000_000:
            data = LOG_FILE.read_text(encoding="utf-8")[-500_000:]
            LOG_FILE.write_text(data, encoding="utf-8")
    except OSError:
        pass


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


# ---------------- 국세청 게시판 읽기 ----------------
def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


ROW_RE = re.compile(r"<tr\b.*?</tr>", re.S | re.I)
LINK_RE = re.compile(r'<a\b[^>]*class="nttInfoBtn"[^>]*>', re.I)
ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
DEPT_RE = re.compile(r'class="bbs_tit".*?</td>\s*<td data-table="write">(.*?)</td>', re.S)
DATE_RE = re.compile(r'data-table="date">\s*(\d{4}\.\d{2}\.\d{2})')


def parse_list(page_html):
    """게시판 목록 HTML → [{id, title, dept, date}, ...] (화면 순서)"""
    items = []
    for row in ROW_RE.findall(page_html):
        m = LINK_RE.search(row)
        if not m:
            continue
        attrs = dict(ATTR_RE.findall(m.group(0)))
        nid = attrs.get("data-id", "")
        if not nid.isdigit():
            continue
        title = html.unescape(attrs.get("title", "")).strip()
        dept = ""
        dm = DEPT_RE.search(row)
        if dm:
            dept = re.sub(r"<!--.*?-->|<[^>]+>", "", dm.group(1), flags=re.S).strip()
        date = ""
        dt = DATE_RE.search(row)
        if dt:
            date = dt.group(1)
        items.append({"id": nid, "title": title, "dept": dept, "date": date})
    return items


# ---------------- 텔레그램 ----------------
def tg_call(token, method, params):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=20) as r:
        res = json.loads(r.read().decode("utf-8"))
    if not res.get("ok"):
        raise RuntimeError(f"텔레그램 오류: {res}")
    return res["result"]


def tg_send(cfg, text):
    for chat_id in str(cfg["chat_id"]).split(","):
        tg_call(cfg["bot_token"], "sendMessage",
                {"chat_id": chat_id.strip(), "text": text[:4000]})


def format_item(board, item):
    url = VIEW_URL.format(mi=board["mi"], id=item["id"])
    head = f"📢 국세청 {board['name']}"
    meta = " · ".join(x for x in (item["date"], item["dept"]) if x)
    return f"{head}\n\n{item['title']}\n{meta}\n{url}"


# ---------------- 실행 모드 ----------------
def run_setup(cfg):
    token = cfg.get("bot_token", "")
    if not token or "여기에" in token:
        print("config.json 에 bot_token 을 먼저 넣어 주세요.")
        return
    updates = tg_call(token, "getUpdates", {})
    found = {}
    for u in updates:
        msg = u.get("message") or u.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            name = chat.get("title") or " ".join(
                x for x in (chat.get("first_name"), chat.get("last_name")) if x)
            found[chat["id"]] = f"{name} ({chat.get('type')})"
    if not found:
        print("받은 메시지가 없습니다. 텔레그램에서 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요.")
        return
    print("아래 chat_id 를 config.json 의 chat_id 에 넣으세요.")
    for cid, name in found.items():
        print(f"  chat_id = {cid}   ← {name}")


def run_test(cfg):
    for board in active_boards(cfg):
        items = parse_list(fetch(LIST_URL.format(**board)))
        if not items:
            print(f"[{board['name']}] 글을 읽지 못했습니다.")
            continue
        tg_send(cfg, "[시험 발송]\n" + format_item(board, items[0]))
        print(f"[{board['name']}] 시험 발송 완료: {items[0]['title']}")


def active_boards(cfg):
    return [b for b in cfg.get("boards", []) if b.get("enabled", True)]


def run_check(cfg):
    state = load_json(STATE_FILE, {"boards": {}, "fail_count": 0, "fail_alerted": False})
    errors = []
    for board in active_boards(cfg):
        key = f"{board['bbsId']}"
        seen = state["boards"].get(key)
        try:
            items = None
            for attempt in range(3):
                try:
                    items = parse_list(fetch(LIST_URL.format(**board)))
                    break
                except Exception as e:  # 일시 오류는 재시도
                    if attempt == 2:
                        raise
                    time.sleep(5)
            if not items:
                raise RuntimeError("목록에서 글을 하나도 찾지 못함 (사이트 구조 변경 가능)")
        except Exception as e:
            errors.append(f"{board['name']}: {e}")
            log(f"[{board['name']}] 읽기 실패: {e}")
            continue

        ids = [it["id"] for it in items]
        if seen is None:
            # 처음 실행: 지금 있는 글은 '이미 본 글'로 기록만 하고 알림은 보내지 않음
            state["boards"][key] = ids
            log(f"[{board['name']}] 감시 시작 — 기존 글 {len(ids)}건 기록")
            continue

        new_items = [it for it in items if it["id"] not in seen]
        for it in reversed(new_items):  # 오래된 글부터 발송
            try:
                tg_send(cfg, format_item(board, it))
            except Exception as e:
                # 못 보낸 글은 '본 글'로 기록하지 않음 → 다음 실행 때 다시 보냄
                log(f"[{board['name']}] 텔레그램 발송 실패(다음에 재시도): {e}")
                break
            log(f"[{board['name']}] 알림 발송: {it['title']}")
            seen.append(it["id"])
            time.sleep(1)
        state["boards"][key] = seen[-300:]
        if not new_items:
            log(f"[{board['name']}] 새 글 없음")

    # 연속 실패 감시 (사이트 접속 불가·구조 변경을 알아채기 위함)
    if errors:
        state["fail_count"] = state.get("fail_count", 0) + 1
        if state["fail_count"] >= FAIL_ALERT_AFTER and not state.get("fail_alerted"):
            try:
                tg_send(cfg, "⚠️ 국세청 알림 프로그램이 게시판을 계속 읽지 못하고 있습니다.\n"
                             + "\n".join(errors) + "\n로그(nts_alert.log)를 확인해 주세요.")
                state["fail_alerted"] = True
            except Exception as e:
                log(f"경고 발송 실패: {e}")
    else:
        if state.get("fail_alerted"):
            try:
                tg_send(cfg, "✅ 국세청 알림 프로그램이 다시 정상 작동합니다.")
            except Exception:
                pass
        state["fail_count"] = 0
        state["fail_alerted"] = False
    save_json(STATE_FILE, state)


def main():
    import os
    cfg = load_json(CONFIG_FILE, None)
    if not cfg:
        print("config.json 이 없거나 형식이 잘못되었습니다.")
        sys.exit(1)
    # GitHub Actions 등에서는 토큰을 환경변수(Secrets)로 받음 — config.json 값보다 우선
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        cfg["bot_token"] = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    if os.environ.get("TELEGRAM_CHAT_ID"):
        cfg["chat_id"] = os.environ["TELEGRAM_CHAT_ID"].strip()
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "--setup":
        run_setup(cfg)
    elif mode == "--test":
        run_test(cfg)
    else:
        run_check(cfg)


if __name__ == "__main__":
    main()
