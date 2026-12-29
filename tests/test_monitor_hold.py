"""요약 모델 한도·인증으로 막혔을 때 — 큐를 쉬고, 시도 횟수를 태우지 않는다(2026-12-29)."""
from datetime import datetime

import pytest

import channel_monitor
import cm_base
import cm_health
import cm_notify
import llm_gateway

CLAUDE = "모든 요약 모델 실패: Claude Opus 5.6: You've hit your 5-hour limit · resets 9:40pm (Asia/Seoul)"
GPT = ("You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
       "https://chatgpt.com/settings/usage to purchase more credits or try again at 5:46 PM.")
OPUS = [{"model": "claude-opus-5-6", "effort": "medium"}]


@pytest.fixture(autouse=True)
def _hold_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cm_base, "HOLD_PATH", str(tmp_path / "hold.json"))


@pytest.mark.parametrize("msg,now,hours", [
    (CLAUDE, "2026-12-20 19:03", 2.65),                       # 21:40 + 2분
    (GPT, "2026-12-23 15:16", 2.53),
    (CLAUDE + " / GPT-6.2 Sol: " + GPT, "2026-12-20 16:00", 1.8),   # 먼저 풀리는 쪽
    (CLAUDE, "2026-12-20 21:41", 1 / 12),                     # 막 지난 시각은 내일이 아니다(최소 5분)
    ("hit your weekly limit · resets Jan 2, 9am (Asia/Seoul)", "2026-12-31 08:00", 6),   # 해를 넘긴 날짜, 6시간마다 확인
    ("try again at Dec 31st, 2026 5:46 PM", "2026-12-31 15:46", 2.03),
    ("Invalid API key · Please run /login", "2026-12-31 15:46", 1),
])
def test_hold_lasts_until_the_reset_time(msg, now, hours):
    assert cm_health.hold_seconds(msg, datetime.fromisoformat(now)) == pytest.approx(hours * 3600, abs=60)


def test_blocked_needs_every_model_to_be_blocked():
    assert llm_gateway.is_blocked(CLAUDE) and llm_gateway.is_blocked(CLAUDE + " / GPT-6.2 Sol: " + GPT)
    assert not llm_gateway.is_blocked(CLAUDE + " / GPT-6.2 Sol: gpt 타임아웃(600s)")
    assert not llm_gateway.is_blocked("모든 요약 모델 실패: Claude Opus 5.6: API Error: 400 prompt is too long")


def test_gate_picks_only_registered_families_without_calling_a_model(monkeypatch):
    monkeypatch.setattr(llm_gateway, "run_command", lambda *a, **k: pytest.fail("상태 확인에 모델을 부르면 안 된다"))
    monkeypatch.setattr(llm_gateway, "resolve_claude_bin", lambda: "/nonexistent/claude")
    monkeypatch.setattr(llm_gateway, "resolve_codex_bin", lambda: "/bin/echo")
    ok, mode, detail = cm_health.summarizer_gate(["opus"])
    assert (ok, mode) == (False, "none") and "claude" in detail      # 슬롯에 없는 GPT를 골라 StopIteration으로 죽었다
    assert cm_health.summarizer_gate(["opus", "gpt"])[:2] == (True, "gpt")


def _queue(monkeypatch, error=None, result=None):
    calls, notices = [], []
    v = {"id": 7, "yt_id": "x", "title": "t", "url": "https://youtu.be/x", "channel_id": "manual", "attempt_count": 5}
    monkeypatch.setattr(channel_monitor.db, "queue_claim_one", lambda: calls.append("claim") or dict(v))
    monkeypatch.setattr(channel_monitor.db, "queue_claim_kf_retry", lambda: None)
    monkeypatch.setattr(channel_monitor.db, "reserve_monitor_summary_slots", lambda: {"slots": OPUS})
    monkeypatch.setattr(channel_monitor.db, "get_monitor_summary_slots", lambda: {"slots": OPUS})
    monkeypatch.setattr(channel_monitor.db, "channel_name_by_cid", lambda cid: "")
    for name in ("queue_unclaim", "queue_defer", "queue_set_status", "queue_mark_kf_retry"):
        monkeypatch.setattr(channel_monitor.db, name, lambda *a, _n=name, **k: calls.append(_n) or "deferred")
    monkeypatch.setattr(cm_health, "summarizer_gate", lambda fams: (True, "opus", ""))
    monkeypatch.setattr(channel_monitor, "_get_prompt", lambda: "p")

    def process(*a, **k):
        if error:
            raise error
        return result
    monkeypatch.setattr(channel_monitor, "process_video", process)
    monkeypatch.setattr(cm_notify, "notify", notices.append)
    return calls, notices


def test_usage_limit_rests_the_queue_without_spending_attempts(monkeypatch):
    calls, notices = _queue(monkeypatch, cm_health.ClaudeUnavailable("요약: " + CLAUDE))
    channel_monitor.drain()
    assert calls == ["claim", "queue_unclaim"] and len(notices) == 1
    channel_monitor.drain()                                    # 쉬는 동안에는 꺼내지도 알리지도 않는다
    assert calls == ["claim", "queue_unclaim"] and len(notices) == 1
    monkeypatch.setattr(channel_monitor.db, "get_monitor_summary_slots", lambda: {"slots": [{"model": "gpt-6.2-sol"}]})
    channel_monitor.drain()                                    # 요약 슬롯을 바꾸면 바로 다시 돈다
    assert calls.count("claim") == 2


@pytest.mark.parametrize("where", ["summary", "capture"])
def test_capture_retry_waits_when_the_same_cycle_hits_the_limit(monkeypatch, where):
    """본편이 한도에 걸린 바로 그 주기에 캡처 재시도가 돌면 또 막히고, 쉬는 시각을 덮어쓰고, 알림이 두 번 갔다."""
    if where == "summary":
        _, notices = _queue(monkeypatch, cm_health.ClaudeUnavailable("요약: " + CLAUDE))
    else:
        _, notices = _queue(monkeypatch, result={"txt_path": "/tmp/x.md", "kf_note": "vision_failed", "kf_systemic": False,
                                                 "kf_permanent": False, "kf_blocked": CLAUDE})
    monkeypatch.setattr(channel_monitor.db, "queue_claim_kf_retry", lambda: pytest.fail("쉬는 중에는 캡처도 꺼내지 않는다"))
    channel_monitor.drain()
    assert len(notices) == 1 and cm_health.held_until(OPUS)


def test_temporary_failure_still_uses_the_retry_budget(monkeypatch):
    calls, _ = _queue(monkeypatch, cm_health.ClaudeUnavailable("요약: 모든 요약 모델 실패: Claude: overloaded"))
    channel_monitor.drain()
    assert calls == ["claim", "queue_defer"] and cm_health.held_until(OPUS) is None


def test_capture_blocked_by_limit_is_retried_after_the_hold(monkeypatch):
    calls, _ = _queue(monkeypatch, result={"txt_path": "/tmp/x.md", "kf_note": "vision_failed", "kf_systemic": False,
                                           "kf_permanent": False, "kf_blocked": CLAUDE})
    channel_monitor.drain()
    assert calls == ["claim", "queue_mark_kf_retry"] and cm_health.held_until(OPUS)


def test_capture_block_does_not_stop_a_queue_that_gemini_can_summarize(monkeypatch):
    calls, _ = _queue(monkeypatch, result={"txt_path": "/tmp/x.md", "kf_note": "vision_failed", "kf_systemic": False,
                                           "kf_permanent": False, "kf_blocked": CLAUDE})
    slots = OPUS + [{"model": "gemini-3.5-flash", "effort": ""}]
    monkeypatch.setattr(channel_monitor.db, "reserve_monitor_summary_slots", lambda: {"slots": slots})
    channel_monitor.drain()
    assert calls == ["claim", "queue_mark_kf_retry"] and cm_health.held_until(slots) is None


def test_capture_retry_blocked_by_limit_keeps_its_only_retry(monkeypatch):
    calls, _ = _queue(monkeypatch)
    v = {"id": 7, "yt_id": "x", "title": "t", "url": "u", "channel_id": "manual", "txt_path": "/tmp/x.md",
         "added_at": datetime.now().isoformat(sep=" ", timespec="seconds")}
    monkeypatch.setattr(channel_monitor.db, "queue_claim_one", lambda: None)
    monkeypatch.setattr(channel_monitor.db, "queue_claim_kf_retry", lambda: dict(v))
    monkeypatch.setattr(channel_monitor.db, "queue_defer_kf_retry", lambda i, sec, reason: calls.append(sec))
    monkeypatch.setattr(channel_monitor, "_live_status", lambda url: "")      # 유튜브를 실제로 조회하지 않게
    monkeypatch.setattr(channel_monitor, "process_capture_only",
                        lambda *a, **k: {"ok": False, "reason": "vision_failed", "error": CLAUDE})
    channel_monitor.drain()
    assert len(calls) == 1 and calls[0] >= 300 and cm_health.held_until(OPUS)
