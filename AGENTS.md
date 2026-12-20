# youtube-script 작업 규칙

YouTube 영상을 전사(whisper.cpp)하고 한국어로 요약·캡처해 서재(5001)에 쌓고 블로그로 발행하는 서비스다.
이 문서에는 **지금 지켜야 할 규칙**만 둔다. 도입 계기 영상·실측 수치·소급 건수·백업 이름·뒤집힌 옛 결정은 `docs/HISTORY.md`, 구성 표·환경변수 표·PO 토큰 절차는 `README.md`를 본다.

- 서버는 launchd `com.yhandhs.youtube-script`(KeepAlive, `.venv/bin/python app.py`, 포트 5001)다. `.py`를 고치면 `launchctl kickstart -k gui/$(id -u)/com.yhandhs.youtube-script`, 정적 프런트는 새로고침만으로 반영된다.
  - **큐가 전사 중이면 재시작을 미룬다**(2026-12-07 실측): drain 자식(`channel_monitor.py --drain-only`)은 새 세션으로 떠 있어도 kickstart에 함께 죽고, 서버 안의 전사 잡도 사라진다 — 큐 항목은 '전사 잡 소실(서버 재시작)'으로 재시도 예약되어 받은 만큼의 전사를 처음부터 다시 한다. 재시작 전에 `pgrep -f whisper-cli`·큐의 processing 항목을 본다.
- 채널 감시는 launchd `com.yhandhs.youtube-monitor`(10분 주기, 2026-11-18 사용자 결정 — plist `StartInterval`과 `yt_queue.QUEUE_CYCLE_SEC`를 함께 바꾼다. 403은 간격과 무관함을 로그로 확인)다. 서버 로그는 `~/Library/Logs/hermes/youtube-script.{out,err}.log`.
- 비상 스위치 환경변수는 launchd plist에 넣고 kickstart한다.

## 코드 구조 (2026-11-16~17 리팩토링)

- **원칙**: 동작은 바꾸지 않고 옮기기·합치기만 한다. HTTP 라우트 주소·응답은 그대로 둔다(채널 모니터·일괄 재요약이 HTTP로 부른다). 공용 UI 자산(`hermes-theme.{js,css}`·`model-selector.{js,css}`)은 `~/projects/hermes-reader-fonts/ui/` 단일 정본을 `/reader-fonts/ui/`로 서빙하며, `llm_catalog_fallback.py`는 wm과 동일하게 유지한다.
- **LLM 실행은 `llm_runners.py` 한 곳**(1단계)
  - `run_text(계열, 프롬프트, model·effort·purpose·title·timeout, postprocess)`가 Claude(json)·Codex·Grok(--prompt-file)·Gemini(API) 단일턴을 실행하고 이력(llm_log)을 남긴다.
  - `postprocess`를 주면(요약) 다듬은 결과가 비었을 때 '빈 응답' 실패로 기록한다.
  - Claude stream-json 요약은 `stream_claude`가 ("model", id)·("text", 조각)을 내보내고 `StreamOutcome`을 돌려준다(모니터 슬롯 경로·수동 경로가 함께 쓴다).
  - app 쪽은 계열별 기본 모델·실행 파일을 채우는 `yt_models._llm_text`와 얇은 래퍼(`_summarize_with_gpt/grok/gemini`, 제목 번역·한눈 요약용 `_TITLE_TR_PROVIDERS`)만 남는다 — 새 계열은 `llm_runners.run_text`에 분기 하나와 `_llm_text` 기본 모델 한 줄로 붙인다.
  - Grok 문체 보정(`_GROK_STYLE_NOTE`)은 `_summarize_with_grok` 래퍼가 붙인다.
  - 이미지를 보는 호출은 `run_vision(계열, 프롬프트, model·images·title·timeout, finish, …)`이 맡는다(캡처). 응답 해석과 실패 기록은 호출처가 `finish`로 넘긴다. 추론 수준·CLI 최소 구성 인자는 붙이지 않는다(Read 도구가 필요하다).
- **app.py는 진입점만**(2단계)
  - 기능별 모듈로 나눴다 — `yt_web`(Flask 앱·원격 접근 제한 `_REMOTE_DATA_ALLOWED`·압축), `yt_core`(설정·jobs·md 도구), `yt_transcribe`, `yt_jobs`, `yt_models`, `yt_summary`, `yt_titles`, `yt_queue`, `yt_blog`, 라우트 `routes_main/summary/queue/channels/history/media`.
  - 라우트 모듈은 `from yt_web import app`으로 `@app.route`를 그대로 쓰므로 엔드포인트 이름이 예전과 같다(Blueprint 아님). app.py가 라우트 모듈을 가져와야 라우트가 붙는다(`ROUTE_MODULES`).
  - 다른 모듈의 이름은 `yt_core.SUMMARY_DIR`처럼 **모듈 이름을 붙여** 부른다 — 시험에서 `monkeypatch.setattr(yt_core, "GROK_BIN", …)`처럼 그 이름이 사는 모듈을 바꿔 끼우면 모든 호출처에 먹는다(`app.X`로 바꾸면 안 먹는다).
  - 새 기능은 맞는 모듈에 넣고 라우트 모듈끼리는 서로 가져오지 않는다(공용 도우미는 `yt_*`로).
  - 문자열 배선 검사 테스트는 `tests/test_regression._server_src()`(app.py+yt_*+routes_* 합본)를 읽는다.
  - 분할은 일회용 도구로 했고 옮긴 구문 342개가 모듈 한정자만 빼면 원본과 같음을 대조했다.
- **프런트 공용화**(3단계)
  - 모바일 화면(`/m`)의 스크립트·스타일은 `static/js/mobile.js`·`static/css/mobile.css`다(템플릿 `templates/mobile.html`은 마크업과 자원 목록만, 같은 자리에서 일반 `<script>`/`<link>`로 실어 실행 순서·전역 함수가 예전과 같다).
  - PC(`index.js`)와 모바일에 같은 글로 두 벌 있던 계산·API는 `common.js`의 `YS.fmtUnreadDur`·`YS.hms`·`YS.thumbFallback`·`YS.termSenseTitle`·`YS.uploaderSort`·`YS.queueApi`로 모았고, 양쪽 옛 함수 이름은 한 줄 래퍼로 남아 onclick·템플릿 문자열 호출처가 그대로다.
  - 같은 이름이어도 상태 배열(`_historyItems`↔`ALL`)·DOM이 다른 함수(toggleRead·deleteCard 등)는 억지로 합치지 않았다.
  - 새 기능이 양쪽에 필요하면 계산·API는 `YS`에, 그리기만 각 화면에 둔다.
  - 문자열 배선 테스트는 모바일을 `tests/test_regression._read_src`(html+mobile.js+mobile.css 합본)로 읽는다.
- **DB 영역 분리**(4단계)
  - `db.py`는 연결(`_conn`·`close_conn`)·스키마(`_SCHEMA`)·공용 도우미(`_now`·`_after`·`_json_list/_dict`)·경로 상수만 두고, 쿼리는 `db_items`·`db_channels`·`db_terms`·`db_queue`로 나눴다.
  - **호출은 계속 `db.이름`** — db.py 끝에서 네 모듈의 이름을 다시 내보낸다. 영역 모듈 안에서도 db의 다른 이름은 `db.`를 붙여 부르므로(같은 모듈 안 호출도) 시험의 `monkeypatch.setattr(db, …)`·`importlib.reload(db)`가 예전처럼 먹는다.
  - 새 쿼리 함수는 맞는 영역 모듈에 넣고 db.py의 다시 내보내기 목록에 이름을 더한다(안 더하면 `db.새이름`이 없다).
  - 마이그레이션은 `db_migrations.MIGRATIONS`(번호별 함수, **역사적 순서 그대로 — v20이 v19보다 앞**)이고 `db.init()`은 시작 때 읽은 user_version보다 큰 번호만 목록 순서대로 돌린다.
  - 분리 때 마이그레이션 26개·쿼리 구문 전부가 `db.` 접두어만 빼면 원본과 같고, 새 DB 스키마가 글자까지 같음을 대조했다.
- **설정 위치**(4단계)
  - 서버 환경변수는 대부분 `yt_core`의 설정 블록 한 곳이다.
  - 도메인에 붙은 값(whisper 세부값 `yt_transcribe`, 제목 번역 기본 모델 `yt_titles`, 큐 주기 `yt_queue`, 한눈 요약 생략 길이 `summary_policy`)은 그 모듈에 두고 README '주요 환경변수'에 위치를 적었다 — 옮기면 시험의 패치 대상만 바뀌고 얻는 게 없어 그대로 뒀다.

- **다운로드 재시도는 `yt_download.py` 한 곳**(11-17)
  - 음성(`yt_jobs.run_job`)과 영상(`kf_frames.download_video`)이 `download_with_retry`를 함께 쓴다: 3번 시도, 1번 실패 → 곧바로 2번, 2번 실패 → 75초 뒤 3번.
  - **대체 클라이언트를 쓰는 시도와 재시도 조건은 호출처가 넘긴다** — 음성은 3번째에 대체·403만 재시도, 영상은 1번째에 대체·빈 파일·포맷 없음·SABR까지 재시도. 실측으로 따로 맞춘 값이라 하나로 합치지 않는다.
  - 스트림 잘림 감지(`after_download`)·취소 확인(`should_stop`)·알림 문구(`on_retry`)는 호출처가 넘긴다.
  - **403이 잦아지면 먼저 yt-dlp 버전을 본다**(2026-11-19·12-12 실측): 2026.7.4(넉 달 묵음)에서 기본 클라이언트(android_vr)가 모든 영상에서 403이었고, 2026.10.26에서도 11-23부터 deno n-challenge(`addOnDisposeCallback`) 오류·403이 잦아 2026.12.6(`yt-dlp-ejs 0.9.0`)으로 올려 해결했다. 올릴 때는 임시 venv에서 기본·대체 다운로드를 먼저 시험하고, `requirements.txt` 핀도 함께 바꾼 뒤 서버를 재시작한다. bgutil 플러그인은 실행 중인 토큰 서버(4416)와 같은 1.3.1을 유지한다.
- **캡처는 `kf_*` 네 모듈 + 진입점**(11-17)
  - `kf_base`(설정값·ffmpeg 경로·`_hms`) / `kf_targets`(요약·전사에서 캡처 대상 고르기, 오프닝 제외) / `kf_frames`(영상 받기·후보 프레임 추출) / `kf_vision`(비전 판정 `classify_and_assign`, 실패 사유 `_LAST_VISION_ERR`).
  - `keyframe_report.py`에는 진입점 `generate_keyframes`와 요약 md에 끼워 넣는 코드만 남는다.
  - 캡처 설정은 `kf_base` 한 곳이고 테스트는 `monkeypatch.setattr(kf_base, "FRAME_WIDTH", …)`처럼 거기 값을 바꾼다.
- **채널 감시는 `cm_*` 네 모듈 + 진입점**(11-17)
  - `cm_base`(설정값·알림용 환경 파일 읽기·재시도 간격) / `cm_health`(요약 모델 상태 점검 `summarizer_gate`) / `cm_notify`(텔레그램 알림) / `cm_detect`(신규 영상 감지·걸러내기·큐 적재 `poll_channels`, `_defer_policy`).
  - **텔레그램은 실패·경고만 보낸다**(2026-11-19 사용자 지시): 자동 요약 완료·캡처 재시도 성공·캡처 재시도 예약은 알리지 않고 로그(`youtube-monitor.out.log`)에만 남긴다. 캡처가 다시 해 볼 수 없게 실패하면 '⚠️ 캡처 실패 — 요약은 완료'로 알린다. 성공 알림을 되살리지 말 것.
  - `channel_monitor.py`에는 영상 처리(`process_video`)·큐 비우기(`drain`)·`main`만 남는다. launchd가 부르는 파일 이름은 그대로다.
  - **`cm_base`가 환경 파일을 읽은 뒤에 토큰·기본값을 잡는다** — 감시기의 다른 모듈은 `cm_base`를 먼저 불러온다. 서버(`routes_channels`)는 채널 ID 확인에 `cm_detect`만 불러온다.
- **용어 뜻 판정(`term_senses`)**: 로컬 LLM 이력 기록은 `llm_gateway`가 맡는다(`llm_track`·`local_host_label`·`llm_record_openai`). 판정 백엔드(Spark → 맥, 환경변수 `QWEN_BASE_URL`·`QWEN_MODEL`·`OMLX_*`)는 `term_senses.BACKENDS`에 있다.
- **PC 화면 스크립트는 `index.js` + `index-*.js`**(11-17)
  - 읽는 순서: `index.js`(상태·프롬프트·설정 창) → `index-history.js`(이력·검색조건·채널 팝업) → `index-queue.js`(진행 표시·처리 큐 팝업) → `index-run.js`(전사 시작·요약 생성·파일 창) → `index-urlqueue.js`(주소 대기열) → `index-summary.js`(요약 창·글꼴·전사 번역) → `index-boot.js`.
  - 전역 범위를 함께 쓰는 일반 스크립트라 읽는 순서가 실행 순서다. **페이지가 열릴 때 바로 도는 호출(`loadHistory()` 등)은 `index-boot.js`에만 둔다** — 앞 파일에 두면 뒤 파일이 읽히기 전에 응답이 돌아와 함수를 못 찾을 수 있다.
  - 파일을 더하면 `templates/index.html`과 `tests/test_regression._DESKTOP_JS`에 넣는다. 문자열 배선 테스트는 `_read_src(root, "static/js/index.js")`가 `index*.js` 전부를 합쳐 읽는다.
  - `common.js`는 한 IIFE라 글자 그대로는 나눌 수 없어 그대로 뒀다.
- **일회용 스크립트는 `tools/`**: `batch_resummarize.py`·`backfill_compress.py`·`backfill_audio_archive.py`. 저장소 루트를 경로에 넣고 돌므로 어디서 실행해도 된다.
- **옮긴 뒤 대조**: 글자 그대로 옮긴 것은 구문 단위로(모듈 한정자만 빼고) 원본과 대조하고, 동작이 바뀔 수 있는 통합(다운로드 재시도·비전 호출·번역 이력)은 가짜 실행기로 전후의 명령·대기·이력 기록을 떠서 비교했다. 다음에 옮길 때도 같은 방식으로 한다.

## 모델 설정

- 모델 목록·표시 이름·추론 단계는 공용 LLM 카탈로그(`~/projects/hermes-llm-log/llm_catalog.py`, `~/.hermes/data/llm_catalog.json`)에서 오고 포탈 모델 관리 화면에서 관리한다. 화면에 독립된 선택 목록을 만들지 않는다.
- 선택·슬롯 수·순번·폴백 순서는 yt에 둔다. 저장된 선택은 카탈로그 장애·모델 비활성화 때도 보존하고(신규 선택만 막는다), 새로 발견된 모델은 수동으로 켜기 전까지 후보다.
- 과거 요약의 실제 모델 ID는 바꾸지 않는다. 카탈로그를 읽는 코드가 포탈 가동 여부에 기대거나 추론 호출을 일으키면 안 된다.
- **카탈로그는 부가 정보다 — 못 불러와도 본업이 멈추면 안 된다.** import는 `try/except Exception`으로 감싸고, 실패하면 같은 API를 흉내 내는 `llm_catalog_fallback.py`(wm과 같은 내용)로 대신한다. 카탈로그 경로는 `sys.path.append`로 **뒤에** 붙인다.
- 대체 모드의 선택지는 무엇이든 '포함'으로 답하므로, 모델 계열은 선택지 소속(`in …_CHOICES`)이 아니라 `llm_catalog.resolve()`의 provider → 모델 ID 접두어 순으로 판단한다. 검증은 `tests/test_catalog_isolation.py`.
- 요약 선택지는 `llm_gateway.SUMMARY_MODEL_CHOICES` 하나다(Claude·Codex·Grok·Gemini 실행기의 카탈로그 text 모델). Grok 구체 모델 ID도 받는다. `opus` 별칭은 Claude CLI의 최신 Opus로 풀린다.
- **요약 슬롯**: 1~5개, 슬롯마다 구체 모델+추론. 큐 영상마다 시작 슬롯을 한 칸씩 넘기고, 실패하면 같은 순환의 다음 슬롯이 받는다. 같은 모델을 여러 칸에 두는 것은 시작 비중을 높이는 용도다(사용자 결정).
- 실패 폴백(`yt_summary._summary_attempts`)은 모델별 첫 등장만 남겨 방금 실패한 모델을 다시 부르지 않는다(추론만 다른 같은 모델도 한 번).
- 저장은 `monitor_settings.summary_slots`·`summary_cursor`, 원자적 예약은 `db.reserve_monitor_summary_slots`. 게이트(`summarizer_gate`)는 계열 단위라 슬롯 계열 순서로 묻고, 쓸 수 있는 계열의 첫 슬롯부터 `/summarize`에 `slots`로 넘긴다.
- 수동 요약처럼 모델 하나만 필요한 경로는 `yt_models._model_versions()`(계열별 첫 슬롯)를 쓴다.
- **Gemini는 구독 CLI가 아니라 API 키**로 부른다(계열 키 `gemini`, `hermes-llm-log/gemini_api.py`, 키 `~/.hermes/gemini.env`). 요약 슬롯·제목 번역·한눈 요약에 쓰고 실패·한도 초과는 다음 순번이 받는다. 옛 3계열 순번(`MODEL_KEYS`·`SLOT_COUNT`)에는 넣지 않으며 게이트는 키 유무만 본다. **캡처(비전)·인명 검색에는 쓰지 않는다**(이미지·웹 검색 러너 없음).
- **제목 번역 모델**: 저장값 `monitor_settings.title_model/title_effort`(`yt_titles._title_tr_setting`)가 먼저 맡고, 실패한 묶음만 요약 슬롯 순번(추론 기본값)으로 넘긴다. 저장값이 비면 `TITLE_TR_MODEL`·`TITLE_TR_REASONING`. 로컬 모델은 러너가 없어 서버가 400으로 거부한다.
- **인명 확인 모델**: 판별·검색(웹)을 따로 고른다(`monitor_settings.name_detect_model/effort`·`name_lookup_model/effort`, 빈 값 = `name_resolver.default_choice()`). 웹 검색 도구가 있는 Claude·Codex만 허용한다. `name_fix`가 매 실행마다 DB에서 읽어 재시작이 필요 없고, 못 읽으면 기본값으로 돈다.
- **모델 선택기는 wm과 같은 공용 디자인**이다. `~/projects/hermes-reader-fonts/ui/model-selector.{js,css}` 단일 정본을 `/reader-fonts/ui/`로 함께 쓴다(`tests/test_model_versions.py`가 연결·정본 존재 검증). yt는 '슬롯 모드', wm은 '계열 모드'를 쓴다.
- 선택기 상태·저장은 `common.js`의 `YS.monitorModels`가 맡고 PC·모바일이 같이 쓴다. 구성은 요약 슬롯·인명 확인·'예외 규칙'(`/channels`의 `model_notes`, 읽기 전용)이고 바꾸면 바로 저장한다. '다음' 글자 없이 번호 배지 강조(`is-next`)로만 다음 차례를 보인다.
- **모델 라벨은 Claude 접두어 없이 등급+버전**이다(`Opus 5.5`·`GPT 6 Astra`). 정본은 `yt_models._model_label`이고 두 조각 ID(`claude-opus-5`)도 `Opus 5`로 바꾼다. 별칭만 알 때는 응답으로 확인된 마지막 버전, 그 전에는 `Opus`.
- 옛 요약 파일의 모델 표기는 **파일을 고치지 않고** 화면에서 `YS.normalizeModelLabel`로 바꿔 보인다. 모델 칩은 블로그 본문에도 들어가므로 표기 규칙을 바꾸면 `BLOG_RENDER_VERSION`도 올린다.
- **CLI 최소 구성**(wm·yt·sa·td 공통): 텍스트 전용 Claude·Codex 호출(요약·제목 번역)에는 `hermes-llm-log/cli_minimal.py` 인자를 붙인다. 요약의 `_SUMMARY_SYS`는 교체한 시스템 프롬프트 뒤에 붙인다. 모듈이 없으면 예전 구성으로 돈다. 비상 스위치 `HERMES_CLI_MINIMAL=0`.

## 요약 프롬프트

`prompt.txt`와 `prompt_default.txt`는 같은 글로 유지한다.

- 첫 호출은 `## 3. 핵심 내용`부터 본문만 받는다. `summary_format.py`가 전사 메타정보로 원제와 표를 조립한다. 각 단락 직후 `[각주] 제목 | 해설` 행을 기존 `term-notes` HTML로 변환한다. 저장 형식과 화면·블로그의 각주 처리는 유지한다.
- 핵심 내용 머리글이나 본문이 없는 응답은 실패로 처리한다. 소제목 수(3~10개), 빈 섹션, 시각 형식·순서·범위 위반은 경고만 남기며 재요청하지 않는다. 구간 전사는 원본 시각 기준으로 `clip_start`부터 전사 길이만큼 검사한다.

- **프롬프트 효과는 3회 이상 돌려 판정한다.** 1회 통과 뒤 운영에서 재발한 적이 있다.
- **요약 파일을 다시 쓰면 mtime이 바뀌어 발행된 글이 '수정 가능'이 된다.** 규칙을 바꿔도 기존 요약은 소급하지 않는 것이 기본이다.
- **원문 표기**: 회사·브랜드·제품·모델·기관명은 요약·제목 번역·전사 번역 모두 원문 표기다(NVIDIA·Google — 엔비디아·구글도 쓰지 않는다, 사용자 결정). 인명도 예외 없이 원문 철자다(Elon Musk 포함). 지명은 널리 알려진 곳만 한글. Neocloud는 음차하지 않는다.
- **어조는 화자의 의도를 따른다**(2026-12-03 사용자 지시): 화자가 단정하면 단정 그대로 쓰고, 화자가 스스로 추정·유보할 때만 `~로 본다`·`~일 수 있다`. 1인 영상 전달 문장 금지(주어 생략)는 유지하되, 2026-09-27부터 '의견·당위·전망은 `~로 본다`로 표시'하던 규칙이 요약 한 편에 평균 7회의 `~본다`를 낳아 바꿨다. 인터뷰 발언자 표시 예시도 `Nadella는 ~로 본다` → `Nadella의 진단은 이렇다`. 블라인드 비교 없이 적용(사용자 결정).
- **달러 금액은 `$`+축약 단위**(`$9.25B`·`$500M`, wm·sa와 통일). 화자가 한국어로 말한 '억·조'와 다른 통화는 환산하지 않는다.
- 두 프롬프트(`prompt.txt`, `yt_titles._TITLE_TR_PROMPT`)를 같은 표기 기준으로 유지한다.
- **1인 영상은 주체를 세우지 않는다**: 화자가 한 명인 영상은 `진행자는/그는/영상은 ~ 짚는다·전한다` 같은 전달 문장을 쓰지 않는다. 사건·수치·경과는 주체 없이 직설로 쓰고, 어조는 위 '어조는 화자의 의도를 따른다'대로(단정은 단정, 화자가 스스로 유보한 말만 `~로 본다`·`~일 수 있다` — 2026-12-03 개정 전의 '의견·당위·전망은 `~로 본다`'는 폐기). '누가·어떤 형식으로 진행하는 영상인지' 소개하는 도입 문장도 쓰지 않는다.
- 인터뷰·대담은 대상이 아니다 — 의견 단락 첫머리에 발언자 이름을 밝힌다.
- 이 규칙은 **프롬프트 맨 앞 '원칙'에 둬야 지켜진다**(표기 규칙 목록 안쪽에 두면 모델이 어긴다). `~로 본다` 빈도를 줄이는 지시는 넣지 않는다(사용자 결정).
- 원칙을 바꿀 때는 표기 규칙·Grok 문체 보정·한눈 요약 프롬프트(`brief_rebuild.PROMPT`)까지 같은 기준인지 함께 본다.
- **소제목 개수**는 `영상 분수 ÷ 6 내외, 최소 3개·최대 10개`이고 예시 개수를 함께 적는다.
- **섹션 깊이는 소제목이 다루는 영상 시간에 비례한다**: 4분 미만 1단락 3~5문장, 4~8분 1~2단락, 8분 이상 2단락 이상(중심 주제 최대 4단락). 논쟁 대목은 발언자별 주장과 근거를 각각 남긴다. 고정 분량('섹션당 3~5문장')은 긴 영상에서 하한으로 읽혀 과압축된다.
- **볼드는 각 단락 안에서 중요한 내용에만** 쓴다. 밑줄 강조는 쓰지 않는다.
- **순번 나열은 불릿으로**: `첫째·둘째`, `첫 번째 ~은`, `세 가지를 꼽는다. A, B, C이다`는 한 줄 도입문 뒤 `-` 불릿으로 나눈다. 순번어는 다시 쓰지 않고, 근거·수치는 그 불릿 안에, 결론은 목록 뒤 단락에 둔다.
- **번역·재게시 영상**(비즈카페 등)은 그 영상을 그대로 전사·요약하고 원본 영상은 찾지도 링크를 달지도 않는다. 설명문 링크 읽기·검색 추정·원본으로 갈아타 전사하기는 되살리지 않는다(`tests/test_original_video.py`).
- **간소화 시험(2026-12-07, 미적용)**: 8,254자 → 4,825·5,033·5,408자 세 판을 Opus 5.5로 영상 3편×3회씩 돌렸다. 소제목 수·분량·각주·원문 표기·한눈 요약 비움은 기존 수준이었지만, **여러 사람이 말하는 영상에서 `누구는 ~라고 본다`가 늘었다**(같은 영상 기존 요약 0~1회 → 판별 평균 4.7·3.2·2.7회). 어조·발언자 표시 대목(원칙의 1인 영상 줄, 출력 형식의 '주장과 사실' 줄)을 현행 문구 그대로 둔 판에서도 남았다 — 원인 대목은 가려내지 못했다. 다시 줄이려면 이 지표(`(로|고|라고|으로) 본다`)를 다인 영상으로 먼저 본다. 당시에는 자동 주입되는 각주 제외 목록(205개·9,116자)이 본문보다 길었다 — 이 주입은 2026-12-10에 없앴다(아래 '각주 제외').
- **2026-12-15 개선안 검토 → 현행 유지**(사용자 결정, 다시 제안하지 않는다): 불확실성 표현 보존 줄·주관적 확률 구분 줄·각주의 외부 지식 허용 줄 추가, 달러 금액 `$` 일괄 통일(한국어 '억·조' 예외 삭제), 27·28·30행(어미 뒤 쉼표·`~다는 것이다`·상투구 금지) 삭제. 방향은 '프롬프트를 빡빡하게 적지 않는다'여서 규칙 줄을 더하는 제안은 실패 사례와 빈도를 먼저 댄다.
- **Grok 문체 보정**(`yt_summary._GROK_STYLE_NOTE`)은 Grok 호출에만 프롬프트 맨 앞에 붙는다(종결어미·한 문장 한 동작·주어 생략 금지·영어 조각 금지·표기 통일·불릿 1~2문장).

## 한눈 요약

- **본문을 다 쓴 뒤 별도 호출로 만든다**(사용자 결정). `yt_summary._rebuild_brief`가 같은 모델(추론 기본값)을 한 번 더 불러 `## 3. 핵심 내용`만 근거로 **소제목 하나당 불릿 하나, 소제목 순서대로** 채운다.
- 프롬프트·검증·교체는 `brief_rebuild.py`다. 키프레임·각주 묶음은 입력에서 빼고, 머리글이 없으면 핵심 내용 앞에 넣는다. 이력 purpose `brief`.
- 호출 실패·불릿 수 불일치·문자 누출이면 **한 번만** 다시 시도하고, 그래도 안 되면 빈 머리글만 걷어 내고 저장한다(저장은 막지 않는다).
- 자동 모니터의 모든 요약 슬롯과 수동 Claude·Grok 폴백에서 같은 방식으로 조립한다. 구형 응답도 핵심 내용부터 사용하며 이미 저장된 요약은 다시 쓰지 않는다.
- 비상 스위치 `YT_BRIEF_REBUILD=0`은 한눈 요약 없이 저장한다. 2절이 없을 수 있으므로 `name_fix`는 `## 2.`가 없으면 `## 3.`부터 본다.
- **6분 이하 영상은 한눈 요약만 만들지 않는다**(사용자 결정 — 본 요약·캡처는 평소대로). 규칙은 `summary_policy.skip_brief` 한 곳: 전사 md의 `duration`이 360초 이하면 `/summarize`가 `brief=False`를 넘긴다. 구간 전사(`clip_start`)와 길이를 모르는 md는 만든다. 조정 `YT_BRIEF_MIN_SECONDS`(0 = 모든 영상).
- 각주 대상이 아니다 — 별표도 `term-notes`도 넣지 않는다(`brief_rebuild.PROMPT` + 렌더의 `_stripBriefMarks`).
- 카드(`.ys-tldr`)는 **소제목과 다른 모양**을 유지한다: 사방 테두리 카드, 채운 배지 '✦ 한눈 요약', '요점 N개', 번호 원 요점. 왼쪽 막대+그라데이션 띠는 h3 전용이다. 기본은 접힘.
- **번호를 누르면 짝인 소제목으로 이동**(2026-11-23 사용자 지시): `_linkBriefToSections`가 i번째 요점과 `## 3. 핵심 내용`의 i번째 h3에 `data-brief`·`data-brief-sec`를 단다 — 개수가 다르면(옛 형식·사용자 프롬프트) 잇지 않는다. 클릭은 문서 위임 `_onBriefNumClick`이 번호 칸(li 왼쪽 여백)만 받고, 고정 제목 높이만큼 `scroll-margin-top`을 두고 부드럽게 스크롤한 뒤 도착한 소제목에 테두리 빛(`.ys-brief-hit`)을 잠깐 준다.

## 각주(용어 해설)

- `## 3. 핵심 내용`에서 일반 독자에게 생소한 약어·기관·시장/기술 용어는 **첫 등장에만** `\*`를 붙이고 정의만 담은 짧은 해설을 둔다. 각주를 단 용어에는 반드시 `\*`를 붙인다. 개수 상한은 없다.
- **알려진 용어라 각주를 달지 않는 것**: Codex·ASIC·HBM·open-weight(오픈웨이트)·FSD·ETF·FDA·AGI·Neocloud·bay(베이)·토큰(token)·API·LLM·GPU·CPU·SaaS·클라우드·데이터센터·반도체·오픈소스·스타트업·벤치마크·프롬프트·에이전트·강화학습·휴머노이드·피지컬 AI·샌드박스·KV 캐시·MoE·RAG·어텐션·chain of thought(CoT)·컨텍스트 창.
- 본문에 풀네임·역할이 나와도 이름만으로 무엇인지 알 수 없으면 해설한다 — 각주는 '무엇인지'를 알려 주는 자리다. 낯선 영문 약어인 기관·프로젝트·임무명도 첫 등장 단락 뒤에 풀네임과 짧은 각주를 붙인다(전사의 음차를 영문으로 교정한 경우에도).
- 영문 약어는 확실히 특정되는 표준 풀네임을 `약어 (Full Name)`으로 함께 쓰되 추측하지 않는다. 용어당 1회다.
- 영문 용어의 각주 제목은 원어만 쓴다(본문에서 음차·번역어로 썼어도). 화면 `common.js`가 `한글 (English)` 제목을 영어만 남기므로 프롬프트도 같은 기준이어야 한다.
- 본문 반복·추가 배경·함의는 넣지 않고, 회사·제품명과 일반어까지 남발하지 않는다.
- 일상 한국어 단어의 결합만으로 뜻이 드러나는 합성어(언어 모델, 코딩 에이전트)는 대상이 아니다. 한국어여도 분야를 모르면 알 수 없는 말(레티클 한계, 투기적 디코딩)은 대상이다.
- **형식**: 용어가 처음 나온 단락 바로 다음에 `<div class="term-notes">`로 묶고 용어마다 `<p class="term-note">…</p>` 한 행. 다른 단락의 각주를 섹션 끝으로 합치지 않는다. 설명은 마침표 없는 명사형 문구로 끝낸다.
- **표시**: PC·모바일·블로그 모두 묶음 하나에만 인용선, 행 사이는 줄바꿈만, 본문보다 작은 회색 글꼴. 블로그에는 인라인 스타일로 보존한다.
- **표식과 각주의 짝은 요약 원본에서 맞춘다 — 렌더링에서 맞추지 않는다**(사용자 결정). `term_marks.fix`가 저장 직전(`yt_summary._polish_summary`)과 일괄 교정(`python term_marks.py --apply --backup-dir DIR`)에서 같은 규칙으로 고친다.
  - 소제목·한눈 요약의 표식은 지운다. 각주 묶음과 그 앞 단락을 한 단위로 글자가 맞는 것부터 짝짓고, 남은 수가 같으면 순서대로 짝짓는다.
  - 짝 없는 표식은 지우고(한 글자 이름 뒤 `A\*`는 보존), 표식 없는 각주는 용어 첫 등장 뒤에 표식을 더한다. 본문에 용어가 없는 각주는 그대로 둔다.
  - 순서로 짝지을 때 다른 각주와 글자가 맞는 표식은 뺀다. 순서로 짝지은 각주의 용어가 본문에 있으면 표식을 그 용어 뒤로 옮긴다.
  - **두 번 돌려도 같은 결과여야 한다**(`tests/test_term_marks.py`).
- **각주 묶음 위치**(`term_marks._relocate_notes`): 각주가 놓인 소제목(제목 포함)에 그 용어가 **한 번도 나오지 않을 때만** 용어가 처음 표식된 단락 뒤로 옮긴다. 소제목 주제가 그 용어이면 자리를 존중한다.
- **이미지 캡션(alt)은 각주 대상이 아니다**: 비전 판정 지시문이 별표를 금지하고, `_caption_text`가 저장 전에 별표를 지우며, `term_marks`는 `<`로 시작하는 HTML 줄을 건드리지 않는다.
- **각주 제외**: 뷰어 각주 행의 용어(굵은 글자)를 누르면 확인 뒤 그 용어를 `term_exclusions`에 넣는다(2026-11-19 사용자 지시로 ✕ 버튼 삭제 — 단어 클릭 `.term-note-word`, 본문 단어에는 달지 않음, 블로그·HTML 파일에선 `_stripTermNoteWords`로 표시만 뗌). 제외 목록은 화면 렌더(`applyTermExclusions`)·블로그 발행 HTML에 적용된다. **요약 프롬프트에는 싣지 않는다**(2026-12-10 사용자 지시 — yt 2461 'Delete Your Prompts' 검토 뒤 적용. 그 전에는 전사 앞에 목록을 주입했는데 205개·9,116자·약 3,900토큰으로 지시문 본문 8,254자보다 길었다). 주입이 있던 최근 2주 요약 241건에서는 제외 표기 각주가 5개뿐이었으므로, 이제 모델이 제외 용어에도 각주를 쓰고(주입 전인 9월 실측 요약당 0.41개) 화면·블로그가 숨긴다 — 뜻이 기록된 용어는 그만큼 `term_senses` 판정(로컬 Qwen, 건당 5~30초)이 늘어난다. 지시문 본문의 고정 목록('대상 아님'·'기본어' 줄)은 그대로다. 다시 주입하려면 이 수치(숨겨지는 각주 수·판정 호출 수)를 먼저 본다. API는 `/terms/excluded`(원격 허용).
- **제외는 뜻 단위다**(사용자 결정 — AI '하네스'를 뺐더니 차량 배선 하네스 각주까지 사라졌다). 용어 클릭은 각주 설명문을 `term_exclusions.senses`에 뜻으로 기록하고, 같은 표기의 다른 각주는 로컬 Qwen(`term_senses.py`, Spark→oMLX)이 같은 뜻인지 판정해 `term_sense_checks`에 캐시한다.
- **통합 제외**(2026-12-02 사용자 지시 '제외를 한 곳에서'): wm ✕·sa·td ✕로 뺀 용어와, 뺀 용어의 다른 표기(한글·영문·풀네임)를 공용 용어집(`~/projects/hermes-llm-log/term_glossary.exclusion_view`)에서 읽어 yt에도 같이 적용한다 — `db.shared_term_exclusions()`(60초 캐시, 못 읽으면 빈 dict), 뜻 판정은 `db.effective_term_exclusions()`(yt 목록 + 통합), 화면은 `/terms/excluded`의 `shared`를 `_termExcl`에 합친다. 설정 탭 칩에는 yt 목록(`terms`)만 보인다(다른 서비스에서 뺀 것은 거기서 되돌린다). 뜻 판정·남길 각주(`keep`)는 기존 `term_senses` 그대로. yt에서 뺀 용어는 용어집 sync(30분) 뒤 wm·sa·td에 반영된다. 통합 제외로 사라진 각주는 블로그 '수정 필요' 판정(`_excluded_note_mtime`)에 잡히지 않는다(추가 시각이 없어서). 테스트는 `HERMES_TERM_GLOSSARY_DB`를 없는 파일로 둬 운영 용어집을 읽지 않는다(conftest).
- **알려진 용어 목록은 wm과 하나로 쓴다**(2026-12-13 사용자 지시 '목록 통일'): yt 프롬프트 '대상 아님' 줄은 그대로 두고, wm `KNOWN_ABBREVIATIONS`(`term_glossary.known_forms('wm')`)를 `db.shared_term_exclusions()`에 모든 뜻 제외로 더해 화면·블로그에서 뺀다(yt 자체 제외가 같은 표기에 있으면 그쪽이 우선, 칩에는 안 보인다). 그 전 30일 yt가 SEC·ESG·CPI·NAND에 각주 14개를 달았다. 테스트는 `conftest.py`의 `TERM_GLOSSARY_WM_TERMS`로 실제 wm 파일을 읽지 않는다.
- **각주 대상의 독자 기준**(2026-12-02): `prompt.txt`·`prompt_default.txt`의 '대상'은 일반 독자가 아니라 'AI·반도체·금융 뉴스를 매일 읽는 숙련된 개인 투자자이자 개발자'이고, '독자가 이미 아는 분야의 기본어' 줄(사용자가 각주를 지운 이력에서 뽑은 범주)이 '대상 아님' 줄 바로 다음에 있다. wm·sa·td 프롬프트와 같은 기준이다(정본 설명은 hermes-llm-log AGENTS.md). '대상 아님' 줄 자체는 용어집 sync가 글자로 읽으니 꼴을 바꾸지 않는다.
  - 화면은 '다른 뜻' 판정(`keep`)만 남기고 판정 전·실패는 뺀다. 판정은 요약 저장(`_reindex_summary`)·요약 열기·뜻 추가 때 백그라운드로 돈다.
  - 프롬프트에는 `용어(뜻 앞 40자)`로 싣는다. 설정 탭에서 직접 입력한 용어(뜻 없음)는 모든 뜻을 뺀다.
  - **같은 뜻 여부를 글자 유사도로 가리지 않는다.** 전수 판정은 `.venv/bin/python term_senses.py --backfill [--dry-run]`.
- 제외 용어의 본문 별표는 `_stripExcludedMarks`가 지운다. 원어 병기의 닫는 괄호를 허용하고, 볼드로 노드가 갈려도 그 별표가 든 노드만 고친다. **단어 경계를 지킨다**(`(?<![A-Za-z가-힣])`, 숫자로 시작하지 않는 용어는 앞 숫자 허용) — 없으면 'PR'이 CRISPR\*의 별표를 지운다.
- 본문 별표는 렌더 마지막(`_supTermMarks`)에 파란 굵은 윗첨자 `<sup class="term-mark">*</sup>`로 감싼다(2026-11-18, sa·td 용어 툴팁·wm과 같은 모양). 앞 단계 규칙은 모두 글자 `*` 기준이라 반드시 맨 마지막에 두고, 감싼 뒤에도 글자는 `*`라 용어 클릭 제외 직후 `_stripExcludedMarks`가 그대로 통한다. 블로그는 `_BL.mark` 인라인 스타일.
- **요약 팝업 화면은 각주 대신 용어 툴팁**(2026-12-07 사용자 지시 'td처럼, 블로그 내보내기는 기존 유지'): `YS.termNotesToTips(root)`가 렌더 뒤 별표 앞 용어에 인명과 같은 회색 점선 밑줄(`.term-tip`)을 긋고 각주 행·묶음과 별표를 걷어 낸다. 누르면 `#ys-term-tip` 창(용어·풀네임·뜻풀이, td `term-tips`와 같은 모양), 창의 '✕ 각주 제외'는 각주 행 용어 클릭과 같은 뜻 단위 제외(`POST /terms/excluded {term, sense}`)이고 확인창 없이 되돌리기를 준다 — 같은 표기가 이미 제외돼 있으면 되돌리기(DELETE는 표기 전체를 지운다)를 숨긴다.
  - 부르는 곳은 화면 5곳(PC 요약 창·몰입형·구간 수정 뒤 다시 그리기, 모바일 요약·구간 수정 뒤)뿐이다. **`renderMarkdown`에는 넣지 않는다** — 블로그 발행(`mdToBloggerHtml`)·HTML 파일(`buildSummaryHtmlFile`)은 마크다운에서 새로 그려 기존 각주 묶음·윗첨자를 그대로 쓴다. 요약 원본도 그대로다(프롬프트·`term_marks`·블로그 무변경).
  - 짝짓기: 각주 묶음 앞 블록(이전 묶음·소제목까지)의 별표 중 표기(제목·괄호 밖·괄호 안)가 별표 바로 앞에서 끝나는 것부터, 남은 것은 순서대로. 영문 각주를 본문에서 한국어로 옮겨 쓴 경우는 표기 낱말 수만큼(최대 3) 거슬러 잡고 조사로 끝나는 낱말에서 멈춘다. 짝을 못 찾은 각주 행은 예전 모양으로 남긴다(최근 300편 1,209개 중 1개).
  - 화면 테스트: `NODE_PATH=~/.hermes/hermes-agent/node_modules PW_CHANNEL=chrome ~/.hermes/node/bin/node tools/test_term_tips.cjs`(playwright 번들 브라우저가 없으면 설치된 Chrome으로).

## 요약 후처리와 문자 누출 게이트

- **문체를 고치는 후처리(윤문)는 두지 않는다**(2026-12-15 사용자 지시 '윤문 처리 기능을 다 제거. 모델 성능이 나날이 개선되니 프롬프트를 믿는 방향'). 저장 직전 연결어미 뒤 쉼표·`~다는 것이다`를 걷던 `humanize_korean.py`(2026-08-23~12-15)는 `경고,`·`광고,`·`재고,` 같은 명사 뒤 쉼표와 원제의 쉼표까지 지웠다(요약 53편 66곳, 같은 날 복원). 형식 조립 외에 본문에 적용하는 교정은 표기 치환(`notation`)과 각주 짝 맞추기(`term_marks`)뿐이다.
- **문자 누출**(`yt_summary._script_leaks`): 한국어 요약에 섞인 중국어 단어, 한글 사이 한 글자 한자, 아랍·키릴 문자를 찾는다. 한글 뒤 괄호 병기(반(反))와 한 글자 단독 사용(前 CEO·전년比)은 정상이다.
- **영어 조각**(`_latin_fragments`): 소문자 4자 이상 영어 낱말이 ① 앞에 공백 두 칸 ② 한글 낱말 안 ③ 한글 조사가 바로 붙음 중 하나이고, 전사·제목에 어간이 없고(`_stem`), 요약 안에 3회 미만일 때 누출이다. 영문 제목·메타 표·캡션·각주·괄호 병기·코드·수식은 빼고, 띄어 쓴 일반 영어 용어는 둔다.
- `_summarize_ordered`의 GPT/Grok 경로는 누출이 있으면 교정 지시(`_SCRIPT_RETRY_NOTE`)를 붙여 1회 재요청하고, 남으면 실패로 처리해 다음 모델로 넘긴다. Claude 스트리밍 경로는 `_warn_script_mix` 경고만 남긴다.
- **누출 규칙을 바꾸면 기존 요약 전체(`SUMMARY_DIR`)로 오탐을 다시 보정한다.**
- **표기 치환**(`notation.py`): 저장 직전에 흔한 한글 브랜드 표기를 원문으로 바꾸고 영문 이름 뒤 조사(Anthropic가→Anthropic이)를 고친다. td `~/projects/telegram-digest/notation.py`와 바이트 동일 — 고치면 양쪽을 맞춘다. 2026-11-28 금융사·반도체·중국 기업 이름 보강(Micron·Kioxia·JPMorgan·Goldman Sachs 등)과 같은 이름을 되풀이한 괄호 떼기('루멘텀(Lumentum)'→'Lumentum')가 들어갔다. 사람 성·일반어와 겹치는 이름(번스타인·코히런트·퍼플렉시티)은 넣지 않는다.
  - 회사명 말고도 쓰이는 이름(아마존·애플·오라클·테슬라)은 **자동 치환하지 않는다.**
  - 코드블록·여러 줄 인용·태그·링크 주소·확장자가 있는 경로·H1·메타 표는 **글 전체 기준으로** 보호한다(줄 단위로 자르면 여러 줄 보호가 깨진다). 밑줄 볼드 `__X__`는 경로로 보지 않는다. 한국어 원제 영상의 제목도 건드리지 않는다.

## 인명 원문 표기·소개

- 요약 저장 직후 `name_fix.schedule`이 뒤에서 공용 `~/projects/hermes-llm-log/name_resolver.py`로 인명을 찾고, 처음 보는 인물은 웹 검색으로 영문 철자·소개를 확인한다. 끄려면 `NAME_FIX=0`.
- **출처 사이트 2곳 이상의 인용에 그 철자가 있을 때만** 한글 음차를 바꾼다(성만 쓴 곳은 성만). 바꾸면 제목 바로 앞에 `<!--NAME_FIX: 원래→바뀐-->` 흔적을 남긴다.
- 중국·일본 인명도 로마자로 바꾸고 외국인 한글 유지 예외는 없다. 한국인은 소개만 붙인다.
- 결과는 `~/.hermes/data/person_names.db`(yt·td 공유)에 쌓인다. **확인 실패는 영구다 — 다시 검색하지 않는다**(사용자 결정). 다시 등장한 인물의 소개만 30일마다 재확인하고(철자 고정), 소개 창·블로그 팝업에 'YYYY.MM 확인'을 붙인다.
- **증권사·리서치 애널리스트는 국적과 무관하게 인명 소개에 넣지 않는다**(`persons.analyst=1`, 사용자 결정). 한국인 애널리스트는 검색도 하지 않고, 외국인은 철자 교정을 위해 검색은 한다.
- **제목·메타정보는 교정 대상이 아니다**(yt·td 공통): `name_fix.process`는 `## 2.`(없으면 `## 3.`) 앞은 그대로 두고 본문만 바꾼다. 파일 쓰기는 캡처 주입과 같은 잠금(`document_io.summary_lock`)을 쓴다.
- **회사명 전사 오류 교정**(2026-12-12 사용자 지시 "name_fix를 회사명까지 넓혀줘. 틀리더라도 오처리는 최소화되도록 보수적으로", yt 2489 'NSK' = Nscale): 인명 단계 뒤에 `name_resolver.resolve_companies`가 돈다. 찾기(인명 판별 모델, `company-detect`)가 문맥과 안 맞는 회사 표기만 의심하고, 의심 표기는 문서당 2개까지 웹 검색(인명 검색 모델, `company-lookup`)한다. **다음이 모두 맞을 때만 바꾼다**: 검색이 '적힌 이름은 틀림·high', 서로 다른 사이트 2곳 이상의 인용에 고칠 이름, 고칠 이름이 기업 등록부 회사(표기는 등록부 원문), 적힌 이름은 등록부 회사·별칭·티커가 아님(아는 회사끼리는 안 바꾼다 — 검색도 안 함), 소리 유사 결정적 판정(`_sounds_alike`: 로마자는 첫 글자 같고 글자 순서 포함 NSK⊂Nscale, 한글은 등록부 한글 표기와 초성 같고 자모 60%↑). 조사는 등록부 한글 표기의 받침으로 맞춘다(NSK는 → Nscale은). 바꾸면 `<!--COMPANY_FIX: 원래→바뀐-->` 흔적. 판정은 `person_names.db`의 `company_fixes`에 **문서 단위**로 남아 재요약 때 검색하지 않는다(다른 글의 같은 표기는 진짜 그 회사일 수 있어 전역 캐시 없음). 전사본(transcript md)은 받아 적은 그대로 둔다. 등록부에 없는 회사로는 바꾸지 않으므로, 놓친 회사는 등록부에 추가하면 다음 처리부터 잡힌다. 2026-12-12 dry-run 60편: 의심 2건(NSK → Nscale 채택, Megaspeed → 검색이 '맞게 씀'), 오치환 0.
- **화면 소개**(`YS.decoratePeople`, `/summary/content`의 `people`): 한 글에서 같은 인물은 첫 등장 한 번만 점선 밑줄, 누르면 그 낱말 곁에 어두운 소개 창.
- 소개 링크가 본문 첫 등장에 붙도록 다음은 건너뛴다: h1, 메타정보 표(`data-person-skip`), 제목 머리 영역(`.sum-head-sticky`·`.sum-title-orig`·`.ys-meta`), 한눈 요약, 소제목 h2~h6(`_PERSON_SKIP`, 화면·블로그 공통).
- 창의 '인명 소개 제외'는 그 인물을 yt·td 소개에서 모두 뺀다(`POST /people/excluded`, `persons.excluded`, 되돌리기 가능 — 철자 교정은 그대로).
- **한글로 보기**(2026-12-13 사용자 지시 '외국인이지만 내가 원하는 건 한글명으로'): 소개 창의 '한글로 보기/원문 표기로'(`POST /people/korean`, `persons.prefer_korean`, yt·td 공통)를 켜면 그 인물의 로마자 표기를 서버가 준 `display` 지도대로 한글로 바꿔 그린다(`_koreanizePeople` — 화면은 원래 표기를 담은 `.ko-name`으로 감싸 끄면 바로 되돌리고, 블로그 발행은 글자만 바꾼다). 본문·소제목·한눈 요약은 바꾸고 제목 머리·메타정보 표·코드는 그대로다. 낱말 안·주소·해시태그는 두고, 한 낱말 표기(성)는 앞에 다른 로마자 낱말이 붙으면(Melania Trump), 어떤 표기든 뒤에 대문자 낱말·Jr가 이어지면(Trump Media·Trump Jr.·Trump Accounts) 두는 `_koNameOk` 규칙은 yt·td·wm·sa가 같다(hermes-llm-log AGENTS.md). 요약 원문 파일과 이름 교정은 바뀌지 않는다. 이미 발행한 블로그 글은 '블로그 수정'을 누른 글만 바뀐다.

## 전사

- **전사 슬롯**(2026-12-11 사용자 지시 "기존 whisper, gemini 무료, gemini 유료를 넣어줘. 그 슬롯은 yt 설정창에 붙여줘. 내가 골라 쓸게. 60분 이상 영상은 자동으로 gemini 무료를 사용하지 않고 다음 슬롯"):
  - 목록은 공용 카탈로그의 **별도 전사 목록**(`llm_catalog.transcribe_models`, 포탈 모델 관리 '전사 모델' 섹션)이고, 선택·순번은 yt(`monitor_settings.transcribe_slots`, DB v30)에 둔다. 값은 '제공사/등급/모델'(`local/macmini/whisper-large-v3`·`gemini/free/gemini-transcribe-1`·`gemini/paid/gemini-transcribe-1`·`local/macmini/cohere-transcribe-2.0`).
  - 순번은 **우선순위**다(요약 슬롯처럼 돌려 쓰지 않는다). 1~5칸(2026-12-13 사용자 지시로 3→5), 1번이 먼저 하고 실패·건너뜀이면 다음 칸. 빈 설정 = whisper 단독(예전 동작). 설정창 '전사' 블록(`common.js` `mmTranscribeBlock`)에서 바꾸면 바로 저장된다.
  - **Gemini 무료 칸은 실패하면 30초 간격으로 2회 더 시도**한 뒤 다음 칸으로 넘어간다(2026-12-11 사용자 지시 — yt 2487: 무료가 503 '수요 몰림'으로 5초 만에 실패해 바로 유료로 넘어갔다). `yt_asr.run_gemini`가 감싸고(시도마다 llm_log 1행), 유료 칸과 '무료 키 없음'은 다시 하지 않는다. 조정 `GEMINI_FREE_RETRIES`(2)·`GEMINI_FREE_RETRY_WAIT_SEC`(30). 중지하면 기다리는 중에도 바로 멈춘다.
  - **60분 이상 영상은 Gemini 무료 칸을 건너뛴다**(`yt_asr.plan`, `GEMINI_FREE_MAX_SEC` 3600) — 무료 티어는 분당 입력 10만 토큰이라 초당 25토큰 오디오는 66분이 넘으면 한 요청에 못 들어간다. 남는 칸이 없으면 whisper로 돈다.
  - 실행은 `yt_jobs._transcribe_with_slots` → whisper 칸은 `_whisper_pass`(아래 1차·붕괴·대체 언어 흐름 그대로), Gemini 칸은 `yt_asr.run_gemini`(Interactions API, verbatim + 단어 시각, 14MB 넘는 오디오는 Files API 업로드 후 삭제). Gemini 결과는 **whisper JSON 모양으로 `<오디오>.json`에 써서** 시각 마커·말 없는 영상·붕괴 판정·저장을 그대로 탄다. 단어 주석의 `start_index/end_index`는 **UTF-8 바이트** 위치다(`to_segments`).
  - 키: 유료 = 기존 연결(`gemini_api.api_key()`, `~/.hermes/gemini.env`), 무료 = `GEMINI_FREE_ENV`(기본 `~/.hermes/.env`의 `GEMINI_API_KEY` — hermes 에이전트용 Google 키, 2026-12-11 사용자 결정. 같은 프로젝트라 하루 요청 한도를 hermes와 함께 쓴다) — 키가 없으면 그 칸은 실패로 넘어간다. 이력은 llm_log 1행(purpose `transcribe`, meta `tier`·`audio_sec`, 무료는 cost 0). 무료 티어 입력은 구글 학습·사람 검토에 쓰일 수 있다(공개 영상이라 허용).
  - **영상별 맞춤 단어장**(2026-12-13 사용자 지시): Gemini 칸은 `custom_vocabulary`에 이 영상의 이름을 최대 `GEMINI_VOCAB_MAX`(50)개 넣는다(`yt_asr.vocabulary`/`job_vocabulary`). 재료는 yt-dlp 제목·챕터·태그·설명(`jobs[id]["asr_context"]`, md에는 안 남김). 순서: 한글 위주 제목·챕터에 섞인 라틴 낱말 → 영어 제목은 SpaceX·xAI·IPO처럼 첫 글자 뒤에도 대문자가 있는 낱말만(제목식 대문자는 이름이 아니다) → 제목·챕터·태그·설명에 나온 기업 등록부 회사(한글·혼합 별칭·칩 별칭으로 찾아 원문 표기)·제품·브랜드 → 공용 용어집 라틴 용어. 라틴은 대소문자까지 맞아야(Target ≠ target), 한글은 낱말 경계(조사 허용 — 애플 ≠ 애플리케이션), 주소 안은 안 본다. **고정 대형 목록으로 바꾸지 않는다** — 같은 날 하네스에서 1,000개 공통 목록은 효과가 없었고(SpaceX 22회 그대로 음차), 그 영상 이름 3개는 SpaceX 22회 전부 원문 표기·Solidigm 정답 '솔리다임'(VERDICTS §7). 단어장은 토큰 과금이 없다. 이력 meta `vocab`(개수), 서버 로그 `vocab=N`. 등록부에 없는 회사(Solidigm·Boston Dynamics 등)는 영문 표기가 메타에 없으면 못 잡는다 — 등록부에 넣으면 다음 영상부터 들어간다.
  - **호출 이력**(2026-12-13 사용자 지시 'whisper도 같이 남겨줘'): Gemini뿐 아니라 whisper·Cohere 칸도 시도마다 llm_log 1행 — provider `local`, model = 슬롯 키(`whisper-large-v3`·`cohere-transcribe-2.0`), purpose `transcribe`, meta `audio_sec`·`language`(최종 사용 언어)·`cost_usd` 0, backend `whisper.cpp`·`mlx-audio`. whisper는 1차·붕괴 재전사·대체 언어 재전사를 합친 한 칸이 1행(`yt_jobs._whisper_slot`), Cohere는 전사 세마포어를 잡은 뒤부터 잰다(+`load_sec`·`chars`). 실패·중지는 status error와 사유. 포탈 표시 이름은 전사 목록 이름(`llm_catalog.model_name`).
  - **Cohere 칸**(2026-12-13 사용자 지시 "카탈로그에 추가, 슬롯에 넣으면 바로 쓸 수 있게"): `yt_asr.run_cohere`가 작업마다 `cohere_transcribe.py`를 mlx-audio 전용 venv(`COHERE_PYTHON`, 기본 `~/.hermes/venvs/mlx-audio/bin/python -I`)로 실행하고 끝나면 종료한다 — whisper-cli처럼 상주하지 않고, 모델(`COHERE_MODEL`, 기본 `~/models/mlx-community/cohere-transcribe-2.0-bf16`)은 돌 때만 4~5GB. whisper와 같은 전사 세마포어를 잡는다(같은 GPU, 운영 Qwen 8080과는 나눠 씀). **언어를 꼭 넘긴다**(안 주면 영어로 받아 적음): whisper와 같은 표본 감지(`yt_transcribe.resolve_language`) → 제작자 선언 언어 → Cohere가 모르는 언어면 `auto`(`yt_asr.cohere_language`). 결과는 약 30초 구간의 단어 시각을 Gemini 변환과 같은 기준(문장 끝·1.5초 쉼·15초)으로 끊어 whisper JSON 모양으로 쓴다(`cohere_segments`, 빈 음악 구간은 버림). 단어장 기능 없음. 실패 사유는 실행 로그 마지막 줄(깨진 출력 등 예외도 실패로 다음 칸). 하네스 실측(VERDICTS §7 12-13): 한 언어 영상은 whisper보다 10편 모두 낫고 Gemini와 비슷, 오디오 200분을 3.8분에. **섞인 영상은 지정 언어가 아닌 쪽 문장을 통째로 빠뜨리는 일이 있다**(옵티머스: 영어 39% 누락) — 그런 채널은 Gemini 칸이 낫다. 수동 시험용 서버 `~/.hermes/scripts/cohere_asr_server.sh`(8082)는 yt와 무관.
  - 비교 실측(2026-12-11, `~/projects/llm-ab-harness` VERDICTS §7): 붕괴 세트 8편 전부 Gemini가 최저 불일치·루프 0, 한국어 해설+영어 인터뷰 영상에서 whisper는 해설을 영어로 번역해 적음. 한국어는 군말 '자,'를 남기고 영문 이름을 음차(SpaceX→스페이스 엑스)하는 버릇이 있다.
- **요약 화면의 전사 모델 칩**(2026-12-11 사용자 지시 '요약페이지에 전사모델도 같이 메타정보로 표기. gemini는 무료/유료 구분X', '기존 영상은 모두 whisper로'): 전사가 끝나면 쓴 슬롯 값을 전사 md frontmatter `transcriber`(`_MD_META_ORDER` 끝)에 남기고, 요약 저장 때 `yt_summary._transcriber_line`이 `<!--TRANSCRIBE_MODEL:표시 이름-->` 마커를 요약 모델 마커 바로 뒤에 심는다. `common.js renderMarkdown`이 요약 모델과 한 칩에 '로고 전사 모델 → 로고 요약 모델'로 그린다(2026-12-12 사용자 지시 '화살표로 이어서 한 칩으로', 전사 모델 로고는 2026-12-17 — whisper는 OpenAI 로고, 표지 파일이 없는 모델은 이름만). 표시 이름은 `transcriber_label` — 모델만, Gemini 무료·유료와 whisper 실행 기기(맥미니)는 뗀다. **기록이 없는 전사·요약은 whisper**(슬롯 도입 전에는 whisper뿐이었다): 서버 마커도 화면 칩도 `Whisper large-v3`로 본다. 기존 요약·전사 파일은 고쳐 쓰지 않았다(요약 mtime이 바뀌면 발행한 블로그가 모두 '수정 필요'가 된다).
- **whisper 1차 기본값**(`yt_transcribe._run_whisper`): 컨텍스트 `_FIRST_CONTEXT`(64)·`_NO_SPEECH_THOLD`(0.6)·VAD(`whisper.cpp/ggml-silero-v6.2.0.bin`, 파일이 없으면 VAD 없이 돈다).
- 1차가 붕괴하면 컨텍스트 재전사를 건너뛰고 바로 구간 분할로 간다. **구간 분할은 VAD를 끈다**(`--offset-t`/`--duration`이 VAD로 줄인 타임라인에 적용되기 때문).
- VAD 결과는 무음만큼 `_coverage_ratio`가 낮지만, 커버리지 판정은 붕괴 재전사 결과(VAD 없음)에만 쓰여 조정이 필요 없다. 알려진 한계: 음악 위로 읽는 크레딧을 VAD가 자를 수 있다.
- 비상 스위치(예전 경로): `WHISPER_VAD=0`·`WHISPER_FIRST_CONTEXT=-1`·`WHISPER_NO_SPEECH=0.8`. 다른 VAD 모델은 `WHISPER_VAD_MODEL`.
- **반복 붕괴 판정**(`_looks_collapsed`) — 하나라도 걸리면 재전사한다. 붕괴가 그대로 저장되면 중복 제거 때문에 본문이 몇 줄로 줄어든 채 '정상 완료'로 보인다.
  - 같은 문장 연속 50회, 또는 연속 120초(`_COLLAPSE_MIN_SECS` — 세그먼트가 길면 횟수로는 못 잡는다).
  - 같은 문장 연속 반복 안에 25초 이상 세그먼트가 2번 이상(`_COLLAPSE_LONG_SEG`·`_COLLAPSE_LONG_REPS`).
  - 서로 다른 2~6문장 묶음이 그대로 되풀이(`_repeat_cycle`)되기를 20회 이상·60초 이상(시각 없는 출력은 50회). 맞장구 사이 문장이 매번 다르면 묶음이 아니다.
  - 무음·음악 정형 환각(`_HALLUCINATION_LINE_RE`·음악 표시·`_SUBTITLE_CREDIT_RE`)은 세지 않는다.
- **말 없는 영상 거르기**(`yt_transcribe._speech_body`): 전사 글자수 기준(분당 `MIN_CHARS_PER_MIN` 40자)을 셀 때 시각 마커, 음악·효과음 표시, whisper가 무음 구간에 지어내는 정형 문장 줄(줄 전체가 그것뿐일 때만)을 뺀다.
- 1분 미만 영상은 실제 말이 `MIN_SHORT_CHARS`(10자) 미만이면 실패 처리한다. 사유에 '음성 없는 영상'을 넣어 채널 모니터가 영구 실패로 보고 재시도하지 않는다.
- **전사 모델은 벤치마크 순위만 보고 바꾸지 않는다.** 수동 자막이 있는 실제 yt 영상으로 CER·WER을 같은 하네스(`~/projects/llm-ab-harness/tools/asr_*.py`)로 잰다. Qwen3-ASR·Nemotron Transcribe는 이렇게 재서 보류했다(한국어 열세).
- **다운로드 오디오 90일 보관**(사용자 결정): 전사 성공 후 mp3를 `res/audio_archive/YYYYMMDD/`로 옮기고(`yt_jobs._archive_audio`) 그때마다 90일 지난 파일을 지운다(`_prune_audio_archive`). 기한은 전사 시각 기준이다(옮길 때 파일 시각을 지금으로 맞춘다).
  - 실패한 잡의 오디오는 계속 지운다. `/files` 목록은 res 아래 한 단계만 훑어 보관 파일이 섞이지 않는다.
  - 조정: `AUDIO_RETENTION_DAYS`(0 = 즉시 삭제)·`AUDIO_ARCHIVE_DIR`·`KEEP_AUDIO=1`(원래 자리에 영구 보존). 보관 전 영상은 `tools/backfill_audio_archive.py --days N`으로 채운다.
  - whisper 설정 A/B는 이 보관본으로 한다.
- **전사 전문 번역은 없다**(2026-12-09 사용자 지시로 삭제: 번역본을 읽는 곳이 전사 창의 번역 탭뿐이었고 쓰지 않았다. Spark Qwen 출력의 약 30%). launchd `com.yhandhs.youtube-translate`·`transcript_translator`·`translation_guards`·`res/translated/`·`transcript_translation` 테이블(v29에서 DROP)을 모두 지웠고 과거 번역본도 백업 없이 삭제했다. 되살리지 말 것.

## 캡처(키프레임)

- **캡처 전용 모델 설정은 없다**(사용자 결정). `/keyframes`가 순서를 받지 않으면 `yt_models._capture_order`가 요약 파일의 `SUMMARY_MODEL` 마커로 그 영상을 요약한 모델을 먼저 쓰고, 실패하면 요약 슬롯 순서(중복 제거, vision 가능 모델만)로 넘긴다. 자동모니터·수동 캡처·재요약 배치가 모두 이 경로다.
- `monitor_settings.capture_models` 열은 남아 있지만 읽지 않는다. **캡처에는 추론 수준을 두지 않는다**(판정은 같고 시간만 는다).
- **비전에서 Claude Opus는 Sonnet으로 바꿔 부른다**: `_capture_order`가 Opus를 `VISION_OPUS_TO`(env `YT_VISION_OPUS_TO`, 기본 claude-sonnet-5-5)로 바꾼다. 순서를 못 받았거나 요약 슬롯에 vision 모델이 없으면 `VISION_MODEL`(claude-sonnet-5-5). 되돌리기는 `YT_VISION_OPUS_TO=`(빈 값)·`VISION_MODEL=opus`.
- 비전 Claude CLI 호출은 `DISABLE_PROMPT_CACHING=1`·`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` 환경으로 돈다(`_vision_claude_env`). 이미지 Read 도구가 필요해 cli_minimal 인자는 붙이지 못한다. 비상 스위치 `HERMES_CLI_NO_CACHE=0`·`HERMES_CLI_AUTO_MEMORY=1`. 이미지를 `-i`로 첨부하는 Codex 호출에는 최소 구성을 붙인다.
- 비전 입력 토큰은 이미지가 대부분이다. 모델 간 비교는 input+cache_read+cache_write 합으로 한다.
- **장면전환 프레임은 장면이 끝나기 직전(다음 장면 0.7초 전) 프레임으로 바꾼다**(`_settle_scene_frames`) — 슬라이드는 제목만 띄운 채 시작해 채워진다. 2초 미만 장면은 그대로, 끄려면 `SCENE_SETTLE=0`. 교체는 **후보 상한 뒤에 뽑힌 장면에만** 한다(전 장면을 select 식 하나에 넣으면 ffmpeg가 프레임을 하나도 내지 않는다).
- **장표 완성 시점으로 옮기기**(`_settle_unfinished_frames`): 영상 전체를 1초 간격으로 훑어 정지 구간을 찾고, 다음 정지 화면에 기존 내용이 80% 이상 남으면 같은 장표로 보고 최대 `HOLD_MAX_WAIT`(75초)까지 따라가 그 끝 프레임으로 바꾼다.
  - 움직이는 화면에서 첫 정지 화면까지 3초를 넘으면 그 둘도 80% 이상 겹쳐야 옮긴다(없으면 인물 프레임이 다른 슬라이드로 바뀐다).
  - 같은 정지 구간의 프레임은 75초 간격으로 한 장만 남긴다. 분석 실패 시 원래 후보를 쓰고, 끄려면 `HOLD_SETTLE=0`.
  - 알려진 한계: 단계마다 내용이 바뀌는 장표는 중간 단계 화면이 다음 단계로 밀릴 수 있다.
- 균등 후보는 `fps=1/N`이 아니라 `select`+`showinfo`로 실제 시각을 읽는다(`_uniform_select`). 같은 초 프레임은 점수 높은 한 장만 남긴다(`_dedupe_same_second`).
- 시각 단서 정규식 오탐(발표·목표·`look at`)은 고치지 않기로 했다.
- 소제목당 캡처 상한은 `MAX_FRAMES_PER_SECTION`(4)이다. 소제목 개수 규칙을 바꾸면 영상당 캡처 수가 줄지 않게 함께 본다.
- **캡처에는 캡션을 달지 않는다**(사용자 결정). 캡처 스트립(`_augment_summary_md`)은 `figcaption` 없이 비전 모델의 설명을 `alt`로만 남긴다. 옛 요약의 캡션은 공용 CSS(`.kf-strip figcaption`)로 숨기고 라이트박스에도 띄우지 않는다.
- **다운로드 재시도 틀은 `yt_download.py` 한 곳**이고 순서는 호출처가 정한다: 캡처 영상은 대체 클라이언트(tv_simply·web_embedded) → 기본 → 75초 뒤 기본, 전사 오디오는 기본 → 새 세션 → 대체. 따로 실측해 맞춘 값이라 합치지 않는다.
- 캡처 이미지(`/sframe/`)는 로드에 실패하면 `common.js`가 0.8·1.6·2.4초 간격으로 3번까지 다시 받는다(원격에서 여러 장을 동시에 받다 실패하면 브라우저는 다시 받지 않는다).

## 채널 감시와 큐

- **캡처 재시도 예약(`db.queue_mark_kf_retry`)은 `next_retry_at`을 10분 뒤로 잡는다**(2026-12-12): 비워 두면 같은 `drain()`의 `_drain_kf_retry_one()`이 즉시 꺼내 1회뿐인 재시도를 같은 일시 오류에 소진한다. 중단 복구(`db.queue_recover_interrupted`)는 `kf_attempts > 0`인 `processing` 행을 `pending`이 아닌 `kf_retry`로 되돌려 중복 요약을 막는다.
- **중복 정리는 요약까지 끝난 이력에만 적용한다**(`db.has_summary_for_yt_id`). 전사만 남은 반쪽 이력을 중복으로 닫으면 요약이 영영 생기지 않는다.
- 요약 대기시간은 `MONITOR_SUMM_TIMEOUT`(기본 1800초, 사용자 결정)이고 영상 처리 주기 10분과는 별개다.
- **광고 영상은 건너뛴다**: 새 영상 제목에 광고 표기 태그가 있으면 `skipped`(사유 `ad`)로 둔다(`is_ad_title` — 괄호로 감싼 AD·광고·유료광고·Sponsored, 해시태그 `#광고`; 'ADR'·'AD램'은 걸리지 않는다). 수동 큐는 막지 않는다.
- **라이브는 건너뛴다**: 자동 감지분은 방송 예정(`This live event will begin`)과 끝난 다시보기(`post_live`·`was_live`)를 `skipped`(사유 `live_skip:…`, error_kind `live_skipped`)로 확정 제외한다(`filter_verdict`·`_defer_policy`). 필요한 라이브는 수동 등록한다.
- **진행 중(`is_live`)은 바로 제외하지 않는다**(2026-12-12): 프리미어도 상영 중에는 yt-dlp가 `is_live`로 보고해 라이브와 가를 수 없다(Yuval Noah Harari 'When your first love is an AI'가 공개 9분 뒤 감지돼 확정 제외되고 8시간 처리되지 않았다. 지금은 `not_live`). 자동 감지분도 `live:is_live`로 30분마다 재확인해, 끝난 뒤 `was_live`·`post_live`면 건너뛰고 `not_live`면 처리한다.
- 수동 등록분(`channel_id='manual'`)은 방송이 끝나기를 기다렸다가 다시보기를 처리한다. 프리미어는 라이브가 아니라 공개를 기다린 뒤 처리한다.
- **자동수집을 껐다 켜면 그동안 쌓인 영상은 제외한다**: `db.set_channel_enabled`가 `channels.resumed_at`을 남기고, `poll_channels`는 그보다 이른 미처리 영상을 `skipped`(사유 '수집 재개 전 영상')로 기록만 한다. 끄기 전에 이미 `pending`이던 영상은 그대로 처리된다.
- **자동처리를 끈 채널은 메타만 모은다**(2026-12-13 사용자 지시 — 큐 팝업 [꺼진 채널 영상] 탭에서 골라 바로 큐에 넣는 것이 목적): `channel_monitor` 감시 주기마다 `cm_detect.collect_off_feed`가 `enabled=0` 채널의 RSS(실패하면 채널 /videos 페이지)를 읽어 `off_feed` 테이블(v31)에 제목·게시 시각·조회수·길이만 둔다. 큐에 넣지 않고 yt-dlp 판정도 하지 않는다. 쇼츠는 빼고, 게시 3일(`db.OFF_FEED_DAYS`, 처음 7일 → 같은 날 사용자 지시로 3일)이 지나면 지운다. 목록(`db.off_feed_list`)은 **이미 전사된 영상과 채널 길이 하한(`min_duration`, 자동처리와 같은 기준 — 하한 이하 제외, 0이면 면제) 이하 영상, 제목에 광고 표기가 있는 영상(`cm_detect.is_ad_title`, 자동처리와 같은 규칙)을 보이지 않는다**(같은 날 사용자 지시). 행은 지우지 않고 목록에서만 걸러 채널 길이 설정을 바꾸면 바로 반영되고, 길이를 모르는 영상은 남긴다. 길이는 RSS에 없어 **새 영상이 보일 때만** 채널 페이지를 한 번 읽어 채운다(라이브·프리미어처럼 /videos에 없으면 빈칸). 수집이 실패해도 감시·처리는 계속한다. 화면은 `GET /queue/off-feed` + 공용 `YS.offFeed`(common.js, PC·폰 같은 마크업)이고, '큐에 넣기'는 손으로 넣는 것과 같은 `POST /queue/items`(채널 'manual', 캡처·증류는 그 채널을 지난번에 넣은 설정)다. 탭은 마지막 것을 기억한다(localStorage `ytQueueTab`), 탭 숫자 = 아직 넣지 않은 영상 수.
- **RSS 대체**(`yt_listing.py`): YouTube RSS가 실패한 채널만 `/channel/<UC>/videos`를 Accept-Language ko로 읽어 대신한다. **이미 아는 영상 앞까지만** 새 영상으로 본다(`until_known`, 기준이 없으면 넣지 않음 — 백필 방지). 게시일은 근사값이고 Shorts 탭은 읽지 않는다.
- **한국어 제목**: 외국어 영상의 `title_ko`는 이 목록의 한국어 제목이 1순위이고, 없을 때만 LLM으로 번역한다(`yt_titles.translate_pending_titles`). 번역에 한글이 없거나 원제와 같으면 원제만 쓰고, 실패하면 NULL로 둬 다음에 다시 한다. 원제 `title`은 바꾸지 않는다. 한국어판 썸네일이 목록에 있으면 우선 저장한다.
- **유튜브 한국어 제목 예외 채널**(2026-12-08 사용자 지시): `yt_titles.YT_KO_TITLE_SKIP_CHANNELS`(Vampyre Drakul·Latent Space·Everyday Astronaut·iConnections·a16z·New York Times Events·Axios Live)는 채널이 단 한국어 제목이 편집 파일명·남의 영상 제목·인명만·철자 오기였다. 이 채널들은 목록을 읽지 않고 늘 원제를 LLM으로 옮긴다. 같은 문제가 보이는 채널은 이 표에 channel id를 더한다.
- **채널명**: `channels.title`은 한국 시청자가 보는 이름(Accept-Language ko의 og:title)에 맞춘다. `items.uploader`와 다를 수 있으므로 **이름이 아니라 채널 주소로 잇는다**. `handle`은 @ 없이 저장한다.
- 목록·필터·검색의 채널명은 `/history` 응답에서 UC id로 등록 채널을 찾아 `channels.title`로 바꿔 보인다(`db._apply_channel_title`). DB의 `items.uploader`는 그대로 둔다(블로그 라벨·증류 제외 매칭이 쓴다).
- **채널 추가는 찾기 → 추가 2단계**(2026-12-13 사용자 지시 — 입력하자마자 등록하지 않는다): 설정 > 채널 탭 맨 위 '채널 찾기' 칸이 `GET /channels/search?q=`를 부른다. 이름·키워드는 YouTube 공개 검색 페이지(필터 '채널', `_parse_channel_search` — 구독자 수와 @핸들이 어느 칸에 오는지는 판마다 바뀌어 글자로 가른다)에서 최대 12개, @핸들·채널 주소·UC… ID는 그 채널 하나(`resolve_channel_id` — 채널 페이지 canonical 우선, 추천 채널 ID 오인 방지)다. 결과마다 '추가' 또는 '등록됨(· 자동 꺼짐)'이 붙고, '추가'가 `POST /channels {handle: UC…, handle_name}`로 등록한다(자동 수집 켜짐, 첫 확인은 기준선만). 없는 채널 404, 이미 있으면 409.
- 새 채널은 첫 확인 때 지금 피드를 '본 것'으로만 기록한다(백필 방지). 채널별 수집 길이 하한은 `min_duration`(기본 180초)이다.
- **수동 큐 등록은 같은 채널에 지난번 넣은 캡처·증류 설정을 기본값으로 따른다**(`db.last_queue_prefs_for_channel`): 캡처는 최근 큐 항목의 명시값, 증류는 `items.distill` → 큐 값 → 모니터 채널 기본 순, 이력이 없으면 둘 다 켜짐. `/queue/preview`가 `prefs`로 내려주고, `/queue/items` POST도 값이 없으면 서버가 같은 규칙으로 채운다.

- **큐 팝업 표시(2026-11-21 사용자 지시, PC·폰 공용 `YS.queueFlag`·`queueResult`)**: 서버 `queue_overview`가 행마다 실제 캡처·증류 여부(`capture_on`·`distill_on`, 영상 지정 > 채널 설정 > 기본 포함)와 근거(`*_src`)를 싣는다. 대기 행은 '✓ 캡처'(채운 칩)·'✕ 캡처'(옅은 취소선) 버튼으로 눌러 바꾸고, 진행·캡처 재시도 행은 표시만. 최근 처리 10건은 '완료 MM-DD HH:MM'(`updated_at`) · 실제 캡처 장수(요약 `.frames` 폴더의 jpg, 없으면 '캡처 없음', 제외였으면 '✕ 캡처') · 이력의 최종 증류 여부(`_history_distill`). 대기 순서는 ⤒ 맨 위 · ↑ · ↓ · ⤓ 맨 아래(`queue_move` 'top'·'bottom' — 같은 큐 안에서만).
- **PC 요약 팝업 머리줄**: 요약 배지 · 몰입형 읽기 | (오른쪽) 글자 크기 · 글꼴 · YouTube에서 보기 · 닫기(2026-11-21).

## 블로그 발행

- **주소·alt**(2026-12-13, 블로거 게시 서비스 의견): 새 발행은 `slug_title=원제`를 넘겨, 번역 제목에 로마자 낱말이 없으면 원제로 먼저 올려 주소를 만든 뒤 제목을 고친다(`hermes_blogger.publish` — 그 전엔 yt 319건 중 26건이 `blog-post_N.html`). 썸네일 `<img>`의 alt는 글 제목이다. 본문에 `<h1>`을 넣지 않는다(`mdToBloggerHtml`이 뺀다, 실측 0건). **이미 발행한 글을 한꺼번에 API로 고치지 않는다** — sitemap `lastmod`가 한날로 몰린다(2026-11-20 '뉴스' 태그 소급 때 1,537건이 같은 날로 몰렸다). 옛 글의 빈 alt·주소는 그대로 둔다.

- **발행 메뉴**(`YS.openBlogMenu`): 발행된 요약의 버튼은 `발행됨`이다. 머리 한 줄 `MM.DD HH:MM 게시`, 항목은 '블로그에서 보기', '지금 내용으로 수정'(꼬리표 `MM.DD HH:MM 변경`·`형식 변경`, 바뀐 것이 없으면 비활성), '삭제'(빨간 글씨).
- **수정 활성 조건**(`yt_blog._blog_state`): 발행 이후 내용이 바뀌었거나(요약 파일 mtime·`summary_notes.updated_at`) 발행 당시 렌더 버전(`items.blog_render_ver`)이 현재 `BLOG_RENDER_VERSION`과 다를 때. 발행시각 기록이 없는 옛 글은 수정 가능으로 본다.
- **태그 `유튜브` 필수**(2026-11-20 사용자 지시): 새 발행은 채널명 태그 앞에 `유튜브`를 붙이고(`yt_blog._with_blog_tag`), 수정 때는 기존 태그에 없을 때만 붙인다(`_blog_labels_for_update`, 태그를 못 읽어도 본문 수정은 진행). wm은 `뉴스`.
- 수정은 `/history/publish-blog`에 `mode="update"`로 기존 `blog_post_id`의 제목·본문을 덮어쓴다(URL 유지, `blog_published_at` 갱신). 이미 발행된 글을 자동으로 갱신하지 않는다.
- **블로그 본문 표시 형식을 바꾸면 `yt_blog.BLOG_RENDER_VERSION`을 올리고 서버를 재기동한다.** 안 올리면 발행된 글이 옛 모양으로 남고 수정 버튼도 비활성이라 되돌릴 방법이 없다.
- **삭제**: `POST /history/delete-blog`가 `hermes_blogger.delete_post` 후 `db.clear_blog_publish`로 발행 기록을 비운다. 블로거에서 이미 지워진 글(404)과 post id 없는 옛 기록은 기록만 비우고, 그 밖의 실패는 기록을 둔다(앱과 블로그가 어긋나지 않게).
- 발행·수정·삭제 확인은 `confirm()` 대신 공용 팝업 `YS.askConfirm`(wm 발행 팝업과 같은 배치)을 쓴다. 확인 버튼은 `--highlight`, 삭제만 `--error`.
- **제목**: 외국어 영상에 `title_ko`가 있으면 글 제목은 그 제목이고, 본문 맨 아래 푸터(원본 영상 링크 위)에 `원제 : {원래 제목}`을 한 번 둔다. 한국어 원제이거나 번역과 같으면 원제 행을 만들지 않는다. 서버 발행 경로가 최종 보장한다.
- **썸네일**: 발행·수정 직전 서버(`yt_blog._insert_blog_thumbnail`)가 영상 썸네일을 R2(`hermes_blogger.r2`)에 올려 본문 맨 위에 `<div data-ys-thumb="1">`로 넣는다. 고해상도(`maxresdefault`)가 안 되면 `res/thumbs/` 사본을 쓴다. **data URI·i.ytimg.com 직링크 금지**(wm과 같은 원칙). R2 실패면 썸네일 없이 발행한다.
- **모양은 wm과 맞춘다**: 소제목(`_BL.h3`) 18px 굵게·아이콘·형광펜 없음, 본문(`_BL.p`·`_BL.li`) 15px, 원제·원본 영상은 푸터(`data-summary-footer`), 썸네일은 맨 앞. wm 쪽은 `static/dashboard-blog.js`의 `BLOG_HEAD_CSS`·`BLOG_LI_CSS`·`xBlogHtml`. 한쪽을 바꾸면 다른 쪽도 바꾼다.
- **블로그 테마는 `.post-body p, .post-body div`의 margin을 `8px !important`로 고정한다.** 간격은 padding이나 span(display:block)으로 준다.
- **인명 소개**: `mdToBloggerHtml(md, {people})`가 앱과 같은 규칙(`_wrapPeopleNames` 공용)으로 인명을 span으로 감싸고, 글 끝 인라인 `<script>` 하나(`_BLOG_PEOPLE_JS`)가 클릭 팝업을 띄운다.
  - 리스너는 글이 여럿이어도 한 번(`window.__ypInit`)이고, 블로거 편집기가 바꾸는 `&`·`<`를 스크립트에 쓰지 않는다. 스크립트가 못 도는 곳은 span의 `title` 툴팁이 대신한다.
  - 인명 목록은 발행·수정 직전에 `YS.blogPeople(item)`로 새로 받는다(실패하면 인명 없이 발행). 블로그에는 '제외' 버튼이 없다.
- **메모**: 서버의 최신 저장 메모를 이스케이프한 텍스트와 인라인 스타일로 넣는다. 블로그 본문은 인라인 style만 먹으므로 💡는 문자 자체를 앞에 넣는다.
- 한눈 요약, 소제목 편집 버튼·편집창, 섹션 래퍼는 발행 HTML에 넣지 않는다.

## 화면

- **강조색 = 에르메스 오렌지**(2026-11-21 사용자 지시, 그 전 붉은색): `--highlight` 다크 `#F37021`(에르메스 오렌지 그대로), 라이트 `#D45A12`(흰 바탕 글자 대비를 위해 한 톤 깊게). `index.css`·`mobile.css` 두 곳에 같은 값. **바꾸지 않은 빨강**: YouTube 로고(`#ff0033`)·'YouTube에서 보기' 버튼(`#c00`, YouTube 표지)·삭제/실패 등 위험 표시(`#dc2626`).
- **크기 토큰(2026-11-20 정리)**: `index.css`·`mobile.css`의 글자 크기는 `--fs-2xs`(10px)·`--fs-xs`(11)·`--fs-sm`(12)·`--fs-md`(13)·`--fs-lg`(14)·`--fs-xl`(15) 6단계, 모서리는 `--radius-xs`(4)·`--radius-sm`(6)·`--radius`(8)·`--radius-lg`(12)와 알약(999px)만 쓴다. 9~15px 글자 크기나 px 반경을 직접 적지 않는다(16px 이상 제목·입력칸, 본문의 rem·`--reader-scale` 계산식은 그대로). 토큰은 두 파일의 `:root`에 각각 있다(폰 화면은 `index.css`를 싣지 않는다).
- **색상 모드**: PC·모바일 모두 공용 `hermes-theme`(시스템·라이트·다크, localStorage `hermes-theme`)을 쓴다. `~/projects/hermes-reader-fonts/ui/hermes-theme.{js,css}` 단일 정본을 `/reader-fonts/ui/`로 로드한다(로컬 사본을 두지 않는다). 다크 색은 `:root[data-theme="dark"]`에 두고, 공용 메뉴의 `--ui-*` 토큰은 yt 색 변수로 이어 둔다.
- **팝업이 열려 있는 동안 뒤 화면 스크롤을 막되 화면 배치는 건드리지 않는다**(wm·sa·td·yt·xw 공통). 스크롤 입력만 막는다. body를 `position:fixed`로 고정하거나 html/body에 `overflow:hidden`을 걸면 상단 고정 영역이 사라진다.
  - **키 스크롤은 막지만 말고 팝업 본문으로 돌린다**(2026-12-08, yt): 포커스가 팝업 밖(보통 body — 본문 글자를 눌러도 포커스는 body다)이거나 팝업 안의 스크롤 영역 밖(머리줄 버튼)이면 ↑↓·PageUp/Down·Space·Home/End를 막고 `popupScroller`가 고른 영역을 직접 움직인다 — 마우스가 올라간 스크롤 영역(몰입형은 캡처 열·본문 중 그쪽), 없으면 맨 위 팝업에서 가장 긴 영역. 화살표는 즉시 이동(부드럽게 하면 꾹 누를 때 끊긴다), 버튼 위 Space는 버튼 누르기로 둔다. 캡처 확대 창은 ←→만. 막기만 하던 때는 요약 창에서 이 키들이 전혀 먹지 않았다. wm·sa·td·xw는 아직 막기만 하는 옛 코드다.
- **원격 접근**: 공용 본문 글꼴 경로 `/reader-fonts/`는 원격 허용(`yt_web._restrict_remote_access`)에 있어야 한다 — 빠지면 폰에서 모든 글꼴이 대체 글꼴로 보인다. 글꼴 검증은 Tailscale 주소로도 200을 확인한다.
- **설정 팝업은 3탭**: [모델](선택기 + 큐 현황) [채널] [각주 제외]. 마지막 탭은 localStorage `ytSettingsTab`(PC·모바일 공유). 프롬프트 팝업은 [요약 프롬프트][Grok 문체 보정] 2탭.
- **채널 탭**은 PC·모바일 공용 `static/js/channel-list.js`(`YS.channelList.mount`)가 그린다. 줄마다 로고(`/channels/logo/<UC…>`, `res/channel_logos/`에 30일 캐시 — **누르면 YouTube 채널 페이지가 새 탭으로 열린다**, @핸들이 있으면 `/@핸들`, 2026-12-13 사용자 지시. 찾기 결과의 로고도 같다), 이름·길이 뱃지, @핸들·처리 편수·마지막 처리일. 스위치 순서는 **자동 > 캡처 > 증류**, 자동이 꺼진 채널은 흐리게. 검색칸은 이름·@핸들·채널 ID를 낱말 AND로 거른다. '마지막 확인 시각'은 보이지 않는다.

### 요약 뷰어

- **HTML 파일로 보내기**(2026-11-17 사용자 지시 '상세팝업을 아는 사람에게 html 파일로'): 요약 팝업 하단(PC·모바일) 'HTML 파일' 버튼 → `YS.exportSummaryFile`(`common.js`). 팝업과 같은 렌더러로 본문을 만들고(제목 번역·목차 생략·섹션 구조, 한눈 요약은 펼친 상태), 캡처 이미지는 data URI로, 스타일은 `index.css`·`hermes-theme.css`·주입 스타일(`ys-kf-style`)을 그대로 실어 **파일 하나만으로 열린다** — 받는 사람은 이 서버에 들어올 수 없기 때문이다. 내 메모·편집 버튼·인명 소개·서버 주소 링크·서버 글꼴은 넣지 않는다. 원본 영상 링크와 만든 시각을 맨 아래에 붙인다. 휴대폰 공유 시트가 파일을 받을 수 있으면(보안 연결) 공유, 아니면 내려받기 — Tailscale `http://` 주소에선 공유 시트가 안 떠 파일로 저장된다. 좁은 폰(≤430px)에선 'HTML 파일'이 아이콘만 보인다.
- **X 아티클 복사**(2026-12-14 사용자 지시, PC 요약 하단 좌측 'HTML 파일' 옆): `YS.mdToXArticle` → `YS.copyRich`로 서식(text/html)과 평문을 함께 싣는다. 본문은 블로그 발행과 같은 `_summaryBodyDom`(메타·한눈 요약·목차·캡처 이미지 제외)이고, X 아티클 편집기가 받는 서식(제목·소제목·굵게·링크·평평한 목록·인용)만 남긴다 — 소제목은 모두 h2, 표는 행마다 한 줄 불릿, 중첩 목록은 '– ' 줄, class·style·내 서버 링크는 뗀다. 첫 줄 h1은 제목 칸으로 옮겨 쓰는 용도, 끝에 원제·원본 영상 링크. 인명 한글 표기는 화면의 인물 목록(`_allPeople`)을 쓴다 — 복사 전에 서버를 부르면 클릭 직후 복사 권한이 끊길 수 있다. copy 이벤트 방식이라 Tailscale `http://`에서도 된다(iOS Safari용으로 보이지 않는 칸을 잠깐 선택한 뒤 실행). 모바일 요약에는 두지 않는다(같은 날 넣었다가 사용자 지시 'x 아티클 관련 2개 버튼은 모바일에서는 숨겨줘'로 버튼·`copySummaryForXM`·`openXCoverM` 삭제 — X 표지도 같다). X 편집기의 붙여넣기 해석(h2가 '소제목'이 되는지)은 실측하지 않았다.
- **X 아티클 표지 이미지**(2026-12-14 사용자 지시 'yt 요약으로 아티클 쓸 때 썸네일로 쓸 이미지도 필요', 'X 아티클 복사' 다음 버튼): `GET /x-cover/<글 번호>.jpg`(`routes_media.serve_x_cover`)가 블로그 썸네일과 같은 그림(`yt_blog._blog_thumb_bytes` — maxresdefault 우선, 없으면 카드 사본)을 X가 권하는 5:2로 잘라 준다(Pillow, 16:9는 세로 29%가 잘림). `?y=0~100`은 자르는 세로 위치(CSS object-position과 같은 뜻, 기본 50), `?full=1`은 원본. 썸네일마다 얼굴·글자 위치가 달라 PC는 버튼 위 작은 창(`openXCover`, `.xc-pop`)에서 원본을 5:2 틀에 넣어 보이고 슬라이더·그림 끌기로 위치를 고른 뒤 저장한다(파일 `x-cover-<글 번호>.jpg`). PC 전용이다(모바일 요약에는 버튼이 없다). 원본은 프로세스 안에 4장·10분만 들고 있고 디스크에 남기지 않는다. 원격(Tailscale)에서도 받도록 `yt_web._restrict_remote_access`의 허용 경로에 `/x-cover/`(GET)가 있다 — 처음엔 빠져 있어 원격에서 302가 나가 미리보기가 '썸네일을 찾지 못했습니다'로 깨졌다(`tests/test_x_cover.py`가 원격 주소로 확인).
- **요약 팝업 하단 버튼**(2026-11-18 정리, 2026-11-22 자리 바꿈): HTML 파일 · 증류 ↪ 포함/제외 | (오른쪽) 읽음 처리 · 블로그 발행. PC·모바일 같다. PC만 HTML 파일 다음에 X 아티클 복사·X 표지가 더 있다. '메타 갱신'(제목·썸네일을 유튜브에서 다시 가져오던 ↻ 버튼, `/history/refresh-meta`)은 사용자 지시로 서버 경로·`fetch_localized_title`·`clear_title_ko`·`save_thumbnail(force=)`까지 삭제했다 — 되살리려면 git 이력. 증류 버튼은 PC·모바일 모두 `증류 ↪ 포함`처럼 짧게 쓰고 근거(채널/기본 설정)는 툴팁에 둔다.

- **요약 창 상단 고정 영역 = 제목 + 원제 + 메타 칩 줄**(PC 2026-11-21, 폰 2026-11-27 사용자 지시): 공용 렌더러는 제목(+원제)만 `.sum-head-sticky`로 감싸고, PC 팝업(일반·몰입형·구간 편집 후)과 폰 요약 창(최초·구간 편집 후)이 `YS.pinMetaToHead`로 `.ys-meta`를 그 안에 옮긴다. 모음·내보내기 파일은 그대로. **폰은 메타 줄을 한 줄로**: 칩 글자 .7rem·여백 축소, 줄바꿈 없음, 넘치면 제목처럼 가로 스크롤(2026-12-14 사용자 지시 — 그 전엔 긴 채널명 칩만 말줄임, `mobile.css`). 소제목 고정 위치는 머리 높이를 재서 자동으로 맞는다.
- **`###` 소제목**은 해당 섹션 안에서만 sticky다(제목 고정 영역 아래 8px) — 다음 섹션이 올라오면 밀려나야 한다. **지나간 소제목은 밀려 나가기 전에 미리 숨긴다**(2026-11-29 사용자 지시): 고정 중인 h3 아래 남은 섹션 높이가 '소제목 높이 + 24px' 미만이면 `.sum-topic-leaving`(opacity 0)을 붙이고, 되돌아오면 뗀다(`_syncStickyLeave`, 문서 capture 스크롤 하나로 창·팝업·몰입 본문 공통). 저장 마크다운에는 섹션 래퍼를 넣지 않는다.
- **구간 ✎ 수정**(버튼 자리는 섹션 끝 '내 의견 메모' 버튼 옆, 2026-11-27 사용자 지시 — 예전엔 소제목 오른쪽): 버튼은 섹션 요소(`_secEditBtn`)가 들고 메모 상자가 다시 그려질 때마다 `_placeSectionEditBtn`으로 되붙고, 메모 편집 중엔 숨는다. 편집창은 메모 상자 바로 위에 열린다. 뷰어가 마크다운을 `###` 단위로 잘라(`YS.splitSummarySections`, 코드펜스 안은 제외) 원래 텍스트와 새 텍스트를 `/summary/section`에 보낸다. 서버는 원래 텍스트가 파일에 **정확히 한 번** 나올 때만 갈아 끼우고 재색인한다(아니면 409). 저장 후 각주·메모·sticky를 다시 붙인다.
- **섹션 메모**는 `summary_notes`에 전사 경로·소제목·동명 소제목 순번 기준으로 저장하고 재색인 시 유지한다.
  - 머리말 없이 본문만 두고 첫 글자 앞에 💡(`.summary-memo-text::before`). 모양은 **노란 메모지 카드**다 — 왼쪽 강조선+초록 바탕은 쓰지 않는다(사용자 결정).
  - 빈 내용 저장은 삭제이며 행은 `body=''`로 남긴다(행을 지우면 발행 뒤 삭제를 '변경 없음'으로 잘못 판정한다).
  - 저장·삭제는 `/summary/note` 응답의 `blog` 상태와 `ys:blog-state` 이벤트로 열린 발행 버튼에 바로 반영된다.
- **처리 모델 칩의 제공사 로고**(2026-11-21 사용자 지시): 🧠 대신 제공사 로고(Anthropic·OpenAI·xAI·Google·로컬 계열). 이름 → 제공사는 공용 `llm_catalog.provider_mark`(카탈로그 우선, 카탈로그에 없는 옛 모델은 계열), 로고 파일은 공용 `~/projects/hermes-reader-fonts/providers/`. 서버 `/llm/model-marks?names=a|b`가 data URI로 돌려주고(원격 허용), `common.js`가 하루 동안 기기에 저장해 다음부터는 렌더 때 바로 `<img>`로 그린다 — HTML 내보내기 파일에도 실린다. 처음 보는 이름은 🧠 자리표시 뒤 문서 변화 감시(MutationObserver)로 채운다. 제공사를 모르면 🧠 그대로. 대체 모드(`llm_catalog_fallback`)는 로고 없음.
- 메타정보 날짜는 `YY.MM.DD`, 영상 길이와 압축률은 한 칩으로 묶는다(저장된 메타 원문은 그대로). 길이는 **분으로만**(2026-12-12 사용자 지시): 요약마다 제각각인 표기('29분 48초'·'47:40'·'1:20:47'·'8분 57초 (537초)' 등)를 초로 환산해 반올림한 'N분'(최소 1분, 못 읽으면 원문). 2,334편 전수에서 실패 0, DB `duration`과 1분 넘게 어긋난 것 0. 메타 칩은 본문 글꼴·작은 패딩으로 한 줄 우선 배치한다.
- 모바일 요약 헤더의 컨트롤(뒤로가기·YouTube·글꼴·글자크기)은 높이 32px로 통일한다.
- **폰 요약 읽기 모드**(2026-11-20): 아래로 읽어 내려가면 하단 버튼 줄을 숨기고 제목의 원제 줄을 접는다. 위로 올리거나 맨 위·맨 끝에 닿으면 다시 보인다(`mobile.js` `_updateReadingChrome`, `.modal.reading`). 접고 펼 때 스크롤 위치 보정으로 반대 방향 이벤트가 올 수 있어 바꾼 직후 0.3초는 판정을 쉰다.
- **세로 영상 캡처는 비율 유지**(2026-11-20 사용자 지시, yt 2076 쇼츠): 캡처가 세로(높이 > 폭×1.05)면 `figure.kf-portrait`를 붙여 높이 `min(420px, 62vh)`·폭은 비율대로 보인다(16:9 상자에 cover로 넣으면 위아래가 잘렸다). 표시는 `common.js`가 문서 캡처 단계 `load` 리스너 한 곳에서 붙여 PC·폰이 같고, 스타일은 `ys-kf-style`(+ `#sum-panel-body`·몰입형 덮어쓰기는 `index.css`).
- 요약 팝업 일반형 폭은 860px이다(캡처는 한 화면 2장). 몰입형(`.sum-panel.immersive`)은 별개다.
- **몰입형 갤러리는 본문 스크롤을 따라간다**(2026-12-20 사용자 지시): `_setImmersive`가 본문에서 뺀 캡처 묶음(`.kf-strip`) 자리마다 빈 표식 `.imm-kf-anchor`(`data-fig` = 그 묶음 첫 캡처 번호)를 남기고, 본문 스크롤 때 `_syncImmGallery`가 '읽는 자리(본문 창 위 35%) → 갤러리 위치'를 표식 사이 비례로 이어 `gal.scrollTop`을 맞춘다. 첫 묶음 전은 맨 위, 본문 끝은 갤러리 끝. 갤러리를 손으로 넘기는 건 막지 않는다(본문을 다시 스크롤하면 읽는 자리로 돌아온다).

### 영상 모음

- **모음 페이지는 지웠다**(2026-12-09 사용자 지시 '우측상단의 영상모음 기능은 제거(관련코드 모두 삭제)'): PC 헤더 '영상 모음' 버튼·폰 상단 바 아이콘·`/collections`·`/collection/<slug>`·`/collection/<slug>/items`·`templates/collection.html`·`static/js/collection.js`·`static/css/collection.css`, 시각을 yt-dlp로 받아 두던 백그라운드 채우기(`_schedule_fill`)까지. **되살리지 않는다.** 모음은 이제 이력 화면 채널 팝업의 '영상 모음' 탭(아래 '이력 목록')에서만 고르고, 공개 사본(아래)은 그대로 돈다. 폰 상단 바는 처리 큐·설정·색상 모드 3개(새로고침 버튼은 2026-11-19에 지웠다 — 목록은 아래로 당겨서 새로고침).
- 모음 정의는 `collections_view.COLLECTIONS` 한 곳(제목에 들어갈 문구 `match`·재생목록·행사 현지 시간대 `tz`·행사 시작일 `start` — 'N일차'는 시작일부터 센다·선택 `schedule`). 지금 모음: 포춘 500 혁신 포럼(`fortune500-2026`), TomorrowX Summit(`tomorrowx-2026`, 같은 날 사용자 지시), Semafor Silicon Valley & The World(`semafor-svw-2026`, 2026-11-21 — 재생목록에 같은 세션이 생중계 구간(일부 공개)과 편집 공개본으로 두 번 올라와 공개본만 넣고 생중계 시작 시각을 `schedule`에 적었다). 제목 앞뒤에 행사 이름이 여러 모양으로 붙으면 `strip`(정규식 목록)으로 짧은 제목에서 뗀다. NYT DealBook Summit 2026(`dealbook-2026`, 2026-11-22): 공식 영상 제목에 행사 이름이 없어 `include`(yt_id 12개)로만 모으고, 세션 시각이 공개되지 않은 하루 행사라 `one_day`로 한 날에 묶고 시각은 숨긴다(순서는 업로드 순). 다른 채널 재업로드본은 넣지 않는다. Reagan National Defense Forum 2026(`rndf-2026`)·Axios AI+ SF Summit 2026(`axios-aisf-2026`, 2026-12-07 사용자 지시): 둘 다 DealBook처럼 공식 재생목록의 세션을 `include`로 모으고 `one_day`로 묶는다(세션 시각 비공개). Reagan은 공식 일정표(reaganfoundation.org 행사 페이지, 순서만 있고 시각 없음)와 업로드 순서가 같음을 대조했고, `match`를 'RNDF 2026'으로 둬 이력의 다른 채널 재업로드본(News Central의 Shotwell)은 안 잡는다. Axios는 1~2분 짧은 영상·4시간 생중계를 뺐다. Fortune Brainstorm AI San Francisco 2026(`fortune-brainstorm-ai-2026`)·WSJ Tech: Qatar 2026(`wsj-tech-qatar-2026`)·AWS re:Invent 2026(`aws-reinvent-2026`, 2026-12-09 사용자 선택): Fortune은 `match`+`release_timestamp`로 일자별·시각순, WSJ·AWS는 공식 재생목록 세션을 `include`로 모아 타 채널 영상 혼입을 막고 `strip`으로 해시태그·행사 접두어를 뗀다. **편집본을 행사 뒤에 몰아 올리는 행사는 업로드 시각으로는 일차가 틀린다** — 그때는 `schedule`에 공식 일정표의 무대 시각(현지 'YYYY-MM-DD HH:MM')을 영상별로 적고, 일정표에 없는 영상은 업로드 시각으로 두되 카드에 '업로드'라고 표시한다(`time_src`). TomorrowX는 새 편집본이 올라오면 `schedule`에 한 줄씩 더한다. 영상은 이력(items)과 처리 큐(처리 전·실패)에서 제목으로 모은다 — 제목에 행사 이름이 없는 강연은 `include`(yt_id 목록)로, 짧은 제목에서 떼는 꼬리가 `match`와 다르면 `tail`로 지정한다(TomorrowX: Astera Labs·Apollo 편집본, 2026-11-20). **TomorrowX 채널은 자동 감시 대상이 아니다** — 새 편집본은 재생목록을 보고 큐에 넣는다(사용자 확인 뒤). 공식 일정표는 tomorrowxsummit.com 첫 화면의 AGENDA(Day 2는 탭 클릭, JS 렌더라 브라우저로). 새 모음은 여기 한 줄을 더한다.
- 순서(공개 사본)는 일자별·방송 시작 시각순: `res/collections/<slug>.json`에 남은 시각(지운 모음 페이지가 yt-dlp `release_timestamp`로 받아 두던 값)이나 `schedule`을 행사 현지 날짜로 묶는다. 둘 다 없으면 게시일로 그날 맨 뒤 — 새 공개 모음을 만들면 시각은 `schedule`로 적는다.
- **공개 사본**(2026-11-19 사용자 지시 '포츈500 리스트 페이지랑 하위 페이지들을 무료로 공개', 방식은 사용자 선택 = 정적 사본, 2026-12-09 모음 페이지 삭제 뒤에도 유지): `COLLECTIONS`에 `"public": True`인 모음만(fortune500-2026, tomorrowx-2026 — 2026-11-20 추가) `collection_publish.py`가 읽기 전용 정적 페이지로 만들어 **hermes-blogger R2 버킷의 `c/` 아래**에 올린다. 시작 주소는 `<R2_PUBLIC_BASE_URL>/c/index.html`(지금 `https://pub-41d62db27ef3434ea946bb316d6e6a36.r2.dev/c/index.html`). 서버를 바깥에 여는 방식(Funnel·Tunnel)은 쓰기 기능·lan_guard 때문에 택하지 않았다.
  - 싣는 것: 모음 목록·모음(일자별·시간순, 썸네일은 `i.ytimg.com`)·영상별 요약(한눈 요약·본문·각주·원본 영상 링크). **싣지 않는 것: 전사·전문 번역·캡처 이미지(저작권), 내 메모·읽음 표시·버튼, 처리 전 영상.** 모든 페이지 `noindex`.
  - 요약 페이지는 화면과 같은 렌더러 `YS.buildSummaryHtmlFile`로 만든다: 헤드리스 크롬(`/Applications/Google Chrome.app`)이 yt 서버의 `/collection/<slug>/public-render`(공개 모음만, 요약 원문을 서버가 실어 줌 — `/summary/content`를 부르지 않아 뜻 판정 등 부작용 없음)를 `--dump-dom`으로 열어 결과를 받는다. **yt 서버가 떠 있어야 한다.** CSS 주석·이미지는 올리기 전에 지운다.
  - **모양은 지운 yt 모음 화면과 같던 배치다**(2026-11-20 사용자 지시 '공개 페이지도 같은 모양으로'): 카드는 한 줄 2개·썸네일 16:9(`hqdefault`), 영상 페이지는 위 막대(모음으로·이전·다음·YouTube) + 왼쪽 영상 목록(현재 강조) + 오른쪽 요약, 본문 끝에 이전·다음 칸, 폰은 목록이 ☰ 서랍. 틀은 `templates/collection_public_viewer.html`을 `_finish_summary_page`가 내보내기 파일 `<body>` 바로 뒤에 끼운다(내보내기 파일은 문서 전체가 스크롤되므로 막대·목록은 fixed, 본문은 `body.pv-body` 여백으로 비킴). 색은 기기 설정(다크면 `data-theme=dark`). 본문의 `<img>`만 지우고 틀의 목록 썸네일은 남긴다.
  - r2.dev는 폴더 주소에 index.html을 붙여 주지 않는다 — 링크는 모두 파일 이름까지(`…/index.html`, `v/<yt_id>.html`).
  - 자동 갱신: 채널 모니터(launchd 20분) 주기 끝 `collection_publish.sync_if_changed()` — 서명(요약 파일 mtime·번역 제목·순서·제외 용어·화면 코드·`FORMAT_VERSION`)이 바뀐 때만 다시 만들고, 내용이 바뀐 파일만 올린다(`res/public/manifest.json`, 사본 `res/public/site/`). 실패는 로그만. 수동: `.venv/bin/python -m collection_publish [--force] [--local]`.
  - 공개를 끄려면 `public`을 빼는 것만으로는 이미 올린 파일이 남는다 — R2의 `c/<slug>/`도 지운다.

### 이력 목록

- **카드 구성(2026-11-20 사용자 승인 디자인 개선, PC·폰 공통)**: 제목은 번역 제목(`title_ko`, `/history` 응답에 실린다)을 크게, 원제를 아래 한 줄로(`YS.cardTitles`). 제목 검색은 원제·번역 제목 둘 다 본다. 읽은 카드는 썸네일·제목을 흐리게(빨간 점만으로는 구분이 안 됐다). 영상 길이는 `12:24`(`YS.fmtClock`), 날짜는 `26.11.20`(`YS.fmtDateShort`) — PC·폰·요약 메타가 같은 표기다. 날짜·번호·길이는 고정폭 글꼴 대신 본문 글꼴(`tabular-nums`).
- **PC 한 페이지 카드 수는 열 수의 배수**(2026-11-21 사용자 지시 '우측 하단이 비어 보임'): 기본 20개를 그리드 실제 열 수의 배수로 올린다(8열→24, 6열→24, 4열→20, 3열→21 — `histPageSize`). 그리드 폭이 바뀌면(`ResizeObserver`) 보던 첫 카드가 든 페이지로 다시 그린다.
- **카드 버튼**: 밖에는 읽음(폰은 읽음·북마크, PC 북마크는 썸네일 위)과 ⋯만 둔다. 전사 보기·YouTube에서 열기·삭제는 ⋯ 메뉴(`YS.openCardMenu`, 블로그 발행 메뉴와 같은 모양)다 — 요약 보기는 카드 클릭과 같아 뺐고, 삭제는 자주 누르는 버튼 옆에서 뗐다.
- **PC 상단**: 로고 줄 오른쪽에 큐·설정·프롬프트·색상 모드(`.hdr-tools`), 필터 줄에는 보기 조건(새로고침·채널·정렬·검색·증류만·북마크만·미읽음만·초기화)과 건수만 둔다. 켜진 필터는 색을 채운다. 이력/로그 탭 줄은 localhost에서만 보인다(원격은 `.remote-mode`가 숨김).
- **폰 목록**: 검색 줄 아래 한 줄(`.list-bar`)에 건수 · 켜진 필터 칩(누르면 해제) · 보기 전환(카드/목록, localStorage `ytMobileView`). 목록 보기는 썸네일을 왼쪽에 작게 두고 원제·번호·북마크 버튼을 숨긴다(북마크는 ⋯ 메뉴). 썸네일은 카드 세로 가운데(2026-11-24 — 위에 붙이면 두 줄 제목 카드에서 아래만 넓게 빈다). 검색 줄의 켜진 필터 아이콘도 색을 채운다.
- **썸네일 사본 버전**(2026-12-07): `/thumb`은 1년 캐시라 `/history`가 항목마다 사본 mtime을 `thumb_v`로 싣고 PC·폰 카드가 `/thumb/<id>?v=<thumb_v>`로 부른다 — 사본을 다시 받으면 주소가 바뀌어 새 그림이 보인다. 생중계 영상은 방송 전 기본 그림이 사본으로 남을 수 있다(포춘 500 포럼 36편을 이렇게 다시 받았다, 옛 사본은 `res/thumbs_backup-20261207/`). Semafor는 YouTube에서도 전 영상 썸네일이 같아 정상이다.
- 카드 좌하단 `#<item_id>`(내부 DB id)를 클릭하면 `yt 1234` 형식으로 복사한다. `common.js`의 캡처 단계 위임 리스너가 받아 카드 클릭으로 번지지 않게 한다.
- **채널 팝업 = 채널·영상 모음·북마크·증류**(2026-11-22 사용자 지시, PC·폰 같다): 팝업 위에 '북마크만'·'증류만' 버튼(필터 줄·폰 검색 줄에서 옮겼다, 팝업은 닫지 않는다), 그 아래 정렬 3개(안읽은 개수·길이 합계·평균 길이) 옆에 '영상 모음' 탭. **모음 목록은 행사 시작일(`start`) 최신순, 같은 날이면 나중에 더한 모음 먼저**(2026-12-09 사용자 지시, 서버 `collections_view.newest_first`). 모음 탭에서 하나를 고르면 그 모음의 요약된 영상만 보인다(`histFilter.collection`, 서버 `/collections/members`가 모음별 이력 id를 준다, 공용 `YS.collections`). 모음과 채널은 한쪽을 고르면 다른 쪽이 풀린다. PC 채널 버튼 글자는 '모음 이름 · 북마크 · 증류'처럼 함께 건 조건을 붙이고, 폰은 필터 칩 줄에 모음 칩이 생긴다. PC 필터 줄의 '초기화'는 '새로고침'으로 바꿨다(초기화 기능 삭제). 채널 목록의 '전체 채널' 줄은 목록을 내려도 위에 고정(`.up-all` sticky, 검색 중엔 없음).
- **채널 선택은 팝업**이다: PC는 `#hf-uploader-btn` → `#uploader-modal`, 모바일은 `#uploader-filter-btn` → 유틸 모달. 채널마다 미읽음 배지·전체 건수·안읽은 영상 길이 합계(`.up-dur`, `YS.fmtUnreadDur`), 맨 위 '전체 채널', 검색란.
  - PC의 필터 상태는 숨긴 `<select id="hf-uploader">`가 그대로 든다. 모바일은 `histFilter.uploader`(PC와 같은 키)이고 카드의 채널명 탭도 이 선택을 토글한다.
  - 정렬은 버튼 3개(`#uploader-sort`): 안읽은 개수(기본)·길이 합계·평균 길이, 선택은 localStorage `ytUploaderSort`. **규칙은 `common.js`의 `YS.uploaderSort` 한 곳이다.**
- **증류만 필터**(PC `#hf-distill-btn`, 모바일 `#distill-filter-btn`): 항목의 `distill`은 증류 파이프라인(`~/.hermes/scripts/distill/source_repository._doc_from_path`)과 같은 규칙이다 — `items.distill` 오버라이드가 있으면 그것, 없으면 채널명이 `db.distill_excluded_names`에 걸리면 제외(`db._history_distill`). **파이프라인 규칙을 바꾸면 이 함수도 맞춘다.**
  - 영상 게시일 7일 이내(게시일이 없으면 전사 처리일 — `YS.withinRecentDays`)도 함께 건다. 선택은 `histFilter.distill`.
- 채널 이름이나 증류 설정이 바뀌면 `history_revision`이 바뀌어 목록을 다시 받는다.
- **삭제 되돌리기**(sa·wm과 같은 방식): 확인창 없이 카드를 바로 빼고 토스트 '삭제했습니다 · 되돌리기'를 6초 띄운다. yt 삭제는 파일까지 지워 복원할 수 없으므로 **서버 삭제 요청은 확정 때 보낸다**(`YS.deleteWithUndo` — 6초 경과·다음 토스트·페이지 이탈 중 먼저 오는 때, `apiDeleteItem`은 keepalive).
  - 대기 중인 항목은 목록을 다시 받아도 숨긴다(`YS.isPendingDelete`). 안읽음만 보기에서 읽음 처리로 사라진 카드도 되돌리기 토스트(`YS.undoToast`)를 띄운다. 토스트는 한 번에 하나다.
  - **시험할 때 주의**: 6초 안에 되돌리기를 누르지 않으면 실제로 지워진다.
