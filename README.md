# Elysium KR 공지 봇

Elysium 한국 커뮤니티 텔레그램 공지방([공지방](https://t.me/elysium_KR) · [채팅방](https://t.me/elysium_KR_Chat)) 운영을 돕는 봇 모음입니다.
Hyperliquid KR 공지 봇(hyperliquidkr-ui/hl-kr-tg2x)을 복사해 만들었고, 프로젝트별 값은 모두 `project.json`과 `STYLE.md`에 있습니다.
모든 것은 **GitHub Actions**에서 돌아가고, 관리자는 **텔레그램 봇 DM**에서 버튼으로 승인만 합니다.
Elysium은 **텔레그램 공지방에만 게시**합니다 (`project.json`의 `"x_posting": false`). X는 읽기(트렌드 검색·계정 추적·X 링크 읽기)에만 쓰고, `X_BEARER_TOKEN` 하나로 인증합니다.

---

## 기능 한눈에 보기

| 기능 | 언제 | 관리자 DM에 오는 것 |
|---|---|---|
| **공지방 → X 미러** (`x_posting`이 true일 때만, 지금은 꺼짐) | 공지방에 글이 올라오면 | "X에 올릴까요?" + [✅ X에 게시] [❌ 건너뛰기] |
| **링크로 초안 쓰기** | DM에 X·웹사이트 링크(또는 공지 캡처)를 보내면 | 공지방 스타일 초안 + [📤 공지방에 게시] [❌ 건너뛰기] |
| **트렌드 리포트** | 6시간마다 (한국 09·15·21·03시) | X 화제글 중 1차 소식 초안 (없으면 "새 소식 없음") |
| **계정 추적** | 10분마다 | 지정한 X 계정의 새 원글 초안 (검증을 통과한 내용이 없으면 건너뜀 알림) |
| **텔레그램 채널 추적** | 10분마다 | 지정한 공개 채널의 새 공지 초안 (사진·영상 포함, 지금은 없음) |

흐름: **소싱 → 원출처 추적 → 수치 확인 → 초안 + 검증 메모 → [📤 공지방에 게시] → 공지방에 그대로 복사** (`x_posting`이 true면 이어서 "X에 올릴까요?" → [✅ X에 게시])
버튼을 누른 메시지는 DM에서 자동으로 지워집니다. 실패하면 메시지가 남고 다시 누르면 재시도합니다.

### 팩트체크 (factcheck.py)
초안을 쓰기 전에 봇이 출처를 따라가고 수치를 확인합니다. 게시 버튼은 그대로이고, 확인 결과는 초안 아래 **검증 메모**(공지방에 안 올라감)로 옵니다.
1. **원출처 추적:** 인용 글을 원본까지 최대 3단계 따라가고, 글마다 공식·티어 1·일반 계정인지와 계정 나이를 적습니다
2. **수치 확인:** 글 속 수치를 뽑아 아래처럼 정합니다
   - `$KNTQ` 공급량·투자자·바이백: 공식 계정(`fact_check.official_accounts`) 글에 있을 때만 남김
   - 공식·티어 1 계정(`fact_check.tier1_accounts`)이 쓴 수치: 그대로 남김
   - 추적 계정(@0xOmnia, @chiefkeith1000 등 공식 목록에 없는 `watch_accounts`): 수치는 아래처럼 확인하되, 계정 검증 안내는 하지 않음
   - 글과 인용 원문의 이미지(차트·표)도 같이 보고 수치를 뽑음 (글마다 최대 3장)
   - 그 밖의 수치: DefiLlama 값과 10%(`fact_check.tolerance`) 안이면 남기고, 기간이 없거나 못 찾거나 맞지 않으면 뺌
   - DefiLlama에 접속하지 못하면 그 수치는 빼고, 메모에 접속 실패를 적음
3. **초안:** 남긴 수치만 쓰고, DefiLlama로 확인한 수치가 남으면 링크 아래에 `*Data source: DefiLlama`를 붙임
4. **검증 메모:** ✅·❌ 수치별 결과, 출처 추적, DefiLlama 페이지. 일반 계정이면 상호 팔로워·유저네임 변경 이력을 직접 확인하라고 적음 (X API로 볼 수 없음)

- 트렌드 리포트·계정 추적은 남길 내용이 없으면 초안을 건너뜁니다. DM으로 보낸 링크는 항상 초안을 씁니다
- 웹페이지·캡처는 봇이 원문을 직접 못 읽어서, 초안을 쓴 뒤 초안 속 수치를 확인하고 맞지 않는 수치를 뺍니다
- 초안에 답장으로 고쳐 달라고 하면 출처 줄은 유지되고, 이전 초안에 없던 수치는 새로 넣지 않습니다 (답장에 직접 쓴 수치는 예외)
- `/status`에 DefiLlama 접속 여부가 나옵니다

### 같은 소식 다시 안 보내기
트렌드 리포트·계정 추적·DM 링크가 **최근 3일 동안 보낸 초안 기록을 함께** 봅니다.
- 이미 보낸 글, 그 글을 인용한 글, 이미 보낸 글이 인용한 원문은 건너뜁니다
- 같은 발표를 다시 알리는 글(리마인더·카운트다운·재공유·번역·요약)은 Claude가 걸러 냅니다. 출시처럼 새 진전이 있으면 보냅니다
- DM으로 직접 보낸 링크는 항상 초안을 쓰고, 기록만 남깁니다
- 계정 추적이 건너뛴 글과 이유는 `watch.json`의 `skipped`에 최근 30개 남습니다

### 생태계 프로젝트 소식
Claude가 글마다 **Elysium·Kinetiq 자체 소식(core)**인지 **그 위에서 만드는 다른 프로젝트 소식(ecosystem)**인지 나눕니다.
ecosystem 소식은 `ecosystem_shoutout_account`(@0xOmnia)가 최근 7일 안에 그 프로젝트 계정을 언급·리포스트·인용했거나 그 글을 직접 리포스트·인용했을 때만 초안을 씁니다.
@0xOmnia 본인 글과 DM 링크는 이 조건 없이 초안을 씁니다.

### 사칭·스캠 주의 안내는 빼기
트렌드 리포트와 계정 추적은 "스레드 아래 사칭 글 주의" 같은 일반 보안 안내를 가져오지 않습니다 (누가 올렸든). 실제 해킹·자금 손실 같은 사고 소식은 보냅니다. DM으로 직접 보낸 링크는 그대로 초안을 씁니다.

### X에 올릴 때 (`x_posting`이 true일 때만)
- 공지 끝 푸터(`Elysium_KR` / 공지방 | 채팅방 …)는 빼고 올립니다
- 마지막 X 링크는 **인용 트윗**으로 바꿔 링크 요금을 피합니다 (거부되면 링크 포함으로 다시 시도)
- 사진(최대 4장) 또는 GIF·영상 1개를 첨부합니다
- 긴 글은 Premium 기준 한 트윗 (`X_MAX_WEIGHT`=280이면 스레드로 나눔)

### 초안 스타일
`STYLE.md`가 기준입니다. 이 파일만 고치면 다음 초안부터 반영됩니다.
- 제목은 굵게, 본문은 텔레그램 인용 블록 (소제목이 있는 주간 업데이트형은 소제목만 인용)
- 푸터는 **DM에 고정된 메시지**를 그대로 붙입니다 → 푸터 메시지에 답장으로 `/footer`

---

## DM 명령어

| 명령 | 하는 일 |
|---|---|
| `/start`, `/status` | 설정 점검 (채널·권한·관리자 ID·푸터·X 읽기 키) |
| `/footer` (메시지에 답장) | 그 메시지를 초안 푸터로 고정 |
| 링크 보내기 | 공지방 스타일 초안 작성 (요청을 같이 써도 됨: "짧게") |
| 사진만 보내기 | 캡처 속 글로 초안 작성 (복사 막힌 채널용) |
| 초안에 답장 | "더 짧게" 등 수정 요청 |

---

## 구성

| 파일 | 역할 |
|---|---|
| `project.json` | **프로젝트 설정**: 이름, 검색 키워드, 추적 계정·채널, 푸터 (아래 표) |
| `STYLE.md` | 공지 스타일 가이드 (AI 프롬프트에 그대로 들어감) |
| `project.py` | `project.json`을 읽어 다른 파일에 넘겨줌 |
| `bot.py` | 상시 실행 봇: 미러, 버튼 처리, DM 초안, 계정·채널 추적, 정시 실행 |
| `trends.py` | 트렌드 리포트 (공통 함수: 초안 미리보기, 푸터, X 조회) |
| `writer.py` | 링크·캡처·채널 글로 초안 쓰기 |
| `.github/workflows/mirror.yml` | 봇 실행 |
| `.github/workflows/trends.yml` | 트렌드 리포트 |

### 계속 켜져 있는 구조
- `mirror.yml`은 한 번에 55분 돌고, 시작하자마자 다음 실행을 대기열에 걸어 끊김 없이 이어집니다
- GitHub 예약 실행(cron)은 자주 늦거나 빠지므로, **봇이 트렌드 리포트를 정시에 직접 실행**합니다.
  늦게 도착한 cron 실행은 `guard` 단계에서 건너뜁니다
- **봇을 멈추려면**: Actions → Telegram → X mirror → ⋯ → Disable workflow

### 저장되는 상태 (별도 브랜치)
| 브랜치 | 파일 | 내용 |
|---|---|---|
| `watch-state` | `watch.json` | 추적 계정·채널의 마지막 글 번호, **sent**(계정 추적·DM으로 보낸 초안, 3일), **skipped**(중복·언급 없음으로 건너뛴 글), **heartbeat**(봇 생존·처리 위치), **errors**(최근 오류) |
| `trends-state` | `history.json` | 최근 3일 트렌드 제안 (중복 방지) + 초안별 전송 결과 |

지워도 고장 나지 않습니다 (기준점부터 다시 쌓임).

---

## 설정

### Secrets (Settings → Secrets and variables → Actions)
| 이름 | 값 |
|---|---|
| `TELEGRAM_BOT_TOKEN` | @BotFather 봇 토큰 |
| `TELEGRAM_CHAT_ID` | 공지방 (`@채널아이디` 또는 `-100…`) |
| `TELEGRAM_ADMIN_ID` | 관리자 텔레그램 숫자 ID (봇에게 `/start` 보내면 알려줌) |
| `X_BEARER_TOKEN` | X 개발자 콘솔 앱의 Bearer Token (앱 전용 인증). 트렌드 검색·계정 추적·X 링크 읽기에 사용 (검색은 유료 요금제·크레딧 필요) |
| `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET` | **X에 게시할 때만** (`x_posting`이 true). OAuth 1.0a, Read and write. Elysium은 게시를 끄므로 넣지 않아도 됨. `X_BEARER_TOKEN`이 없으면 읽기에도 이 4개를 씀 |
| `ANTHROPIC_API_KEY` | Claude API 키 |

### 프로젝트 설정 (`project.json`)
| 항목 | 지금 값 | 뜻 |
|---|---|---|
| `project_name` | `Elysium` | 알림 문구·AI 프롬프트에 들어가는 프로젝트 이름 |
| `community_name` | `Elysium 한국 커뮤니티` | 커뮤니티 이름 (프롬프트용) |
| `channel_name` | `Elysium_KR 공지방` | 공지방 이름 (프롬프트용) |
| `trend_keywords` | `Elysium`, `$KNTQ`, `Kinetiq` | 트렌드 리포트 X 검색어 (OR로 묶음, 리트윗·답글 제외) |
| `trends_query` | (비움) | 검색어를 직접 쓰고 싶을 때만. 채우면 `trend_keywords` 대신 사용 |
| `related_keywords` | `Elysium`, `$KNTQ`, `Kinetiq` | `계정:kw`로 지정한 계정은 이 키워드가 든 글만 가져옴 |
| `watch_accounts` | `Enter_Elysium`, `Kinetiq_xyz`, `0xOmnia`, `chiefkeith1000` | 새 원글을 추적할 X 계정. `"계정:kw"`는 관련 글만 |
| `watch_tg_channels` | (없음) | 새 글을 추적할 텔레그램 공개 채널 아이디 (복사 제한 채널은 불가) |
| `footer_name` | `Elysium_KR` | 푸터 첫 줄. DM 고정 푸터를 알아보는 표시 |
| `ecosystem_shoutout_account` | `0xOmnia` | 생태계 프로젝트 소식은 이 계정이 그 프로젝트를 언급·리포스트·인용했을 때만 초안을 씀. 비우면 이 조건 없음 |
| `ecosystem_shoutout_days` | `7` | 위 계정의 최근 며칠 글까지 언급으로 볼지 |
| `fact_check` | 티어 1 12개, 공식 2개 | 팩트체크 설정: `tier1_accounts`, `official_accounts`, `new_account_days`(180), `tolerance`(0.10), `defillama_chain_keys`, `defillama_chain_fees_protocol` |
| `x_posting` | `false` | true면 공지방 글마다 "X에 올릴까요?" 승인 요청을 보냄. false면 텔레그램에만 게시 |
| `footer_links` | 공지방, 채팅방 | 기본 푸터 둘째 줄의 [글자, 링크]. 앞의 두 글자가 든 줄을 푸터로 보고 X에는 빼고 올림 |

### Variables (Settings → Secrets and variables → Actions → Variables, 모두 선택)
| 이름 | 기본 | 뜻 |
|---|---|---|
| `X_MAX_WEIGHT` | 25000 | X 글 길이 기준. Premium이 아니면 `280` (스레드로 나눔) |
| `TRENDS_FETCH_COUNT` | 50 | 한 번에 가져올 X 글 수 (비용 = 글 수 × 약 7원) |
| `TRENDS_QUERY` | (없음) | 넣으면 `project.json`보다 우선하는 X 검색어 |
| `WATCH_ACCOUNTS`, `WATCH_TG_CHANNELS` | (없음) | 넣으면 `project.json`보다 우선 (쉼표로 구분) |

트렌드 검색 기간은 `trends.yml`의 `TRENDS_WINDOW_HOURS`(6, 실행 간격과 같게)입니다.

수동 실행: Actions → Trends report → Run workflow (`best_one` 체크 시 제일 나은 1건만)

---

## 다른 프로젝트에 적용하기

코드는 고치지 않습니다. **`project.json`과 `STYLE.md`만** 바꾸면 됩니다.

### 1. 저장소 복사
1. 이 저장소 Settings → **Template repository** 체크
2. **Use this template** → 새 저장소 생성 (Public 권장: Actions 무료)
3. 새 텔레그램 봇 생성 → 그 프로젝트 공지방 관리자로 추가 (메시지 게시 권한 포함)
4. 위 Secrets 입력. 텔레그램 3개는 새로, X·Claude 키는 같은 걸 써도 됨 (비용 합산). X에 게시하지 않으면 X는 `X_BEARER_TOKEN`만 있으면 됨
5. 봇에게 `/start` → 받은 숫자를 `TELEGRAM_ADMIN_ID`에 → `/status`로 점검

### 2. 프로젝트에 맞게 바꿀 곳
| 파일 | 바꿀 것 |
|---|---|
| `project.json` | 이름, 공지방 이름, 검색 키워드, 관련 키워드, 추적 계정·채널, X 게시 여부, 푸터 이름·링크 |
| `STYLE.md` | 공지방 스타일·예시 (가장 중요) |

트렌드 실행 시각은 `trends.yml`의 cron과 `bot.py`의 `SCHEDULES`가 같아야 합니다 (지금은 한국 09·15·21·03시).

### 3. 비용 (월, 대략)
| 항목 | 금액 |
|---|---|
| X 검색 (50개 × 하루 4회) | 약 4만 원 |
| 계정·채널 추적 초안 | 새 글 1개당 약 150~200원 |
| X 게시 | 1건당 약 20원 (링크 포함 시 약 280원) |
| Claude (트렌드·초안) | 월 1~3만 원 |
| GitHub Actions | Public 저장소면 무료 |

---

## 문제가 생겼을 때

| 증상 | 확인 |
|---|---|
| DM에 아무 반응 없음 | 봇에게 `/status`. 답이 없으면 Actions에서 mirror 실행 중인지, `watch-state`의 `heartbeat` 시간이 최근인지 |
| 초안이 안 옴 | `watch-state`의 `errors`, `trends-state`의 각 항목 `result` |
| "다른 프로그램이 같은 봇 토큰…" 알림 | 같은 봇 토큰을 다른 곳(예: Claude Code 텔레그램 연결)에서 쓰는 중 → 해제 |
| X 게시 실패 `402 credits depleted` | X 개발자 콘솔에서 크레딧 충전 |
| 공지방 게시 실패 | 봇의 공지방 "메시지 게시" 권한 (`/status`) |
| `/status`에서 "고정된 메시지가 푸터가 아님" | 푸터 메시지에 `project.json`의 `footer_name`(`Elysium_KR`)이 들어 있어야 함 |
| 로고 이모지가 🌧로 보임 | 텔레그램 정책상 봇은 커스텀 이모지를 못 씀 → 게시 후 공지방에서 수정 |
