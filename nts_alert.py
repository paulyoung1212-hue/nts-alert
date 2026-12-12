# -*- coding: utf-8 -*-
"""
국세청·세무사회 새 글 → 텔레그램 알림

사용법
  python nts_alert.py --setup   : 텔레그램 chat_id 확인 (봇에게/그룹에 메시지를 보낸 뒤 실행)
  python nts_alert.py --test    : 켜 둔 출처마다 최신 글 1건을 묶어서 시험 발송
  python nts_alert.py           : 새 글 확인 후 알림 (주기적으로 실행)

출처 종류(config.json 의 boards[].type)
  nts   : 국세청 게시판 (bbsId, mi)
  rss   : RSS 주소 목록 (urls) — 세무사신문 등
  kacta : 한국세무사회 게시판 (path, 예: /notice_view/not_press/press.asp)
  sheet : 구글시트(링크 보기 공개)의 A열 id·B열 본문 — Claude 예약 작업이 쓴 메시지를 그대로 전달

외부 라이브러리 없이 파이썬 기본 기능만 사용합니다.
"""
import csv
import html
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "seen.json"
LOG_FILE = BASE / "nts_alert.log"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
FAIL_ALERT_AFTER = 6   # 같은 출처가 연속으로 이만큼 실패하면 텔레그램으로 경고 1회
KEEP_SEEN = 300        # 출처마다 기억할 글 수
MSG_LIMIT = 3900       # 텔레그램 한 메시지 글자 수 한도(4096)보다 조금 작게


def log(msg):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        if LOG_FILE.stat().st_size > 1_000_000:
            LOG_FILE.write_text(LOG_FILE.read_text(encoding="utf-8")[-500_000:], encoding="utf-8")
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


def fetch(url, encoding="utf-8", timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(encoding, errors="replace")


def fetch_retry(url, encoding="utf-8"):
    for attempt in range(3):
        try:
            return fetch(url, encoding)
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5)


def clean(s):
    # 진짜 태그(<img ..>, </a> 등)만 지움 — 세무사회 제목의 '<조세일보 외>' 같은 글자는 남김
    s = re.sub(r"<!--.*?-->|</?[A-Za-z][^>]*>", "", s, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


# ---------------- 국세청 게시판 ----------------
NTS = "https://www.nts.go.kr"
NTS_LIST = NTS + "/nts/na/ntt/selectNttList.do?mi={mi}&bbsId={bbsId}"
NTS_VIEW = NTS + "/nts/na/ntt/selectNttInfo.do?mi={mi}&nttSn={id}"
ROW_RE = re.compile(r"<tr\b.*?</tr>", re.S | re.I)
LINK_RE = re.compile(r'<a\b[^>]*class="nttInfoBtn"[^>]*>', re.I)
ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
DEPT_RE = re.compile(r'class="bbs_tit".*?</td>\s*<td data-table="write">(.*?)</td>', re.S)
DATE_RE = re.compile(r'data-table="date">\s*(\d{4}\.\d{2}\.\d{2})')


def parse_nts(page_html, board):
    items = []
    for row in ROW_RE.findall(page_html):
        m = LINK_RE.search(row)
        if not m:
            continue
        attrs = dict(ATTR_RE.findall(m.group(0)))
        nid = attrs.get("data-id", "")
        if not nid.isdigit():
            continue
        dm, dt = DEPT_RE.search(row), DATE_RE.search(row)
        items.append({
            "id": nid,
            "title": html.unescape(attrs.get("title", "")).strip(),
            "meta": " · ".join(x for x in (dt.group(1) if dt else "",
                                          clean(dm.group(1)) if dm else "") if x),
            "url": NTS_VIEW.format(mi=board["mi"], id=nid),
        })
    return items


def list_nts(board):
    return parse_nts(fetch_retry(NTS_LIST.format(**board)), board)


# ---------------- RSS (세무사신문 등) ----------------
def parse_rss(xml_text):
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    items = []
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()
        title = clean(it.findtext("title") or "")
        if not link or not title:
            continue
        m = re.search(r"idxno=(\d+)", link)
        pub = (it.findtext("pubDate") or "").strip()
        items.append({"id": m.group(1) if m else link, "title": title,
                      "meta": pub[:10].replace("-", "."), "url": link})
    return items


def list_rss(board):
    merged, seen_ids = [], set()
    for url in board["urls"]:
        for it in parse_rss(fetch_retry(url)):
            if it["id"] not in seen_ids:
                seen_ids.add(it["id"])
                merged.append(it)
    merged.sort(key=lambda x: (x["meta"], x["id"]), reverse=True)  # 최신 글이 앞
    return merged


# ---------------- 한국세무사회 게시판 ----------------
KACTA = "https://www.kacta.or.kr"
KACTA_ROW_RE = re.compile(
    r"goView\((\d+),(\d+)\)\">(.*?)</a>\s*</td>\s*<td[^>]*><font[^>]*>(\d{4}-\d{2}-\d{2})", re.S)
KACTA_TITLE_RE = re.compile(r"제 목</b></font></td>\s*<td[^>]*>(.*?)</td>", re.S)


def kacta_view_url(board, key):
    return f"{KACTA}{board['path']}?mode=view&GotoPage=1&bbs_key={key}"


def parse_kacta(page_html, board):
    items = []
    for _page, key, title, date in KACTA_ROW_RE.findall(page_html):
        items.append({"id": key, "title": clean(title), "meta": date.replace("-", "."),
                      "url": kacta_view_url(board, key)})
    return items


def list_kacta(board):
    return parse_kacta(fetch_retry(KACTA + board["path"], "euc-kr"), board)


def kacta_full_title(item):
    """목록 제목은 잘려 있어(… / ...) 새 글일 때만 본문 화면에서 제목 전체를 읽음"""
    if not re.search(r"(…|\.\.\.)\s*$", item["title"]):
        return item
    try:
        m = KACTA_TITLE_RE.search(fetch(item["url"], "euc-kr"))
        if m and clean(m.group(1)):
            full = clean(m.group(1))
            if len(full) >= len(item["title"]) - 3:
                item["title"] = full
    except Exception as e:
        log(f"제목 전체 읽기 실패(목록 제목 사용): {e}")
    return item


# ---------------- 구글시트 (Claude 예약 작업 메시지) ----------------
def list_sheet(board):
    """A열 id, B열 본문(여러 줄 가능). 첫 줄은 머리글. 아래쪽 행이 최신."""
    url = (f"https://docs.google.com/spreadsheets/d/{board['sheet_id']}"
           f"/export?format=csv&gid={board.get('gid', 0)}")
    rows = list(csv.reader(io.StringIO(fetch_retry(url))))
    items = []
    for row in rows[1:]:
        if len(row) >= 2 and row[0].strip() and row[1].strip():
            items.append({"id": row[0].strip(), "title": row[1].strip(), "meta": "", "url": ""})
    items.reverse()  # 다른 출처처럼 최신이 앞
    if not items:
        items = [{"id": "__empty__", "title": "", "meta": "", "url": ""}]  # 빈 시트도 정상으로 봄
    return items


LISTERS = {"nts": list_nts, "rss": list_rss, "kacta": list_kacta, "sheet": list_sheet}


def board_type(b):
    return b.get("type", "nts")


def board_key(b):
    return str(b.get("key") or b.get("bbsId"))


def list_items(board):
    return LISTERS[board_type(board)](board)


def enrich(board, item):
    if board_type(board) == "kacta":
        return kacta_full_title(item)
    return item


# ---------------- 텔레그램 ----------------
def tg_call(token, method, params):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode("utf-8")
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
        res = json.loads(r.read().decode("utf-8"))
    if not res.get("ok"):
        raise RuntimeError(f"텔레그램 오류: {res}")
    return res["result"]


def tg_send(cfg, text, preview=False):
    params = {"text": text, "parse_mode": "HTML",
              "link_preview_options": json.dumps({"is_disabled": not preview})}
    for chat_id in str(cfg["chat_id"]).split(","):
        tg_call(cfg["bot_token"], "sendMessage", dict(params, chat_id=chat_id.strip()))


def esc(s):
    return html.escape(s, quote=False)


def build_messages(groups, head="📢 새 소식"):
    """groups: [(출처 이름, [글, ...]), ...] → 텔레그램 메시지 목록(길면 나눔)"""
    total = sum(len(items) for _, items in groups)
    blocks = []
    for name, items in groups:
        lines = [f"<b>[{esc(name)}]</b>"]
        for it in items:
            meta = f" <i>({esc(it['meta'])})</i>" if it.get("meta") else ""
            lines.append(f'• <a href="{html.escape(it["url"])}">{esc(it["title"])}</a>{meta}')
        blocks.append(lines)
    messages, cur = [], f"{head} {total}건\n"
    for lines in blocks:
        for i, line in enumerate(lines):
            piece = ("\n" if i == 0 else "") + line + "\n"
            if len(cur) + len(piece) > MSG_LIMIT:
                messages.append(cur.rstrip())
                cur = f"{head} (이어서)\n" + (f"\n{lines[0]}\n" if i else "")
                piece = ("\n" if i == 0 else "") + line + "\n"
            cur += piece
    messages.append(cur.rstrip())
    return messages, total


# ---------------- 실행 모드 ----------------
def active_boards(cfg):
    return [b for b in cfg.get("boards", []) if b.get("enabled", True)]


def run_setup(cfg):
    token = cfg.get("bot_token", "")
    if not token or "여기에" in token:
        print("config.json 에 bot_token 을 먼저 넣어 주세요.")
        return
    found = {}
    for u in tg_call(token, "getUpdates", {}):
        msg = u.get("message") or u.get("channel_post") or u.get("my_chat_member") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            name = chat.get("title") or " ".join(
                x for x in (chat.get("first_name"), chat.get("last_name")) if x)
            found[chat["id"]] = f"{name} ({chat.get('type')})"
    if not found:
        print("받은 메시지가 없습니다. 봇에게(또는 봇이 있는 그룹에) 메시지를 보낸 뒤 다시 실행하세요.")
        return
    print("아래 chat_id 를 config.json(또는 GitHub 비밀값 TELEGRAM_CHAT_ID)에 넣으세요.")
    for cid, name in found.items():
        print(f"  chat_id = {cid}   ← {name}")


def run_test(cfg):
    groups = []
    for board in active_boards(cfg):
        try:
            items = list_items(board)
        except Exception as e:
            print(f"[{board['name']}] 읽기 실패: {e}")
            continue
        if board_type(board) == "sheet":
            print(f"[{board['name']}] 시트 행 {len([i for i in items if i['id'] != '__empty__'])}건 읽음(시험 발송에서는 생략)")
            continue
        if items:
            groups.append((board["name"], [enrich(board, items[0])]))
            print(f"[{board['name']}] 최신 글: {items[0]['title']}")
        else:
            print(f"[{board['name']}] 글을 찾지 못했습니다.")
    if not groups:
        raise SystemExit("보낼 글이 없습니다.")
    messages, _ = build_messages(groups, head="🧪 시험 발송 —")
    for m in messages:
        tg_send(cfg, m)
    print("시험 발송 완료")


def load_state():
    state = load_json(STATE_FILE, {})
    state.setdefault("boards", {})
    # 예전 형식(전체 실패 횟수 하나)을 출처별로 바꿈
    if not isinstance(state.get("fail"), dict):
        state["fail"] = {}
    if not isinstance(state.get("fail_alerted"), dict):
        state["fail_alerted"] = {}
    state.pop("fail_count", None)
    return state


def run_check(cfg):
    state = load_state()
    groups, pending, errors, recovered = [], [], [], []
    raw_messages, raw_pending = [], []   # 구글시트 출처: 본문을 그대로 한 통씩

    for board in active_boards(cfg):
        key, name = board_key(board), board["name"]
        try:
            items = list_items(board)
            if not items:
                raise RuntimeError("목록에서 글을 하나도 찾지 못함 (사이트 구조 변경 가능)")
        except Exception as e:
            log(f"[{name}] 읽기 실패: {e}")
            state["fail"][key] = state["fail"].get(key, 0) + 1
            if state["fail"][key] >= FAIL_ALERT_AFTER and not state["fail_alerted"].get(key):
                errors.append((key, f"{name}: {e}"))
            continue

        if state["fail_alerted"].get(key):
            recovered.append(name)
        state["fail"][key] = 0
        state["fail_alerted"][key] = False

        seen = state["boards"].get(key)
        if seen is None:
            state["boards"][key] = [it["id"] for it in items]
            log(f"[{name}] 감시 시작 — 기존 글 {len(items)}건 기록")
            continue
        new_items = [it for it in items if it["id"] not in seen]
        if not new_items:
            log(f"[{name}] 새 글 없음")
            continue
        new_items = [enrich(board, it) for it in reversed(new_items)]  # 오래된 글부터
        if board_type(board) == "sheet":
            for it in new_items:
                if it["id"] == "__empty__":
                    continue
                body = esc(it["title"])
                head = f"<b>[{esc(name)}]</b>\n"
                for i in range(0, len(body), MSG_LIMIT):
                    raw_messages.append(head + body[i:i + MSG_LIMIT])
            raw_pending.append((key, [it["id"] for it in new_items]))
            continue
        groups.append((name, new_items))
        pending.append((key, [it["id"] for it in new_items]))

    if groups:
        messages, total = build_messages(groups)
        try:
            for i, m in enumerate(messages):
                tg_send(cfg, m, preview=(total == 1))
                if i + 1 < len(messages):
                    time.sleep(1)
        except Exception as e:
            # 못 보낸 글은 '본 글'로 기록하지 않음 → 다음 실행 때 다시 보냄
            log(f"텔레그램 발송 실패(다음에 재시도): {e}")
            pending = []
        for key, ids in pending:
            state["boards"][key] = (state["boards"][key] + ids)[-KEEP_SEEN:]
        if pending:
            log(f"알림 발송: {total}건 / 메시지 {len(messages)}개")

    if raw_messages:
        try:
            for m in raw_messages:
                tg_send(cfg, m)
                time.sleep(1)
            for key, ids in raw_pending:
                state["boards"][key] = (state["boards"][key] + ids)[-KEEP_SEEN:]
            log(f"시트 메시지 발송: {len(raw_messages)}통")
        except Exception as e:
            log(f"시트 메시지 발송 실패(다음에 재시도): {e}")
    else:
        for key, ids in raw_pending:   # '__empty__'만 있던 경우 기록
            state["boards"][key] = (state["boards"][key] + ids)[-KEEP_SEEN:]

    notes = []
    if errors:
        notes.append("⚠️ 알림 프로그램이 아래 게시판을 계속 읽지 못하고 있습니다.\n"
                     + "\n".join(esc(msg) for _, msg in errors))
    if recovered:
        notes.append("✅ 다시 정상 작동: " + ", ".join(esc(n) for n in recovered))
    for note in notes:
        try:
            tg_send(cfg, note)
            for key, _ in errors:
                state["fail_alerted"][key] = True
        except Exception as e:
            log(f"경고 발송 실패: {e}")
    save_json(STATE_FILE, state)


def main():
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
