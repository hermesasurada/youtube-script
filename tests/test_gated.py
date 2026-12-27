"""멤버십 전용·비공개로 건너뛴 영상의 공개 재확인(2026-12-27) — 멤버 선공개 영상이 공개된 뒤에도 묻히던 문제."""
import importlib
from datetime import datetime, timedelta

import pytest

import cm_detect
import db

CH = "UCgatedgatedgatedgated00"
MEMBERS = "meta_error:ERROR: [youtube] puNnR9lartQ: Join this channel to get access to memb"
PRIVATE = "meta_error:ERROR: [youtube] A4Q7zAayW20: Private video. Sign in if you've been"


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("INDEX_DB", str(tmp_path / "g.db"))
    importlib.reload(db)
    db.init()
    db._conn().execute("DELETE FROM watch_queue WHERE yt_id LIKE 'GT_%'")
    monkeypatch.setattr(cm_detect, "db", db)
    channel = {"id": 1, "channel_id": CH, "title": "채널", "handle": "ch", "enabled": 1, "baseline_done": 1,
               "min_duration": None, "resumed_at": None}
    monkeypatch.setattr(db, "list_channels", lambda: [channel])
    monkeypatch.setattr(db, "mark_channel_checked", lambda cid: None)
    monkeypatch.setattr(cm_detect, "rss_recent", lambda cid: [
        {"yt_id": "GT_A", "title": "선공개", "url": "u", "published": None, "short": False}])
    verdict = {"v": (False, MEMBERS), "calls": 0}

    def fake(url, min_dur=0, *, allow_live=False):
        verdict["calls"] += 1
        return verdict["v"]
    monkeypatch.setattr(cm_detect, "filter_verdict", fake)
    yield channel, verdict
    db._conn().execute("DELETE FROM watch_queue WHERE yt_id LIKE 'GT_%'")


def _row():
    return dict(db._conn().execute("SELECT * FROM watch_queue WHERE yt_id = 'GT_A'").fetchone())


def _due(**cols):
    cols = {"next_retry_at": "2000-01-01 00:00:00", **cols}
    db._conn().execute("UPDATE watch_queue SET " + ", ".join(f"{k} = ?" for k in cols) + " WHERE yt_id = 'GT_A'",
                       tuple(cols.values()))


@pytest.mark.parametrize("reason", [MEMBERS, PRIVATE])
def test_public_release_is_picked_up(env, reason):
    _, verdict = env
    verdict["v"] = (False, reason)
    assert cm_detect.poll_channels() == 0
    r = _row()
    assert (r["status"], r["error_kind"]) == ("skipped", "gated") and r["next_retry_at"]
    assert all(v["yt_id"] != "GT_A" for v in db.queue_overview()["waiting"])      # 대기 목록에 보이지 않는다
    cm_detect.poll_channels()
    assert verdict["calls"] == 1                                                # 확인 시각 전에는 묻지 않는다
    _due()
    cm_detect.poll_channels()
    assert _row()["status"] == "skipped" and _row()["next_retry_at"] > db._now()   # 아직 멤버 전용 → 다시 예약
    _due()
    verdict["v"] = (True, "")
    assert cm_detect.poll_channels() == 1
    assert (_row()["status"], _row()["next_retry_at"]) == ("pending", None)


def test_recheck_stops(env):
    channel, verdict = env
    cm_detect.poll_channels()
    # 요청 제한은 판정이 아니다 — 원래 사유를 두고 다음 차례에
    _due()
    verdict["v"] = (False, "meta_error:ERROR: [youtube] X: Sign in to confirm you’re not a bot")
    cm_detect.poll_channels()
    assert _row()["reason"] == MEMBERS and _row()["next_retry_at"]
    # 발견한 지 7일이 지나면 확정 제외
    verdict["v"] = (False, MEMBERS)
    old = (datetime.now() - timedelta(days=db.GATED_DAYS, hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    _due(added_at=old)
    cm_detect.poll_channels()
    assert (_row()["status"], _row()["next_retry_at"]) == ("skipped", None)
    # 공개됐지만 라이브 다시보기·짧은 영상이면 원래 규칙대로 제외
    _due(added_at=db._now())
    verdict["v"] = (False, "live_skip:was_live")
    cm_detect.poll_channels()
    assert (_row()["status"], _row()["next_retry_at"]) == ("skipped", None)
    # 채널을 끄면 확인도 멈춘다
    _due()
    channel["enabled"] = 0
    n = verdict["calls"]
    cm_detect.poll_channels()
    assert verdict["calls"] == n and _row()["next_retry_at"] is None
