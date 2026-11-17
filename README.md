# myKrxBot

KRX 정규장 거래대금 상위 50 종목을 매 영업일 장 마감 후 텔레그램으로 보내는 봇입니다.

- `krx_top_value.py` 가 pykrx 로 코스피·코스닥 전종목 시세를 받아 순위표와
  전 영업일 대비 신규 진입·이탈 종목을 전송합니다.
- `.github/workflows/daily.yml` 이 GitHub Actions 에서 스크립트를 실행합니다.
- 실행 시각 예약은 GitHub 의 `schedule` 이 아니라 **외부 크론 서비스(cron-job.org)** 가 담당합니다.
  (GitHub 의 예약 실행이 이 저장소에서 한 번도 동작하지 않아 교체했습니다.)

## 저장소 Secrets

Settings → Secrets and variables → Actions 에 아래 네 개가 있어야 합니다.

| 이름 | 내용 |
| --- | --- |
| `KRX_ID` | KRX 정보데이터시스템(data.krx.co.kr) 아이디 |
| `KRX_PW` | KRX 정보데이터시스템 비밀번호 |
| `TELEGRAM_BOT_TOKEN` | @BotFather 에게 받은 봇 토큰 |
| `TELEGRAM_CHAT_ID` | 메시지를 받을 채팅 ID |

## 자동 실행 설정 (cron-job.org)

### 1. GitHub 토큰 만들기

1. GitHub → 오른쪽 위 프로필 → **Settings** → 왼쪽 맨 아래 **Developer settings**
   → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**
2. 아래처럼 설정합니다.
   - **Token name**: `mykrxbot-cron`
   - **Expiration**: 가능한 가장 긴 기간 (만료되면 다시 만들어 cron-job.org 에 갱신해야 합니다)
   - **Repository access**: *Only select repositories* → `myKrxBot`
   - **Permissions → Repository permissions → Actions**: **Read and write**
     (Metadata 는 자동으로 Read-only 가 붙습니다. 그 외는 모두 No access)
3. **Generate token** 을 누르고 나오는 `github_pat_...` 문자열을 복사해 둡니다.
   이 화면을 벗어나면 다시 볼 수 없습니다.

### 2. cron-job.org 작업 만들기

1. https://cron-job.org 에 가입(무료)하고 로그인합니다.
2. **Cronjobs** → **Create cronjob** 을 누르고 아래처럼 입력합니다.

**Common 탭**

| 항목 | 값 |
| --- | --- |
| Title | `myKrxBot 거래대금 상위 50` |
| URL | `https://api.github.com/repos/soolsool/myKrxBot/actions/workflows/daily.yml/dispatches` |
| Execution schedule | *Custom* 선택 → Days of month: 전체, Days of week: 월~금, Months: 전체, Hours: `16`, Minutes: `37` |
| Timezone | `Asia/Seoul` |

**Advanced 탭**

| 항목 | 값 |
| --- | --- |
| Request method | `POST` |
| Headers | 아래 세 줄을 각각 추가 |
| Request body | `{"ref":"main"}` |

Headers 세 개:

| Key | Value |
| --- | --- |
| `Authorization` | `Bearer github_pat_여기에_토큰` |
| `Accept` | `application/vnd.github+json` |
| `User-Agent` | `mykrxbot-cron` |

3. **Create** 로 저장한 뒤, 작업 목록에서 **Run now** (▶) 를 눌러 바로 테스트합니다.
   - cron-job.org 의 실행 기록에 상태 코드 **204** 가 찍히면 성공입니다.
   - 몇 초 뒤 GitHub 저장소 **Actions** 탭에 새 실행이 생기고, 30초쯤 뒤 텔레그램에 메시지가 옵니다.
   - **401** 이면 토큰이 잘못됐거나 Authorization 헤더 형식이 틀린 것이고,
     **404** 면 토큰에 이 저장소의 Actions 권한이 없는 것입니다.

### 3. 참고

- 정규장은 15:30 에 마감하고 KRX 시세는 보통 15:45 이전에 반영되므로 16:37 은 충분히 여유 있는 시각입니다.
- 휴장일에는 스크립트가 "거래 데이터 없음" 으로 판단해 아무것도 보내지 않습니다.
- 특정 날짜를 다시 보내려면 GitHub Actions 탭 → 워크플로 → **Run workflow** 에서 날짜(YYYYMMDD)를 입력하면 됩니다.

## 로컬에서 실행

```bash
pip install -r requirements.txt
export KRX_ID=... KRX_PW=... TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...
python krx_top_value.py --dry-run          # 전송 없이 화면에만 출력
python krx_top_value.py --date 20261113    # 특정 일자 전송
```
