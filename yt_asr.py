"""전사 슬롯 — 전사 모델 순번과 Gemini Transcribe 실행기 (2026-12-11 사용자 지시).

"모델 카탈로그에 전사모델 섹션을 따로 만들고, 기존 whisper, gemini 무료, gemini 유료를 넣어줘. 그 슬롯은
yt 설정창에 붙여줘. 내가 골라 쓸게. 60분 이상 영상은 자동으로 gemini 무료를 사용하지 않고 다음 슬롯을 사용."

- 슬롯 값은 카탈로그 전사 목록의 값 '제공사/등급/모델'(`llm_catalog.transcribe_value`)이다.
  예: local/macmini/whisper-large-v3, gemini/free/gemini-transcribe-1, gemini/paid/gemini-transcribe-1,
  local/macmini/cohere-transcribe-2.0(2026-12-13 추가 — 아래 Cohere 실행기).
- 순번은 우선순위다(요약 슬롯처럼 돌려 쓰지 않는다): 1번이 먼저 하고, 실패하거나 건너뛰면 다음 칸이 받는다.
- 60분(FREE_MAX_SEC) 이상 영상은 Gemini 무료 칸을 건너뛴다 — 무료 티어는 분당 입력 10만 토큰이라
  초당 25토큰인 오디오는 66분이 넘으면 한 요청에 못 들어간다.
- Gemini 결과는 whisper JSON과 같은 모양(`transcription[].text/offsets`)으로 `<오디오>.json`에 써서
  뒤 단계(시각 마커·말 없는 영상 판정·붕괴 판정·저장)를 그대로 탄다.
- 무료 키는 `GEMINI_FREE_ENV`(기본 ~/.hermes/.env — hermes 에이전트용 Google 키, 2026-12-11 사용자 결정), 유료 키는
  기존 연결(`gemini_api.api_key()` — ~/.hermes/gemini.env)이다. 키는 헤더로만 보내고 로그·이력·화면에 남기지 않는다.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

import llm_gateway

log = logging.getLogger("yt-script")

WHISPER_VALUE = "local/macmini/whisper-large-v3"
DEFAULT_SLOTS = [WHISPER_VALUE]          # 설정 전 동작 = 지금까지와 같은 whisper 단독
MIN_SLOTS, MAX_SLOTS = 1, 5             # 2026-12-13 사용자 지시 '슬롯 한도를 5개로' (이전 3)
FREE_MAX_SEC = int(os.environ.get("GEMINI_FREE_MAX_SEC", "3600"))   # 이 길이 이상은 무료 칸을 건너뛴다

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
UPLOAD_URL = "https://generativelanguage.googleapis.com/upload/v1beta/files"
FILES_URL = "https://generativelanguage.googleapis.com/v1beta/"
INLINE_MAX = 14 * 1024 * 1024            # base64는 4/3배 — 요청 20MB 한도 안쪽만 인라인, 나머지는 Files API
REQUEST_TIMEOUT = int(os.environ.get("GEMINI_ASR_TIMEOUT", "1800"))
FREE_ENV = os.path.expanduser(os.environ.get("GEMINI_FREE_ENV", "~/.hermes/.env"))   # 2026-12-11 사용자 결정: hermes 키
_AUDIO_MIME = {".mp3": "audio/mp3", ".m4a": "audio/m4a", ".wav": "audio/wav", ".flac": "audio/flac",
               ".ogg": "audio/ogg", ".opus": "audio/opus", ".webm": "audio/webm", ".aac": "audio/aac"}

# ── 영상별 맞춤 단어장(custom_vocabulary) ─────────────────────────────────
# 2026-12-13 사용자 지시 "영상별 맞춤 단어장 넣어줘". 같은 날 하네스 시험(VERDICTS §7): 모든 영상에 같은 1,000개를
# 넣으면 효과가 없고(SpaceX 22회 전부 '스페이스 엑스' 그대로), 그 영상에 나오는 이름 3개만 넣으면 SpaceX가 전부
# 원문 표기, Solidigm이 정답 '솔리다임'으로 바뀌었다. 그래서 영상마다 제목·챕터·태그·설명에 실제로 나온 이름만,
# 적게(VOCAB_MAX) 넣는다. 단어장은 입력 토큰에 잡히지 않는다(텍스트 1토큰) — 비용 없음.
VOCAB_MAX = int(os.environ.get("GEMINI_VOCAB_MAX", "50"))
COMPANY_REGISTRY = os.path.expanduser(os.environ.get("COMPANY_REGISTRY", "~/.hermes/vault-enrich/company_registry.json"))
_CO_SUFFIX = re.compile(r",?\s+(?:Inc\.?|Incorporated|Corporation|Corp\.?|Co\.?|Ltd\.?|Limited|plc|PLC|N\.V\.|S\.A\.|"
                        r"SE|AG|Holdings?|Group|Company)$")
_LATIN_TERM = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .&'+\-]{1,48}")
_URL = re.compile(r"https?://\S+|www\.\S+|\S+@\S+")
_LATIN_RUN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9.&'+\-]*(?:\s+[A-Za-z][A-Za-z0-9.&'+\-]*){0,2}")
_LATIN_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9][A-Za-z0-9&+\-]*")
_vocab_cache: dict = {}


def _short_name(name: str) -> str:
    for _ in range(3):
        name = _CO_SUFFIX.sub("", name).strip()
    return name


def _vocab_entries() -> list[tuple[list[str], str]]:
    """(찾을 표기들, 단어장에 넣을 원문 표기). 기업 등록부: 회사 이름·별칭·한글/혼합 칩 별칭 → 회사 원문 이름,
    제품·브랜드 → 그 이름. 공용 용어집: 용어·풀네임·한글 표기 → 라틴 용어. 파일 mtime으로 캐시, 못 읽으면 그 출처만 뺀다."""
    entries: list[tuple[list[str], str]] = []
    try:
        mt = os.path.getmtime(COMPANY_REGISTRY)
        if _vocab_cache.get("reg_mtime") != mt:
            reg = json.load(open(COMPANY_REGISTRY, encoding="utf-8"))
            rows = []
            for key, info in (reg.get("companies") or {}).items():
                info = info if isinstance(info, dict) else {}
                names = [key] + [str(a) for a in info.get("aliases") or []]
                latin = [_short_name(f.strip()) for f in names if _LATIN_TERM.fullmatch(f.strip())]
                # 칩 별칭은 소문자 정규형이라 라틴만인 것은 대소문자가 안 맞는다 — 한글이 섞인 것만 찾는 데 쓴다
                chips = [str(c) for c in info.get("chip_aliases") or [] if re.search(r"[가-힣]", str(c))]
                if latin:
                    short = _short_name(key)
                    rows.append((names + [short] + chips, short if _LATIN_TERM.fullmatch(short) else min(latin, key=len)))
                for p in [str(x) for x in (info.get("products") or []) + (info.get("brands") or [])]:
                    if _LATIN_TERM.fullmatch(p.strip()):
                        rows.append(([p.strip()], p.strip()))
            _vocab_cache.update(reg_mtime=mt, reg=rows)
        entries += _vocab_cache.get("reg") or []
    except Exception as e:  # noqa: BLE001 — 단어장은 덤이다. 전사를 막지 않는다
        log.warning("vocab: registry unreadable: %s", e)
    try:
        import sqlite3
        path = os.path.expanduser(os.environ.get("HERMES_TERM_GLOSSARY_DB", "~/.hermes/data/term_glossary.db"))
        mt = os.path.getmtime(path)
        if _vocab_cache.get("glo_mtime") != mt:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            rows = []
            try:
                for term, full, korean, forms_json in con.execute(
                        "SELECT term, full_name, korean, forms_json FROM terms"):
                    term = (term or "").strip()
                    if _LATIN_TERM.fullmatch(term):
                        forms = [term, full or "", korean or ""] + [str(f) for f in json.loads(forms_json or "[]")]
                        rows.append(([f for f in forms if f], term))
            finally:
                con.close()
            _vocab_cache.update(glo_mtime=mt, glo=rows)
        entries += _vocab_cache.get("glo") or []
    except Exception as e:  # noqa: BLE001
        if not isinstance(e, FileNotFoundError):
            log.warning("vocab: glossary unreadable: %s", e)
    return entries


def _mentioned(form: str, text: str, low: str) -> bool:
    """표기가 글에 낱말로 나오는가. 라틴은 적힌 대소문자 그대로(Target이 'target'에 걸리지 않게), 한글·혼합(스페이스X)은
    대소문자 무시하고 앞뒤가 낱말 경계여야 한다(조사는 허용 — '애플'이 '애플리케이션'에 걸리지 않게)."""
    form = form.strip()
    if len(form) < 2 or (len(form) < 3 and not form.isupper()):
        return False
    if _LATIN_TERM.fullmatch(form):
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(form)}(?![A-Za-z0-9])", text) is not None
    if not re.search(r"[가-힣]", form):
        return False
    return re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(form.lower())}"
                     rf"(?:[은는이가을를의와과도로에]|에서|으로)?(?![가-힣A-Za-z0-9])", low) is not None


def _title_names(line: str) -> list[str]:
    """제목·챕터 한 줄의 라틴 이름. 한글 위주 줄은 섞인 라틴 덩어리(1~3낱말) 전부 — 한글 글에 영문으로 적힌 건 대개
    이름이다. 영어 줄은 제목식 대문자와 구별이 안 되므로 SpaceX·xAI·IPO처럼 첫 글자 뒤에도 대문자가 있는 낱말만."""
    hangul = len(re.findall(r"[가-힣]", line))
    latin = len(re.findall(r"[A-Za-z]", line))
    if hangul and hangul >= latin * 0.5:
        return [m.group(0) for m in _LATIN_RUN.finditer(line)
                if len(m.group(0)) >= 2 and not (m.group(0).islower() and len(m.group(0)) <= 3)]
    return [t for t in (m.group(0) for m in _LATIN_TOKEN.finditer(line))
            if len(t) >= 2 and any(c.isupper() for c in t[1:])]


def vocabulary(title: str = "", chapters=(), tags=(), description: str = "", *, limit: int | None = None) -> list[str]:
    """이 영상의 맞춤 단어장 — 제목·챕터의 라틴 이름을 먼저, 그다음 제목·챕터·태그·설명에 나온 등록부 회사·제품과
    용어집 용어(원문 표기)를 넣는다. 중복은 대소문자 무시로 한 번, 최대 limit(VOCAB_MAX)개."""
    limit = VOCAB_MAX if limit is None else limit
    if limit <= 0:
        return []
    head = [_URL.sub(" ", str(x)) for x in [title or ""] + list(chapters or [])]
    text = "\n".join(head + [str(t) for t in tags or []] + [_URL.sub(" ", description or "")]).replace("#", " ")
    low = text.lower()
    out: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        term = term.strip(" .,'-")
        if term and term.lower() not in seen and len(out) < limit:
            seen.add(term.lower())
            out.append(term)

    for line in head:
        for name in _title_names(line):
            add(name)
    for forms, term in _vocab_entries():
        if len(out) >= limit:
            break
        if term.lower() not in seen and any(_mentioned(f, text, low) for f in forms):
            add(term)
    return out


def job_vocabulary(job_id: str) -> list[str]:
    """잡에 실린 영상 정보(meta 제목·태그, asr_context 설명·챕터)로 만든 단어장. 실패하면 빈 목록."""
    try:
        import yt_core
        job = yt_core.jobs.get(job_id) or {}
        meta = job.get("meta") or {}
        ctx = job.get("asr_context") or {}
        return vocabulary(meta.get("title") or "", ctx.get("chapters") or [], meta.get("tags") or [],
                          ctx.get("description") or "")
    except Exception as e:  # noqa: BLE001
        log.warning("vocab: build failed: %s", e)
        return []


# 세그먼트 나누기 — whisper 세그먼트와 비슷한 길이(문장 끝·긴 쉼·최대 길이에서 끊는다)
_SEG_MAX_SEC = 15.0
_SEG_GAP_SEC = 1.5
_SENT_END = re.compile(r"[.?!。？！…]['\"”’)]*$")


# ── 슬롯 ─────────────────────────────────────────────────────────────

def parse(value: str) -> tuple[str, str, str]:
    """'제공사/등급/모델' → (provider, target, key). 모양이 다르면 ('', '', value)."""
    parts = str(value or "").split("/", 2)
    return (parts[0], parts[1], parts[2]) if len(parts) == 3 else ("", "", str(value or ""))


def kind_of(value: str) -> str:
    """실행기 종류 — 'whisper' · 'gemini' · ''(실행기 없음)."""
    provider, _target, key = parse(value)
    if provider == "local" and key.startswith("whisper"):
        return "whisper"
    if provider == "gemini" and key.startswith("gemini-transcribe"):
        return "gemini"
    if provider == "local" and key.startswith("cohere-transcribe"):
        return "cohere"
    return ""


def label_of(value: str) -> str:
    try:
        for o in llm_gateway.llm_catalog.transcribe_options([value]):
            if o.get("value") == value:
                return re.sub(r" \((?:비활성|미등록|카탈로그 없음)[^)]*\)$", "", o.get("label") or value)
    except Exception:  # noqa: BLE001 — 표시용
        pass
    provider, target, key = parse(value)
    tier = {"free": "무료", "paid": "유료"}.get(target, "")
    return key + (f" · {tier}" if tier else "")


def normalize(value, existing=()) -> list[str]:
    """저장용 슬롯 목록 — 문자열만, 중복 제거, 최대 MAX_SLOTS. 비면 기본값."""
    out = []
    for v in value if isinstance(value, list) else []:
        v = str(v or "").strip()
        if v and v not in out:
            out.append(v)
    return out[:MAX_SLOTS] or list(DEFAULT_SLOTS)


def is_valid(value, existing=()) -> bool:
    """설정 저장 검증 — 1~MAX_SLOTS칸, 실행기가 있는 값, 카탈로그에서 켜져 있거나 이미 저장돼 있던 값."""
    if not isinstance(value, list) or not (MIN_SLOTS <= len(value) <= MAX_SLOTS):
        return False
    if len({str(v) for v in value}) != len(value):
        return False
    try:
        enabled = {o["value"] for o in llm_gateway.llm_catalog.transcribe_options() if o.get("enabled")}
    except Exception:  # noqa: BLE001 — 카탈로그 장애 때는 기존 값만 허용
        enabled = set()
    keep = set(existing or ())
    return all(isinstance(v, str) and kind_of(v) and (v in enabled or v in keep) for v in value)


def plan(slots: list[str], duration_sec: float) -> tuple[list[str], list[str]]:
    """이번 영상에 쓸 칸(순서대로)과 건너뛴 이유. 60분 이상이면 Gemini 무료 칸을 뺀다.

    실행기가 없는 값도 뺀다. 남는 칸이 하나도 없으면 whisper로 돈다(전사가 멈추면 안 된다)."""
    use, skipped = [], []
    for v in slots or []:
        provider, target, _key = parse(v)
        if not kind_of(v):
            skipped.append(f"{v}: 실행기 없음")
        elif provider == "gemini" and target == "free" and duration_sec >= FREE_MAX_SEC:
            skipped.append(f"{label_of(v)}: {int(duration_sec // 60)}분 영상 — 무료는 {FREE_MAX_SEC // 60}분 미만만")
        elif v not in use:
            use.append(v)
    return (use or [WHISPER_VALUE]), skipped


# ── Gemini Transcribe 실행기 ───────────────────────────────────────────

def _free_key() -> str:
    key = os.environ.get("GEMINI_FREE_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(FREE_ENV, encoding="utf-8") as fh:
            for line in fh:
                name, sep, value = line.strip().partition("=")
                if sep and name.strip().removeprefix("export ").strip() == "GEMINI_API_KEY":
                    return value.strip().strip("'\"")
    except OSError:
        pass
    return ""


def api_key(target: str) -> str:
    if target == "free":
        return _free_key()
    gem = llm_gateway.gemini_api
    return gem.api_key() if gem is not None else ""


def _request(url: str, *, key: str, body: bytes | None = None, method: str = "GET",
             headers: dict | None = None, timeout: int = 120):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"x-goog-api-key": key, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def _upload(path: str, mime: str, key: str) -> dict:
    """Files API 재개형 업로드 → ACTIVE까지 대기. 반환: file 객체(uri·name)."""
    size = os.path.getsize(path)
    with _request(UPLOAD_URL, key=key, method="POST",
                  body=json.dumps({"file": {"display_name": os.path.basename(path)}}).encode(),
                  headers={"Content-Type": "application/json", "X-Goog-Upload-Protocol": "resumable",
                           "X-Goog-Upload-Command": "start", "X-Goog-Upload-Header-Content-Length": str(size),
                           "X-Goog-Upload-Header-Content-Type": mime}) as r:
        url = r.headers["X-Goog-Upload-URL"]
    with open(path, "rb") as fh:
        data = fh.read()
    put = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Length": str(size), "X-Goog-Upload-Offset": "0",
                                          "X-Goog-Upload-Command": "upload, finalize"})
    with urllib.request.urlopen(put, timeout=900) as r:
        f = json.load(r)["file"]
    for _ in range(120):
        if f.get("state") in (None, "ACTIVE"):
            return f
        if f.get("state") == "FAILED":
            raise RuntimeError("업로드 파일 처리 실패")
        time.sleep(5)
        with _request(FILES_URL + f["name"], key=key, timeout=60) as r:
            f = json.load(r)
    raise RuntimeError("업로드 파일 처리 대기 초과")


def _delete(name: str, key: str) -> None:
    try:
        _request(FILES_URL + name, key=key, method="DELETE", timeout=60).close()
    except Exception:  # noqa: BLE001 — 지우지 못해도 48시간 뒤 자동 삭제된다
        pass


def _interaction(audio_part: dict, key: str, model: str, vocab: list[str] | None = None) -> dict:
    # verbatim + 단어 시각: 시각 마커·캡처가 시각을 쓴다. 언어는 자동 감지(섞인 영상도 구간별로 받아 적는다).
    cfg = {"mode": {"type": "verbatim", "timestamp_granularities": ["word"]}}
    if vocab:
        cfg["custom_vocabulary"] = list(vocab)
    body = {"model": model, "input": [audio_part], "generation_config": {"transcription_config": cfg}}
    with _request(INTERACTIONS_URL, key=key, method="POST", body=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json"}, timeout=REQUEST_TIMEOUT) as r:
        return json.load(r)


def _offset(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.rstrip("s"))
        except ValueError:
            return None
    return None


def _content(resp: dict) -> tuple[str, list]:
    """응답 → (본문, 단어 주석). 본문은 steps[].content[].text, 단어는 그 annotations(word_info)."""
    texts, words = [], []
    for step in resp.get("steps") or []:
        for c in (step.get("content") if isinstance(step, dict) else None) or []:
            if isinstance(c, dict) and isinstance(c.get("text"), str):
                if not texts:
                    words = [a for a in c.get("annotations") or [] if isinstance(a, dict) and a.get("type") == "word_info"]
                texts.append(c["text"])
    if not texts and isinstance(resp.get("output_text"), str):
        texts.append(resp["output_text"])
    return "\n".join(texts), words


def to_segments(text: str, words: list) -> list[dict]:
    """본문 + 단어 시각 → whisper JSON의 transcription 항목들(text·offsets ms).

    단어 주석의 start_index/end_index는 본문의 **UTF-8 바이트** 위치라(한글 1자 = 3바이트, 실측) 바이트로 자른다.
    문장 끝·1.5초 넘는 쉼·15초에서 끊는다. 시각이 없는 단어는 앞 세그먼트에 붙인다."""
    raw = text.encode("utf-8")
    segs, cur = [], None

    def close():
        if cur and cur["b0"] < cur["b1"]:
            seg_text = raw[cur["b0"]:cur["b1"]].decode("utf-8", errors="ignore").strip()
            if seg_text:
                segs.append({"text": " " + seg_text,
                             "offsets": {"from": int(round(cur["t0"] * 1000)), "to": int(round(cur["t1"] * 1000))}})

    for w in words:
        b0, b1 = w.get("start_index"), w.get("end_index")
        t0, t1 = _offset(w.get("start_offset")), _offset(w.get("end_offset"))
        if not isinstance(b0, int) or not isinstance(b1, int) or t0 is None:
            continue
        t1 = t1 if t1 is not None else t0
        if cur is None:
            cur = {"b0": b0, "b1": b1, "t0": t0, "t1": t1}
        elif t0 - cur["t1"] > _SEG_GAP_SEC or t1 - cur["t0"] > _SEG_MAX_SEC:
            close()
            cur = {"b0": b0, "b1": b1, "t0": t0, "t1": t1}
        else:
            cur["b1"], cur["t1"] = b1, max(cur["t1"], t1)
        if _SENT_END.search(str(w.get("text") or "")):
            close()
            cur = None
    close()
    if not segs and text.strip():                       # 단어 시각이 없으면 본문 통째로(시각 0)
        segs = [{"text": " " + text.strip(), "offsets": {"from": 0, "to": 0}}]
    return segs


def _usage(resp: dict) -> dict:
    u = resp.get("usage") or {}
    return {"input_tokens": u.get("total_input_tokens"), "output_tokens": u.get("total_output_tokens"),
            "model": resp.get("model")}


FREE_RETRIES = int(os.environ.get("GEMINI_FREE_RETRIES", "2"))
FREE_RETRY_WAIT_SEC = float(os.environ.get("GEMINI_FREE_RETRY_WAIT_SEC", "30"))


def run_gemini(job_id: str, audio_path: str, value: str, *, title: str | None = None) -> tuple[int, str]:
    """Gemini 칸 하나. 무료 칸은 실패하면 30초 간격으로 2회 더 시도한 뒤 다음 칸으로 넘긴다(2026-12-11 사용자 지시 —
    yt 2487: 무료가 503 '수요 몰림'으로 5초 만에 실패해 바로 유료로 넘어갔다). 키가 없으면 다시 하지 않는다."""
    import yt_core
    rc, reason = _gemini_once(job_id, audio_path, value, title=title)
    if rc == 0 or parse(value)[1] != "free" or reason.startswith("Gemini 무료 키 없음"):
        return rc, reason
    stop = yt_core.jobs[job_id]["stop_event"]
    for n in range(1, FREE_RETRIES + 1):
        yt_core.jobs[job_id]["queue"].put(
            f"{label_of(value)} 무료 실패: {reason[:120]} — {FREE_RETRY_WAIT_SEC:.0f}초 뒤 재시도 {n}/{FREE_RETRIES}")
        log.warning("gemini free failed (%s) — retry %d/%d in %.0fs: %s", reason[:120], n, FREE_RETRIES,
                    FREE_RETRY_WAIT_SEC, os.path.basename(audio_path))
        if stop.wait(FREE_RETRY_WAIT_SEC):
            return 1, "중지됨"
        rc, reason = _gemini_once(job_id, audio_path, value, title=title)
        if rc == 0:
            return rc, reason
    return rc, reason


def _gemini_once(job_id: str, audio_path: str, value: str, *, title: str | None = None) -> tuple[int, str]:
    """Gemini Transcribe 1회 → `<audio>.json`(whisper 모양). (0, '') 성공 / (1, 사유) 실패.

    이력은 llm_log에 1행(service yt, purpose transcribe). 무료 키는 cost 0으로 남긴다."""
    import yt_core
    q = yt_core.jobs[job_id]["queue"]
    _provider, target, model = parse(value)
    key = api_key(target)
    if not key:
        where = FREE_ENV if target == "free" else "~/.hermes/gemini.env"
        return 1, f"Gemini {'무료' if target == 'free' else '유료'} 키 없음({where})"
    mime = _AUDIO_MIME.get(os.path.splitext(audio_path)[1].lower(), "audio/mp3")
    vocab = job_vocabulary(job_id)
    meta = {"tier": target, "audio_sec": round(yt_core.get_file_duration(audio_path) or 0, 1), "vocab": len(vocab)}
    if target == "free":
        meta["cost_usd"] = 0.0
    with llm_gateway.llm_track("gemini", model, purpose="transcribe", title=title, backend="http",
                               meta=meta) as call:
        uploaded = None
        try:
            if os.path.getsize(audio_path) > INLINE_MAX:
                q.put("Gemini 전사: 오디오 업로드 중…")
                uploaded = _upload(audio_path, mime, key)
                part = {"type": "audio", "uri": uploaded["uri"], "mime_type": mime}
            else:
                with open(audio_path, "rb") as fh:
                    part = {"type": "audio", "data": base64.b64encode(fh.read()).decode(), "mime_type": mime}
            q.put(f"{label_of(value)} 전사 요청 중…")
            t0 = time.time()
            resp = _interaction(part, key, model, vocab)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:300]
            reason = f"HTTP {e.code}" + (" (한도 초과)" if e.code == 429 else "") + f": {detail}"
            llm_gateway.llm_fill(call, fail=reason)
            return 1, reason
        except Exception as e:  # noqa: BLE001
            reason = f"{type(e).__name__}: {e}"
            llm_gateway.llm_fill(call, fail=reason, status="timeout" if "timed out" in str(e) else "error")
            return 1, reason
        finally:
            if uploaded:
                _delete(uploaded.get("name") or "", key)
        llm_gateway.llm_fill(call, usage=_usage(resp))
        text, words = _content(resp)
        if resp.get("status") not in (None, "completed") or not text.strip():
            reason = f"빈 응답(status={resp.get('status')})"
            llm_gateway.llm_fill(call, fail=reason)
            return 1, reason
        segs = to_segments(text, words)
        with open(audio_path + ".json", "w", encoding="utf-8") as fh:
            json.dump({"transcription": segs, "transcriber": value}, fh, ensure_ascii=False)
        langs = {}
        for w in words:
            langs[w.get("language_code") or "?"] = langs.get(w.get("language_code") or "?", 0) + 1
        top = ", ".join(f"{k} {v}" for k, v in sorted(langs.items(), key=lambda kv: -kv[1])[:3])
        q.put(f"{label_of(value)} 완료: {time.time() - t0:.0f}초, 단어 {len(words)}개({top})")
        log.info("gemini transcribe ok: %s %s %.0fs words=%d langs=%s vocab=%d", value,
                 os.path.basename(audio_path), time.time() - t0, len(words), top, len(vocab))
        return 0, ""


# ── Cohere Transcribe 실행기(맥미니 mlx-audio, 2026-12-13 사용자 지시) ─────────────────────────
# whisper-cli처럼 작업마다 `cohere_transcribe.py`를 mlx-audio venv 파이썬으로 실행하고 끝나면 종료한다(상주 서버 없음).
# 언어를 꼭 지정해야 한다(안 주면 영어로 받아 적는다) — whisper 경로와 같은 표본 감지 결과를 넘기고, Cohere가
# 모르는 언어면 auto. 섞인 영상에서는 지정 언어가 아닌 쪽 문장을 통째로 빠뜨리는 일이 있다(VERDICTS §7 12-13).
COHERE_PYTHON = os.path.expanduser(os.environ.get("COHERE_PYTHON", "~/.hermes/venvs/mlx-audio/bin/python"))
COHERE_MODEL = os.path.expanduser(os.environ.get("COHERE_MODEL", "~/models/mlx-community/cohere-transcribe-2.0-bf16"))
COHERE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cohere_transcribe.py")
COHERE_TIMEOUT = int(os.environ.get("COHERE_TIMEOUT", "3600"))
COHERE_LANGS = {"ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh"}


def cohere_language(*candidates: str) -> str:
    """앞에서부터 Cohere가 아는 첫 언어. 없으면 'auto'."""
    for v in candidates:
        if v in COHERE_LANGS:
            return v
    return "auto"


def cohere_segments(raw: dict) -> list[dict]:
    """Cohere 출력(약 30초 구간 + 단어 시각) → whisper JSON의 transcription 항목들.

    단어를 공백으로 이어 문장 끝·1.5초 넘는 쉼·15초에서 끊는다(Gemini 변환과 같은 기준). 단어 시각이 없는 구간은
    구간 글을 통째로 그 구간 시각에 둔다. 빈 구간(음악 등)은 버린다."""
    segs = []
    for block in raw.get("segments") or []:
        words = [w for w in block.get("words") or []
                 if isinstance(w, dict) and str(w.get("word") or "").strip() and isinstance(w.get("start"), (int, float))]
        if not words:
            text = str(block.get("text") or "").strip()
            if text:
                t0 = float(block.get("start") or 0)
                segs.append({"text": " " + text, "offsets": {"from": int(round(t0 * 1000)),
                                                              "to": int(round(float(block.get("end") or t0) * 1000))}})
            continue
        cur = None
        for w in words:
            t0 = float(w["start"])
            t1 = float(w["end"]) if isinstance(w.get("end"), (int, float)) else t0
            word = str(w["word"]).strip()
            if cur and (t0 - cur["t1"] > _SEG_GAP_SEC or t1 - cur["t0"] > _SEG_MAX_SEC):
                segs.append(cur)
                cur = None
            if cur is None:
                cur = {"words": [word], "t0": t0, "t1": t1}
            else:
                cur["words"].append(word)
                cur["t1"] = max(cur["t1"], t1)
            if _SENT_END.search(word):
                segs.append(cur)
                cur = None
        if cur:
            segs.append(cur)
    out = []
    for c in segs:
        if "words" in c:
            out.append({"text": " " + " ".join(c["words"]),
                        "offsets": {"from": int(round(c["t0"] * 1000)), "to": int(round(c["t1"] * 1000))}})
        else:
            out.append(c)
    return out


def run_cohere(job_id: str, audio_path: str, value: str, language: str) -> tuple[int, str]:
    """Cohere 칸 하나 → `<audio>.json`(whisper 모양). (0, '') 성공 / (1, 사유) 실패.

    whisper와 같은 전사 세마포어를 잡는다(같은 GPU). 중지 버튼이면 프로세스를 죽인다.
    이력은 llm_log에 1행(provider local, purpose transcribe, cost 0 — 2026-12-13 사용자 지시). 세마포어를 잡은 뒤부터 잰다."""
    import yt_core
    q = yt_core.jobs[job_id]["queue"]
    stop = yt_core.jobs[job_id]["stop_event"]
    for path, what in ((COHERE_PYTHON, "mlx-audio 파이썬"), (COHERE_MODEL, "모델 폴더"), (COHERE_SCRIPT, "실행 스크립트")):
        if not os.path.exists(path):
            return 1, f"Cohere {what} 없음({path})"
    lang = cohere_language(language)
    raw_path, log_path = audio_path + ".cohere.json", audio_path + ".cohere.log"
    if not yt_core._transcribe_sem.acquire(blocking=False):
        q.put("다른 전사가 진행 중입니다 — 대기열에서 대기...")
        yt_core._transcribe_sem.acquire()
    try:
        if stop.is_set():
            return 1, "중지됨"
        title = (yt_core.jobs[job_id].get("meta") or {}).get("title")
        call = llm_gateway.llm_begin("local", parse(value)[2], purpose="transcribe", title=title, backend="mlx-audio",
                                     meta={"audio_sec": round(yt_core.get_file_duration(audio_path) or 0, 1),
                                           "language": lang, "cost_usd": 0.0})
        try:
            rc, reason, info = _cohere_proc(job_id, audio_path, value, lang, raw_path, log_path)
        except Exception as e:  # noqa: BLE001 — 깨진 출력 등도 이력에 남기고 다음 칸으로
            rc, reason, info = 1, f"{type(e).__name__}: {e}", {}
        llm_gateway.llm_finish(call, meta=info, fail=reason if rc else None,
                               status="timeout" if reason.startswith("시간 초과") else "error")
        return rc, reason
    finally:
        yt_core.jobs[job_id]["proc"] = None
        yt_core._transcribe_sem.release()
        for p in (raw_path, log_path):
            try:
                os.remove(p)
            except OSError:
                pass


def _cohere_proc(job_id: str, audio_path: str, value: str, lang: str, raw_path: str,
                 log_path: str) -> tuple[int, str, dict]:
    """실행·변환 본체 → (rc, 사유, 이력 meta 추가분)."""
    import yt_core
    q = yt_core.jobs[job_id]["queue"]
    stop = yt_core.jobs[job_id]["stop_event"]
    q.put(f"{label_of(value)} 전사 시작(언어 {lang})…")
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8") as logf:
        proc = subprocess.Popen([COHERE_PYTHON, "-I", COHERE_SCRIPT, audio_path, raw_path, lang, COHERE_MODEL],
                                stdout=logf, stderr=subprocess.STDOUT)
        yt_core.jobs[job_id]["proc"] = proc
        while proc.poll() is None:
            if stop.wait(1):
                proc.kill()
                proc.wait()
                return 1, "중지됨", {}
            if time.time() - t0 > COHERE_TIMEOUT:
                proc.kill()
                proc.wait()
                return 1, f"시간 초과({COHERE_TIMEOUT}초)", {}
    yt_core.jobs[job_id]["proc"] = None
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            tail = [l.strip() for l in fh.read().splitlines() if l.strip()]
    except OSError:
        tail = []
    if proc.returncode != 0 or not os.path.exists(raw_path):
        return 1, f"종료 코드 {proc.returncode}: {(tail[-1] if tail else '')[:300]}", {}
    with open(raw_path, encoding="utf-8") as fh:
        raw = json.load(fh)
    info = {"load_sec": raw.get("load_sec"), "chars": len(raw.get("text") or "")}
    segs = cohere_segments(raw)
    if not segs:
        return 1, "빈 결과", info
    with open(audio_path + ".json", "w", encoding="utf-8") as fh:
        json.dump({"transcription": segs, "transcriber": value, "language": lang}, fh, ensure_ascii=False)
    q.put(f"{label_of(value)} 완료: {time.time() - t0:.0f}초(모델 적재 {raw.get('load_sec')}초), "
          f"{len(raw.get('text') or '')}자")
    log.info("cohere transcribe ok: %s %s lang=%s %.0fs chars=%d", value, os.path.basename(audio_path), lang,
             time.time() - t0, len(raw.get("text") or ""))
    return 0, "", info
