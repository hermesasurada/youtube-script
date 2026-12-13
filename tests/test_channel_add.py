"""채널 추가 API(2026-11-14 사용자 지시) — @핸들·주소·채널 ID로 등록, 중복·없는 채널 거절. 실제 네트워크 없이."""
import types

import app
import db
import routes_channels

UC = "UC" + "A" * 22


def _client(monkeypatch, resolved=UC, title="테스트 채널"):
    fake = types.SimpleNamespace(resolve_channel_id=lambda h: resolved)
    monkeypatch.setitem(__import__("sys").modules, "cm_detect", fake)
    monkeypatch.setattr(routes_channels, "_channel_feed_title", lambda cid: title)
    return app.app.test_client()


def _cleanup(cid):
    db._conn().execute("DELETE FROM channels WHERE channel_id = ?", (cid,))


def test_add_by_handle_then_duplicate_is_refused(monkeypatch):
    _cleanup(UC)
    c = _client(monkeypatch)
    r = c.post("/channels", json={"handle": "https://www.youtube.com/@TestCh/videos"})
    assert r.status_code == 200, r.get_json()
    ch = r.get_json()["channel"]
    assert ch["channel_id"] == UC and ch["handle"] == "TestCh" and ch["title"] == "테스트 채널"
    assert ch["enabled"] == 1 and ch["baseline_done"] == 0            # 첫 확인은 기준선만(백필 방지)
    r2 = c.post("/channels", json={"handle": "@TestCh"})
    assert r2.status_code == 409 and r2.get_json()["channel"]["channel_id"] == UC
    _cleanup(UC)


def test_add_by_channel_id_skips_handle_lookup(monkeypatch):
    uc = "UC" + "B" * 22
    _cleanup(uc)
    c = _client(monkeypatch, resolved=None, title="ID로 넣은 채널")
    r = c.post("/channels", json={"handle": f"youtube.com/channel/{uc}"})
    assert r.status_code == 200 and r.get_json()["channel"]["channel_id"] == uc
    _cleanup(uc)


def test_unknown_or_bad_input(monkeypatch):
    c = _client(monkeypatch, resolved=None)
    assert c.post("/channels", json={"handle": "@없는채널"}).status_code == 404
    assert c.post("/channels", json={"handle": ""}).status_code == 400
    assert c.post("/channels", json={"handle": "hello world"}).status_code == 400


# ── 채널 찾기 → 결과에서 추가(2026-12-13 사용자 지시, 2단계) ──
UC2 = "UC" + "B" * 22


def _search_page(*renderers):
    import json
    data = {"contents": [{"channelRenderer": r} for r in renderers]}
    return "<script>var ytInitialData = " + json.dumps(data, ensure_ascii=False) + ";</script>"


def test_parse_channel_search_reads_handle_and_subscribers_in_either_slot():
    page = _search_page(
        {"channelId": UC2, "title": {"simpleText": "새 채널"},
         "navigationEndpoint": {"browseEndpoint": {"canonicalBaseUrl": "/@NewCh"}},
         "subscriberCountText": {"simpleText": "@NewCh"}, "videoCountText": {"simpleText": "구독자 1.2만명"},
         "thumbnail": {"thumbnails": [{"url": "//yt3.ggpht.com/x=s88"}, {"url": "//yt3.ggpht.com/x=s176"}]},
         "descriptionSnippet": {"runs": [{"text": "소개"}]}},
        {"channelId": UC2, "title": {"simpleText": "중복"}},              # 같은 채널은 한 번만
        {"channelId": "not-a-channel", "title": {"simpleText": "잘못된 ID"}})
    got = routes_channels._parse_channel_search(page)
    assert got == [{"channel_id": UC2, "title": "새 채널", "handle": "NewCh", "subscribers": "구독자 1.2만명",
                    "thumbnail": "https://yt3.ggpht.com/x=s176", "description": "소개"}]


def test_search_marks_registered_and_add_keeps_handle(monkeypatch):
    _cleanup(UC)
    _cleanup(UC2)
    c = _client(monkeypatch)
    assert c.post("/channels", json={"handle": "@TestCh"}).status_code == 200
    monkeypatch.setattr(routes_channels, "_search_channels", lambda q: [
        {"channel_id": UC, "title": "테스트 채널", "handle": "TestCh", "subscribers": "", "thumbnail": "", "description": ""},
        {"channel_id": UC2, "title": "새 채널", "handle": "NewCh", "subscribers": "", "thumbnail": "", "description": ""}])
    d = c.get("/channels/search?q=테스트").get_json()
    assert [(r["channel_id"], r["registered"]) for r in d["results"]] == [(UC, True), (UC2, False)]
    # @핸들·주소는 검색하지 않고 그 채널 하나
    one = c.get("/channels/search?q=@TestCh").get_json()["results"]
    assert [r["channel_id"] for r in one] == [UC] and one[0]["registered"]
    assert c.get("/channels/search?q=").status_code == 400
    # 2단계: 결과의 채널 ID + @핸들로 등록
    r = c.post("/channels", json={"handle": UC2, "handle_name": "@NewCh"})
    assert r.status_code == 200 and r.get_json()["channel"]["handle"] == "NewCh"
    _cleanup(UC)
    _cleanup(UC2)


def test_add_uses_search_title_when_feed_title_fails(monkeypatch):
    _cleanup(UC2)
    c = _client(monkeypatch, title="")
    r = c.post("/channels", json={"handle": UC2, "handle_name": "NewCh", "title_name": "검색 결과 이름"})
    assert r.status_code == 200 and r.get_json()["channel"]["title"] == "검색 결과 이름"
    _cleanup(UC2)


def test_poll_fills_missing_channel_title(monkeypatch):
    """등록 때 이름을 못 읽은 채널(2026-12-13 @peterdiamandis)은 감시 주기에 이름을 채운다."""
    import cm_detect
    _cleanup(UC2)
    cid = db.add_channel(UC2, "peter", "")
    db.set_channel_enabled(cid, False)            # 꺼진 채널도 이름은 채운다(RSS 감시는 안 함)
    monkeypatch.setattr(cm_detect, "db", db)
    monkeypatch.setattr(cm_detect, "channel_title", lambda ch_id: "Peter H. Diamandis")
    monkeypatch.setattr(cm_detect, "recheck_deferred", lambda chs, dry=False: 0)
    monkeypatch.setattr(db, "list_channels", lambda: [db.get_channel(cid)])
    cm_detect.poll_channels()
    assert db.get_channel(cid)["title"] == "Peter H. Diamandis"
    _cleanup(UC2)
