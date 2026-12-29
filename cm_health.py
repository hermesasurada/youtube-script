"""요약 모델 상태 — 처리를 시작해도 되는지(`summarizer_gate`), 한도·인증으로 막혔으면 언제까지 쉴지(`hold`).

상태를 알아보려고 모델을 부르지 않는다. 2026-12-29까지는 영상마다 Haiku에게 "ok"를 답하게 했는데, 이력에 남지 않는
호출이 하루 약 9번이었고 Haiku가 답한다고 요약 모델이 된다는 보장도 없었다. 지금은 실제 요약의 실패 문구로 판단한다.
"""
from __future__ import annotations

import cm_base  # noqa: F401 — 알림용 환경 파일을 먼저 읽는다(아래 환경변수 기본값이 그 뒤에 잡히도록)
from datetime import datetime, timedelta
import json
import os
import re
import llm_gateway


class ClaudeUnavailable(Exception):
    """지정한 요약 모델이 모두 실패 — 영상 탓이 아니라 나중에 다시 하면 되는 실패."""


# 사용량 한도·인증 — 풀릴 때까지 어떤 영상도 요약할 수 없다. 영상 하나에만 해당할 수 있는 'API Error: 400' 같은 것은
# 넣지 않는다(그 영상 때문에 큐 전체가 멈춘다).
_BLOCKED = re.compile(
    r"hit your [^.]{0,30}limit|usage limit|session limit|credit balance|quota"
    r"|authenticat|unauthor|oauth|invalid api key|/login|\b401\b"
    r"|사용 한도|세션 한도|한도 초과|인증",
    re.I,
)
# 위에 더해, 기다리면 나아질 서버 장애. 403/500/503은 yt-dlp·ffmpeg의 HTTP 오류(봇차단 등)와 겹쳐 오판하므로 뺀다.
_SYSTEMIC = re.compile(
    r"rate.?limit|too many requests|\b429\b|\b529\b|exceeded|overloaded|api error", re.I)

HOLD_DEFAULT_SEC = 3600       # 풀리는 시각을 알 수 없을 때
HOLD_MAX_SEC = 6 * 3600       # 주간 한도처럼 멀어도 이 간격으로는 한 번 확인한다
_RESET_RE = re.compile(
    r"(?:resets|try again at)\s+(?:(?P<mon>[A-Z][a-z]{2})[a-z]*\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+"
    r"(?:\d{4},?\s+)?(?:at\s+)?)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap])m", re.I)


def is_blocked(msg: str) -> bool:
    """'A 실패 / B 실패'로 이어진 사유가 **모두** 한도·인증인가 — 하나라도 일시 장애면 평소처럼 곧 다시 해 본다."""
    return all(_BLOCKED.search(part) for part in (msg or "").split(" / "))


def _is_systemic(msg: str) -> bool:
    return bool(_BLOCKED.search(msg or "") or _SYSTEMIC.search(msg or ""))


def _reset_time(match: re.Match, now: datetime) -> datetime | None:
    """'resets 9:40pm (Asia/Seoul)' · 'try again at Dec 31st, 2026 5:46 PM' → 이 컴퓨터 시각(CLI가 현지 시각으로 적는다)."""
    try:
        hour = int(match["h"]) % 12 + (12 if match["ap"].lower() == "p" else 0)
        at = now.replace(hour=hour, minute=int(match["m"] or 0), second=0, microsecond=0)
        if match["mon"]:
            month = datetime.strptime(match["mon"].title(), "%b").month
            at = at.replace(month=month, day=int(match["day"]))
            return at.replace(year=at.year + 1) if at < now - timedelta(days=180) else at
        # 날짜가 없으면 다음에 오는 그 시각. 막 지난 시각은 내일이 아니라 지금 풀린 것이다.
        return at + timedelta(days=1) if at < now - timedelta(minutes=30) else at
    except ValueError:
        return None


def hold_seconds(msg: str, now: datetime | None = None) -> int:
    """막힌 실패 문구 → 쉴 시간(초). 여러 모델이 막혔으면 가장 먼저 풀리는 쪽."""
    now = now or datetime.now()
    resets = [t for t in (_reset_time(m, now) for m in _RESET_RE.finditer(msg or "")) if t]
    if not resets:
        return HOLD_DEFAULT_SEC
    wait = (min(resets) - now).total_seconds() + 120      # 정각에는 아직 막혀 있을 수 있다
    return int(max(300, min(wait, HOLD_MAX_SEC)))


def _models(slots) -> list[str]:
    return sorted(str(s["model"]) for s in slots)


def hold(msg: str, slots) -> datetime:
    """요약 모델이 모두 막힌 것을 적어 두고 풀리는 시각을 돌려준다. 요약 슬롯을 바꾸면 바로 풀린다."""
    until = datetime.now() + timedelta(seconds=hold_seconds(msg))
    tmp = cm_base.HOLD_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"until": until.isoformat(timespec="seconds"), "models": _models(slots)}, f)
    os.replace(tmp, cm_base.HOLD_PATH)
    return until


def held_until(slots) -> datetime | None:
    try:
        with open(cm_base.HOLD_PATH, encoding="utf-8") as f:
            data = json.load(f)
        until = datetime.fromisoformat(data["until"])
        return until if until > datetime.now() and data["models"] == _models(slots) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def summarizer_gate(families) -> tuple[bool, str, str]:
    """요약 슬롯의 계열 순서에서 실행할 수 있는 첫 계열 → (진행?, 계열, 건너뛴 사유).

    실행 파일·API 키가 있는지만 본다. 실제 요청에서는 그 계열의 첫 슬롯부터 남은 순서를 서버에 넘겨
    인증·한도 오류까지 순차 폴백한다. 요약 슬롯에 없는 계열은 고르지 않는다.
    """
    failures = []
    for key in families:
        if key == llm_gateway.GEMINI_FAMILY:
            ok, detail = llm_gateway.gemini_ready()
        else:
            path = {"opus": llm_gateway.resolve_claude_bin, "gpt": llm_gateway.resolve_codex_bin,
                    "grok": llm_gateway.resolve_grok_bin}[key]()
            ok, detail = bool(path) and os.access(path, os.X_OK), f"실행 파일 없음 ({path})"
        if ok:
            return True, key, "; ".join(failures)
        failures.append(f"{key}: {detail}")
    return False, "none", "; ".join(failures)
