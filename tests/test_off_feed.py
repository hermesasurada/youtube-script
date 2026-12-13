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
