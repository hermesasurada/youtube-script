"""자동처리를 끈 채널의 최근 영상 메타(2026-12-13) — 큐 팝업 '꺼진 채널 영상' 탭."""
import importlib
import json
from datetime import datetime, timedelta, timezone

import cm_detect
import db
import yt_listing

ON, OFF = "UC" + "o" * 22, "UC" + "f" * 22
NOW = datetime.now(timezone.utc)   # 정리(prune)가 SQLite의 지금 시각을 쓰므로 고정 날짜를 쓰지 않는다


def _iso(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("INDEX_DB", str(tmp_path / "f.db"))
    importlib.reload(db)
    db.init()
    on = db.add_channel(ON, "on", "켜진 채널")
    off = db.add_channel(OFF, "off", "꺼진 채널")
    db.set_channel_enabled(off, False)
    db._conn().execute("DELETE FROM off_feed")          # 테스트 DB는 파일 하나를 같이 쓴다
    db._conn().execute("DELETE FROM watch_queue WHERE yt_id LIKE 'OF_%'")
    monkeypatch.setattr(cm_detect, "db", db)
    monkeypatch.setattr(db, "list_channels", lambda: [db.get_channel(on), db.get_channel(off)])
    return on, off


def _rss(cid):
    assert cid == OFF, "켜진 채널은 읽지 않는다"
    return [
        {"yt_id": "NEW", "title": "새 영상", "url": "u", "published": _iso(1), "short": False, "views": 10},
        {"yt_id": "SHORT", "title": "쇼츠", "url": "u", "published": _iso(1), "short": True},
        {"yt_id": "OLD", "title": "4일 전", "url": "u", "published": _iso(4), "short": False},
    ]


def test_collects_meta_of_disabled_channels_only(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(cm_detect, "rss_recent", _rss)
    pages = []
    monkeypatch.setattr(yt_listing, "channel_videos",
                        lambda cid: pages.append(cid) or [{"yt_id": "NEW", "duration": 2185}])
    assert cm_detect.collect_off_feed(now=NOW) == 1
    rows = db.off_feed_list()
    assert [r["yt_id"] for r in rows] == ["NEW"]                  # 쇼츠·3일 지난 영상은 넣지 않는다
    assert rows[0]["duration"] == 2185 and rows[0]["views"] == 10
    assert rows[0]["channel_name"] == "꺼진 채널" and rows[0]["state"] == ""
    assert not db.in_queue("NEW")                                  # 큐에는 넣지 않는다
    # 다음 주기: 새 영상이 없으면 길이 조회(채널 페이지)를 다시 하지 않는다
    assert cm_detect.collect_off_feed(now=NOW) == 0
    assert pages == [OFF]


def test_state_and_prune(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    db.off_feed_upsert(OFF, [
        {"yt_id": "A", "title": "a", "published": datetime.now(timezone.utc).isoformat()},
        {"yt_id": "OF_B", "title": "b", "published": datetime.now(timezone.utc).isoformat()},
        {"yt_id": "GONE", "title": "g", "published": (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()},
    ])
    db.enqueue_video("OF_B", "u", "b", "manual", status="pending")
    assert db.off_feed_prune() == 1
    states = {r["yt_id"]: r["state"] for r in db.off_feed_list()}
    assert states == {"A": "", "OF_B": "pending"}


def test_hides_transcribed_and_follows_channel_min_duration(monkeypatch, tmp_path):
    _, off = _setup(monkeypatch, tmp_path)
    db._conn().execute("DELETE FROM items WHERE yt_id LIKE 'OF_%'")
    now = datetime.now(timezone.utc).isoformat()
    db.off_feed_upsert(OFF, [
        {"yt_id": "OF_DONE", "title": "전사됨", "published": now, "duration": 3000},
        {"yt_id": "OF_SHORT", "title": "2분", "published": now, "duration": 120},
        {"yt_id": "OF_EDGE", "title": "딱 3분", "published": now, "duration": 180},
        {"yt_id": "OF_LONG", "title": "10분", "published": now, "duration": 600},
        {"yt_id": "OF_NODUR", "title": "길이 모름", "published": now},
        {"yt_id": "OF_AD", "title": "신제품 리뷰 [AD]", "published": now, "duration": 900},
    ])
    db._conn().execute("INSERT INTO items(md_path, date, stem, yt_id, mtime_md, indexed_at) VALUES ('x/OF_DONE.md', '2026-12-13', 's', 'OF_DONE', 0, 0)")
    ids = lambda: {r["yt_id"] for r in db.off_feed_list()}  # noqa: E731
    assert ids() == {"OF_LONG", "OF_NODUR"}            # 전사됨·기본 하한(180초) 이하·광고 제외
    db.set_channel_min_duration(off, 900)
    assert ids() == {"OF_NODUR"}                        # 채널 하한을 따른다
    db.set_channel_min_duration(off, 0)
    assert ids() == {"OF_SHORT", "OF_EDGE", "OF_LONG", "OF_NODUR"}   # 0이면 면제
    db._conn().execute("DELETE FROM items WHERE yt_id LIKE 'OF_%'")


def test_route_lists_items_and_off_channels(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    db.off_feed_upsert(OFF, [{"yt_id": "A", "title": "a", "published": datetime.now(timezone.utc).isoformat()}])
    import app
    d = json.loads(app.app.test_client().get("/queue/off-feed").data)
    assert d["ok"] and d["days"] == 3 and d["channels"] == ["꺼진 채널"]
    assert [v["yt_id"] for v in d["items"]] == ["A"]


def test_rss_marks_shorts_and_reads_views(monkeypatch):
    xml = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/">
      <entry><yt:videoId>S1</yt:videoId><title>s</title><link rel="alternate" href="https://www.youtube.com/shorts/S1"/>
        <published>2026-12-12T00:00:00+00:00</published></entry>
      <entry><yt:videoId>V1</yt:videoId><title>v</title><link rel="alternate" href="https://www.youtube.com/watch?v=V1"/>
        <published>2026-12-12T00:00:00+00:00</published>
        <media:group><media:thumbnail url="https://i/v1.jpg"/><media:community><media:statistics views="123"/></media:community></media:group>
      </entry></feed>"""

    class R:
        text = xml
        def raise_for_status(self):
            pass
    monkeypatch.setattr(cm_detect.requests, "get", lambda *a, **k: R())
    got = {v["yt_id"]: v for v in cm_detect.rss_recent(ON)}
    assert got["S1"]["short"] is True and got["V1"]["short"] is False
    assert got["V1"]["views"] == 123 and got["V1"]["thumbnail"] == "https://i/v1.jpg"


def test_listing_reads_duration_badge():
    item = {"thumbnailBadgeViewModel": {"text": "1:02:03"}}
    assert yt_listing._duration(item) == 3723
    assert yt_listing._duration({"thumbnailBadgeViewModel": {"text": "36:25"}}) == 2185
    assert yt_listing._duration({"thumbnailBadgeViewModel": {"text": "LIVE"}}) is None


class _YDL:
    """yt-dlp 대역 — url → 메타(dict) 또는 예외."""
    answers: dict = {}
    calls: list = []

    def __init__(self, opts):
        assert opts["ignore_no_formats_error"], "예정 라이브는 포맷이 없어 이 옵션이 없으면 예외로 온다"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download):
        _YDL.calls.append(url)
        r = _YDL.answers[url]
        if isinstance(r, Exception):
            raise r
        return r


def test_unreleased_live_is_hidden_until_replay(monkeypatch, tmp_path):
    """아직 게시되지 않은 라이브는 숨기고, 끝나면 길이를 채워 보인다(2026-12-26 사용자 지시)."""
    from types import SimpleNamespace
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(cm_detect.cm_base, "yt_dlp", SimpleNamespace(YoutubeDL=_YDL))
    monkeypatch.setattr(cm_detect, "rss_recent", lambda cid: [
        {"yt_id": "LIVE", "title": "예정 라이브", "url": "live", "published": _iso(2.9), "short": False, "views": 0},
        {"yt_id": "VOD", "title": "보통 영상", "url": "vod", "published": _iso(1), "short": False},
        {"yt_id": "NET", "title": "일시 오류", "url": "net", "published": _iso(1), "short": False},
        {"yt_id": "MEM", "title": "멤버십", "url": "mem", "published": _iso(1), "short": False},
    ])
    monkeypatch.setattr(yt_listing, "channel_videos", lambda cid: [{"yt_id": "VOD", "duration": 1200}])
    start = NOW + timedelta(hours=2)
    _YDL.calls = []
    _YDL.answers = {
        "live": {"live_status": "is_upcoming", "duration": None, "release_timestamp": int(start.timestamp())},
        "net": Exception("Unable to download webpage: timed out"),
        "mem": Exception("Join this channel to get access to members-only content"),
    }
    ids = lambda: {r["yt_id"] for r in db.off_feed_list()}  # noqa: E731
    cm_detect.collect_off_feed(now=NOW)
    assert ids() == {"VOD", "NET", "MEM"}
    assert sorted(_YDL.calls) == ["live", "mem", "net"]            # 길이를 아는 영상은 묻지 않는다

    # 요청 제한(429) 때는 예외 없이 live_status가 빈 메타가 온다 — 일반 영상으로 확정하지 않는다
    _YDL.answers["net"] = {"live_status": None, "duration": None}
    cm_detect.collect_off_feed(now=NOW)
    assert next(r for r in db.off_feed_live_due(NOW.isoformat()))["yt_id"] == "NET"

    # 예정 시각 전에는 다시 묻지 않는다. 일시 오류만 다시 보고, 영구 오류는 끝
    _YDL.calls = []
    _YDL.answers["net"] = {"live_status": "not_live", "duration": 700}
    cm_detect.collect_off_feed(now=NOW + timedelta(minutes=10))
    assert _YDL.calls == ["net"]

    # 방송 중에도 숨긴다
    _YDL.calls = []
    _YDL.answers["live"] = {"live_status": "is_live", "duration": None, "release_timestamp": int(start.timestamp())}
    cm_detect.collect_off_feed(now=NOW + timedelta(hours=3))
    assert _YDL.calls == ["live"] and "LIVE" not in ids()

    # 끝나면 다시보기가 길이·방송 시작 시각과 함께 나온다. RSS 게시 시각이 3일을 넘겨도 지워지지 않는다
    _YDL.answers["live"] = {"live_status": "was_live", "duration": 5400, "release_timestamp": int(start.timestamp())}
    cm_detect.collect_off_feed(now=NOW + timedelta(hours=5))
    row = next(r for r in db.off_feed_list() if r["yt_id"] == "LIVE")
    assert row["duration"] == 5400
    assert datetime.fromisoformat(row["published"]) == start.replace(microsecond=0)
    _YDL.calls = []
    cm_detect.collect_off_feed(now=NOW + timedelta(hours=6))
    assert _YDL.calls == []


def test_deferred_item_can_be_cancelled(monkeypatch, tmp_path):
    """재시도 예약(deferred) 영상도 큐에서 지운다(2026-12-26 사용자 지시 — 화면의 ×가 pending에만 있었다)."""
    _setup(monkeypatch, tmp_path)
    db.enqueue_video("OF_WAIT", "u", "w", "manual", status="deferred", retry_after_seconds=3600)
    qid = next(v["id"] for v in db.queue_overview()["waiting"] if v["yt_id"] == "OF_WAIT")
    import app
    assert json.loads(app.app.test_client().delete(f"/queue/items/{qid}").data)["ok"]
    assert db.queue_status_of("OF_WAIT") == "skipped"
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    for path, flag in (("static/js/index-queue.js", "${waiting ? `"), ("static/js/mobile.js", "${waitingRow ? `")):
        assert flag in (root / path).read_text(encoding="utf-8")      # ×는 대기 상태 전부에 붙는다
