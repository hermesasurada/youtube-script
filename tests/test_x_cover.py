"""X 아티클 표지 이미지(2026-12-14) — 영상 썸네일을 5:2로 가운데 자르기, /x-cover/<글 번호>.jpg."""
import io

from PIL import Image

import app  # noqa: F401 — 라우트 등록
import db
import routes_media
import yt_blog
from yt_web import app as flask_app


def _jpeg(w, h, color=(200, 30, 30)):
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, "JPEG")
    return out.getvalue()


def test_crop_to_5_by_2():
    im = Image.open(io.BytesIO(routes_media._x_cover(_jpeg(1280, 720))))
    assert im.size == (1280, 512)                       # 16:9 → 위아래를 자른다
    im = Image.open(io.BytesIO(routes_media._x_cover(_jpeg(1500, 300))))
    assert im.size == (750, 300)                        # 5:2보다 납작하면 좌우를 자른다


def test_crop_keeps_the_middle_band():
    src = Image.new("RGB", (1000, 600), (0, 0, 0))
    src.paste((255, 255, 255), (0, 100, 1000, 500))     # 가운데 400px 띠만 흰색
    buf = io.BytesIO()
    src.save(buf, "JPEG", quality=95)
    im = Image.open(io.BytesIO(routes_media._x_cover(buf.getvalue())))
    assert im.size == (1000, 400)
    assert min(im.getpixel((500, 5))) > 200 and min(im.getpixel((500, 395))) > 200


def test_crop_position():
    src = Image.new("RGB", (1000, 600), (0, 0, 0))
    src.paste((255, 255, 255), (0, 0, 1000, 400))       # 위 400px만 흰색
    buf = io.BytesIO()
    src.save(buf, "JPEG", quality=95)
    top = Image.open(io.BytesIO(routes_media._x_cover(buf.getvalue(), 0)))
    bottom = Image.open(io.BytesIO(routes_media._x_cover(buf.getvalue(), 100)))
    assert top.size == bottom.size == (1000, 400)
    assert min(top.getpixel((500, 390))) > 200          # y=0 → 맨 위 띠(전부 흰색)
    assert max(bottom.getpixel((500, 390))) < 60        # y=100 → 맨 아래 띠(아래쪽은 검정)


def test_route(monkeypatch):
    routes_media._X_COVER_SRC.clear()
    monkeypatch.setattr(db, "get_history_item", lambda i: {"item_id": i, "yt_id": "abcde12345"} if i == 7 else None)
    monkeypatch.setattr(yt_blog, "_blog_thumb_bytes", lambda yt_id: _jpeg(1280, 720) if yt_id == "abcde12345" else None)
    c = flask_app.test_client()
    r = c.get("/x-cover/7.jpg", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert Image.open(io.BytesIO(r.data)).size == (1280, 512)
    full = c.get("/x-cover/7.jpg?full=1", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert Image.open(io.BytesIO(full.data)).size == (1280, 720)                                    # 미리보기용 원본
    assert c.get("/x-cover/8.jpg", environ_base={"REMOTE_ADDR": "127.0.0.1"}).status_code == 404   # 없는 글
    # 원격(Tailscale) 접속에서도 받는다 — 원격 허용 경로에 없으면 이력 페이지로 302가 나가 미리보기가 깨졌다
    remote = c.get("/x-cover/7.jpg?full=1", environ_base={"REMOTE_ADDR": "100.64.0.9"})
    assert remote.status_code == 200 and remote.mimetype == "image/jpeg"


def test_buttons_wired():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    assert 'onclick="openXCover(this)"' in (root / "templates/index.html").read_text(encoding="utf-8")
    assert "function openXCover(btn)" in (root / "static/js/index-summary.js").read_text(encoding="utf-8")
    assert 'onclick="openXCoverM()"' in (root / "templates/mobile.html").read_text(encoding="utf-8")
    assert "function openXCoverM" in (root / "static/js/mobile.js").read_text(encoding="utf-8")
