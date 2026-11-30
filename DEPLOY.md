# 배포 가이드: Vercel + Neon (무료 상시 운영)

텔레그램이 메시지를 Vercel로 보내면(웹훅), 봇이 처리하고 답한 뒤 다시 대기해요.
초대 기록·사용량·쿨다운은 Neon(Postgres)에 저장돼요. 둘 다 무료 요금제로 충분해요.

```
텔레그램 ──(비밀 헤더 포함)──▶ Vercel  /api/telegram  ──▶ AeroAPI · adsb.fi
                                     │
                                     └──▶ Neon Postgres (초대, 사용량, 쿨다운, 캐시)
```

---

## 0. 준비물
- GitHub 계정, Vercel 계정(GitHub로 가입), Neon 계정(카드 불필요)
- 지금 쓰는 `AEROAPI_KEY`, `TELEGRAM_BOT_TOKEN`

## 1. 비밀값 만들기 (내 컴퓨터)
```powershell
python -m pip install -r requirements.txt
python bot_admin.py secrets
```
`pip` 대신 `python -m pip`을 쓰세요. Anaconda가 있으면 `pip`이 다른 Python에 설치하는 경우가 있어요.
출력된 `INVITE_CODE`, `WEBHOOK_SECRET`을 `.env`에 넣으세요.
초대 코드는 이제 16자 이상이어야 해서 **새 초대 링크**를 쓰게 돼요.

## 2. Neon 데이터베이스
1. Neon에서 **New Project** → Region은 **AWS Asia Pacific (Singapore)**.
2. 프로젝트 화면의 **Connect** → **Connection pooling을 켠 상태**의 연결 문자열을 복사해요.
   (주소에 `-pooler`가 들어 있고 끝이 `?sslmode=require...`인 것)
3. `.env`에 `DATABASE_URL=복사한값`을 넣고 테이블을 만들어요.
   ```powershell
   python bot_admin.py init-db
   ```
   `Tables ready: authorized_chats, cooldowns, ...`가 나오면 성공이에요.
   `No module named 'psycopg'`가 나오면 1단계의 `python -m pip install -r requirements.txt`를 다시 실행하세요.

## 3. GitHub 비공개 저장소에 올리기
```powershell
git init
git add .
git status            # 목록에 .env 가 없어야 해요 (.gitignore가 막아요)
git commit -m "Flight tracker bot"
```
GitHub에서 **Private** 저장소를 만든 뒤 안내대로 `git remote add` → `git push` 하세요.

## 4. Vercel 배포
1. Vercel → **Add New → Project** → 방금 만든 저장소 **Import**.
   FastAPI로 자동 인식돼요 (`app.py`의 `app`).
2. **Environment Variables**에 `.env`의 값을 하나씩 넣어요.
   - `AEROAPI_KEY`, `TELEGRAM_BOT_TOKEN`, `DATABASE_URL`, `INVITE_CODE`, `WEBHOOK_SECRET`
     → **Sensitive** 체크, 환경은 **Production만**
   - 한도 값(`REFRESH_COOLDOWN_SEC` 등)은 기본값을 쓰면 생략해도 돼요.
3. **Deploy**. 끝나면 `https://<프로젝트>.vercel.app/` 을 열어 `{"ok":true}`가 보이는지 확인해요.
   (`vercel.json`에서 실행 지역을 싱가포르 `sin1`로 정해 두었어요. Neon과 가까워 빨라요.)

## 5. 텔레그램을 Vercel에 연결
1. **내 컴퓨터에서 돌리던 `python bot.py`를 먼저 끄세요** (Ctrl+C). 둘이 동시에 받을 수 없어요.
2. 웹훅 등록:
   ```powershell
   python bot_admin.py set-webhook https://<프로젝트>.vercel.app
   ```
   `Webhook set.`과 함께 `Pending updates: 0`, 오류 없음이 나오면 성공이에요.

## 6. 다시 초대하고 테스트
- 예전 초대 기록은 노트북 파일에 있었어서 새 DB엔 없어요. 휴대폰에서 한 번 열어주세요:
  `https://t.me/<봇아이디>?start=<새 INVITE_CODE>`
- `160`, `going jakarta now`, `china`를 보내 보고, Refresh·Live location 버튼도 눌러 보세요.
- 문제가 있으면 Vercel 프로젝트 → **Logs**, 그리고 `python bot_admin.py webhook-info`의 `Last error`를 확인하세요.

---

## 보안 체크리스트

| # | 항목 | 어떻게 지켜지나 |
|---|---|---|
| 1 | 가짜 요청 차단 | 텔레그램만 아는 `WEBHOOK_SECRET`을 모든 요청 헤더로 확인. 틀리면 403, 아무 작업도 안 함 (코드에 포함) |
| 2 | 아무나 쓰지 못하게 | 24자 무작위 초대 코드 + 시간차 공격에 안전한 비교. 초대 안 된 채팅은 무응답 (코드에 포함) |
| 3 | 비밀값 보관 | Vercel 환경변수에 **Sensitive + Production만**. `.env`는 `.gitignore`로 제외, 저장소는 **Private** |
| 4 | 미리보기 주소 노출 | Vercel 기본 보호(Standard Protection)가 미리보기 배포를 막아요. **Production에는 보호를 켜지 마세요** — 텔레그램이 못 들어와요. 미리보기엔 비밀값이 없어서 자동으로 모든 요청을 거절해요 |
| 5 | 불필요한 입구 차단 | FastAPI 자동 문서(`/docs`, `/openapi.json`) 꺼둠. 열린 주소는 `/`와 `/api/telegram` 둘뿐 |
| 6 | 받는 메시지 종류 제한 | 웹훅 등록 시 `message`, `callback_query`만 받도록 설정 (`set-webhook`이 처리) |
| 7 | 중복 처리·비용 폭주 방지 | 같은 update 번호는 한 번만 처리. 하루 조회·월 AeroAPI 상한과 5분 쿨다운을 DB에서 원자적으로 계산 (동시에 20건이 와도 정확히 지켜짐) |
| 8 | DB 연결 암호화 | Neon 연결 문자열의 `sslmode=require`. 설정 검사에서 빠져 있으면 경고 |
| 9 | 로그에 개인정보 남기지 않기 | 메시지 내용은 기록하지 않음. 토큰이 찍히는 라이브러리 로그는 꺼둠 |

**값이 유출됐을 때**
- 봇 토큰: BotFather → `/revoke` → 새 토큰을 Vercel에 넣고 재배포 → `set-webhook` 다시 실행
- `WEBHOOK_SECRET`: `secrets`로 새로 만들어 Vercel에 넣고 재배포 → `set-webhook` 다시 실행
- `DATABASE_URL`: Neon → Roles에서 비밀번호 재설정 → 새 연결 문자열로 교체
- AeroAPI 키: FlightAware에서 새 키 발급 후 기존 키 삭제

---

## 나중에 로컬에서 고치고 테스트할 때
```powershell
python bot_admin.py delete-webhook   # 웹훅 잠시 해제
python bot.py                        # 같은 Neon DB로 로컬 실행 (Ctrl+C로 종료)
python bot_admin.py set-webhook https://<프로젝트>.vercel.app   # 다시 연결
```
코드를 GitHub에 push하면 Vercel이 자동으로 다시 배포해요. 웹훅은 그대로 유지돼요.

## 알아둘 점
- **첫 응답 지연:** 한동안 안 쓰다가 보내면 Vercel과 Neon이 깨어나느라 첫 답이 몇 초 늦을 수 있어요.
- **사용량 확인:** 봇에 `/usage` 또는 `python bot_admin.py usage`.
- **비용:** Vercel Hobby·Neon Free 모두 0원. AeroAPI는 월 $5 무료 범위 안에서 상한이 막아줘요.