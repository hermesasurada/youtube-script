"""처리 큐 도우미 — 영상 ID·시작 시각 추출, oEmbed, 모니터 드레인 기동·ETA.

2026-11-16 리팩토링 2단계에서 app.py에서 옮겨 왔다(동작 변경 없음).
"""
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
import db
import logging

log = logging.getLogger("yt-script")

# ── 채널 자동 모니터링(로컬 전용 — 원격은 before_request에서 차단) ──────
# ── 처리 큐 (단일 파이프라인 관리) ────────────────────────────────────
# 수동 전사 요청도 자동 모니터와 같은 watch_queue에 줄을 선다(유휴면 즉시, 이후 10분에 1건).

_YT_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?[^#]*v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{11})")


def _extract_yt_id(url: str) -> str | None:
    m = _YT_ID_RE.search(url or "")
    return m.group(1) if m else None


_T_PARAM_RE = re.compile(r"[?&#](?:t|start)=([0-9hms]+)", re.I)
_T_HMS_RE   = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$", re.I)


def _extract_start_sec(url: str) -> int:
    """공유 링크의 시작 시각(`?t=266`, `?t=4m26s`, `&start=90`) → 초. 없으면 0."""
    m = _T_PARAM_RE.search(url or "")
    if not m:
        return 0
    raw = m.group(1)
    if raw.isdigit():
        return int(raw)
    hms = _T_HMS_RE.match(raw)
    if not hms or not any(hms.groups()):
        return 0
    h, mi, se = (int(g or 0) for g in hms.groups())
    return h * 3600 + mi * 60 + se


def _oembed_meta(url: str) -> dict:
    """oEmbed로 제목·채널명을 가볍게 조회(미디어 서버를 건드리지 않아 차단 위험 없음).

    퍼가기를 막은 공개 영상은 oEmbed가 401을 준다(2026-12-03 No Priors ml0IsJkoBsw — 큐 추가 폼이
    '영상 정보를 가져올 수 없습니다'로 막혔다). 그때는 시청 페이지의 제목·채널 메타를 읽는다."""
    try:
        with urllib.request.urlopen(
                "https://www.youtube.com/oembed?format=json&url="
                + urllib.parse.quote(url, safe=""), timeout=8) as r:
            d = json.loads(r.read())
            meta = {"title": (d.get("title") or "").strip(),
                    "channel": (d.get("author_name") or "").strip()}
            if meta["title"]:
                return meta
    except Exception:
        pass
    return _watch_page_meta(_extract_yt_id(url))


_WATCH_TITLE_RE = re.compile(r'<meta name="title" content="([^"]*)"')
_WATCH_OWNER_RE = re.compile(r'"ownerChannelName":("(?:[^"\\]|\\.)*")')


def _watch_page_meta(yt_id: str | None) -> dict:
    """시청 페이지 HTML의 <meta name="title">·ownerChannelName. 비공개·삭제 영상은 제목 메타가 비어 {}."""
    if not yt_id:
        return {}
    try:
        req = urllib.request.Request(
            f"https://www.youtube.com/watch?v={yt_id}",
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/125.0 Safari/537.36",
                     "Accept-Language": "en"})
        with urllib.request.urlopen(req, timeout=10) as r:
            page = r.read().decode("utf-8", "replace")
    except Exception:
        return {}
    m = _WATCH_TITLE_RE.search(page)
    title = html.unescape(m.group(1)).strip() if m else ""
    if not title:
        return {}
    o = _WATCH_OWNER_RE.search(page)
    try:
        channel = json.loads(o.group(1)).strip() if o else ""
    except ValueError:
        channel = ""
    return {"title": title, "channel": channel}


# ── 추가 큐(2027-01-02) — 외부에서 API로 올리는 영상 후보 ──────────────
INBOX_MAX = 50        # 한 번에 받는 건수
_INBOX_TEXT = {"title": 300, "channel": 100, "source": 40, "note": 500}   # 글자 수 상한


def _inbox_entry(raw) -> dict:
    """요청 한 건 → 저장할 값. 잘못된 입력이면 ValueError."""
    if isinstance(raw, str):
        raw = {"url": raw}
    if not isinstance(raw, dict):
        raise ValueError("항목은 객체나 URL 문자열이어야 합니다.")
    url = str(raw.get("url") or "").strip()
    yt_id = _extract_yt_id(url)
    if not yt_id:
        raise ValueError("유튜브 URL이 아닙니다.")
    start = _extract_start_sec(url)
    v = {k: " ".join(str(raw.get(k) or "").split())[:n] for k, n in _INBOX_TEXT.items()}
    return {**v, "yt_id": yt_id, "url": f"https://www.youtube.com/watch?v={yt_id}" + (f"&t={start}" if start else "")}


def inbox_submit(entries: list) -> list[dict]:
    """추가 큐에 올리고 입력 순서대로 결과를 준다: {url, yt_id, title, status: added|duplicate|error, …}.

    제목·채널을 주지 않은 새 영상만 유튜브에 묻는다(이미 있는 영상은 묻지 않는다)."""
    results, todo = [], []
    for raw in entries:
        given = raw.get("url") if isinstance(raw, dict) else raw
        res = {"url": given if isinstance(given, str) else ""}
        results.append(res)
        try:
            v = _inbox_entry(raw)
        except ValueError as e:
            res.update(status="error", error=str(e))
            continue
        res["yt_id"] = v["yt_id"]
        dup = db.inbox_duplicate(v["yt_id"])
        if dup:
            res.update(status="duplicate", duplicate=dup)
        else:
            todo.append((res, v))
    need = [v for _, v in todo if not (v["title"] and v["channel"])]
    if need:
        with ThreadPoolExecutor(4) as ex:
            for v, meta in zip(need, ex.map(lambda v: _oembed_meta(v["url"]), need)):
                v["title"] = v["title"] or meta.get("title") or ""
                v["channel"] = v["channel"] or meta.get("channel") or ""
    for res, v in todo:
        if not v["title"]:
            res.update(status="error", error="영상 정보를 가져올 수 없습니다(비공개·삭제 여부 확인).")
        elif db.inbox_add(v):
            res.update(status="added", title=v["title"])
        else:                       # 한 요청에 같은 영상이 두 번
            res.update(status="duplicate", duplicate="inbox")
    return results


_QUEUE_CYCLE_SEC = int(os.environ.get("QUEUE_CYCLE_SEC", "600"))  # launchd StartInterval과 같게
_MONITOR_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "channel_monitor.py")
_MONITOR_LOG_DIR = os.path.expanduser("~/Library/Logs/hermes")


def _queue_idle_enough(now: float | None = None) -> bool:
    """최근 주기 동안 실제 처리가 없었고, 지금 돌아가는 작업도 없으면 유휴."""
    if db.queue_has_processing():
        return False
    last = db.last_queue_activity_epoch()
    if last is None:
        return True
    return (now if now is not None else time.time()) - last >= _QUEUE_CYCLE_SEC


def _next_drain_epoch(now: float) -> float:
    """다음 본편/캡처 슬롯이 열릴 epoch초."""
    last = db.last_queue_activity_epoch()
    if db.queue_has_processing():
        return max(now, (last or now) + _QUEUE_CYCLE_SEC)
    if _queue_idle_enough(now):
        return now
    return (last or now) + _QUEUE_CYCLE_SEC


def _spawn_drain() -> bool:
    """launchd를 기다리지 않고 drain 한 사이클을 띄운다. 락이 잡혀 있으면 자식이 바로 종료."""
    try:
        os.makedirs(_MONITOR_LOG_DIR, exist_ok=True)
        out_path = os.path.join(_MONITOR_LOG_DIR, "youtube-monitor.out.log")
        err_path = os.path.join(_MONITOR_LOG_DIR, "youtube-monitor.err.log")
        with open(out_path, "a", encoding="utf-8") as out, open(err_path, "a", encoding="utf-8") as err:
            # -u: 자식의 stdout을 버퍼링하지 않는다. 파일로 리다이렉트된 stdout은 블록
            # 버퍼링이라, 자식이 갑자기 죽으면 '[drain] 처리 시작' 같은 줄이 통째로
            # 사라져 큐가 왜 processing으로 남았는지 추적할 수 없었다(2026-09-03
            # GOOGLE IS BACK: 전사는 끝났는데 요약 호출 없이 고아가 됨, 로그 0줄).
            subprocess.Popen(
                [sys.executable, "-u", _MONITOR_PY, "--drain-only"],
                cwd=os.path.dirname(_MONITOR_PY),
                stdout=out,
                stderr=err,
                start_new_session=True,
                env=os.environ.copy(),
            )
        log.info("idle queue — drain started immediately")
        return True
    except Exception as e:
        log.warning("idle drain spawn failed: %s", e)
        return False


def _kick_drain_if_idle() -> bool:
    if not _queue_idle_enough():
        return False
    waiting = db.queue_overview().get("waiting") or []
    if not any(v.get("status") in ("pending", "kf_retry") for v in waiting):
        return False
    return _spawn_drain()


def _epoch(ts: str | None) -> float:
    try:
        return time.mktime(time.strptime(ts or "", "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return float("inf")


def _summary_hold() -> dict | None:
    """요약 모델이 모두 한도·인증으로 막혀 큐가 쉬는 중이면 {until(epoch초), why}."""
    import cm_health
    until = cm_health.held_until(db.get_monitor_summary_slots()["slots"])
    return {"until": until.timestamp(), "why": cm_health.hold_why()} if until else None


# 큐에 남는 사유 문구 → 화면에 보일 까닭 한 줄. 위에서부터 처음 맞는 것.
_WHY_BY_KIND = {
    "llm_unavailable": "요약 모델 응답 실패",
    "live_upcoming": "라이브·프리미어 시작 대기",
    "metadata_transient": "영상 정보 조회 실패",
    "worker_interrupted": "처리 중 중단됨",
}
_WHY_PATTERNS = [(re.compile(p, re.I), text) for p, text in (
    (r"한도·인증", "모델 사용량 한도"),
    (r"^VOD 처리 대기", "라이브 직후 영상 준비 대기"),
    (r"vision_failed", "캡처 판정 실패"),
    (r"download_failed", "캡처용 영상 받기 실패"),
    (r"no_frames", "캡처할 화면 추출 실패"),
    (r"^캡처 (?:실패|재시도)", "캡처 실패"),
    (r"HTTP Error 403|\b403\b", "유튜브가 영상 받기를 거부함(403)"),
    (r"sign in to confirm|not a bot", "유튜브가 로그인 확인을 요구함"),
    (r"\b429\b|too many requests", "유튜브 요청 제한(429)"),
    (r"시간초과|timed? ?out", "시간 초과"),
    (r"서버 재시작", "처리 중 서버 재시작"),
)]


def _why(v: dict) -> str:
    """재시도 예약·실패 행의 까닭 한 줄. 모르는 문구는 머리말만 다듬어 그대로 보인다."""
    reason = (v.get("reason") or v.get("last_fail_reason") or "").strip()
    if v.get("status") == "deferred" and v.get("error_kind") in _WHY_BY_KIND:
        return _WHY_BY_KIND[v["error_kind"]]
    for pattern, text in _WHY_PATTERNS:
        if pattern.search(reason):
            return text
    reason = re.sub(r"^meta_error:\s*(?:ERROR:\s*)?(?:\[[^\]]*\]\s*[\w-]*:?\s*)?", "영상 정보 조회 실패: ", reason)
    reason = re.sub(r"^전사 error:?\s*", "전사 실패: ", reason).rstrip(": ")
    return " ".join(reason.split())[:90]


def _assign_slots(rows: list[dict], base: float) -> None:
    """주기마다 '그 시점까지 줄에 선 항목' 중 순번이 가장 앞선 한 건을 처리한다고 보고 eta를 붙인다.

    재시도 시각(next_retry_at)이 남은 항목은 그때부터 줄에 선다 — 단순 순번 곱으로는 순서가 어긋난다
    (재시도 간격과 처리 주기가 같은 박자라 자주 겹친다). ready가 없는 주기는 배정 없이 지나가므로,
    항목 수가 아니라 '남은 항목이 있는 동안' 주기를 소비한다.
    """
    remain, t = list(rows), base
    for _ in range(len(rows) * 4 + 8):
        if not remain:
            break
        ready = [v for v in remain
                 if v["status"] == "pending"
                 or (v["status"] == "kf_retry" and not v.get("next_retry_at"))
                 or _epoch(v.get("next_retry_at")) <= t]
        if ready:
            pick = min(ready, key=lambda v: (v.get("position") or v["id"], v["id"]))
            pick["eta"] = t
            remain.remove(pick)
        t += _QUEUE_CYCLE_SEC


def _attach_queue_eta(overview: dict) -> dict:
    """대기 항목에 예정 시작 시각(eta, epoch초)과 까닭(why)을 붙인다.

    실제 처리가 주기 이상 없었으면 첫 슬롯은 지금이다(수동 추가 즉시 시작). 본편과 캡처(kf_retry)는
    슬롯이 따로라 각자 센다. 요약 모델이 한도·인증으로 막혀 있으면 둘 다 풀리는 시각부터다(`hold`).
    """
    base = _next_drain_epoch(time.time())
    hold = _summary_hold()
    if hold:
        base = max(base, hold["until"])
    overview["hold"] = hold
    waiting = overview.get("waiting", [])
    _assign_slots([v for v in waiting if v.get("status") in ("pending", "deferred")], base)
    _assign_slots([v for v in waiting if v.get("status") == "kf_retry"], base)
    for v in waiting:
        if v.get("status") in ("deferred", "kf_retry"):
            v["why"] = _why(v)
        if hold and v.get("status") != "processing" and v.get("eta") is not None:
            v["why"] = hold["why"]
    for v in overview.get("recent", []):
        if v.get("status") == "failed":
            v["why"] = _why(v)
    return overview
