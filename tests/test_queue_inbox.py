"""추가 큐(2027-01-02) — 외부 API로 올린 영상 후보. 처리 큐와 따로 두고 골라 넣는다."""
import app
import db
import pytest
import yt_queue

V = "https://www.youtube.com/watch?v="


@pytest.fixture
def api(monkeypatch):
    db.init()
    for t in ("queue_inbox", "watch_queue"):
        db._conn().execute(f"DELETE FROM {t}")
    db._conn().execute("DELETE FROM items WHERE yt_id LIKE 'inbox%'")
    asked = []
    monkeypatch.setattr(yt_queue, "_oembed_meta",
                        lambda url: asked.append(url) or ({} if "private" in url else {"title": "조회 제목", "channel": "조회 채널"}))
    monkeypatch.setattr(yt_queue, "_kick_drain_if_idle", lambda: False)
    c = app.app.test_client()
    c.asked = asked
    yield c
    db._conn().execute("DELETE FROM items WHERE yt_id LIKE 'inbox%'")


def _items(c):
    return c.get("/queue/inbox").get_json()["items"]


def test_add_one_then_move_to_queue(api):
    r = api.post("/queue/inbox", json={"url": "https://youtu.be/inbox000001?t=90", "source": "td", "note": "추천\n까닭"})
    d = r.get_json()
    assert r.status_code == 200 and d["ok"] and d["added"] == 1
    assert d["results"][0]["status"] == "added" and d["results"][0]["yt_id"] == "inbox000001"
    v = _items(api)[0]
    assert (v["title"], v["channel"], v["source"], v["note"]) == ("조회 제목", "조회 채널", "td", "추천 까닭")
    assert v["url"] == V + "inbox000001&t=90"
    assert not db.in_queue("inbox000001")                       # 올리기만 해서는 처리하지 않는다
    assert api.post("/queue/items", json={"url": v["url"], "title": v["title"]}).get_json()["start_sec"] == 90
    assert _items(api) == [] and db.in_queue("inbox000001")
    d = api.post("/queue/inbox", json={"url": V + "inbox000001"}).get_json()
    assert d["ok"] and d["added"] == 0 and d["results"][0]["duplicate"] == "queue"


def test_batch_reports_each_and_skips_lookup_when_given(api):
    d = api.post("/queue/inbox", json={"items": [
        {"url": V + "inbox000002", "title": "준 제목", "channel": "준 채널"},
        V + "inbox000003", V + "inbox000003", "https://example.com/x", {"url": V + "private0001"}, 7]}).get_json()
    assert [r["status"] for r in d["results"]] == ["added", "added", "duplicate", "error", "error", "error"]
    assert d["added"] == 2 and V + "inbox000002" not in api.asked
    assert {v["yt_id"]: v["title"] for v in _items(api)} == {"inbox000002": "준 제목", "inbox000003": "조회 제목"}


def test_dismissed_and_transcribed_do_not_return(api):
    api.post("/queue/inbox", json={"url": V + "inbox000004"})
    assert api.delete("/queue/inbox/inbox000004").status_code == 200
    assert api.delete("/queue/inbox/inbox000004").status_code == 404
    assert api.post("/queue/inbox", json={"url": V + "inbox000004"}).get_json()["results"][0]["duplicate"] == "dismissed"
    api.post("/queue/inbox", json={"url": V + "inbox000005"})
    db._conn().execute("INSERT INTO items(md_path, date, stem, yt_id, mtime_md, indexed_at) VALUES ('x/inbox5.md', '2027-01-02', 's', 'inbox000005', 0, 0)")
    assert _items(api) == []                                    # 다른 길로 전사되면 목록에서 빠진다
    assert api.post("/queue/inbox", json={"url": V + "inbox000005"}).get_json()["results"][0]["duplicate"] == "history"


def test_bad_requests(api):
    for body in ("", "[]", "null", '"x"', '{"items": []}', '{"items": null}', "{}", '{"url": "https://example.com"}'):
        r = api.post("/queue/inbox", data=body, content_type="application/json")
        assert r.status_code == 400 and r.get_json()["ok"] is False, body
    r = api.post("/queue/inbox", json={"items": [V + "inbox000006"] * (yt_queue.INBOX_MAX + 1)})
    assert r.status_code == 400 and _items(api) == []


def test_open_to_tailscale_only(api):
    post = lambda ip: api.post("/queue/inbox", json={"url": V + "inbox000007"}, environ_base={"REMOTE_ADDR": ip})  # noqa: E731
    assert post("192.168.1.50").status_code == 403
    assert post("100.100.1.2").get_json()["added"] == 1
