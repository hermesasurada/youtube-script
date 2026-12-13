"""블로그 썸네일 = 메인 화면 영상 썸네일(2026-10-29) — R2 주소만, 원제 줄 뒤, 실패해도 발행은 그대로."""
import app
from hermes_blogger import r2
import yt_blog

BODY = '<div style="x">\n<p data-ys-original-title="1" style="y">원제 : T</p><h2>A</h2></div>'


def _fake(monkeypatch, puts, data=b"\xff\xd8" + b"0" * 4000):
    monkeypatch.setattr(r2, "configured", lambda: True)
    monkeypatch.setattr(yt_blog, "_blog_thumb_bytes", lambda yt_id: data)

    def put(key, blob, content_type=None, **kw):
        puts.append((key, content_type))
        return "https://pub-x.r2.dev/" + key
    monkeypatch.setattr(r2, "put", put)


def test_thumbnail_goes_after_original_title_with_r2_url(monkeypatch):
    puts = []
    _fake(monkeypatch, puts)
    out = yt_blog._insert_blog_thumbnail(BODY, "abcde12345", "https://www.youtube.com/watch?v=abcde12345")
    assert puts[0][0].startswith("yt/thumb/abcde12345-") and puts[0][1] == "image/jpeg"
    assert out.index("원제 :") < out.index('data-ys-thumb="1"') < out.index("<h2>")
    assert 'src="https://pub-x.r2.dev/yt/thumb/abcde12345-' in out
    assert "data:image" not in out and "i.ytimg.com" not in out
    assert 'alt=""' in out                                                    # 제목을 안 주면 빈 alt
    titled = yt_blog._insert_blog_thumbnail(BODY, "abcde12345", alt='전쟁의 "미래"')
    assert 'alt="전쟁의 &quot;미래&quot;"' in titled                          # 발행 경로는 글 제목을 alt로(2026-12-13)
    assert yt_blog._insert_blog_thumbnail(out, "abcde12345") == out          # 두 번 넣지 않는다


def test_footer_original_title_stays_below_and_thumbnail_on_top(monkeypatch):
    _fake(monkeypatch, [])
    body = ('<div style="x"><h3>A</h3><div style="f" data-summary-footer="1">'
            '<p data-ys-original-title="1" style="y">원제 : T</p></div></div>')
    out = yt_blog._insert_blog_thumbnail(body, "abcde12345")
    assert out.index('data-ys-thumb="1"') < out.index("<h3>") < out.index("원제 :")


def test_original_title_is_added_inside_footer():
    body = '<div style="x"><h3>A</h3><div style="f" data-summary-footer="1"><div>원본 영상: u</div></div></div>'
    out = yt_blog._ensure_blog_original_title(body, "Original", "번역")
    assert out.index("<h3>") < out.index('data-summary-footer="1"') < out.index("원제 :") < out.index("원본 영상")


def test_without_original_title_goes_to_wrapper_start(monkeypatch):
    _fake(monkeypatch, [])
    out = yt_blog._insert_blog_thumbnail('<div style="x"><h2>A</h2></div>', "abcde12345")
    assert out.startswith('<div style="x">\n<div data-ys-thumb="1"')


def test_failures_publish_unchanged(monkeypatch):
    _fake(monkeypatch, [], data=None)
    assert yt_blog._insert_blog_thumbnail(BODY, "abcde12345") == BODY        # 그림 없음
    _fake(monkeypatch, [])
    monkeypatch.setattr(r2, "put", lambda *a, **k: (_ for _ in ()).throw(r2.R2Error("boom")))
    assert yt_blog._insert_blog_thumbnail(BODY, "abcde12345") == BODY        # 업로드 실패
    monkeypatch.setattr(r2, "configured", lambda: False)
    assert yt_blog._insert_blog_thumbnail(BODY, "abcde12345") == BODY        # R2 미설정
    assert yt_blog._insert_blog_thumbnail(BODY, "") == BODY                  # 영상 id 없음(오디오 파일)
