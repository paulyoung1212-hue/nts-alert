# 국세청·세무사회 새 글 → 텔레그램 알림

GitHub Actions가 30분마다 아래 게시판을 확인하고, 새 글이 있으면 텔레그램으로 **한 메시지에 묶어** 보냅니다.

| 출처 | 기본 |
| --- | --- |
| [국세청 보도자료](https://www.nts.go.kr/nts/na/ntt/selectNttList.do?mi=2201&bbsId=1028) | 켬 |
| [세무사신문](https://webzine.kacta.or.kr) 회무·세정 (RSS) | 켬 |
| [한국세무사회 언론보도](https://www.kacta.or.kr/notice_view/not_press/press.asp) | 켬 |
| 국세청 보도설명·고시·공고·행정예고·공지사항, 세무사회 보도자료/조세브리핑 | 끔 |

켜고 끄기는 `config.json` 의 `enabled` 를 `true`/`false` 로 바꾸면 됩니다.

## 설정
1. Settings → Secrets and variables → Actions → New repository secret
   - `TELEGRAM_BOT_TOKEN` : 봇 토큰
   - `TELEGRAM_CHAT_ID` : 받을 채팅 ID (그룹은 마이너스로 시작하는 숫자, 여러 곳이면 쉼표로 구분)
2. Actions 탭 → '국세청·세무사회 새 글 알림' → Run workflow → '시험 발송' 체크 후 실행

## 참고
- `config.json` 에 토큰을 적지 마세요(공개 저장소). 토큰은 Secrets에만 넣습니다.
- `seen.json` 은 이미 알린 글 목록입니다(자동 갱신). 새 출처를 켜면 첫 실행 때는 기존 글을 기록만 합니다.
- 한 출처를 계속(약 3시간) 못 읽으면 텔레그램으로 경고가 한 번 오고, 다시 읽히면 '정상 작동' 알림이 옵니다.
- 세무사회 보도자료/조세브리핑은 같은 글이 세무사신문 '회무'에 제목 전체로 올라와서 기본으로 꺼 두었습니다.
