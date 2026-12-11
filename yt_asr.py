"""전사 슬롯 — 전사 모델 순번과 Gemini Transcribe 실행기 (2026-12-11 사용자 지시).

"모델 카탈로그에 전사모델 섹션을 따로 만들고, 기존 whisper, gemini 무료, gemini 유료를 넣어줘. 그 슬롯은
yt 설정창에 붙여줘. 내가 골라 쓸게. 60분 이상 영상은 자동으로 gemini 무료를 사용하지 않고 다음 슬롯을 사용."

- 슬롯 값은 카탈로그 전사 목록의 값 '제공사/등급/모델'(`llm_catalog.transcribe_value`)이다.
  예: local/macmini/whisper-large-v3, gemini/free/gemini-transcribe-1, gemini/paid/gemini-transcribe-1.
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
import time
import urllib.error
import urllib.request

import llm_gateway

log = logging.getLogger("yt-script")

WHISPER_VALUE = "local/macmini/whisper-large-v3"
DEFAULT_SLOTS = [WHISPER_VALUE]          # 설정 전 동작 = 지금까지와 같은 whisper 단독
MIN_SLOTS, MAX_SLOTS = 1, 3
FREE_MAX_SEC = int(os.environ.get("GEMINI_FREE_MAX_SEC", "3600"))   # 이 길이 이상은 무료 칸을 건너뛴다

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
UPLOAD_URL = "https://generativelanguage.googleapis.com/upload/v1beta/files"
FILES_URL = "https://generativelanguage.googleapis.com/v1beta/"
INLINE_MAX = 14 * 1024 * 1024            # base64는 4/3배 — 요청 20MB 한도 안쪽만 인라인, 나머지는 Files API
REQUEST_TIMEOUT = int(os.environ.get("GEMINI_ASR_TIMEOUT", "1800"))
FREE_ENV = os.path.expanduser(os.environ.get("GEMINI_FREE_ENV", "~/.hermes/.env"))   # 2026-12-11 사용자 결정: hermes 키
_AUDIO_MIME = {".mp3": "audio/mp3", ".m4a": "audio/m4a", ".wav": "audio/wav", ".flac": "audio/flac",
               ".ogg": "audio/ogg", ".opus": "audio/opus", ".webm": "audio/webm", ".aac": "audio/aac"}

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
    """설정 저장 검증 — 1~3칸, 실행기가 있는 값, 카탈로그에서 켜져 있거나 이미 저장돼 있던 값."""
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


def _interaction(audio_part: dict, key: str, model: str) -> dict:
    body = {"model": model, "input": [audio_part],
            # verbatim + 단어 시각: 시각 마커·캡처가 시각을 쓴다. 언어는 자동 감지(섞인 영상도 구간별로 받아 적는다).
            "generation_config": {"transcription_config": {
                "mode": {"type": "verbatim", "timestamp_granularities": ["word"]}}}}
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
    meta = {"tier": target, "audio_sec": round(yt_core.get_file_duration(audio_path) or 0, 1)}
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
            resp = _interaction(part, key, model)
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
        log.info("gemini transcribe ok: %s %s %.0fs words=%d langs=%s", value,
                 os.path.basename(audio_path), time.time() - t0, len(words), top)
        return 0, ""
