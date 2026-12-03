"""퍼가기 금지 영상의 큐 추가 메타(2026-12-03 ml0IsJkoBsw: oEmbed 401 → 시청 페이지 메타)."""
import io
import urllib.error

import yt_queue

_PAGE = ('<html><meta name="title" content="Why AGI Misses &amp; More">'
         '<script>var x={"ownerChannelName":"No Priors: AI, Tech, \\u0026 Startups"};</script></html>')


def _fake_urlopen(page):
    def opener(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if "oembed" in url:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
        return io.BytesIO(page.encode())
    return opener


def test_embed_disabled_video_falls_back_to_watch_page(monkeypatch):
    monkeypatch.setattr(yt_queue.urllib.request, "urlopen", _fake_urlopen(_PAGE))
    assert yt_queue._oembed_meta("https://youtu.be/ml0IsJkoBsw?si=x") == {
        "title": "Why AGI Misses & More", "channel": "No Priors: AI, Tech, & Startups"}


def test_unavailable_video_stays_empty(monkeypatch):
    monkeypatch.setattr(yt_queue.urllib.request, "urlopen", _fake_urlopen('<meta name="title" content="">'))
    assert yt_queue._oembed_meta("https://youtu.be/ml0IsJkoBsw") == {}
