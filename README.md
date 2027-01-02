# youtube-script

YouTube 영상을 **전사(whisper.cpp) → LLM 요약 → 키프레임 리포트**로 만드는 로컬 Flask 앱.
웹 UI에서 URL을 큐에 넣으면 순서대로 전사·요약하고, 결과는 SQLite(FTS5) 이력으로 검색한다.

## 구성

| 파일 | 역할 |
|------|------|
| `app.py` | 서버 진입점(로깅·FD 한도·DB 초기화·서버 실행, 라우트 모듈 등록) |
| `yt_web.py` | Flask 앱 객체·원격 접근 제한·응답 압축·공용 글꼴 |
| `yt_core.py` | 공용 설정(경로·실행 파일·모델 환경변수)·작업 상태·md 저장/파싱 |
| `yt_transcribe.py` / `yt_jobs.py` | whisper 전사·붕괴 판정 / URL 전사 작업(다운로드·썸네일·오디오 보관) |
| `yt_summary.py` / `yt_models.py` / `yt_titles.py` | 요약 생성·다듬기·한눈 요약 / 모델 설정·라벨·`_llm_text` / 제목 한국어 표기 |
| `llm_runners.py` | 계열별 LLM 실행기(Claude·Codex·Grok·Gemini)·Claude 스트리밍·이미지 판정(`run_vision`) |
| `yt_queue.py` / `yt_blog.py` | 처리 큐 도우미 / 블로그 발행 도우미 |
| `routes_*.py` | HTTP 라우트(main·summary·queue·channels·history·media) — `from yt_web import app`으로 붙인다 |
| `db.py` | SQLite 연결·스키마·공용 도우미 — 쿼리는 `db_items`(이력)·`db_channels`(채널·모니터 설정)·`db_terms`(각주 제외)·`db_queue`(처리 큐), 마이그레이션은 `db_migrations`(번호별 함수 목록). 호출은 `db.이름`으로 통일(db.py가 다시 내보냄) |
| `yt_download.py` | yt-dlp 다운로드의 차단 대응 재시도(음성·영상 공용) |
| `keyframe_report.py` + `kf_*.py` | 캡처: 진입점·요약 md 주입 / `kf_base`(설정) · `kf_targets`(대상 고르기) · `kf_frames`(영상 받기·프레임 추출) · `kf_vision`(LLM 비전 분류) |
| `channel_monitor.py` + `cm_*.py` | 채널 감시(launchd 10분): 영상 처리·큐 비우기 / `cm_base`(설정) · `cm_health`(모델 상태 점검) · `cm_notify`(알림) · `cm_detect`(신규 영상 감지) |
| `tools/` | 일회용·보수용 스크립트(일괄 재요약·압축률 소급·오디오 보관 소급) |
| `templates/` | `index.html`(데스크톱) · `mobile.html`(모바일 이력) |
| `static/js/common.js` | 공유 모듈(`window.YS`): 마크다운 렌더·이스케이프·이력 API·키프레임 라이트박스 |
| `static/js/index.js`, `static/js/index-*.js` | 데스크톱 UI 로직(큐·모달·이력) — 읽는 순서는 `AGENTS.md` 코드 구조 |
| `static/css/index.css` | 데스크톱 스타일 |
| `prompt.txt` | 요약 프롬프트(반드시 `{transcript}` 플레이스홀더 포함) |

## 데이터 흐름

```
URL/파일 → yt-dlp(오디오) → whisper.cpp(--output-json) → 전사 .md(res/{date}/)
        → Opus 5/GPT-6 Astra/Grok 라운드로빈 요약(실패 시 다음 순번 폴백) → 요약 .md(res/summary/{date}/) → db.upsert(인덱싱)
        → (옵션) keyframe_report → res/summary/{date}/{stem}.frames/*.jpg + 요약 md에 스트립 주입
```

- **생성 데이터(`res/`, `index.db`)는 git 비추적**(`.gitignore`). 저장소엔 코드/설정만 커밋.
- URL 작업의 다운로드 오디오는 전사 후 삭제(`KEEP_AUDIO=1`이면 보존). 업로드 파일은 보존.

## 실행 / 운영

launchd 에이전트 `com.yhandhs.youtube-script`(KeepAlive)로 상시 구동 — `.venv/bin/python app.py`, 포트 **5001**.

```bash
# 재기동(KeepAlive라 pkill은 무효 — 반드시 kickstart)
launchctl kickstart -k gui/$(id -u)/com.yhandhs.youtube-script
```

- 정적 프런트(html/js/css)는 no-store → **새로고침만으로 반영**. 서버 `.py`(app·yt_*·routes_*·db·keyframe_report 등) 변경은 재기동 필요.
- 로그: `~/Library/Logs/hermes/youtube-script.{out,err}.log`
- 원격 접속(Tailscale 등)은 **이력 모드** — 이력 조회·요약/전사 보기·읽음 표시·삭제는 허용하되, **새 전사·프롬프트 편집·키프레임 생성·로컬 파일 탐색은 차단**(허용 목록은 `yt_web.py`의 `_REMOTE_DATA_ALLOWED`). 사설망(Tailscale, 본인 기기) 전제.

### 추가 큐 API

외부 스크립트·기기가 영상 후보를 올리면 큐 팝업 [추가 큐] 탭에 쌓이고, 화면에서 [큐에 넣기]를 눌러야 처리된다.
주소는 `http://localhost:5001`(맥미니) 또는 Tailscale 주소다. 인증은 없고 루프백·Tailscale 밖에서는 403이다(`lan_guard.py`).

| 요청 | 동작 |
|------|------|
| `POST /queue/inbox` | 올리기 — 한 건 `{"url": …}` 또는 여러 건 `{"items": [ … ]}`(50건까지, 항목은 객체나 URL 문자열) |
| `GET /queue/inbox` | 고르기를 기다리는 목록 `{ok, items: [{yt_id, url, title, channel, source, note, added_at}]}` |
| `DELETE /queue/inbox/<yt_id>` | 지우기(없으면 404). 지운 영상은 다시 올려도 나타나지 않는다 |
| `POST /queue/items` | 추가 큐를 거치지 않고 바로 처리 큐에 넣기 — `{"url", "title"?, "start_sec"?, "capture"?, "distill"?}` |

| 올릴 때 필드 | 필수 | 설명 |
|------|------|------|
| `url` | ○ | `watch?v=`·`youtu.be/`·`shorts/`·`live/`·`embed/`. `t=90`·`t=4m26s`가 있으면 그 시각부터 전사한다 |
| `title`·`channel` |  | 둘 다 주면 유튜브에 묻지 않는다. 빠진 값만 조회해 채운다(300자·100자까지) |
| `source` |  | 올린 쪽 이름. 목록에 보인다(40자까지) |
| `note` |  | 추천 까닭 등 한 줄. 목록에 보인다(500자까지) |

```bash
curl -s http://localhost:5001/queue/inbox -H 'Content-Type: application/json' \
  -d '{"url": "https://youtu.be/XXXXXXXXXXX", "source": "td", "note": "HBM 공급 전망"}'
# {"ok": true, "added": 1, "results": [{"url": "…", "yt_id": "XXXXXXXXXXX", "status": "added", "title": "…"}]}
```

- `results`는 보낸 순서대로다. `status`: `added`, `duplicate`, `error`(`error`에 까닭).
- `duplicate` 값: `history`(이미 전사됨), `queue`(처리 큐 대기 중), `inbox`(이미 올라옴), `dismissed`(화면에서 지움). 중복은 오류가 아니므로 같은 영상을 거듭 보내도 된다.
- HTTP 상태: 한 건이라도 `added`나 `duplicate`면 200, 본문이 잘못됐거나 모두 `error`면 400.

### PO 토큰 공급자 (다운로드 403 방지)

유튜브가 PO 토큰 없는 세션을 봇차단 실험 버킷(SABR-only·DRM·403)에 무작위 배정한다.
걸린 세션은 `HTTP Error 403: Forbidden`으로 다운로드가 막히며, **`player_client`를 바꿔도
우회되지 않는다**(android→SABR, tv→DRM). 이 저장소 밖 구성이라 여기 절차를 남긴다.

```bash
# 1) yt-dlp 플러그인 (이 프로젝트 venv에)
.venv/bin/pip install bgutil-ytdlp-pot-provider

# 2) 토큰 서버 (플러그인과 버전을 맞춘다 — 아래는 1.3.1 기준)
cd ~/projects && git clone --depth 1 --branch 1.3.1 \
  https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git bgutil-pot-provider
cd bgutil-pot-provider/server && npm ci && npx tsc     # build/main.js 생성
#    ⚠️ 업스트림은 [::]:4416(모든 인터페이스)으로 열어 LAN에 노출된다 → src/main.ts의
#    host 두 곳("::", "0.0.0.0")을 "127.0.0.1"로 바꾼 뒤 빌드(2026-10-28 로컬 패치).
#    새 버전으로 다시 받을 때도 이 패치를 재적용하고 lsof -iTCP:4416로 127.0.0.1인지 확인.

# 3) 상시 구동: launchd 에이전트 com.yhandhs.bgutil-pot (KeepAlive, 포트 4416)
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.yhandhs.bgutil-pot.plist

# 4) 확인
curl -s http://127.0.0.1:4416/ping                     # {"server_uptime":...,"version":"1.3.1"}
.venv/bin/yt-dlp -v "<영상URL>" --simulate 2>&1 | grep "PO Token Providers"
#   → bgutil:http-1.3.1 (external) 이 보이면 정상 (script-node/deno는 unavailable이어도 무관)
```

- 서버는 Node(`~/.local/bin/node` → `~/.hermes/node`, 2026-10-28 22.23.4로 보안 업데이트)로 돌고 로그는 `~/Library/Logs/hermes/bgutil-pot.{out,err}.log`.
- venv를 재생성하면 **1)을 다시 설치**해야 한다. 플러그인만 있고 서버가 죽으면 토큰을 못 받아 403이 다시 는다.
- 토큰이 있어도 간헐적으로 걸릴 수 있어, 403이면 큐 지연 전에 **새 세션으로 즉시 1회 재시도**한다(`app.py` 전사 / `keyframe_report.py` 캡처).

## 주요 환경변수

서버 설정은 대부분 `yt_core.py` 한 곳에서 읽는다(경로·실행 파일·모델·타임아웃·동시 실행·오디오 보관·무음 판정). 그 밖의 위치:
whisper 세부값은 `yt_transcribe.py`(`WHISPER_MIN_COVERAGE`·`WHISPER_CHUNK_SEC`·`WHISPER_FIRST_CONTEXT`·`WHISPER_NO_SPEECH`·`WHISPER_VAD`·`WHISPER_VAD_MODEL`),
Gemini 전사 슬롯은 `yt_asr.py`(`GEMINI_FREE_ENV`·`GEMINI_FREE_API_KEY`·`GEMINI_FREE_MAX_SEC`·`GEMINI_ASR_TIMEOUT`),
제목 번역 기본 모델은 `yt_titles.py`(`TITLE_TR_MODEL`·`TITLE_TR_REASONING`), 큐 주기는 `yt_queue.py`(`QUEUE_CYCLE_SEC`), 한눈 요약 생략 길이는
`summary_policy.py`(`YT_BRIEF_MIN_SECONDS`), DB 경로는 `db.py`(`DB_PATH`), 서버 주소·로그는 `app.py`(`HOST`·`PORT`·`LOG_LEVEL`).
실행 중 바로 읽는 비상 스위치: `YT_BRIEF_REBUILD`(yt_summary)·`NAME_FIX`(name_fix). 캡처 관련은 `keyframe_report.py`, 채널 모니터 관련은 `channel_monitor.py`.

| 변수 | 기본 | 설명 |
|------|------|------|
| `KEEP_AUDIO` | (off) | `1`이면 전사 후 다운로드 오디오 보존 |
| `MAX_CONCURRENT_TRANSCRIBE` | 1 | 동시 전사 수 |
| `MAX_CONCURRENT_SUMMARIZE` | 1 | 동시 요약 수 |
| `MAX_CONCURRENT_KEYFRAMES` | 1 | 동시 키프레임 처리 수(세마포어 직렬화) |
| `CLAUDE_BIN` | (자동탐색) | claude CLI 경로(미설정 시 호출 때마다 최신 설치본 탐색) |
| `CLAUDE_TIMEOUT` | 900 | 요약 Claude CLI wall-clock 제한(초) |
| `CODEX_BIN` / `GPT_MODEL` / `GPT_TIMEOUT` | (자동탐색) / gpt-6-astra / 900 | GPT 요약·폴백용 Codex CLI 경로·모델·제한(초) |
| `VISION_MODEL` | claude-sonnet-5-5 | 키프레임 분류·캡션 모델 (Claude) |
| `GROK_MODEL` | (빈 값) | Grok 폴백 모델. **비우면 `-m` 없이 grok CLI 기본 모델**을 쓴다(CLI 업데이트를 자동으로 따라감) |
| `GROK_VISION_FALLBACK` / `GROK_VISION_MODEL` | 1 / (빈 값) | 비전 Claude 3회 실패 시 Grok 폴백(모델은 요약과 동일 기조 — 비우면 CLI 기본) |
| `VIDEO_MAXH` / `FRAME_WIDTH` | 1080 / 1708 | 다운로드 최대 높이 / 프레임 가로폭 |
| `SCENE_THRESHOLD` | 0.3 | ffmpeg 장면전환 임계값([0,1] clamp) |
| `MAX_CANDIDATES` / `MIN_GAP` | 40 / 6 | 후보 프레임 상한 / 근접 중복 제거 간격(초) |
| `MAX_VISUAL_TARGETS` / `TARGET_WINDOW` / `TARGET_INTERVAL` | 12 / 3 / 2 | 전사의 시각 자료 언급 목표 수 / 목표 전후 탐색 범위(초) / 주변 프레임 간격(초) |
| `MAX_FRAMES_PER_SECTION` | 4 | 점수 판정된 최종 캡처의 소제목별 상한 |
| `PROBE_TIMEOUT` / `FFMPEG_TIMEOUT` / `VISION_TIMEOUT` | 30 / 600 / 300 | subprocess 타임아웃(초) |
| `MONITOR_MAX_PIPELINE_ATTEMPTS` | 5 | 자동 처리 최대 시도 횟수 |
| `MONITOR_RETRY_BASE_SEC` | 1200 | 파이프라인 실패 재시도 간격(20분 고정) |

## 키프레임 추출 개요

1. yt-dlp로 저해상도 영상 다운로드(임시 디렉터리).
2. **전사 기반 후보 보강** — 타임스탬프 전사에서 차트·사진·화면·데모 등의 언급을 찾아 전후 프레임을 추가한다.
3. **하이브리드 후보 추출** — 전사 목표 + 균등 간격(`fps=1/N`, 전 구간 커버) + 장면전환(`select='gt(scene,…)'`).
4. **근접 중복 제거**(6초) — 목표 주변과 장면전환 프레임은 비교용으로 보존하고 인접 균등 프레임만 솎는다. 모델 입력 상한은 40장이다.
5. **문맥형 비전 분류** — 이미지와 앞뒤 15초 전사·소제목을 함께 보고 관련성·정보량·가독성을 평가한다. 토킹헤드·청중·장식 B-roll·오프닝·흐림·중복은 계속 제외한다. 자동모니터 팝업에 저장한 Opus 5/GPT-6 Astra/Grok-4.5 순서대로 폴백하며, 수동 캡처는 기존 Opus 5 → Grok-4.5 정책을 유지한다.
6. 비전 모델의 의미 기반 소제목 배치를 우선하고, 미판정·잘못된 번호에만 시간 라벨(`[mm:ss]`)을 폴백으로 적용해 요약 소제목 직후에 캡처를 주입한다.

## 의존성

`requirements.txt` 참고(Flask, yt-dlp[default], python-dotenv 등). 외부 바이너리: **ffmpeg/ffprobe**, **whisper.cpp**, **claude CLI**, **Codex CLI**(GPT), **grok CLI**, **deno**(yt-dlp의 YouTube JS 챌린지 해독용 — 없으면 포맷 누락·다운로드 실패 발생).
