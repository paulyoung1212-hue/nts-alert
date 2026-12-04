# 국세청 보도자료 → 텔레그램 알림

GitHub Actions가 30분마다 [국세청 보도자료](https://www.nts.go.kr/nts/na/ntt/selectNttList.do?mi=2201&bbsId=1028) 게시판을 확인하고, 새 글이 올라오면 텔레그램으로 보냅니다.

## 설정
1. Settings → Secrets and variables → Actions → New repository secret
   - `TELEGRAM_BOT_TOKEN` : 봇 토큰
   - `TELEGRAM_CHAT_ID` : 받을 채팅 ID (여러 명이면 쉼표로 구분)
2. Actions 탭 → '국세청 보도자료 알림' → Run workflow 로 한 번 실행

## 참고
- `config.json` 에 토큰을 적지 마세요(공개 저장소). 토큰은 Secrets에만 넣습니다.
- 다른 게시판(보도설명 자료·고시·공고·공지사항)은 `config.json` 에서 `enabled` 를 `true` 로 바꾸면 같이 받습니다.
- `seen.json` 은 이미 알린 글 목록입니다(자동 갱신).
- 처음 실행할 때는 기존 글을 기록만 하고 알림은 보내지 않습니다.
