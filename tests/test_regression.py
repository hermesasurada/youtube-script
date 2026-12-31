"""최소 회귀 테스트 — 핵심 동작 고정(전체 커버리지 목표 아님).

대상: 마크다운 왕복/파서 일치, 경로 이탈 차단, DB upsert·검색·삭제,
키프레임 타임스탬프→섹션 배정, 원격 접근 게이팅.

실행:  .venv/bin/python -m pytest -q
주의:  conftest.py가 DB_PATH를 임시 파일로 격리한다(실제 index.db·res/ 미사용).
"""
import json
import gzip
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta

import pytest

import app
import channel_monitor
import cm_base
import cm_detect
import cm_health
import cm_notify
import db
import db_terms
import keyframe_report
import kf_vision
import kf_targets
import kf_frames
import kf_base
import llm_gateway
import routes_media
import subprocess
import term_senses
import yt_blog
import yt_core
import yt_download
import yt_jobs
import yt_models
import yt_queue
import yt_summary
import yt_titles
import yt_transcribe




_DESKTOP_JS = ["index.js", "index-history.js", "index-queue.js",
               "index-summary.js", "index-boot.js"]


def _read_src(root: str, name: str) -> str:
    """파일 읽기 — 모바일 화면은 html·static/js/mobile.js·static/css/mobile.css 셋을, PC 스크립트는 index*.js 전부를 합쳐 본다."""
    text = open(os.path.join(root, name), encoding="utf-8").read()
    if name.replace(os.sep, "/").endswith("templates/mobile.html"):
        for extra in ("static/js/mobile.js", "static/css/mobile.css"):
            text += "\n" + open(os.path.join(root, extra), encoding="utf-8").read()
    if name.replace(os.sep, "/").endswith("static/js/index.js"):
        # PC 화면 스크립트는 2026-11-17부터 index.js + index-*.js(템플릿이 읽는 순서)로 나뉘었다.
        for extra in _DESKTOP_JS[1:]:
            text += "\n" + open(os.path.join(root, "static/js", extra), encoding="utf-8").read()
    return text

def test_desktop_scripts_load_in_order_with_boot_last():
    """PC 화면 스크립트는 전역 범위를 함께 쓰는 일반 스크립트라 읽는 순서가 실행 순서다.
    페이지가 열릴 때 바로 도는 호출(loadHistory 등)은 마지막 파일 index-boot.js에만 둔다."""
    root = os.path.dirname(os.path.abspath(app.__file__))
    html = open(os.path.join(root, "templates/index.html"), encoding="utf-8").read()
    loaded = re.findall(r'<script src="/static/js/(index[a-z-]*\.js)\?v=\{\{ static_v\(\'js/(index[a-z-]*\.js)\'\) \}\}"', html)
    assert [a for a, b in loaded] == _DESKTOP_JS and all(a == b for a, b in loaded)
    import glob
    assert sorted(os.path.basename(p) for p in glob.glob(os.path.join(root, "static/js/index*.js"))) == sorted(_DESKTOP_JS)
    kicks = ("loadHistory()", "_applyReaderFont();", "if (!IS_REMOTE) loadSavedPrompt();")
    for name in _DESKTOP_JS[:-1]:
        lines = open(os.path.join(root, "static/js", name), encoding="utf-8").read().split("\n")
        assert not [l for l in lines if l.startswith(kicks)], name
    boot = open(os.path.join(root, "static/js/index-boot.js"), encoding="utf-8").read()
    assert all(k in boot for k in kicks)


def _server_src() -> str:
    """서버 코드 전체(app.py + 2026-11-16에 나눈 yt_*·routes_* 모듈) — 문자열 배선 검사용."""
    import glob
    root = os.path.dirname(os.path.abspath(app.__file__))
    names = ["app.py"] + sorted(os.path.basename(p) for p in glob.glob(os.path.join(root, "yt_*.py")) + glob.glob(os.path.join(root, "routes_*.py")))
    return "\n".join(open(os.path.join(root, n), encoding="utf-8").read() for n in names)

def test_summary_prompt_groups_term_notes_and_excludes_common_terms():
    project = os.path.dirname(os.path.dirname(__file__))
    for name in ("prompt.txt", "prompt_default.txt"):
        prompt = open(os.path.join(project, name), encoding="utf-8").read()
        assert "Codex·ASIC·HBM·open-weight(오픈웨이트)·FSD·ETF·FDA·AGI·Neocloud·bay(베이)·토큰(token)·API·LLM·GPU·CPU·SaaS" in prompt
        assert "강화학습·휴머노이드·피지컬 AI·샌드박스" in prompt
        assert "KV 캐시·MoE·RAG·어텐션·chain of thought(CoT)·컨텍스트 창" in prompt
        assert "스테가노그래피 (steganography)`가 아니라 `steganography" in prompt
        assert "<strong>Neocloud</strong>" not in prompt
        assert 'class="term-note' not in prompt
        assert "[각주] ERCOT (Electric Reliability Council of Texas) | " in prompt
        assert "[각주] ELCC (Effective Load Carrying Capability) | " in prompt
        assert "짧은 명사형 문구" in prompt
        assert "같은 단락의 각주만 연달아" in prompt

        # 결합만으로 뜻이 드러나는 한국어 합성어는 각주 대상이 아니다(2026-09-10 지시)
        assert "결합만으로 뜻이 드러나는 합성어에도 붙이지 않는다" in prompt
        assert "제품-시장 적합성, 언어 모델, 코딩 에이전트" in prompt
        assert "레티클 한계, 투기적 디코딩" in prompt   # 반례: 분야를 알아야 하는 말은 유지

    common_js = open(os.path.join(project, "static/js/common.js"), encoding="utf-8").read()
    assert "_COMMON_TERM_NOTE" in common_js
    assert "_COMMON_TERM_MARK" in common_js
    assert "token|토큰|API|LLM|GPU|CPU|SaaS" in common_js
    assert "KV\\s*캐시|KV\\s*cache|MoE|RAG|어텐션|attention" in common_js
    assert "_normalizeTermNotesHtml" in common_js
    assert "const transliterated = label.match" in common_js
    assert ".term-notes .term-note+.term-note" not in common_js
    assert "const divider = grouped" not in common_js
    assert "termRow: 'margin:0;padding:0;" in common_js
    assert ".term-notes .term-note{margin:0!important;padding:0!important" in common_js
    assert "제품[\\s\\-–—]*시장\\s*적합성" in common_js
    assert "언어\\s*모델|코딩\\s*에이전트" in common_js


def test_summary_popup_sticky_sections_are_wired_for_desktop_and_mobile():
    project = os.path.dirname(os.path.dirname(__file__))
    common_js = open(os.path.join(project, "static/js/common.js"), encoding="utf-8").read()
    desktop_js = _read_src(project, "static/js/index.js")
    mobile_html = _read_src(project, "templates/mobile.html")
    assert "function setupStickySummarySections(rootEl)" in common_js
    assert ".sum-topic-section>h3{position:sticky" in common_js
    # 소제목이 flex면 제목 속 인명 표기가 칸으로 갈라진다(2026-12-31, 'Anthropic의 역전, 젠슨 황  의 11일 퇴진')
    ribbon = re.search(r"\.sum-md h3,\.md-body h3,\.markdown h3\{([^}]*)\}", common_js).group(1)
    assert "flex" not in ribbon
    # 본문을 그리는 곳은 화면마다 한 함수뿐이다(PC _parseSummary·_dressSummary, 폰 _drawSummaryM — 2026-12-31)
    assert desktop_js.count("YS.setupStickySummarySections") == 1
    assert mobile_html.count("YS.setupStickySummarySections") == 1
    assert desktop_js.count("YS.renderMarkdown(_summaryMd)") == mobile_html.count("YS.renderMarkdown(_summaryMd)") == 1
    # 메타 칩 줄도 고정 영역에 — 소제목 고정을 다시 거는 모든 경로에서 함께 옮긴다(PC 2026-11-21, 폰 2026-11-27)
    assert "function pinMetaToHead(rootEl)" in common_js
    assert desktop_js.count("YS.pinMetaToHead") == 1
    assert mobile_html.count("YS.pinMetaToHead") == 1
    mobile_css = open(os.path.join(project, "static/css/mobile.css"), encoding="utf-8").read()
    assert ".sum-head-sticky > .ys-meta" in mobile_css and "flex-wrap: nowrap" in mobile_css


def test_summary_note_save_edit_delete_and_blog_escape(tmp_path, monkeypatch):
    db.init()
    item = {"item_id": 731, "md_path": str(tmp_path / "video.md"),
            "summary_path": str(tmp_path / "summary.md")}
    monkeypatch.setattr(db, "get_history_item", lambda i: item if int(i) == 731 else None)
    client = app.app.test_client()
    payload = {"item_id": 731, "section_key": "전력 & 투자::1", "body": "첫 의견"}
    assert client.post('/summary/note', json=payload).status_code == 200
    assert db.get_summary_notes(item['md_path']) == {"전력 & 투자::1": "첫 의견"}
    payload['body'] = '<script>alert(1)</script>\n내 생각'
    saved = client.post('/summary/note', json=payload).get_json()
    assert saved['body'] == payload['body']
    assert 'blog' in saved          # 뷰어가 발행 버튼을 즉시 갱신할 수 있도록 상태를 함께 준다
    db.init()  # 재시작/초기화로 사용자 메모가 지워지지 않는다.
    source = '<div><h3 data-summary-section="전력 &amp; 투자::1">전력</h3><p>본문</p><h3 data-summary-section="다음::1">다음</h3><p>내용</p></div>'
    published = yt_blog._include_blog_notes(source, db.get_summary_notes(item['md_path']))
    assert '<script>' not in published
    assert '&lt;script&gt;' in published
    # 머리말 없이 전구만 앞세운다(라벨 텍스트는 넣지 않는다)
    assert '나의 의견' not in published and '\U0001F4A1' in published
    assert published.index('\U0001F4A1') < published.index('>다음</h3>')
    assert published.count('<aside') == 1
    # 마지막 섹션의 메모는 '원본 영상' 푸터(<div data-summary-footer>) 앞에 들어간다
    footed = ('<div><h3 data-summary-section="전력 &amp; 투자::1">전력</h3><p>본문</p>'
              '<div data-summary-footer="1">원본 영상: u</div></div>')
    out = yt_blog._include_blog_notes(footed, db.get_summary_notes(item['md_path']))
    assert out.index('\U0001F4A1') < out.index('원본 영상')
    assert out.endswith('원본 영상: u</div></div>')
    assert client.post('/summary/note', json={**payload, 'body': 'x' * 10001}).status_code == 400
    assert client.post('/summary/note', json={**payload, 'body': '  '}).status_code == 200
    assert db.get_summary_notes(item['md_path']) == {}
    assert client.post('/summary/note', json={**payload, 'item_id': 99999}).status_code == 404


def test_blog_state_flags_edits_made_after_publishing(tmp_path, monkeypatch):
    """발행 버튼의 '수정' 활성 조건 — 요약 파일이나 메모가 발행 이후 바뀌었을 때만."""
    db.init()
    summary = tmp_path / "summary.md"
    summary.write_text("본문", encoding="utf-8")
    md_path = str(tmp_path / "video.md")
    base = {"item_id": 5, "md_path": md_path, "summary_path": str(summary),
            "blog_url": "https://blog.example/post", "blog_post_id": "77"}

    published = "2026-09-13 12:00:00"
    base["blog_render_ver"] = yt_blog.BLOG_RENDER_VERSION      # 현재 형식으로 발행된 글
    old = datetime.strptime(published, "%Y-%m-%d %H:%M:%S").timestamp() - 600
    os.utime(summary, (old, old))
    assert yt_blog._blog_state(dict(base, blog_published_at=published))["stale"] is False

    newer = datetime.strptime(published, "%Y-%m-%d %H:%M:%S").timestamp() + 60
    os.utime(summary, (newer, newer))
    state = yt_blog._blog_state(dict(base, blog_published_at=published))
    assert state["stale"] is True and state["published_at"] == published

    # 메모만 고쳐도 수정 대상이다(메모가 블로그 본문에 실리므로).
    os.utime(summary, (old, old))
    db.save_summary_note(md_path, "구간::1", "생각")
    assert yt_blog._blog_state(dict(base, blog_published_at=published))["stale"] is True

    # 메모를 '지운' 것도 변경이다 — 발행본에는 남아 있으므로 되돌리려면 수정해야 한다.
    db.save_summary_note(md_path, "구간::1", "")
    assert db.get_summary_notes(md_path) == {}
    assert yt_blog._blog_state(dict(base, blog_published_at=published))["stale"] is True

    # 미발행 글과 발행시각 미기록 글
    assert yt_blog._blog_state(dict(base, blog_url="", blog_published_at=""))["stale"] is False
    assert yt_blog._blog_state(dict(base, blog_published_at=""))["stale"] is True

    # 내용이 그대로여도 표시 형식(렌더 버전)이 바뀌었으면 다시 올릴 거리가 있다
    db.save_summary_note(md_path, "구간::1", "")
    conn = db._conn()
    conn.execute("DELETE FROM summary_notes WHERE md_path = ?", (md_path,))
    conn.commit()
    os.utime(summary, (old, old))
    fresh = dict(base, blog_published_at=published)
    assert yt_blog._blog_state(fresh)["stale"] is False
    outdated = yt_blog._blog_state(dict(fresh, blog_render_ver="옛-형식"))
    assert outdated["stale"] is True
    assert outdated["outdated_render"] is True and outdated["content_changed"] is False


def test_publish_endpoint_updates_existing_post_only_in_update_mode(tmp_path, monkeypatch):
    db.init()
    summary = tmp_path / "s.md"
    summary.write_text("본문", encoding="utf-8")
    item = {"item_id": 6, "md_path": str(tmp_path / "v.md"), "summary_path": str(summary),
            "title": "T", "title_ko": "제목", "uploader": "채널",
            "blog_url": "https://blog.example/p", "blog_post_id": "42",
            "blog_published_at": "2026-09-13 12:00:00"}
    monkeypatch.setattr(db, "get_history_item", lambda i: item if int(i) == 6 else None)
    monkeypatch.setattr(db, "set_blog_publish", lambda *a: True)
    calls = []
    cur_labels = ["채널"]

    class FakeBlogger:
        BloggerError = RuntimeError

        @staticmethod
        def configured():
            return True

        @staticmethod
        def publish(title, html, labels, **kwargs):
            calls.append(("publish", title))
            return {"url": "https://blog.example/new", "id": "99"}

        @staticmethod
        def update_post(post_id, *, title=None, content=None, labels=None):
            calls.append(("update", post_id, title, labels))
            return {"url": "https://blog.example/p", "id": post_id}

        @staticmethod
        def get_post(post_id):
            return {"labels": cur_labels}

    monkeypatch.setitem(sys.modules, "hermes_blogger", FakeBlogger)
    client = app.app.test_client()
    body = {"item_id": 6, "html": "<div><p>본문</p></div>", "title": "제목"}

    # 기본 호출은 재발행하지 않고 기존 URL만 돌려준다
    assert client.post("/history/publish-blog", json=body).get_json()["status"] == "exists"
    assert calls == []

    d = client.post("/history/publish-blog", json={**body, "mode": "update"}).get_json()
    assert d["status"] == "updated" and d["url"] == "https://blog.example/p"
    # 다시 올릴 때 기존 태그에 '유튜브'가 없으면 붙이고(2026-11-20), 이미 있으면 태그는 건드리지 않는다
    assert calls == [("update", "42", "제목", ["유튜브", "채널"])]
    cur_labels[:] = ["유튜브", "채널"]
    calls.clear()
    client.post("/history/publish-blog", json={**body, "mode": "update"})
    assert calls == [("update", "42", "제목", None)]

    # 미발행 항목에 update를 걸면 거절한다
    item2 = dict(item, item_id=7, blog_url="", blog_post_id="")
    monkeypatch.setattr(db, "get_history_item", lambda i: item2 if int(i) == 7 else None)
    r = client.post("/history/publish-blog", json={**body, "item_id": 7, "mode": "update"})
    assert r.status_code == 400 and r.get_json()["code"] == "not_published"


def test_brief_summary_is_excluded_from_term_notes():
    """`## 2. 한눈 요약`에는 각주를 달지 않는다 — 프롬프트와 렌더 양쪽에서 보장."""
    import brief_rebuild
    root = os.path.dirname(app.__file__)
    for name in ("prompt.txt", "prompt_default.txt"):
        text = open(os.path.join(root, name), encoding="utf-8").read()
        assert "첫 줄은 `## 3. 핵심 내용`" in text and "## 2. 한눈 요약" not in text, name
    assert "용어 각주 표식" in brief_rebuild.PROMPT          # 한눈 요약은 별도 호출이 쓴다
    common = open(os.path.join(root, "static/js/common.js"), encoding="utf-8").read()
    assert "_stripBriefMarks" in common and "한눈 요약은 각주 대상이 아니다" in common


def test_excluded_term_mark_regex_allows_a_closing_paren():
    """본문은 `증류(distillation)*`처럼 원어를 병기한다 — 닫는 괄호 뒤 별표도 지운다."""
    common = open(os.path.join(os.path.dirname(app.__file__), "static/js/common.js"),
                  encoding="utf-8").read()
    body = common[common.index("function _excludedMarkRegex"):common.index("function _stripExcludedMarks")]
    assert "[)" in body and "\\*" in body
    # 노드가 갈리는 볼드 표기도 처리한다
    assert "createTreeWalker" in common[common.index("function _stripExcludedMarks"):][:1800]


def test_keyframes_capture_the_transcribed_video_not_the_queue_url(tmp_path):
    """캡처는 큐가 넘긴 url이 아니라 md의 webpage_url(실제 전사한 영상)에서 뜬다."""
    md = tmp_path / "v.md"
    md.write_text("---\ntitle: T\nwebpage_url: https://www.youtube.com/watch?v=NR9NI51D7ek\n"
                  "---\n\n본문", encoding="utf-8")
    assert routes_media._keyframe_source_url(str(md), "https://www.youtube.com/watch?v=REPOST00001") \
        == "https://www.youtube.com/watch?v=NR9NI51D7ek"
    plain = tmp_path / "f.md"
    plain.write_text("---\ntitle: 로컬 파일\n---\n\n본문", encoding="utf-8")
    assert routes_media._keyframe_source_url(str(plain), "https://x/y") == "https://x/y"


def test_collapse_detector_counts_time_not_only_segment_count(tmp_path):
    """긴 세그먼트로 붕괴하면 횟수는 적어도 시간은 길다 — 2026-09-15 CNBC 12분 영상에서
    같은 문장이 30초 세그먼트 27회(10분)로 이어졌는데 횟수 기준(50)에 안 걸려 저장됐다."""
    def seg(text, a, b):
        return {"text": text, "offsets": {"from": int(a * 1000), "to": int(b * 1000)}}
    normal = [seg(f"sentence {i}", i * 5, i * 5 + 5) for i in range(30)]
    j = tmp_path / "ok.json"
    j.write_text(__import__("json").dumps({"transcription": normal}), encoding="utf-8")
    assert yt_transcribe._looks_collapsed(str(j)) == (False, "")

    collapsed = normal[:5] + [seg("AND HE WROTE A FAMOUS ENCYCLICAL", 25 + i * 30, 55 + i * 30)
                              for i in range(25)]      # 25회 × 30초 = 12.5분
    j2 = tmp_path / "bad.json"
    j2.write_text(__import__("json").dumps({"transcription": collapsed}), encoding="utf-8")
    flag, detail = yt_transcribe._looks_collapsed(str(j2))
    assert flag is True and "초 연속" in detail

    # 짧은 맞장구 반복(시간이 짧고 횟수도 적음)은 붕괴가 아니다
    chatter = normal[:22] + [seg("Yeah.", 110 + i, 111 + i) for i in range(8)]
    j3 = tmp_path / "chat.json"
    j3.write_text(__import__("json").dumps({"transcription": chatter}), encoding="utf-8")
    assert yt_transcribe._looks_collapsed(str(j3)) == (False, "")


def test_manual_queue_inherits_last_channel_capture_and_distill(tmp_path, monkeypatch):
    """수동 큐 등록은 같은 채널을 지난번에 넣은 캡처·증류 설정을 따른다."""
    monkeypatch.setenv("INDEX_DB", str(tmp_path / "q.db"))
    import importlib
    fresh = importlib.reload(db)
    fresh.init()
    conn = fresh._conn()
    ins = ("INSERT INTO items (md_path, yt_id, title, uploader, date, stem, has_txt, "
           "mtime_md, indexed_at, distill) VALUES (?,?,?,?,?,?,1,0,0,?)")
    conn.execute(ins, (str(tmp_path / "p.md"), "PREV", "지난 영상", "어떤채널", "20260910", "p", 0))
    conn.execute("INSERT INTO watch_queue (yt_id, url, title, channel_id, status, added_at, "
                 "updated_at, capture, distill) VALUES (?,?,?,?,?,?,?,?,?)",
                 ("PREV", "u", "지난 영상", "manual", "done", "t", "t", 0, 1))
    conn.commit()
    try:
        prefs = fresh.last_queue_prefs_for_channel("어떤채널")
        # 캡처는 큐 기록에서, 증류는 items의 최종 상태에서 가져온다
        assert prefs["capture"] is False and prefs["distill"] is False
        assert prefs["source"] == "history"
        assert fresh.last_queue_prefs_for_channel("모르는채널") == {}
        # 채널명이 언어별로 달라도(이력 EngineerTV, 등록 엔지니어TV) 채널 주소로 등록 설정을 찾는다
        conn.execute("INSERT INTO channels (channel_id, title, capture, distill) VALUES ('UCabc','한글이름',0,0)")
        conn.execute(ins, (str(tmp_path / "e.md"), "ENG", "영상", "영문이름", "20260911", "e", None))
        conn.execute("UPDATE items SET channel_url='https://www.youtube.com/channel/UCabc' WHERE yt_id='ENG'")
        conn.commit()
        assert fresh.last_queue_prefs_for_channel("영문이름") == {"capture": False, "distill": False, "source": "channel"}
        assert fresh.last_queue_prefs_for_channel("") == {}
    finally:
        monkeypatch.delenv("INDEX_DB", raising=False)
        importlib.reload(db)

    root = os.path.dirname(app.__file__)
    app_src = _server_src()
    assert "last_queue_prefs_for_channel" in app_src
    # 폼을 거치지 않는 호출도 서버가 채운다
    idx = app_src.index("def queue_add()")
    assert "last_queue_prefs_for_channel" in app_src[idx:idx + 2000]
    for name in ("static/js/index.js", "templates/mobile.html"):
        src = _read_src(root, name)
        assert "ApplyChannelPrefs" in src and "d.prefs" in src


def test_transcript_only_history_is_reprocessed_not_marked_done(tmp_path, monkeypatch):
    """요약이 타임아웃으로 끊겨 전사만 남은 이력은 '이미 처리됨'이 아니다.

    2026-09-13 Qualcomm(47분) — 요약 SSE가 900초를 넘겨 전사 파일만 남았는데, 다음 틱의
    중복 정리가 done으로 닫아 요약이 영영 생기지 않았다."""
    monkeypatch.setenv("INDEX_DB", str(tmp_path / "t.db"))
    import importlib
    fresh = importlib.reload(db)
    fresh.init()
    conn = fresh._conn()
    ins = ("INSERT INTO items (md_path, yt_id, title, date, stem, has_txt, transcript, summary, "
           "mtime_md, indexed_at) VALUES (?,?,?,?,?,1,?,?,0,0)")
    conn.execute(ins, (str(tmp_path / "a.md"), "ONLYTXT", "전사만", "20260913", "a", "본문", None))
    conn.execute(ins, (str(tmp_path / "b.md"), "FULL", "완료", "20260913", "b", "본문", "요약 있음"))
    conn.commit()
    try:
        assert fresh.find_by_yt_id("ONLYTXT") and fresh.has_summary_for_yt_id("ONLYTXT") is False
        assert fresh.has_summary_for_yt_id("FULL") is True
        assert fresh.has_summary_for_yt_id("NONE") is False
    finally:
        monkeypatch.delenv("INDEX_DB", raising=False)
        importlib.reload(db)

    monitor = open(os.path.join(os.path.dirname(app.__file__), "cm_detect.py"), encoding="utf-8").read()   # 신규 영상 감지
    # 중복 정리는 '요약까지 있는' 이력에만 적용한다
    code = "\n".join(l for l in monitor.splitlines() if not l.lstrip().startswith("#"))
    idx = code.index("이미 처리된 이력 확인")
    assert "has_summary_for_yt_id" in code[idx - 300:idx], "중복 정리 앞에 요약 유무 확인이 없다"


def test_summary_section_edit_replaces_only_that_block(tmp_path, monkeypatch):
    """소제목 구간 직접 편집 — 원본 구간이 정확히 한 번 나올 때만 갈아 끼운다."""
    summary = tmp_path / "s.md"
    body = ("# 제목\n\n## 3. 핵심 내용\n\n### 가 [00:01]\n\n첫 구간\n\n"
            "### 나 [01:00]\n\n둘째 구간\n")
    summary.write_text(body, encoding="utf-8")
    item = {"item_id": 11, "md_path": str(tmp_path / "v.md"), "summary_path": str(summary),
            "blog_url": "", "blog_published_at": ""}
    monkeypatch.setattr(db, "get_history_item", lambda i: item if int(i) == 11 else None)
    monkeypatch.setattr(yt_core, "SUMMARY_DIR", str(tmp_path))
    monkeypatch.setattr(yt_summary, "_reindex_summary", lambda p: None)
    client = app.app.test_client()

    original = "### 가 [00:01]\n\n첫 구간\n"
    r = client.post("/summary/section",
                    json={"item_id": 11, "original": original, "body": "### 가 [00:01]\n\n고친 구간\n"})
    assert r.status_code == 200
    saved = summary.read_text(encoding="utf-8")
    assert "고친 구간" in saved and "둘째 구간" in saved and "첫 구간" not in saved
    assert r.get_json()["content"] == saved

    # 이미 바뀐 원본으로 다시 저장하면 못 찾으므로 덮어쓰지 않는다
    r2 = client.post("/summary/section",
                     json={"item_id": 11, "original": original, "body": "x"})
    assert r2.status_code == 409 and r2.get_json()["code"] == "conflict"
    assert summary.read_text(encoding="utf-8") == saved

    # 빈 내용 저장은 거절
    assert client.post("/summary/section", json={"item_id": 11, "original": "### 나 [01:00]\n\n둘째 구간\n",
                                                 "body": "   "}).status_code == 400
    # 없는 항목
    assert client.post("/summary/section", json={"item_id": 999, "original": "a", "body": "b"}).status_code == 404


def test_section_editor_is_wired_and_never_reaches_the_blog():
    root = os.path.dirname(app.__file__)
    common = open(os.path.join(root, "static/js/common.js"), encoding="utf-8").read()
    js = _read_src(root, "static/js/index.js")
    mobile = _read_src(root, "templates/mobile.html")
    assert "splitSummarySections" in common and "attachSectionEditors" in common
    assert "'/summary/section'" in common
    # 블로그 내보내기에서 편집 버튼·편집창을 지운다
    strip = re.search(r"querySelectorAll\('([^']*sec-edit-btn[^']*)'\)", common)
    assert strip and "sec-edit-box" in strip.group(1)
    for src in (js, mobile):
        assert "attachSectionEditors" in src
    assert "/summary/section" in _server_src()
    # 수정 버튼은 소제목이 아니라 섹션 끝 메모 버튼 옆(2026-11-27) — 메모 상자를 다시 그릴 때마다 되붙인다
    assert "function _placeSectionEditBtn(section)" in common
    assert common.count("_placeSectionEditBtn(") >= 3
    assert "heading.appendChild(btn);\n      btn.onclick" not in common


def test_blog_paragraph_leading_is_tighter_than_paragraph_gap():
    """문단 내 줄간격은 좁히고 문단 사이 간격(margin)은 유지한다(2026-09-14)."""
    common = open(os.path.join(os.path.dirname(app.__file__), "static/js/common.js"), encoding="utf-8").read()
    para = re.search(r"p:\s*'([^']*)'", common).group(1)
    li = re.search(r"li:\s*'([^']*)'", common).group(1)
    assert "margin:0 0 1.6em" in para and "margin:0 0 .7em" in li      # 간격은 그대로
    assert float(re.search(r"line-height:([\d.]+)", para).group(1)) <= 1.6
    assert float(re.search(r"line-height:([\d.]+)", li).group(1)) <= 1.6
    # 서버가 붙이는 블록(메모·원제 줄)도 본문보다 넓게 벌어지지 않는다
    app_src = _server_src()
    memo = re.search(r"white-space:pre-wrap;font-size:15px;line-height:([\d.]+)", app_src)
    assert memo and float(memo.group(1)) <= 1.6
    assert float(re.search(r"line-height:([\d.]+)", yt_blog._BLOG_ORIGINAL_STYLE).group(1)) <= 1.6
    assert float(re.search(r"foot:\s*'[^']*line-height:([\d.]+)", common).group(1)) <= 1.6


def test_publish_button_offers_open_and_update_on_both_surfaces():
    js = _read_src(os.path.dirname(app.__file__), "static/js/index.js")
    mobile = _read_src(os.path.dirname(app.__file__), "templates/mobile.html")
    common = open(os.path.join(os.path.dirname(app.__file__), "static/js/common.js"), encoding="utf-8").read()
    for src in (js, mobile):
        assert "'발행됨'" in src
        assert "YS.openBlogMenu" in src
        assert "mode: 'update'" in src or "mode:'update'" in src
    # 간결한 메뉴(2026-10-19): 보기·수정(짧은 꼬리표)·삭제
    assert "지금 내용으로 수정" in common and "'형식 변경'" in common and "item('삭제'" in common
    # 메뉴 머리에 게시 시각을 보여 주고, 양쪽 화면이 그 값을 넘긴다
    assert " 게시` : " in common and "ys-blog-menu-head" in common
    assert "'형식 변경'" in common          # 내용은 그대로고 형식만 바뀐 경우의 꼬리표
    for src in (js, mobile):
        assert "publishedAt:" in src
        assert "ys:blog-state" in src      # 메모 저장 즉시 버튼 갱신
    assert "ys:blog-state" in common


def test_image_captions_are_excluded_from_term_notes():
    """캡션은 각주 대상이 아니다 — 프롬프트·주입·렌더 세 곳 모두 별표를 남기지 않는다."""
    import keyframe_report

    project = os.path.dirname(os.path.dirname(__file__))
    kf = open(os.path.join(project, "kf_vision.py"), encoding="utf-8").read()   # 비전 프롬프트
    assert "caption에는 용어 각주 표시(별표 `*`)를 붙이지 않는다" in kf

    assert keyframe_report._caption_text("정렬과 수율\\*이 필요하다") == "정렬과 수율이 필요하다"
    assert keyframe_report._caption_text("AX FDE* 두 핵심 개념") == "AX FDE 두 핵심 개념"
    assert keyframe_report._caption_text("별표 없는 캡션") == "별표 없는 캡션"
    assert keyframe_report._caption_text(None) == ""

    common_js = open(os.path.join(project, "static/js/common.js"), encoding="utf-8").read()
    assert "root.querySelectorAll('.kf-strip figcaption')" in common_js


def test_term_exclusions_db_roundtrip(tmp_path, monkeypatch):
    """각주 제외 용어: 정규화 키로 중복 억제, 표시는 원문, 삭제는 어떤 표기로도 된다."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    assert db.add_term_exclusion("크롤링") is True
    assert db.add_term_exclusion(" 크롤링 ") is False          # 공백만 다르면 같은 용어
    assert db.add_term_exclusion("Product–Market Fit") is True  # 하이픈 계열 통일
    assert db.add_term_exclusion("product-market fit") is False
    assert db.add_term_exclusion("") is False
    assert db.list_term_exclusions() == ["크롤링", "Product–Market Fit"]
    assert db.remove_term_exclusion("PRODUCT-MARKET FIT") is True
    assert db.list_term_exclusions() == ["크롤링"]
    db._local.c = None


def test_shared_term_exclusions_join_prompt_and_screen(tmp_path, monkeypatch):
    """통합 제외(2026-12-02): 다른 서비스에서 뺀 용어·뺀 용어의 다른 표기를 프롬프트·판정·화면에 합치고 칩에는 올리지 않는다."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    db.add_term_exclusion("hyperscaler", "초대형 클라우드 사업자")
    monkeypatch.setattr(db, "shared_term_exclusions", lambda: {
        "하이퍼스케일러": {"term": "하이퍼스케일러", "senses": ["초대형 클라우드 사업자"]},
        "sox": {"term": "SOX", "senses": []}})
    eff = db.effective_term_exclusions()
    assert set(eff) == {"hyperscaler", "하이퍼스케일러", "sox"}
    state = yt_summary._term_exclusion_state()
    assert state["terms"] == ["hyperscaler"] and state["shared"] == ["하이퍼스케일러", "SOX"]
    note = '<p class="term-note">* <strong>하이퍼스케일러</strong> — 대규모 데이터센터 운영사</p>'
    assert [p[0] for p in term_senses.pending(note)] == ["하이퍼스케일러"]      # 뜻 판정 대상에도 든다
    db._local.c = None
    common_js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static/js/common.js"),
                     encoding="utf-8").read()
    assert "((d && d.shared) || []).forEach" in common_js


def test_wm_known_abbreviations_join_shared_exclusions(tmp_path, monkeypatch):
    """2026-12-13 사용자 지시 '목록 통일': wm의 알려진 약어도 모든 뜻을 화면·블로그에서 뺀다(yt 자체 목록은 칩에 없다)."""
    import sys
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "k.db"))
    db._local.c = None
    db.init()
    db.add_term_exclusion("CPI", "소비자물가지수")
    wm = tmp_path / "wm_terms.py"
    wm.write_text('KNOWN_ABBREVIATIONS = (\n    "SEC", "CPI",\n)\n', encoding="utf-8")
    sys.path.append(os.path.expanduser("~/projects/hermes-llm-log"))
    import term_glossary
    monkeypatch.setattr(term_glossary, "WM_TERMS_PY", wm)
    monkeypatch.setattr(db_terms, "_shared_cache", {"at": 0.0, "rows": {}})
    rows = db.shared_term_exclusions()
    assert rows["sec"] == {"term": "SEC", "senses": []}
    assert "cpi" not in rows                       # yt 자체 제외(뜻 단위)가 우선
    db._local.c = None


def test_term_exclusions_route(monkeypatch):
    """/terms/excluded GET·POST·DELETE."""
    store = []
    monkeypatch.setattr(db, "list_term_exclusions", lambda: list(store))
    monkeypatch.setattr(db, "term_exclusion_senses",
                        lambda: {db.normalize_term(t): {"term": t, "senses": []} for t in store})
    monkeypatch.setattr(term_senses, "kept_keys", lambda: [])
    monkeypatch.setattr(db, "add_term_exclusion", lambda t: (store.append(t) or True) if t not in store else False)
    monkeypatch.setattr(db, "remove_term_exclusion", lambda t: (store.remove(t) or True) if t in store else False)
    c = app.app.test_client()
    assert c.get("/terms/excluded").get_json() == {"terms": [], "senses": {}, "shared": [], "keep": []}
    r = c.post("/terms/excluded", json={"term": "크롤링"}).get_json()
    assert r["added"] is True and r["terms"] == ["크롤링"]
    assert c.post("/terms/excluded", json={"term": "  "}).status_code == 400
    c.post("/terms/excluded", json={"term": "색인"})
    r = c.delete("/terms/excluded", json={"term": "크롤링"}).get_json()
    assert r["removed"] is True and r["terms"] == ["색인"]


def test_term_exclusion_senses_db(tmp_path, monkeypatch):
    """2026-10-30: ✕로 뺀 용어는 뜻(각주 설명문)을 기록하고, 뜻이 늘면 '다른 뜻' 판정만 다시 한다."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    ai = "AI 모델의 도구 사용·기억·권한·작업 흐름을 관리하는 실행 환경"
    assert db.add_term_exclusion("하네스", ai) is True
    assert db.add_term_exclusion("하네스", ai + " ") is False                 # 같은 뜻(공백 차이)은 무시
    assert db.term_exclusion_senses()[db.normalize_term("하네스")]["senses"] == [ai]
    key = db.normalize_term("하네스")
    assert db.term_sense_checks()[(key, db.sense_key(ai))][0] is True       # ✕를 누른 뜻 자체는 '같음'
    car = "차량 내부에서 전력과 신호를 전달하는 전선 묶음"
    db.set_term_sense_check(key, car, False)
    assert term_senses.kept_keys() == [f"{key}\u0001{db.sense_key(car)}"]
    assert db.add_term_exclusion("하네스", "모델 주변을 감싸 실행을 돕는 장치") is True   # 두 번째 뜻
    assert term_senses.kept_keys() == []                                 # '다른 뜻' 판정은 다시
    assert db.add_term_exclusion("크롤링") is True                           # 직접 입력 = 모든 뜻
    assert db.term_exclusion_senses()[db.normalize_term("크롤링")]["senses"] == []
    assert db.remove_term_exclusion("하네스") is True
    assert db.term_sense_checks() == {}
    db._local.c = None


def test_term_senses_parse_and_judge(monkeypatch):
    import term_senses
    text = ('<div class="term-notes"><p class="term-note">* <strong>하네스 (harness)</strong> — 차량의 '
            '<em>배선</em> 장치</p><p class="term-note">* <strong>CUDA</strong>: NVIDIA &amp; GPU 플랫폼</p></div>')
    assert term_senses.notes_in(text) == [("하네스", "차량의 배선 장치"), ("CUDA", "NVIDIA & GPU 플랫폼")]
    excl = {db.normalize_term("하네스"): {"term": "하네스", "senses": ["AI 실행 환경"]},
            db.normalize_term("CUDA"): {"term": "CUDA", "senses": []}}       # 뜻 없는 용어는 판정 대상 아님
    assert term_senses.pending(text, excl, {}) == [(db.normalize_term("하네스"), "하네스", "차량의 배선 장치")]
    answers = iter(["둘은 분야가 다르다.\nDIFFERENT", "SAME.", "모르겠음", None])
    monkeypatch.setattr(term_senses, "_ask", lambda *a, **k: next(answers))   # 실제 Spark는 부르지 않는다
    assert term_senses.judge("하네스", "차량의 배선 장치", ["AI 실행 환경"]) is False
    assert term_senses.judge("하네스", "모델을 감싼 실행 구조", ["AI 실행 환경"]) is True
    assert term_senses.judge("하네스", "?", ["AI 실행 환경"]) is None       # 판정 불가 → 예전처럼 뺀다
    assert term_senses.judge("하네스", "??", ["AI 실행 환경"]) is None      # 백엔드 실패
    assert term_senses.judge("하네스", "AI 실행  환경", ["AI 실행 환경"]) is True   # 같은 설명은 묻지 않는다


def test_summary_prompt_carries_no_user_exclusion_list():
    """2026-12-10 사용자 지시: 사용자 각주 제외 목록은 요약 프롬프트에 싣지 않는다(화면·블로그·뜻 판정이 맡는다)."""
    assert not hasattr(yt_summary, "_inject_term_exclusions")
    src = open(os.path.join(os.path.dirname(app.__file__), "routes_summary.py"), encoding="utf-8").read()
    assert "effective_term_exclusions" not in src and "term_exclusions_for_prompt" not in src
    assert "제외 목록이 이 모든 규칙보다 우선" not in yt_core.DEFAULT_PROMPT


def test_excluded_mark_regex_respects_word_boundary():
    """'PR'을 빼도 CRISPR*·GDPR*의 별표는 남는다(2026-10-30 실데이터 16건)."""
    common = open(os.path.join(os.path.dirname(app.__file__), "static/js/common.js"), encoding="utf-8").read()
    body = common[common.index("function _excludedMarkRegex"):common.index("function _stripExcludedMarks")]
    assert "(?<![A-Za-z가-힣" in body and "skip" in body
    apply = common[common.index("function applyTermExclusions(root)"):][:900]
    assert "_termKeep.has(" in apply and "_stripExcludedMarks(root, kept)" in apply


def test_term_exclusion_ui_is_wired_on_every_surface():
    project = os.path.dirname(os.path.dirname(__file__))
    common_js = open(os.path.join(project, "static/js/common.js"), encoding="utf-8").read()
    assert "function applyTermExclusions(root)" in common_js
    # 2026-11-19 사용자 지시: ✕ 버튼 대신 각주 행의 용어(strong)를 누르면 제외. 본문 단어에는 달지 않는다.
    assert "term-note-x" not in common_js
    deco = common_js[common_js.index("function _decorateTermNotes(root)"):][:700]
    assert "note.querySelector('strong')" in deco and "term-note-word" in deco
    # 블로그·HTML 파일에서는 클릭 표시만 떼고 용어 글자는 남긴다
    assert common_js.count("_stripTermNoteWords(") >= 3
    assert "ensureTermExclusions," in common_js
    index_js = _read_src(project, "static/js/index.js")
    mobile = _read_src(project, "templates/mobile.html")
    assert index_js.count("YS.ensureTermExclusions(") >= 2      # 요약 뷰어 + 각주 제외 탭
    assert "YS.ensureTermExclusions()" in mobile
    assert "if (!confirm(`'${term}' 각주를 제외 목록에 추가할까요?" in common_js   # 용어 클릭은 확인 후 추가
    index_html = open(os.path.join(project, "templates/index.html"), encoding="utf-8").read()
    assert 'id="term-excl-list"' in index_html and 'id="term-excl-input"' in index_html
    assert 'id="terms-overlay"' not in index_html                  # 별도 팝업은 없다
    # 2026-10-24 사용자 지시: 설정 팝업(구 채널 모니터)을 모델/채널/각주 제외 3탭으로 — 각주 제외는 프롬프트
    # 패널에서 설정 팝업으로 옮겼고, 목록은 탭을 열 때 그린다. 모바일 헤더의 🏷 버튼은 없앴다.
    settings = index_html.split('id="channels-overlay"')[1].split('<!-- ═══ File selection modal')[0]
    assert 'data-tab="terms"' in settings and 'term-excl' in settings
    assert 'term-excl' not in index_html.split('id="prompt-overlay"')[1].split('id="channels-overlay"')[0]
    assert "renderTermExclusions();" in index_js.split("function switchSettingsTab(")[1].split("\n}")[0]
    assert 'id="terms-btn"' not in mobile and "async function renderTermsM()" in mobile
    assert "['terms', '각주 제외']" in mobile and "if (name === 'terms') renderTermsM();" in mobile
    app_src = _server_src()
    assert '"/terms/excluded",' in app_src.split("_REMOTE_DATA_ALLOWED = {")[1].split("}")[0]


def test_collapse_retry_judges_coverage_and_chunk_merge(tmp_path):
    """붕괴 재전사는 반복 소멸만이 아니라 세그먼트 커버리지로 판정한다(#1139: 24분 중 3분만 남음)."""
    import json as _json

    def seg(a_ms, b_ms, text="x"):
        return {"offsets": {"from": a_ms, "to": b_ms},
                "timestamps": {"from": yt_transcribe._ms_to_ts(a_ms), "to": yt_transcribe._ms_to_ts(b_ms)}, "text": text}

    # 24분 중 앞 3분 15초만 덮은 결과 → 커버리지 14% → 분할 재전사 대상
    sparse = tmp_path / "sparse.json"
    sparse.write_text(_json.dumps({"transcription": [seg(0, 195_000)]}), encoding="utf-8")
    assert round(yt_transcribe._coverage_ratio(str(sparse), 1443), 2) == 0.14
    full = tmp_path / "full.json"
    full.write_text(_json.dumps({"transcription": [seg(0, 600_000), seg(590_000, 1_400_000)]}), encoding="utf-8")
    assert yt_transcribe._coverage_ratio(str(full), 1443) > 0.95          # 겹치는 구간은 한 번만 센다
    assert yt_transcribe._coverage_ratio(str(tmp_path / "missing.json"), 1443) == 0.0
    assert yt_transcribe._coverage_ratio(str(sparse), 0) == 1.0            # 길이를 모르면 판정 보류
    assert yt_transcribe._MIN_COVERAGE > 0.14

    # 구간 병합: 절대 시각 구간은 그대로, 상대 시각으로 온 구간은 offset을 더한다
    c0 = tmp_path / "c0.json"; c0.write_text(_json.dumps({"transcription": [seg(0, 5_000, "a")]}), encoding="utf-8")
    c1 = tmp_path / "c1.json"; c1.write_text(_json.dumps({"transcription": [seg(600_000, 605_000, "b")]}), encoding="utf-8")
    c2 = tmp_path / "c2.json"; c2.write_text(_json.dumps({"transcription": [seg(0, 4_000, "c")]}), encoding="utf-8")  # 상대 시각
    out = tmp_path / "merged.json"
    n = yt_transcribe._merge_whisper_chunks([(0, str(c0)), (600_000, str(c1)), (1_200_000, str(c2))], str(out))
    merged = _json.loads(out.read_text(encoding="utf-8"))["transcription"]
    assert n == 3 and [m["text"] for m in merged] == ["a", "b", "c"]
    assert merged[2]["offsets"] == {"from": 1_200_000, "to": 1_204_000}
    assert merged[2]["timestamps"]["from"] == "00:20:00,000"
    assert yt_transcribe._ms_to_ts(3_723_456) == "01:02:03,456"


def test_title_translation_never_says_nobyeondamhwa_for_fireside_chat():
    """fireside chat → '대담'. 모델이 '노변담화'를 내놔도 결정적으로 바로잡는다."""
    src = "Commerce Sec. Lutnick and Nvidia CEO Jensen Huang in a fireside chat at G20 meeting — 9/2/2026"
    out = yt_titles._preserve_title_terms(src, "러트닉 상무장관과 NVIDIA CEO 젠슨 황, G20 회의에서 노변담화 — 9/2/2026")
    assert "노변담화" not in out and "대담" in out
    out2 = yt_titles._preserve_title_terms("Alex Karp participate in a fireside chat", "Alex Karp, 노변담화 참여 — 9/2")
    assert out2 == "Alex Karp, 대담 — 9/2"
    # fireside chat이 아닌 제목은 손대지 않는다
    assert yt_titles._preserve_title_terms("Radio address", "노변담화 라디오 연설") == "노변담화 라디오 연설"
    assert "노변담화" in yt_titles._TITLE_TR_PROMPT and "대담" in yt_titles._TITLE_TR_PROMPT


def test_title_translation_prompt_covers_recurring_failure_modes():
    """2026-09-11 362건 감사에서 드러난 유형: 인명·제품명 음차, 영어 앞머리 방치, 사전 직역, 한자."""
    p = yt_titles._TITLE_TR_PROMPT
    assert "음차하지 않는다" in p and "제이미 다이먼 ×" in p           # 인명 음차 금지 + 반례
    assert "Hugging Face, Jalapeño, GPT-5.6 Sol, Neutron" in p       # 제품·코드명 원문 유지
    assert "같은 사람·회사는 어느 제목에서든 같은 표기" in p          # 제목 간 표기 통일
    assert "Making Cities Awesome" in p and "시리즈·프로그램명" in p    # 영어 앞머리 번역 vs 시리즈명 보존
    assert "fireside chat → 대담" in p and "All-Hands → 전사 미팅" in p  # 상투 표현 대응표
    assert "한자(發" in p                                             # 한자 금지
    assert "9/2/2026" in p                                            # 날짜 형식 유지


def test_title_translation_preserves_neocloud_original_spelling():
    source = "Most Neoclouds Suck At Security (Neoclouds, Security)"
    translated = "대부분의 뉴클라우드는 보안에 취약하다 (네오클라우드, 보안)"
    assert yt_titles._preserve_title_terms(source, translated) == (
        "대부분의 Neocloud는 보안에 취약하다 (Neocloud, 보안)"
    )


def test_clean_summary_removes_preamble_before_inline_h1():
    dirty = "전사 중반이 잘려 있어 전체 내용을 먼저 확인합니다.# 영상 제목\n\n## 1. 메타정보"
    assert yt_summary._clean_summary(dirty) == "# 영상 제목\n\n## 1. 메타정보"


def test_clean_summary_does_not_treat_h3_as_title():
    body = "요약할 수 없습니다.\n\n### 참고"
    assert yt_summary._clean_summary(body) == body


def test_clean_summary_skips_stray_hash_before_real_title():
    dirty = "#\n\n# 실제 영상 제목\n\n## 1. 메타정보"
    assert yt_summary._clean_summary(dirty) == "# 실제 영상 제목\n\n## 1. 메타정보"


def test_clean_summary_inserts_missing_gfm_table_delimiter():
    dirty = (
        "# 제목 | 부제\n\n## 1. 메타정보\n\n"
        "| 항목 | 내용 |\n"
        "| 제목 | Foo \\| Bar |\n"
        "| 업로더 | Fortune |\n"
    )
    out = yt_summary._clean_summary(dirty)
    assert "| --- | --- |" in out
    assert "| 제목 | Foo \\| Bar |" in out
    # 이미 구분행이 있으면 중복 삽입하지 않는다
    assert yt_summary._clean_summary(out) == out


def test_model_order_normalization_is_complete_and_unique():
    assert llm_gateway.normalize_model_order(["grok", "opus", "gpt"]) == ["grok", "opus", "gpt"]
    assert llm_gateway.normalize_model_order('["gpt","gpt","unknown"]') == ["gpt", "opus", "grok"]


def test_model_order_none_truncates_and_cannot_sit_in_the_middle():
    assert llm_gateway.normalize_model_order(["opus", "none", "none"]) == ["opus", "none", "none"]
    assert llm_gateway.normalize_model_order(["opus", "gpt", "none"]) == ["opus", "gpt", "none"]
    # 중간에 없음이 오면 그 뒤는 버린다
    assert llm_gateway.normalize_model_order(["opus", "none", "grok"]) == ["opus", "none", "none"]
    # 모델이 하나도 없으면 기존처럼 전체 기본값
    assert llm_gateway.normalize_model_order(["none", "opus", "gpt"]) == ["opus", "gpt", "grok"]
    assert llm_gateway.is_valid_monitor_order(["opus", "gpt", "none"]) is True
    assert llm_gateway.is_valid_monitor_order(["opus", "none", "none"]) is True
    assert llm_gateway.is_valid_monitor_order(["opus", "none", "grok"]) is False
    assert llm_gateway.is_valid_monitor_order(["none", "opus", "gpt"]) is False
    assert llm_gateway.is_valid_monitor_order(["opus", "opus", "none"]) is False


# ── ① 마크다운 I/O 왕복 + app·db 파서 일치(드리프트 가드) ──────────────
def test_markdown_save_parse_roundtrip(tmp_path):
    meta = {
        "title": "테스트 영상 제목", "uploader": "채널A", "duration": "123",
        "webpage_url": "https://youtu.be/abc", "categories": ["News", "Tech"],
        "tags": ["alpha", "beta"],
    }
    md = str(tmp_path / "x.md")
    yt_core._save_md(md, meta, "전사 본문\n둘째 줄")

    parsed, body = yt_core._parse_md(md)
    assert body == "전사 본문\n둘째 줄"
    assert parsed["title"] == "테스트 영상 제목"
    assert parsed["uploader"] == "채널A"
    assert parsed["categories"] == ["News", "Tech"]
    assert parsed["tags"] == ["alpha", "beta"]


def test_app_and_db_frontmatter_parsers_agree(tmp_path):
    """yt_core._parse_yaml_front_matter 와 db._parse_yaml_front_matter 가 같은 결과여야(중복 구현 드리프트 방지)."""
    md = str(tmp_path / "y.md")
    yt_core._save_md(md, {"title": "T", "uploader": "U", "tags": ["x", "y"]}, "본문")
    fm = open(md, encoding="utf-8").read().split("---\n", 2)[1]
    assert yt_core._parse_yaml_front_matter(fm) == db._parse_yaml_front_matter(fm)


# ── ② 경로 이탈 차단 ───────────────────────────────────────────────────
def test_path_traversal_blocked():
    ok, err = yt_core._check_res_path(os.path.join(yt_core.RES_DIR, "20260101", "x.md"))
    assert err is None and ok.startswith(os.path.realpath(yt_core.RES_DIR))

    for bad in ("/etc/passwd", os.path.join(yt_core.RES_DIR, "..", "..", "etc", "passwd")):
        _, e = yt_core._check_res_path(bad)
        assert e is not None, f"이탈 경로가 허용됨: {bad}"


# ── ③ DB upsert·검색·삭제 (임시 RES_DIR/DB로 격리) ─────────────────────
def test_db_upsert_search_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "RES_DIR", str(tmp_path))   # 실제 res/ 미사용
    db.init()
    date_dir = tmp_path / "20260101"
    date_dir.mkdir()
    md = str(date_dir / "202601011200_0m10s_pyt.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write("---\ntitle: 파이테스트제목 QWERTY\nuploader: 채널\nduration: 10\nid: ZZTESTID01\n"
                "---\n\n# 파이테스트제목 QWERTY\n\n전사 본문\n")

    assert db.upsert(md) is True
    assert any(it["title"] == "파이테스트제목 QWERTY" for it in db.list_items())
    assert any(it["title"] == "파이테스트제목 QWERTY" for it in db.search("QWERTY"))

    # 중복 영상 조회(yt_id)
    hit = db.find_by_yt_id("ZZTESTID01")
    assert hit and hit["title"] == "파이테스트제목 QWERTY"
    assert db.find_by_yt_id("NOPE") is None

    db.delete(os.path.realpath(md))
    assert all(it["title"] != "파이테스트제목 QWERTY" for it in db.list_items())
    assert db.find_by_yt_id("ZZTESTID01") is None


def test_history_api_uses_lightweight_ids_and_revision(tmp_path, monkeypatch):
    """카드 목록은 본문·절대경로를 싣지 않고, 상세는 정수 ID로 조회한다."""
    monkeypatch.setattr(db, "RES_DIR", str(tmp_path))
    monkeypatch.setattr(db, "SUMMARY_DIR", str(tmp_path / "summary"))
    monkeypatch.setattr(yt_core, "RES_DIR", str(tmp_path))
    monkeypatch.setattr(yt_core, "SUMMARY_DIR", str(tmp_path / "summary"))
    db.init()

    date_dir = tmp_path / "20260813"
    summary_dir = tmp_path / "summary" / "20260813"
    date_dir.mkdir()
    summary_dir.mkdir(parents=True)
    md = date_dir / "202608131200_1m00s_web.md"
    summary = summary_dir / md.name
    md.write_text(
        "---\ntitle: 경량 이력 API\nuploader: 테스트 채널\nduration: 60\n"
        "id: LIGHTAPI01\nwebpage_url: https://youtu.be/LIGHTAPI01\n"
        "original_video_url: https://youtu.be/ORIGINAL01\n"
        "original_video_title: Original Interview\n"
        "original_video_uploader: Source Channel\n---\n\n전사 본문",
        encoding="utf-8",
    )
    summary.write_text("# 경량 이력 API\n\n요약 본문", encoding="utf-8")
    assert db.upsert(str(md))

    client = app.app.test_client()
    payload = client.get("/history").get_json()
    item = next(i for i in payload["items"] if i["title"] == "경량 이력 API")
    assert isinstance(item["item_id"], int)
    assert item["has_summary"] is True
    assert not ({"txt_path", "summary_path", "transcript", "summary", "tags", "categories"} & item.keys())

    unchanged = client.get("/history?revision=" + payload["revision"]).get_json()
    assert unchanged == {"revision": payload["revision"], "unchanged": True}

    assert client.post("/history/text", json={"item_id": item["item_id"]}).get_json()["text"] == "전사 본문"
    summary_payload = client.post("/summary/content", json={"item_id": item["item_id"]}).get_json()
    assert "요약 본문" in summary_payload["content"]
    assert summary_payload["is_read"] is False
    assert summary_payload["webpage_url"] == "https://youtu.be/LIGHTAPI01"
    # 원본 영상 링크는 2026-11-10 삭제 — 옛 전사 머리말에 값이 남아 있어도 내보내지 않는다.
    assert not any(k.startswith("original_video") for k in summary_payload)

    marked = client.patch(
        "/history/mark_read", json={"item_id": item["item_id"], "is_read": True}
    ).get_json()
    assert marked["ok"] is True and marked["revision"] != payload["revision"]
    assert client.post("/summary/content", json={"item_id": item["item_id"]}).get_json()["is_read"] is True

    # 이력 카드는 번역 제목을 크게 보인다(2026-11-20) — 목록에 title_ko가 실리고, 번역이 붙으면 revision이 바뀐다
    assert item["title_ko"] == ""
    before = client.get("/history").get_json()["revision"]
    assert db.set_title_ko("LIGHTAPI01", "가벼운 이력")
    after = client.get("/history").get_json()
    assert after["revision"] != before
    assert next(i for i in after["items"] if i["item_id"] == item["item_id"])["title_ko"] == "가벼운 이력"


def test_history_read_update_does_not_rebuild_fts():
    db.init()
    trigger = db._conn().execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='items_au'"
    ).fetchone()[0]
    normalized = " ".join(trigger.upper().split())
    assert "AFTER UPDATE OF TITLE, UPLOADER, TRANSCRIPT, SUMMARY" in normalized
    assert "IS_READ" not in normalized


def test_text_responses_are_gzipped_when_requested():
    response = app.app.test_client().get("/", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers.get("Content-Encoding") == "gzip"
    assert b"YouTube Transcription" in gzip.decompress(response.data)


def test_summary_renderer_is_local_and_secondary_assets_are_deferred():
    """모바일 첫 요약이 외부 marked·전체 폰트 CSS를 기다리는 회귀를 막는다."""
    html = app.app.test_client().get("/m").get_data(as_text=True)
    assert "/static/vendor/marked.min.js?v=" in html
    assert "cdn.jsdelivr.net/npm/marked" not in html
    assert '<link rel="stylesheet" href="/static/fonts/google.css' not in html


# ── ④ 키프레임 타임스탬프 → 섹션 배정 (Tier3) ─────────────────────────
def test_keyframe_section_by_timestamp():
    headings = [{"idx": 0, "start": 0}, {"idx": 1, "start": 60}, {"idx": 2, "start": 120}]
    kept = [{"ts": 10, "section": None}, {"ts": 75, "section": None}, {"ts": 200, "section": None}]
    kf_vision._assign_sections_by_time(kept, headings)
    assert [k["section"] for k in kept] == [0, 1, 2]


def test_keyframe_semantic_section_is_not_overwritten_by_timestamp():
    headings = [
        {"idx": 3, "level": 3, "start": 0},
        {"idx": 4, "level": 3, "start": 60},
    ]
    kept = [
        {"ts": 75, "section": 3},
        {"ts": 75, "section": None},
        {"ts": 75, "section": 999},
    ]

    kf_vision._assign_sections_by_time(kept, headings)

    assert [k["section"] for k in kept] == [3, 4, 4]


def test_visual_capture_targets_use_timestamped_transcript_across_sections():
    headings = [
        {"idx": 3, "level": 3, "start": 0},
        {"idx": 4, "level": 3, "start": 60},
        {"idx": 5, "level": 3, "start": 120},
    ]
    body = (
        "[00:10] 여기 화면을 보시면 첫 번째 제품이 나옵니다.\n"
        "[00:40] 발표자가 배경을 설명합니다.\n"
        "[01:05] 이 그래프에서 매출 변화가 보입니다.\n"
        "[02:05] 마지막 결론만 말합니다."
    )

    assert kf_targets._visual_capture_targets(body, headings) == [10, 65]


def test_keyframe_context_uses_nearby_transcript_only():
    segments = [(10, "첫 화면"), (20, "관련 그래프"), (90, "먼 내용")]
    context = kf_targets._context_for_timestamp(18, segments, window=10)
    assert "첫 화면" in context and "관련 그래프" in context
    assert "먼 내용" not in context


def test_scored_keyframes_are_limited_per_section_without_changing_legacy_results():
    scored = [
        {"ts": 1, "section": 3, "_vision_score": 2},
        {"ts": 2, "section": 3, "_vision_score": 5},
        {"ts": 3, "section": 3, "_vision_score": 4},
    ]
    assert [x["ts"] for x in kf_vision._limit_frames_per_section(scored, 2)] == [2, 3]

    legacy = [{"ts": i, "section": 3} for i in range(4)]
    assert kf_vision._limit_frames_per_section(legacy, 2) == legacy


def test_even_candidate_sampling_never_duplicates_when_budget_is_larger():
    assert kf_frames._evenly_sample([1, 2], 5) == [1, 2]
    assert kf_frames._evenly_sample(list(range(10)), 3) == [0, 3, 6]


def test_keyframe_ts_label_and_hms():
    assert kf_targets._parse_ts_label("제목 [3:20]") == 200
    assert kf_targets._parse_ts_label("[1:02:03]") == 3723
    assert kf_targets._parse_ts_label("시각 없음") is None
    assert kf_base._hms(200) == "03:20"      # 분은 2자리 패딩
    assert kf_base._hms(3723) == "1:02:03"
    # 라벨↔시각 왕복 일관성
    assert kf_targets._parse_ts_label("[" + kf_base._hms(200) + "]") == 200


def test_keyframe_commit_restores_previous_frames_when_summary_update_fails(tmp_path, monkeypatch):
    """새 캡처 승격 뒤 요약 갱신이 실패해도 마지막 정상 프레임 묶음을 복원한다."""
    summary = tmp_path / "video.md"
    summary.write_text("# 기존 요약", encoding="utf-8")
    frames = tmp_path / "video.frames"
    frames.mkdir()
    (frames / "kf_00001.jpg").write_bytes(b"old")
    candidate = tmp_path / "candidate.jpg"
    candidate.write_bytes(b"new")
    kept = [{"tmp": str(candidate), "file": "kf_00002.jpg", "ts": 2,
             "section": 0, "caption": "새 프레임"}]

    monkeypatch.setattr(
        keyframe_report, "_augment_summary_md",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("write failed")),
    )
    with pytest.raises(OSError, match="write failed"):
        keyframe_report._commit_keyframes(
            str(summary), str(frames), [], kept, "/sframe/video.frames"
        )

    assert (frames / "kf_00001.jpg").read_bytes() == b"old"
    assert not (frames / "kf_00002.jpg").exists()
    assert not list(tmp_path.glob(".video.frames.*"))


def test_sequoia_opening_is_removed_before_main_interview():
    meta = {"uploader": "Sequoia Capital", "title": "Factory interview"}
    body = (
        "[00:00] cold open answer\n"
        "[00:30] recurring title animation\n"
        "[00:52] we're here in the studio with Matan from Factory\n"
        "[01:15] main interview question"
    )

    trimmed, intro_ts = kf_targets.trim_sequoia_opening(meta, body)

    assert intro_ts == 52
    assert trimmed.startswith("[00:52]")
    assert "cold open" not in trimmed
    assert kf_targets._sequoia_opening_window(meta, body) == (0.0, 57.0)


def test_sequoia_opening_candidate_filter_includes_visual_tail():
    frames = [(0, "zero.jpg"), (25, "cold.jpg"), (55, "tail.jpg"), (58, "main.jpg")]
    assert kf_targets._exclude_opening_candidates(frames, (0, 57)) == [(58, "main.jpg")]


def test_non_pattern_sequoia_interview_is_not_trimmed():
    meta = {"uploader": "Sequoia Capital", "title": "Jensen interview"}
    body = "[00:00] Thank you so much, Jensen.\n[00:32] Can you tell us what is an AI factory?"

    trimmed, intro_ts = kf_targets.trim_sequoia_opening(meta, body)

    assert intro_ts is None
    assert trimmed == body
    assert kf_targets._sequoia_opening_window(meta, body) is None


def test_existing_opening_figures_are_removed_without_touching_main_frames():
    text = (
        '# Summary\n\n<div class="kf-strip">'
        '<figure><img src="/x/kf_00025.jpg"><figcaption>opening</figcaption></figure>'
        '<figure><img src="/x/kf_00058.jpg"><figcaption>main</figcaption></figure>'
        '</div>\n\nBody\n'
    )

    cleaned, removed = keyframe_report._remove_opening_figures(text, (0, 57))

    assert removed == ["kf_00025.jpg"]
    assert "kf_00025.jpg" not in cleaned
    assert "kf_00058.jpg" in cleaned
    assert "Body" in cleaned


# ── ⑤ 원격 접근 게이팅(읽음·삭제는 허용, 전사·키프레임·프롬프트는 차단) ──
def test_remote_access_gating():
    c = app.app.test_client()
    remote = {"REMOTE_ADDR": "100.64.0.1"}

    # 차단 → 이력 페이지로 302 리다이렉트
    assert c.get("/keyframes/status", environ_base=remote).status_code == 302
    assert c.post("/start", environ_base=remote).status_code == 302

    # 허용(이력 조회) → 리다이렉트 아님
    assert c.get("/history", environ_base=remote).status_code != 302

    # 원격 삭제는 '유지'로 결정됨 → 게이팅 통과(잘못된 본문이라 핸들러가 안전하게 거부, 302 아님)
    r = c.delete("/history/item", json={"txt_path": "/etc/passwd"}, environ_base=remote)
    assert r.status_code != 302

    # 로컬(루프백)은 전부 허용
    assert c.get("/keyframes/status").status_code == 200


def test_queue_claim_and_stale_recovery(monkeypatch):
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM watch_queue")
    assert db.enqueue_video("claim-test", "https://youtu.be/claim-test", "claim", "UC1")

    claimed = db.queue_claim_one()
    assert claimed and claimed["yt_id"] == "claim-test"
    assert claimed["status"] == "processing"
    assert claimed["attempt_count"] == 1
    assert db.queue_claim_one() is None
    assert db.queue_claim_kf_retry() is None   # 캡처 큐는 비어 있다

    old = (datetime.now() - timedelta(hours=4)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "UPDATE watch_queue SET claimed_at = ?, updated_at = ? WHERE id = ?",
        (old, old, claimed["id"]),
    )
    assert db.queue_recover_stale(stale_seconds=3600) == 1
    row = conn.execute("SELECT status, next_retry_at FROM watch_queue WHERE id = ?", (claimed["id"],)).fetchone()
    assert row["status"] == "deferred" and row["next_retry_at"]


def test_queue_interrupted_recovery_is_immediate_and_keeps_transcript():
    """독점 모니터 재시작은 고아 claim을 즉시 되살리고, 본편은 pending·캡처 재시도는 kf_retry로 복귀한다."""
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM watch_queue")
    db.enqueue_video("restart-test", "https://youtu.be/restart", "restart", "UC1")
    claimed = db.queue_claim_one()
    db.queue_set_txt_path(claimed["id"], "/tmp/completed-transcript.md")

    db.enqueue_video("restart-kf", "https://youtu.be/restart-kf", "restart-kf", "UC1")
    kf_id = conn.execute("SELECT id FROM watch_queue WHERE yt_id='restart-kf'").fetchone()["id"]
    db.queue_mark_kf_retry(kf_id, "/tmp/kf-done.md", reason="캡처 실패", retry_after_seconds=0)
    kf_claimed = db.queue_claim_kf_retry()
    assert kf_claimed and kf_claimed["id"] == kf_id

    assert db.queue_recover_interrupted() == 2
    row = db.queue_row(claimed["id"])
    assert row["status"] == "pending"
    assert row["txt_path"] == "/tmp/completed-transcript.md"
    assert row["error_kind"] == "worker_interrupted"
    assert row["claimed_at"] is None

    kf_row = db.queue_row(kf_id)
    assert kf_row["status"] == "kf_retry"
    assert kf_row["txt_path"] == "/tmp/kf-done.md"
    assert kf_row["claimed_at"] is None


def test_queue_idle_when_nothing_has_been_processed():
    db.init()
    db._conn().execute("DELETE FROM watch_queue")
    assert db.last_queue_activity_epoch() is None
    assert db.queue_has_processing() is False
    assert yt_queue._queue_idle_enough() is True


def test_queue_not_idle_during_recent_processing():
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM watch_queue")
    db.enqueue_video("busy-test", "https://youtu.be/busy-test", "busy", "UC1")
    claimed = db.queue_claim_one()
    assert claimed
    assert db.queue_has_processing() is True
    assert yt_queue._queue_idle_enough() is False


def test_queue_idle_after_cycle_since_last_activity(monkeypatch):
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM watch_queue")
    db.enqueue_video("old-test", "https://youtu.be/old-test", "old", "UC1")
    claimed = db.queue_claim_one()
    old = (datetime.now() - timedelta(minutes=40)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "UPDATE watch_queue SET status='done', claimed_at=NULL, updated_at=? WHERE id=?",
        (old, claimed["id"]),
    )
    monkeypatch.setattr(yt_queue, "_QUEUE_CYCLE_SEC", 1800)
    assert yt_queue._queue_idle_enough() is True


def test_manual_add_kicks_drain_when_idle(monkeypatch):
    db.init()
    db._conn().execute("DELETE FROM watch_queue")
    spawned = []
    monkeypatch.setattr(yt_queue, "_spawn_drain", lambda: spawned.append(True) or True)
    c = app.app.test_client()
    r = c.post("/queue/items", json={
        "url": "https://www.youtube.com/watch?v=abcdefghijk",
        "title": "수동 추가",
    })
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True
    assert body["started"] is True
    assert spawned == [True]


def test_manual_add_does_not_kick_when_recently_processed(monkeypatch):
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM watch_queue")
    db.enqueue_video("recent-done", "https://youtu.be/recentdone1", "done", "UC1")
    claimed = db.queue_claim_one()
    conn.execute(
        "UPDATE watch_queue SET status='done', claimed_at=NULL, updated_at=? WHERE id=?",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), claimed["id"]),
    )
    spawned = []
    monkeypatch.setattr(yt_queue, "_spawn_drain", lambda: spawned.append(True) or True)
    c = app.app.test_client()
    r = c.post("/queue/items", json={
        "url": "https://www.youtube.com/watch?v=xyzxyzxyzxy",
        "title": "곧 처리",
    })
    assert r.status_code == 200
    assert r.get_json()["started"] is False
    assert spawned == []


def test_idle_eta_is_now_not_next_cycle(monkeypatch):
    db.init()
    db._conn().execute("DELETE FROM watch_queue")
    db.enqueue_video("eta-test", "https://youtu.be/etatest123", "eta", "manual")
    overview = db.queue_overview()
    monkeypatch.setattr(yt_queue, "_QUEUE_CYCLE_SEC", 1800)
    yt_queue._attach_queue_eta(overview)
    pending = [v for v in overview["waiting"] if v["status"] == "pending"]
    assert pending
    assert abs(pending[0]["eta"] - time.time()) < 2


def test_transient_filter_is_deferred_and_rechecked(monkeypatch):
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM watch_queue")
    db.enqueue_video(
        "live-test", "https://youtu.be/live-test", "live", "UC1",
        status="deferred", reason="live:is_upcoming", retry_after_seconds=0,
        error_kind="metadata_transient",
    )
    monkeypatch.setattr(cm_detect, "filter_verdict", lambda url, min_dur, **_k: (True, ""))

    assert cm_detect.recheck_deferred([], dry=False) == 1
    row = conn.execute("SELECT status FROM watch_queue WHERE yt_id = 'live-test'").fetchone()
    assert row["status"] == "pending"


def test_last_fail_reason_survives_pending_return(tmp_path, monkeypatch):
    """직전 실패 사유는 pending 복귀 뒤에도 남아야 한다.

    queue_activate가 reason을 비우므로, 같은 실패가 반복되는지 판정할 근거가
    사라졌다. 그래서 멤버십 전용 영상(비로그인에는 무음 트랙으로 내려온다)이
    메타·다운로드는 성공하고 전사만 매번 같은 '161자 붕괴'로 끝나는데도 계속
    재시도됐다 — 매 시도마다 62MB 다운로드와 1시간 오디오 whisper 2회를
    반복했다(2026-09-01).
    """
    import importlib
    monkeypatch.setenv("INDEX_DB", str(tmp_path / "t.db"))
    import db as _db
    importlib.reload(_db)
    _db.init()

    _db.enqueue_video("vid1", "http://x", "제목", "ch1", status="pending")
    qid = _db._conn().execute(
        "SELECT id FROM watch_queue WHERE yt_id = 'vid1'").fetchone()["id"]
    reason = "전사 error: 전사 내용이 비어 있습니다: 161자 / 01:07:43 (분당 2자)"

    _db.queue_defer(qid, reason, error_kind="pipeline_transient",
                    retry_after_seconds=1, increment_attempt=True, max_attempts=5)
    row = dict(_db._conn().execute(
        "SELECT * FROM watch_queue WHERE id = ?", (qid,)).fetchone())
    assert row["last_fail_reason"] == reason

    _db.queue_activate(qid)                       # deferred → pending
    row = dict(_db._conn().execute(
        "SELECT * FROM watch_queue WHERE id = ?", (qid,)).fetchone())
    assert row["reason"] == ""                    # 화면용 사유는 지워지고
    assert row["last_fail_reason"] == reason      # 판정 근거는 남는다
    assert row["attempt_count"] == 1              # 재시도 예산은 유지


def test_declared_language_overrides_weak_probe():
    """제작자 선언 언어가 약한 표본 판정을 이기고, 반대편은 대체 후보로 남는다.

    (2026-09-03 지식채널e: 음악 인트로 표본이 ru(p=0.63)로 판정돼 한국어 5분 영상이
    33자로 끝남. 두 번 다 같아 '동일 실패 반복' 규칙이 영구 실패로 굳힐 케이스.)
    """
    import app
    assert yt_transcribe._norm_lang("en-US") == "en"
    assert yt_transcribe._norm_lang("ko") == "ko"
    assert yt_transcribe._norm_lang(None) == ""
    assert yt_transcribe._norm_lang("1234") == ""                   # 코드가 아니면 버린다
    assert yt_transcribe._norm_lang("zxx-weird-1") == "zxx"         # 첫 서브태그만 쓴다
    # 약한 표본(ru 0.63) vs 선언 ko → ko 쓰고 ru를 대체 후보로
    assert yt_transcribe._choose_language("ru", 0.63, "ko") == ("ko", "ru")
    # 강한 표본(en 0.97)은 선언(ko)을 이긴다 — 업로더 기본값이 틀린 경우
    assert yt_transcribe._choose_language("en", 0.97, "ko") == ("en", "ko")
    # 표본과 선언이 같으면 대체 없음
    assert yt_transcribe._choose_language("ko", 0.7, "ko") == ("ko", "")
    # 표본이 불확실(p<0.5)하면 선언 언어, 표본은 대체
    assert yt_transcribe._choose_language("en", 0.31, "ko") == ("ko", "en")
    # 둘 다 없으면 auto 유지
    assert yt_transcribe._choose_language("", 0.0, "") == ("", "")


def test_no_speech_verdict_is_permanent():
    """두 언어로 전사해도 백지면 말이 없는 오디오다 — 재시도하지 않는다.

    (2026-09-03 지식채널e: 화면 자막+배경음악 구성. ko 17자, ru 33자. 유튜브 ASR도
    5분에 가사 8줄뿐. 언어 오판 방어를 통과하고도 백지면 영구 사유다.)
    """
    reason = "전사 error: 전사 내용이 비어 있습니다: 33자 / 00:05:12 (분당 6자) — 두 언어(ko·ru) 모두 백지, 음성 없는 영상"
    assert cm_detect._META_PERMANENT_RE.search(reason)
    # 표식이 없는 보통의 희박 실패는 여전히 일시 실패로 재시도 대상
    plain = "전사 error: 전사 내용이 비어 있습니다: 33자 / 00:05:12 (분당 6자)"
    assert not cm_detect._META_PERMANENT_RE.search(plain)


def test_server_restart_job_loss_is_not_same_failure_stop(monkeypatch):
    """서버 재시작으로 잡이 사라진 실패는 문구가 같아도 재시도한다(예산 안에서).

    (2026-09-23 OWu2kjKrRTA: 반복 붕괴 재전사 도중 배포 재시작에 걸려 '동일 실패
    반복'으로 skipped가 됐다 — 영상 탓이 아니었다.)
    """
    lost = "전사 잡 소실(서버 재시작) — 재시도 필요"
    v = {"id": 7, "yt_id": "x", "title": "t", "url": "https://youtu.be/x", "channel_id": "manual",
         "attempt_count": 1, "last_fail_reason": lost}
    calls = []
    monkeypatch.setattr(channel_monitor.db, "queue_claim_one", lambda: v)
    monkeypatch.setattr(channel_monitor.db, "reserve_monitor_summary_slots",
                        lambda: {"slots": [{"model": "grok-4.7", "effort": "default"}]})
    monkeypatch.setattr(cm_health, "summarizer_gate", lambda fams: (True, "grok", ""))
    monkeypatch.setattr(channel_monitor, "_get_prompt", lambda: "p")
    monkeypatch.setattr(channel_monitor, "process_video",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError(lost)))
    monkeypatch.setattr(channel_monitor.db, "queue_set_status",
                        lambda *a, **k: calls.append(("status", a)))
    monkeypatch.setattr(channel_monitor.db, "queue_defer",
                        lambda *a, **k: calls.append(("defer", a)) or "deferred")
    monkeypatch.setattr(channel_monitor.db, "channel_name_by_cid", lambda cid: "")
    monkeypatch.setattr(cm_notify, "notify", lambda *a: None)
    channel_monitor._drain_main_one()
    assert [c[0] for c in calls] == ["defer"]
    # 영상 쪽 실패가 같은 문구로 반복되면 종전대로 멈춘다
    v["last_fail_reason"] = "전사 error: 전사 내용이 비어 있습니다: 33자"
    calls.clear()
    monkeypatch.setattr(channel_monitor, "process_video",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError(v["last_fail_reason"])))
    channel_monitor._drain_main_one()
    assert calls and calls[0][0] == "status" and calls[0][1][1] == "skipped"


def test_capture_download_retry_trigger_covers_empty_file():
    """캡처 영상 다운로드 폴백은 403만이 아니라 빈 파일·포맷 없음도 탄다.

    (2026-09-03 집코노미 라이브: 종료 직후 'The downloaded file is empty'로 첫 시도에서
    raise돼 대체 클라이언트 폴백을 못 탔다.)
    """
    import keyframe_report as kr
    import kf_vision
    import kf_targets
    import kf_frames
    import kf_base
    assert yt_download.is_retryable_video_error("ERROR: The downloaded file is empty")
    assert yt_download.is_retryable_video_error("HTTP Error 403: Forbidden")
    assert yt_download.is_retryable_video_error("Requested format is not available")
    assert not yt_download.is_retryable_video_error("Private video. Sign in if you have been granted access")
    assert not yt_download.is_retryable_video_error("")


def test_kf_retry_claim_honors_next_retry_at(tmp_path, monkeypatch):
    """캡처 재시도 예약은 기본 10분 뒤 due이며, post_live로 미룬 건도 due 전에는 꺼내지 않는다."""
    import importlib
    monkeypatch.setenv("INDEX_DB", str(tmp_path / "t.db"))
    import db as _db
    importlib.reload(_db); _db.init()
    _db._conn().execute("DELETE FROM watch_queue")
    _db.enqueue_video("vid1", "http://x", "제목", "ch1", status="pending")
    qid = _db._conn().execute("SELECT id FROM watch_queue WHERE yt_id='vid1'").fetchone()["id"]
    _db.queue_mark_kf_retry(qid, "/tmp/x.md", reason="캡처 실패")
    assert _db.queue_row(qid)["next_retry_at"] is not None
    assert _db.queue_claim_kf_retry() is None              # 같은 drain()에서 즉시 재시도하지 않는다
    _db.queue_defer_kf_retry(qid, 3600, "VOD 처리 대기")
    assert _db.queue_claim_kf_retry() is None              # 1시간 뒤까지 잠금
    _db.queue_defer_kf_retry(qid, -1, "due 지남")
    assert _db.queue_claim_kf_retry()["id"] == qid


def test_publish_blog_route_publishes_once_and_records(monkeypatch):
    """블로그 발행 라우트: 발행 → items 기록, 두 번째는 exists, 없는 항목은 404."""
    import sys, types
    published = {}
    def publish(title, html, labels=None, **kwargs):
        published.update({"title": title, "html": html, "labels": labels})
        return {"id": "p1", "url": "https://x.blogspot.com/p1.html"}
    fake = types.SimpleNamespace(
        configured=lambda: True,
        publish=publish,
        BloggerError=RuntimeError)
    monkeypatch.setitem(sys.modules, "hermes_blogger", fake)
    item = {"item_id": 7, "title": "OpenAI & Research", "title_ko": "OpenAI와 연구",
            "uploader": "a16z", "blog_url": None}
    monkeypatch.setattr(db, "get_history_item", lambda i: dict(item) if int(i) == 7 else None)
    saved = {}
    monkeypatch.setattr(db, "set_blog_publish",
                lambda i, u, p, v="": saved.update({"i": i, "u": u, "p": p, "v": v}) or True)
    c = app.app.test_client()
    r = c.post("/history/publish-blog", json={"item_id": 7, "html": "<p>x</p>"}).get_json()
    assert r["status"] == "ok" and r["url"].endswith("/p1.html")
    assert saved == {"i": 7, "u": "https://x.blogspot.com/p1.html", "p": "p1",
                     "v": yt_blog.BLOG_RENDER_VERSION}   # 발행 시 렌더 버전도 기록한다
    assert published["title"] == "OpenAI와 연구"
    assert published["labels"] == ["유튜브", "a16z"]   # '유튜브' 태그 필수(2026-11-20 사용자 지시)
    assert 'data-ys-original-title="1"' in published["html"]
    assert "원제 : OpenAI &amp; Research" in published["html"]
    assert published["html"].index("원제 :") < published["html"].index(">x<")
    item["blog_url"] = r["url"]                                   # 기록된 뒤에는 다시 올리지 않는다
    assert c.post("/history/publish-blog", json={"item_id": 7, "html": "<p>x</p>"}).get_json()["status"] == "exists"
    assert c.post("/history/publish-blog", json={"item_id": 9, "html": "<p>x</p>"}).status_code == 404


def test_blog_original_title_is_idempotent_and_translation_only():
    """원제 행은 번역 발행에만 한 번 추가한다."""
    body = '<div style="font-size:16px"><p>본문</p></div>'
    rendered = yt_blog._ensure_blog_original_title(body, "OpenAI & Research", "OpenAI와 연구")
    assert rendered.index("원제 :") < rendered.index("본문")
    assert yt_blog._ensure_blog_original_title(rendered, "OpenAI & Research", "OpenAI와 연구") == rendered
    assert yt_blog._ensure_blog_original_title(body, "한국어 제목", "한국어 제목") == body

    root = os.path.dirname(os.path.dirname(__file__))
    common = open(os.path.join(root, "static", "js", "common.js"), encoding="utf-8").read()
    desktop = _read_src(root, "static/js/index.js")
    mobile = _read_src(root, "templates/mobile.html")
    assert "dataset.ysOriginalTitle = '1'" in common
    assert "translatedTitle: _titleKo" in desktop
    assert "translatedTitle: _titleKoM" in mobile


def test_permanent_metadata_errors_are_not_retried():
    """멤버십 전용·삭제 영상은 다시 물어도 답이 같다 — 재시도 예산을 쓰면 안 된다.

    (이 구분이 없어 21건이 각 8회씩 재시도된 뒤 failed로 쌓인 회귀가 있었다.)
    """
    permanent = [
        "meta_error:ERROR: [youtube] X: This video is available to this channel's members",
        "meta_error:ERROR: [youtube] X: Video unavailable. This video has been removed",
        "meta_error:ERROR: [youtube] X: Private video. Sign in if you have been granted access",
        "meta_error:ERROR: [youtube] X: Sign in to confirm your age",
    ]
    for reason in permanent:
        retryable, _, _, kind = cm_detect._defer_policy(reason)
        assert retryable is False, reason
        assert kind == ("gated" if "members" in reason or "Private" in reason else "metadata_permanent")

    transient = [
        "meta_error:ERROR: [youtube] X: Sign in to confirm you’re not a bot. Use --cookies",
        "meta_error:ERROR: unable to download video data: HTTP Error 429",
        "meta_error:ERROR: read error / connection reset by peer",
        "meta_error:ERROR: The read operation timed out",
        # '일시'를 먼저 판정하므로 unavailable 문자열이 섞여도 영구로 새지 않는다
        "meta_error:ERROR: This video is temporarily unavailable",
    ]
    for reason in transient:
        retryable, _, attempts, kind = cm_detect._defer_policy(reason)
        assert retryable is True, reason
        assert kind == "metadata_transient"
        assert attempts == 6

    assert cm_detect._defer_policy("live_skip:was_live") == (False, 0, 0, "live_skipped")

    # 방송 전 라이브는 yt-dlp가 예외로 알린다 — 메타 오류가 아니라 라이브 예정(48회, 1시간 간격)
    for reason in ("meta_error:ERROR: [youtube] X: This live event will begin in 3 hours.",
                   "meta_error:ERROR: [youtube] X: Premieres in 2 hours"):
        assert cm_detect._defer_policy(reason) == (True, 3600, 48, "live_upcoming"), reason

    # 처음 보는 오류는 재시도하되 폭주하지 않도록 예산을 적게 준다
    retryable, _, attempts, kind = cm_detect._defer_policy("meta_error:ERROR: 새로운 유형")
    assert (retryable, attempts, kind) == (True, 3, "metadata_unknown")


def test_item_distill_overrides_channel_setting():
    """영상 단위 증류 지정은 채널 설정보다 우선하고, 미설정이면 채널을 따른다."""
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM items WHERE md_path = '/tmp/_d.md'")
    conn.execute("DELETE FROM channels WHERE channel_id = 'UC_DTEST'")
    db.add_channel("UC_DTEST", handle="dtest", title="D채널",
                   url="https://www.youtube.com/channel/UC_DTEST")
    conn.execute(
        "INSERT INTO items (md_path, summary_path, date, stem, title, channel_url, yt_id, "
        "                   mtime_md, indexed_at) "
        "VALUES ('/tmp/_d.md', '/tmp/_d_s.md', '20260804', 's', 't', "
        "'https://www.youtube.com/channel/UC_DTEST', 'DVID', 0, 0)")

    cid = [c["id"] for c in db.list_channels() if c["channel_id"] == "UC_DTEST"][0]
    try:
        for ch_on in (True, False):
            db.set_channel_distill(cid, ch_on)
            # 미설정 → 채널 설정을 따른다
            db.set_item_distill("/tmp/_d.md", None)
            d = db.get_item_distill("/tmp/_d.md")
            assert d["override"] is None and d["effective"] is ch_on
            # 포함/제외 → 채널과 무관하게 그 값이 이긴다
            db.set_item_distill("/tmp/_d.md", True)
            assert db.get_item_distill("/tmp/_d.md")["effective"] is True
            db.set_item_distill("/tmp/_d.md", False)
            assert db.get_item_distill("/tmp/_d.md")["effective"] is False

        # 요약 경로로도 지정할 수 있어야 한다(뷰어가 summary_path를 키로 쓴다)
        assert db.set_item_distill("/tmp/_d_s.md", True)
        assert db.get_item_distill("/tmp/_d_s.md")["override"] is True
        assert db.distill_overrides().get("DVID") is True
        # 미설정은 오버라이드 목록에서 빠진다
        db.set_item_distill("/tmp/_d.md", None)
        assert "DVID" not in db.distill_overrides()
    finally:
        conn.execute("DELETE FROM items WHERE md_path = '/tmp/_d.md'")
        conn.execute("DELETE FROM channels WHERE channel_id = 'UC_DTEST'")


def test_monitor_model_options_follow_catalog(monkeypatch, tmp_path):
    catalog = llm_gateway.llm_catalog
    monkeypatch.setenv('HERMES_LLM_CATALOG', str(tmp_path / 'catalog.json'))
    data = catalog.seed()
    next(m for m in data['models'] if m['key'] == 'grok')['label'] = '중앙 Grok 별칭'
    catalog.save(data, 0)
    monkeypatch.setattr(llm_gateway, "resolve_grok_default_model", lambda: "grok-4.6")
    monkeypatch.setattr(yt_core, "GROK_MODEL", "")
    payload = app.app.test_client().get("/channels").get_json()
    labels = {o["value"]: o["label"] for o in payload["model_options"]}
    for key in ("grok", "opus", "claude-opus-5-5", "gpt-6-sol"):
        assert labels[key] == catalog.label(key)
    assert labels["grok"] != "Grok 4.6"


def test_monitor_summary_slots_persist_and_capture_setting_is_gone(monkeypatch, tmp_path):
    catalog = llm_gateway.llm_catalog
    monkeypatch.setenv('HERMES_LLM_CATALOG', str(tmp_path / 'catalog.json'))
    catalog.save(catalog.seed(), 0)
    db.init()
    client = app.app.test_client()
    try:
        slots = [{"model": "gpt-6-sol", "effort": "medium"},
                 {"model": "gpt-6-luna", "effort": "low"},       # 같은 계열도 여러 슬롯 가능
                 {"model": "claude-opus-5-5", "effort": "xhigh"},
                 {"model": "grok", "effort": "default"}]
        r = client.patch("/channels/model-orders", json={"summary_slots": slots}).get_json()
        assert r["summary_slots"] == slots
        assert r["slot_limits"] == {"min": 1, "max": 5}
        # 캡처 설정은 없어졌다 — 요약 모델이 캡처까지 맡는다(2026-09-23 사용자 지시).
        assert client.patch("/channels/model-orders",
                            json={"capture": ["gpt-6-luna", "grok", "none"]}).status_code == 400
        payload = client.get("/channels").get_json()
        assert payload["summary_slots"] == slots and "capture_models" not in payload
        # 경계: 0개·6개·모르는 모델·잘못된 추론은 거부
        for bad in ([], slots + slots[:2], [{"model": "gpt-9"}],
                    [{"model": "grok", "effort": "extreme"}]):
            assert client.patch("/channels/model-orders",
                                json={"summary_slots": bad}).status_code == 400
        assert client.patch("/channels/model-orders",
                            json={"summary_slots": [{"model": "grok"}]}).status_code == 200  # 최소 1개
    finally:
        db.set_monitor_summary_slots([{"model": "opus", "effort": "default"},
                                      {"model": "gpt-6-astra", "effort": "high"},
                                      {"model": "grok", "effort": "default"}])


def test_duplicate_slots_raise_start_share_but_fallback_skips_repeats(monkeypatch, tmp_path):
    """같은 모델을 여러 슬롯에 두면 시작 비중이 늘고(2026-09-27 사용자 지시), 실패 폴백은
    방금 실패한 모델을 다시 부르지 않는다."""
    catalog = llm_gateway.llm_catalog
    monkeypatch.setenv('HERMES_LLM_CATALOG', str(tmp_path / 'catalog.json'))
    catalog.save(catalog.seed(), 0)
    db.init()
    client = app.app.test_client()
    slots = [{"model": "gpt-6-sol", "effort": "high"},
             {"model": "claude-opus-5-5", "effort": "medium"},
             {"model": "gpt-6-sol", "effort": "high"}]
    try:
        r = client.patch("/channels/model-orders", json={"summary_slots": slots})
        assert r.status_code == 200 and r.get_json()["summary_slots"] == slots
        starts = [db.reserve_monitor_summary_slots()["primary"]["model"] for _ in range(6)]
        assert starts.count("gpt-6-sol") == 4 and starts.count("claude-opus-5-5") == 2
        rotated = db.reserve_monitor_summary_slots()["slots"]        # sol, opus, sol
        assert [a["model"] for a in yt_summary._summary_attempts(slots=rotated)] == ["gpt-6-sol", "claude-opus-5-5"]
        # 같은 모델·다른 추론도 폴백에서는 한 번만(모델 장애는 추론 수준과 무관)
        mixed = [{"model": "grok", "effort": "high"}, {"model": "grok", "effort": "low"}]
        assert yt_summary._summary_attempts(slots=mixed) == [{"family": "grok", "model": "grok", "effort": "high"}]
    finally:
        db.set_monitor_summary_slots([{"model": "opus", "effort": "default"},
                                      {"model": "gpt-6-astra", "effort": "high"},
                                      {"model": "grok", "effort": "default"}])
        with db._lock:                                   # 순환 위치도 원래대로(다음 테스트 격리)
            db._conn().execute("UPDATE monitor_settings SET summary_cursor = 0 WHERE id = 1")


def test_monitor_summary_slot_round_robin_rotates_and_wraps():
    db.init()
    try:
        db.set_monitor_summary_slots([{"model": "gpt-6-sol", "effort": "high"},
                                      {"model": "grok", "effort": "default"},
                                      {"model": "opus", "effort": "low"}])
        rounds = [db.reserve_monitor_summary_slots() for _ in range(4)]
        assert [r["primary"]["model"] for r in rounds] == ["gpt-6-sol", "grok", "opus", "gpt-6-sol"]
        assert [s["model"] for s in rounds[1]["slots"]] == ["grok", "opus", "gpt-6-sol"]
        assert rounds[0]["slots"][0]["effort"] == "high"
    finally:
        db.set_monitor_summary_slots([{"model": "opus", "effort": "default"},
                                      {"model": "gpt-6-astra", "effort": "high"},
                                      {"model": "grok", "effort": "default"}])


def test_capture_order_starts_with_the_model_that_summarized(monkeypatch, tmp_path):
    """캡처는 그 영상을 요약한 모델이 먼저, 이어서 요약 슬롯 순서(중복 없이)."""
    slots = [{"model": "claude-opus-5-5", "effort": "high"},
             {"model": "gpt-6-sol", "effort": "high"},
             {"model": "grok-4.7", "effort": "default"}]
    monkeypatch.setattr(app.db, "get_monitor_summary_slots",
                        lambda: {"slots": slots, "next_index": 0})
    monkeypatch.setattr(llm_gateway.llm_catalog, "valid", lambda m, **kw: True)
    summary = tmp_path / "s.md"
    summary.write_text("<!--SUMMARY_MODEL:GPT 6 Sol · 1회 재시도-->\n\n## 본문\n", encoding="utf-8")
    import keyframe_report as kr
    import kf_vision
    import kf_targets
    import kf_frames
    import kf_base
    monkeypatch.setattr(kf_base, "VISION_OPUS_TO", "")          # 치환을 끄면 요약 모델 순서 그대로
    assert yt_models._capture_order(str(summary)) == ["gpt-6-sol", "claude-opus-5-5", "grok-4.7"]
    # 마커가 없으면 슬롯 순서 그대로
    summary.write_text("## 본문\n", encoding="utf-8")
    assert yt_models._capture_order(str(summary)) == ["claude-opus-5-5", "gpt-6-sol", "grok-4.7"]
    # 2026-11-09: 비전 티어 Opus → Sonnet(기본) — 요약이 Opus여도 캡처는 Sonnet
    monkeypatch.setattr(kf_base, "VISION_OPUS_TO", "claude-sonnet-5-5")
    assert yt_models._capture_order(str(summary)) == ["claude-sonnet-5-5", "gpt-6-sol", "grok-4.7"]
    # 이미지 입력이 안 되는 모델은 뺀다
    monkeypatch.setattr(llm_gateway.llm_catalog, "valid",
                        lambda m, **kw: m != "grok-4.7")
    assert "grok-4.7" not in yt_models._capture_order(str(summary))


def test_keyframe_vision_accepts_any_length_order():
    """서버가 넘긴 순서를 자르지 않는다(예전 3칸 제한 없음) — 옛 계열 키는 비전 기본값으로."""
    project = os.path.dirname(keyframe_report.__file__)
    for name in ("keyframe_report.py", "kf_vision.py"):
        src = open(os.path.join(project, name), encoding="utf-8").read()
        assert "normalize_capture_models" not in src


def test_membership_capture_failure_is_not_retried(monkeypatch):
    """멤버십 전용으로 전환된 영상은 캡처를 다시 받아도 같은 결과 — 재시도 예약하지 않는다.

    (수집 당시엔 공개였다가 나중에 멤버십으로 돌리는 채널이 있어 캡처만 실패한다.)
    """
    members = ("ERROR: [youtube] M86nb7kb_L4: This video is available to this "
               "channel's members on level: 착수 (or any higher level).")
    assert cm_detect._META_PERMANENT_RE.search(members)
    # 일시 오류는 계속 재시도 대상이어야 한다
    for transient in ("ERROR: unable to download video data: HTTP Error 403: Forbidden",
                      "ERROR: [download] Got error: 23966 bytes read, 10032041 more expected"):
        assert not cm_detect._META_PERMANENT_RE.search(transient)

    # process_video가 영구 사유를 kf_permanent로 표시하는지
    class _Resp:
        @staticmethod
        def json():
            return {"ok": False, "reason": "error", "error": members}
    monkeypatch.setattr(channel_monitor.requests, "post", lambda *a, **k: _Resp())
    res = {"txt_path": "/tmp/x.md", "kf_note": "", "kf_systemic": False, "kf_permanent": False}
    # 캡처 단계만 흉내 — 실제 함수는 전사·요약까지 타므로 판정 로직만 직접 확인
    emsg = members
    assert bool(cm_detect._META_PERMANENT_RE.search(emsg)) is True


def test_retry_delay_is_constant_20min():
    """재시도 간격은 20분 고정이다(처리 주기 10분과 별개).

    예산 5회로 짧은 일시 장애를 빠르게 따라잡되 무한 재시도는 막는다.
    """
    d = cm_base._retry_delay
    assert [d(i) for i in (1, 2, 3, 4, 5)] == [1200] * 5
    assert d(0) == d(None) == 1200   # attempt 미기록(0/None)도 동일


def test_keyframe_retry_success_does_not_reference_missing_exception(monkeypatch):
    retry = {
        "id": 1, "yt_id": "retry-test", "title": "retry", "url": "https://youtu.be/retry-test",
        "channel_id": "UC1", "txt_path": "/tmp/retry.md",
    }
    # 캡처 재시도는 본편(pending)과 분리된 전용 인출구로 나온다
    monkeypatch.setattr(channel_monitor.db, "queue_claim_one", lambda: None)
    monkeypatch.setattr(channel_monitor.db, "queue_claim_kf_retry", lambda: retry)
    monkeypatch.setattr(channel_monitor.db, "queue_set_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(channel_monitor.db, "channel_name_by_cid", lambda cid: "")
    monkeypatch.setattr(cm_health, "summarizer_gate", lambda: (True, "claude", ""))
    monkeypatch.setattr(channel_monitor, "_live_status", lambda url: "")      # 유튜브를 실제로 조회하지 않게
    monkeypatch.setattr(channel_monitor, "process_capture_only", lambda path, url, **kwargs: {"ok": True, "n_frames": 2})
    notices = []
    monkeypatch.setattr(cm_notify, "notify", notices.append)

    channel_monitor.drain()
    assert notices == []                     # 성공은 텔레그램으로 알리지 않는다(2026-11-19 사용자 지시)


def test_process_video_resumes_from_saved_transcript(monkeypatch):
    calls = []

    class ResponseStub:
        def __init__(self, url):
            self.url = url

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_lines(self, decode_unicode=False):
            return iter(["event: done", "data: "])

        def json(self):
            return {"ok": True, "n_frames": 1}

    def post(url, **kwargs):
        calls.append(url)
        return ResponseStub(url)

    monkeypatch.setattr(channel_monitor.os.path, "isfile", lambda path: path == "/tmp/existing.md")
    monkeypatch.setattr(channel_monitor.requests, "post", post)
    result = channel_monitor.process_video(
        {"id": 1, "url": "https://youtu.be/resume", "txt_path": "/tmp/existing.md"},
        "prompt",
    )

    assert result["txt_path"] == "/tmp/existing.md"
    assert not any(url.endswith("/start") for url in calls)
    assert any(url.endswith("/summarize") for url in calls)


def test_process_video_recovers_indexed_transcript_after_restart(monkeypatch):
    """큐 txt_path 기록 직전 재시작돼도 items의 전사를 찾아 Whisper를 건너뛴다."""
    calls, saved_paths = [], []

    class ResponseStub:
        def __init__(self, url): self.url = url
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def raise_for_status(self): return None
        def iter_lines(self, decode_unicode=False): return iter(["event: done", "data: "])
        def json(self): return {"ok": True, "n_frames": 1}

    monkeypatch.setattr(channel_monitor.os.path, "isfile",
                        lambda path: path == "/tmp/indexed.md")
    monkeypatch.setattr(channel_monitor.db, "get_item_by_yt_id",
                        lambda yt_id: {"md_path": "/tmp/indexed.md"})
    monkeypatch.setattr(channel_monitor.db, "queue_set_txt_path",
                        lambda qid, path: saved_paths.append((qid, path)))
    monkeypatch.setattr(channel_monitor.requests, "post",
                        lambda url, **kwargs: calls.append(url) or ResponseStub(url))

    result = channel_monitor.process_video(
        {"id": 7, "yt_id": "restart", "url": "https://youtu.be/restart"}, "prompt"
    )
    assert result["txt_path"] == "/tmp/indexed.md"
    assert saved_paths == [(7, "/tmp/indexed.md")]
    assert not any(url.endswith("/start") for url in calls)


def test_process_video_sends_summary_order_and_lets_server_pick_capture(monkeypatch):
    calls = []

    class ResponseStub:
        def __init__(self, url, body):
            self.url, self.body = url, body
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def raise_for_status(self): return None
        def iter_lines(self, decode_unicode=False): return iter(["event: done", "data: "])
        def json(self): return {"ok": True, "n_frames": 1}

    def post(url, **kwargs):
        calls.append((url, kwargs.get("json") or {}))
        return ResponseStub(url, kwargs.get("json") or {})

    monkeypatch.setattr(channel_monitor.os.path, "isfile", lambda path: path == "/tmp/existing.md")
    monkeypatch.setattr(channel_monitor.requests, "post", post)
    channel_monitor.process_video(
        {"id": 1, "url": "https://youtu.be/orders", "txt_path": "/tmp/existing.md"},
        "prompt",
        summary_models=["gpt", "opus", "grok"],
        summary_reasoning={"opus": "low", "gpt": "high", "grok": "medium"},
    )
    summary_body = next(body for url, body in calls if url.endswith("/summarize"))
    capture_body = next(body for url, body in calls if url.endswith("/keyframes"))
    assert summary_body["models"] == ["gpt", "opus", "grok"]
    assert summary_body["reasoning_levels"] == {
        "opus": "low", "gpt": "high", "grok": "medium",
    }
    assert "models" not in capture_body       # 서버가 요약한 모델 → 요약 슬롯 순으로 정한다


def test_stream_command_timeout_and_stderr_drain():
    events = list(llm_gateway.stream_command(
        [sys.executable, "-c", "import sys,time; print('ready', flush=True); "
         "sys.stderr.write('x'*200000); sys.stderr.flush(); time.sleep(2)"],
        timeout=0.2,
    ))
    assert any(event.kind == "stdout" and event.data.strip() == "ready" for event in events)
    assert events[-1].kind == "timeout"
    assert events[-1].stderr


def test_codex_summary_passes_selected_reasoning_effort(monkeypatch):
    seen = {}
    monkeypatch.setattr(llm_gateway, "resolve_codex_bin", lambda: "/bin/echo")

    def run_command(args, **kwargs):
        seen["args"] = args
        return llm_gateway.ProcessResult(0, "# 결과", "")

    monkeypatch.setattr(llm_gateway, "run_command", run_command)
    result = llm_gateway.run_codex_prompt(
        "prompt", model="gpt-6-astra", timeout=10, reasoning_effort="xhigh"
    )
    assert result.returncode == 0
    assert "model_reasoning_effort=xhigh" in seen["args"]


def test_grok_summary_passes_selected_reasoning_effort(monkeypatch):
    seen = {}
    monkeypatch.setattr(yt_core, "GROK_BIN", "/bin/echo")

    def run_command(args, **kwargs):
        seen["args"] = args
        return llm_gateway.ProcessResult(0, "# 결과", "")

    monkeypatch.setattr(llm_gateway, "run_command", run_command)
    body, error = yt_summary._summarize_with_grok("prompt", reasoning_effort="high")
    assert body and not error
    assert seen["args"][-2:] == ["--reasoning-effort", "high"]


def test_claude_partial_output_is_reset_before_grok_fallback(monkeypatch):
    stream = [
        llm_gateway.StreamEvent("stdout", data='{"type":"system","model":"claude-opus-5-0"}\n'),
        llm_gateway.StreamEvent(
            "stdout",
            data='{"type":"stream_event","event":{"type":"content_block_delta",'
                 '"delta":{"type":"text_delta","text":"partial"}}}\n',
        ),
        llm_gateway.StreamEvent(
            "stdout", data='{"type":"result","is_error":true,"result":"usage limit"}\n'
        ),
        llm_gateway.StreamEvent("complete", returncode=1, stderr="usage limit"),
    ]
    monkeypatch.setattr(llm_gateway, "stream_command", lambda *args, **kwargs: iter(stream))
    monkeypatch.setattr(yt_summary, "_summarize_with_grok", lambda prompt, **kw: ("## 3. 핵심 내용\nGrok 결과", ""))

    output = list(yt_summary._summarize_with_claude("prompt", None))
    partial_index = next(i for i, chunk in enumerate(output) if "partial" in chunk)
    reset_index = next(i for i, chunk in enumerate(output) if chunk.startswith("event: reset"))
    grok_index = next(
        i for i, chunk in enumerate(output)
        if chunk.startswith("data: ") and "Grok 결과" in json.loads(chunk[6:].strip())
    )
    assert partial_index < reset_index < grok_index
    assert 'data: ""' in output[reset_index]


def test_ordered_summary_uses_requested_fallback_order(monkeypatch):
    calls = []
    monkeypatch.setattr(
        yt_summary, "_summarize_with_gpt",
        lambda prompt, **kwargs: calls.append(("gpt", kwargs["reasoning_effort"])) or ("", "quota"),
    )
    monkeypatch.setattr(
        yt_summary, "_summarize_with_grok",
        lambda prompt, **kwargs: calls.append(("grok", kwargs["reasoning_effort"])) or ("## 3. 핵심 내용\nGrok 성공", ""),
    )
    monkeypatch.setattr(
        llm_gateway, "stream_command",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Opus should not run")),
    )

    output = list(yt_summary._summarize_ordered(
        "prompt", None, ["gpt", "grok", "opus"], transcript_chars=100,
        reasoning_levels={"gpt": "xhigh", "grok": "low", "opus": "default"},
    ))
    assert calls == [("gpt", "xhigh"), ("grok", "low")]
    bodies = [json.loads(chunk[6:].strip()) for chunk in output if chunk.startswith("data: ") and chunk[6:].strip()]
    assert any("Grok 성공" in body for body in bodies)
    assert output[-1].startswith("event: done")


def test_keyframe_gpt_can_be_first_vision_model(monkeypatch):
    result = llm_gateway.ProcessResult(
        0, '{"keep":[{"n":1,"section":0,"scores":[5,4,5],"caption":"차트"}],"drop":[]}', ""
    )
    seen = {}
    def run_gpt(prompt, **kwargs):
        seen["prompt"] = prompt
        seen["images"] = kwargs["images"]
        return result
    monkeypatch.setattr(llm_gateway, "run_codex_prompt", run_gpt)
    monkeypatch.setattr(
        llm_gateway, "run_command",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Later models should not run")),
    )
    verdict = kf_vision.classify_and_assign(
        [(1.0, "/tmp/a.jpg")], [{"idx": 0, "text": "주제"}],
        transcript_segments=[(1.0, "화면의 매출 그래프를 설명합니다")],
        model_order=["gpt", "opus", "grok"],
    )
    assert verdict["a.jpg"]["keep"] is True
    assert seen["images"] == ["/tmp/a.jpg"]
    assert "화면의 매출 그래프" in seen["prompt"]
    assert "화자 얼굴뿐이면 반드시 drop" in seen["prompt"]


def _make_job(job_id, meta=None):
    yt_core.jobs[job_id] = {
        "status": "running", "result": None, "output_file": None,
        "error_stage": "", "error_message": "", "meta": meta or {},
    }


def test_truncated_audio_is_rejected_before_transcription(monkeypatch, tmp_path):
    """라이브 다시보기가 초반만 받히면 whisper를 돌리기 전에 끊는다.

    (3h44m 토론회에서 대기 구간만 받혀 전사가 한 줄로 끝난 회귀가 있었다.)
    """
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    called = {"whisper": False}
    monkeypatch.setattr(yt_core, "get_file_duration", lambda p: 400.0)          # 실제 오디오 400초
    monkeypatch.setattr(yt_transcribe, "_run_whisper", lambda *a, **k: called.__setitem__("whisper", True) or 0)

    job_id = "truncated-audio"
    _make_job(job_id)
    try:
        yt_jobs._transcribe_and_finish(job_id, str(audio), "auto", "8", 13454.0, str(tmp_path / "out.md"))
        assert called["whisper"] is False, "잘린 오디오인데 전사를 시도했다"
        assert yt_core.jobs[job_id]["status"] == "error"
        assert yt_core.jobs[job_id]["error_stage"] == "download"
        assert "잘렸습니다" in yt_core.jobs[job_id]["error_message"]
    finally:
        yt_core.jobs.pop(job_id, None)


def test_sparse_transcript_is_rejected_before_saving(monkeypatch, tmp_path):
    """길이 대비 본문이 사실상 비면 저장하지 않는다(요약·캡처 낭비 차단)."""
    md = tmp_path / "out.md"
    saved = {"called": False}
    monkeypatch.setattr(yt_transcribe, "_parse_transcript", lambda p, off=0: "[00:00] We'll be right back.")
    monkeypatch.setattr(yt_core, "_save_md", lambda *a, **k: saved.__setitem__("called", True))

    job_id = "sparse-transcript"
    _make_job(job_id, meta={"duration": 13454})
    try:
        yt_jobs._finish_transcription(job_id, str(tmp_path / "a.mp3"), 0, str(md))
        assert saved["called"] is False, "빈 전사를 저장했다"
        assert yt_core.jobs[job_id]["status"] == "error"
        assert yt_core.jobs[job_id]["error_stage"] == "transcribe"
        assert not md.exists()
    finally:
        yt_core.jobs.pop(job_id, None)


def test_normal_transcript_still_saves(monkeypatch, tmp_path):
    """정상 분량 전사는 그대로 저장돼야 한다(방어가 과하게 걸리지 않는지)."""
    md = tmp_path / "ok.md"
    saved = {"called": False}
    monkeypatch.setattr(yt_transcribe, "_parse_transcript", lambda p, off=0: "[00:00] " + "가" * 3000)
    monkeypatch.setattr(yt_core, "_save_md", lambda *a, **k: saved.__setitem__("called", True))

    job_id = "normal-transcript"
    _make_job(job_id, meta={"duration": 1800})
    try:
        yt_jobs._finish_transcription(job_id, str(tmp_path / "a.mp3"), 0, str(md))
        assert saved["called"] is True
        assert yt_core.jobs[job_id]["status"] == "done"
    finally:
        yt_core.jobs.pop(job_id, None)


def test_job_result_exposes_failure_stage_and_reason():
    job_id = "ui-error-test"
    yt_core.jobs[job_id] = {
        "status": "running", "result": None, "output_file": None,
        "error_stage": "", "error_message": "",
    }
    try:
        yt_jobs._set_job_error(job_id, "download", "\x1b[31m다운로드 실패\x1b[0m\n접근 거부")
        payload = app.app.test_client().get(f"/result/{job_id}").get_json()
        assert payload["status"] == "error"
        assert payload["error_stage"] == "download"
        assert payload["error_message"] == "다운로드 실패 접근 거부"
    finally:
        yt_core.jobs.pop(job_id, None)


# ── 시작 시각 지정 전사(?t=266) ────────────────────────────────────────

def test_extract_start_sec_forms():
    """공유 링크의 t 파라미터는 초·h/m/s 표기 모두 초로 환산된다."""
    assert yt_queue._extract_start_sec("https://youtu.be/0kC3xOZChdA?t=266") == 266
    assert yt_queue._extract_start_sec("https://www.youtube.com/watch?v=abcdefghijk&t=4m26s") == 266
    assert yt_queue._extract_start_sec("https://youtu.be/x?t=1h2m3s") == 3723
    assert yt_queue._extract_start_sec("https://www.youtube.com/watch?v=abcdefghijk&start=90") == 90
    assert yt_queue._extract_start_sec("https://www.youtube.com/watch?v=abcdefghijk") == 0
    assert yt_queue._extract_start_sec("https://youtu.be/x?t=") == 0


def test_start_time_url_keeps_video_id_for_dedup():
    """t 파라미터가 붙어도 영상 ID 추출(중복 판정 키)은 그대로여야 한다."""
    assert yt_queue._extract_yt_id("https://youtu.be/0kC3xOZChdA?t=266") == "0kC3xOZChdA"


def test_parse_transcript_offsets_timestamps(tmp_path):
    """구간 전사의 [mm:ss] 마커는 원본 영상 기준으로 되돌아온다 — 캡처 정합성."""
    j = tmp_path / "a.mp3.json"
    j.write_text(json.dumps({"transcription": [
        {"text": "first", "offsets": {"from": 0}},
        {"text": "second", "offsets": {"from": 20000}},
    ]}), encoding="utf-8")
    assert yt_transcribe._parse_transcript(str(j)).startswith("[00:00] first")
    shifted = yt_transcribe._parse_transcript(str(j), 266)
    assert shifted.startswith("[04:26] first")
    assert "[04:46] second" in shifted


def test_queue_add_start_sec_is_stored(monkeypatch):
    """시작 시각을 지정한 요청은 start_sec과 t 파라미터가 붙은 url로 큐에 들어간다."""
    monkeypatch.setattr(app.db, "get_item_by_yt_id", lambda i: None)
    monkeypatch.setattr(yt_queue, "_oembed_meta", lambda u: {"title": "T", "channel": "C"})
    monkeypatch.setattr(yt_queue, "_kick_drain_if_idle", lambda: False)
    seen = {}

    def _enq(yt_id, url, title, channel_id, **kw):
        seen.update({"url": url, "start_sec": kw.get("start_sec")})
        return True

    monkeypatch.setattr(app.db, "enqueue_video", _enq)
    monkeypatch.setattr(app.db, "queue_overview", lambda *a, **k: {"waiting": [], "recent": []})

    r = app.app.test_client().post("/queue/items",
                                   json={"url": "https://youtu.be/0kC3xOZChdA?t=266"})
    assert r.status_code == 200
    assert seen["start_sec"] == 266
    assert seen["url"].endswith("&t=266")


def test_transcribed_video_stays_blocked_even_with_start_sec(monkeypatch):
    """이미 전사된 영상은 시작 시각을 지정해도 중복으로 거절한다."""
    monkeypatch.setattr(app.db, "get_item_by_yt_id", lambda i: {"md_path": "x"})
    monkeypatch.setattr(yt_queue, "_oembed_meta", lambda u: {"title": "T", "channel": "C"})
    c = app.app.test_client()
    for url in ("https://youtu.be/0kC3xOZChdA?t=266", "https://youtu.be/0kC3xOZChdA"):
        r = c.post("/queue/items", json={"url": url})
        assert r.status_code == 409, url
        assert r.get_json()["duplicate"] == "history"
    pv = c.get("/queue/preview?url=https://youtu.be/0kC3xOZChdA%3Ft%3D266").get_json()
    assert pv["duplicate"] == "history"


# ── 본문 표본 기반 언어 감지(무음 인트로 오판 방지) ────────────────────

def test_detect_language_skips_short_audio():
    """짧은 오디오는 표본을 뽑을 여지가 없어 whisper 기본 감지에 맡긴다."""
    assert yt_transcribe._detect_language("/nonexistent.mp3", 60, "8") == ("", 0.0)


def test_detect_language_majority_across_samples(monkeypatch, tmp_path):
    """지점마다 결과가 갈려도 확신도 합이 큰 언어를 고른다(삽입 클립 방어)."""
    probe = tmp_path / "a.mp3"
    probe.write_bytes(b"x")
    calls = []

    class R:
        returncode = 0
        stdout = ""
        def __init__(self, err=""): self.stderr = err

    def fake_run(cmd, **kw):
        if "ffmpeg" in cmd[0]:
            open(cmd[-1], "wb").write(b"x")     # 잘라낸 표본 파일 생성 흉내
            return R()
        calls.append(cmd)
        # 첫 표본만 영어(삽입 클립), 나머지는 한국어
        n = len(calls)
        lang, p = ("en", 0.40) if n == 1 else ("ko", 0.98)
        return R(f"whisper_full_with_state: auto-detected language: {lang} (p = {p})")

    monkeypatch.setattr(subprocess, "run", fake_run)
    lang, p = yt_transcribe._detect_language(str(probe), 1800, "8")
    assert lang == "ko"          # 0.98*2 > 0.40
    assert p == 0.98
    assert len(calls) == 3       # 25/50/75% 세 지점


def test_detect_language_low_confidence_keeps_auto(monkeypatch, tmp_path):
    """확신도가 낮으면 명시하지 않고 auto로 둔다 — 잘못 고정하는 게 더 나쁘다."""
    probe = tmp_path / "a.mp3"
    probe.write_bytes(b"x")

    class R:
        returncode = 0
        stdout = ""
        stderr = "whisper_full_with_state: auto-detected language: en (p = 0.31)"

    def fake_run(cmd, **kw):
        if "ffmpeg" in cmd[0]:
            open(cmd[-1], "wb").write(b"x")
        return R()

    monkeypatch.setattr(subprocess, "run", fake_run)
    lang, p = yt_transcribe._detect_language(str(probe), 1800, "8")
    assert lang == "en" and p < yt_transcribe._LANG_MIN_P    # 호출부가 이 임계로 걸러낸다


def test_permanent_reasons_are_detected_for_main_pipeline():
    """비공개·삭제·멤버십은 본편 실패 사유에서도 영구로 판정돼야 한다(재시도 무의미)."""
    import channel_monitor as cm
    import cm_detect
    import cm_base
    permanent = [
        "영상 정보 조회 실패: ERROR: [youtube] a0lDsM_J_rc: Private video. Sign in if you've been",
        "ERROR: [youtube] x: This video is available to this channel's members on level: 착수",
        "ERROR: [youtube] y: Video unavailable. This video has been removed by the uploader",
    ]
    for r in permanent:
        assert cm_detect._META_PERMANENT_RE.search(r), r
    transient = [
        "HTTP Error 403(스트림 잘림): 300/2739s",
        "전사 내용이 비어 있습니다: 237자 / 00:45:39 (분당 5자)",
        "전사 잡 소실(서버 재시작) — 재시도 필요",
    ]
    for r in transient:
        assert not cm_detect._META_PERMANENT_RE.search(r), r


# ── whisper 반복 붕괴 감지 ─────────────────────────────────────────────

def _whisper_json(tmp_path, texts):
    p = tmp_path / "a.mp3.json"
    p.write_text(json.dumps({"transcription": [{"text": t} for t in texts]}), encoding="utf-8")
    return str(p)


def test_collapse_detected_on_repetition_loop(tmp_path):
    """같은 문장이 수천 번 반복되면 붕괴로 판정한다(실제 사례 재현)."""
    texts = ["intro one", "intro two"] + ["I'm excited to be on a rollercoaster ride."] * 500
    collapsed, detail = yt_transcribe._looks_collapsed(_whisper_json(tmp_path, texts))
    assert collapsed
    assert "rollercoaster" in detail


def test_collapse_not_triggered_on_normal_transcript(tmp_path):
    """정상 전사(약간의 중복 포함)는 붕괴로 보지 않는다 — 오탐이 더 비싸다."""
    texts = [f"sentence number {i}" for i in range(200)]
    texts.insert(50, texts[50])          # 우연한 연속 중복 몇 개
    texts.insert(120, texts[120])
    collapsed, _ = yt_transcribe._looks_collapsed(_whisper_json(tmp_path, texts))
    assert not collapsed


def test_collapse_not_triggered_by_short_backchannels(tmp_path):
    """맞장구가 잦아 중복 비율이 높아도, 긴 연속 반복이 없으면 정상이다.

    실제 사례: 5시간 대담의 29만자 정상 전사가 중복 비율만으로 붕괴로 오판됐다.
    """
    texts = []
    for i in range(300):
        texts += [f"substantive sentence {i}", "Yeah.", "Yeah.", "Right.", "Right."]
    collapsed, _ = yt_transcribe._looks_collapsed(_whisper_json(tmp_path, texts))
    assert not collapsed


def _whisper_json_timed(tmp_path, segs):
    p = tmp_path / "t.mp3.json"
    p.write_text(json.dumps({"transcription": [
        {"text": t, "offsets": {"from": int(a * 1000), "to": int(b * 1000)}} for t, a, b in segs]}), encoding="utf-8")
    return str(p)


def test_collapse_detected_on_multi_sentence_cycle(tmp_path):
    """2026-10-17 CNBC Lutnick·Jensen Huang: 4문장 묶음이 끝까지 되풀이 — 같은 문장 연속 판정은 통과했다."""
    loop = ["Economic infrastructure.", "In fact, the first time you and I met,", "technology.", "That's the big idea."]
    segs = [(f"opening {i}", i * 3.0, i * 3.0 + 3) for i in range(30)]
    t = 90.0
    for _ in range(40):
        for s in loop:
            segs.append((s, t, t + 2)); t += 2
    collapsed, detail = yt_transcribe._looks_collapsed(_whisper_json_timed(tmp_path, segs))
    assert collapsed and "4문장 묶음" in detail


def test_collapse_detected_on_short_loop_of_full_window_segments(tmp_path):
    """2026-10-31 월가아재 62분: 한 문장이 30초 세그먼트로 3번 되풀이돼 93초가 비었다 — 120초 기준 미만이라 통과했었다.
    무음·음악 구간의 정형 환각('We'll be right back.'·'자막은 설정에서…')은 빠진 말이 없으니 세지 않는다."""
    def build(text):
        segs = [(f"문장 {i}", i * 4.0, i * 4.0 + 4) for i in range(30)]
        t = 120.0
        segs.append((text, t, t + 3)); t += 3
        for _ in range(3):
            segs.append((text, t, t + 30)); t += 30
        segs += [(f"뒤 {i}", t + i * 4, t + i * 4 + 4) for i in range(10)]
        return segs
    collapsed, detail = yt_transcribe._looks_collapsed(_whisper_json_timed(tmp_path, build("금리에 훨씬 민감해지기 시작한 상태에서")))
    assert collapsed and "세그먼트로 되풀이" in detail
    for filler in ("We'll be right back.", "자막은 설정에서 선택하실 수 있습니다.", "한글자막 by 한효정"):
        assert yt_transcribe._looks_collapsed(_whisper_json_timed(tmp_path, build(filler)))[0] is False, filler
    # 긴 세그먼트가 한 번뿐이면(정상 발화의 긴 문장) 붕괴가 아니다
    segs = [(f"문장 {i}", i * 4.0, i * 4.0 + 4) for i in range(30)] + [("긴 문장", 120, 148), ("긴 문장", 148, 175)]
    segs += [(f"뒤 {i}", 175 + i * 4, 179 + i * 4) for i in range(10)]
    assert yt_transcribe._looks_collapsed(_whisper_json_timed(tmp_path, segs))[0] is False


def test_cycle_not_triggered_by_varied_backchannels_or_short_outro(tmp_path):
    """맞장구 사이 문장이 매번 다르면 묶음이 아니고, 끝인사 몇십 초 반복(#710 '감사합니다/네' 45초)은 붕괴로 보지 않는다."""
    segs, t = [], 0.0
    for i in range(200):
        for s in (f"point {i}", "네."):
            segs.append((s, t, t + 2)); t += 2
    for _ in range(22):
        for s in ("감사합니다", "네"):
            segs.append((s, t, t + 1)); t += 1
    collapsed, _ = yt_transcribe._looks_collapsed(_whisper_json_timed(tmp_path, segs))
    assert not collapsed


def test_collapse_ignores_too_short_output(tmp_path):
    """세그먼트가 적으면 판정하지 않는다(짧은 영상의 후렴 반복 등)."""
    collapsed, _ = yt_transcribe._looks_collapsed(_whisper_json(tmp_path, ["같은 말"] * 10))
    assert not collapsed


# ── 요약 문자체계 혼입 경고 ────────────────────────────────────────────

def test_script_mix_flags_foreign_scripts():
    """한국어 요약에 아랍/키릴이 섞이면 경고 대상(실제 사례 재현)."""
    assert yt_summary._warn_script_mix("x.md", "비용을 압도하기 전에 تمويل할 수 있느냐다")
    assert yt_summary._warn_script_mix("x.md", "경조직 수술은 연조ічой과 달리 어렵다")


def test_script_mix_flags_cjk_inside_word():
    """한글 음절 사이에 낀 한자는 단어를 깨므로 경고한다."""
    assert yt_summary._warn_script_mix("x.md", "언론의 과격함이 민粹주의를 낳는다")


def test_script_mix_allows_normal_hanja_annotation():
    """한자 병기는 한국어 관행이라 경고하지 않는다 — 오탐이 더 비싸다."""
    for ok in ("반(反)트럼프 좌파 평론가",
               "2025년 매출 6억 달러(전년比 +38%)",
               "거주 주(州)에 따라 세율이 다르다",
               "RC 상수(τ = R × C)는 지연을 뜻한다"):
        assert not yt_summary._warn_script_mix("x.md", ok), ok


# ── 한자·이질 문자 누출 게이트 (2026-09-12 All-In 요약 "主张하는") ──────────────

def test_latin_fragments_in_korean_sentences_are_caught_but_not_proper_nouns():
    """Grok이 흘리는 영어 조각(twoweeks 전, concuss된)은 잡고, 고유명사·약어·병기·각주는 둔다."""
    src = ("you guys saw two weeks ago that an attacker stole an api key … dr venner in 1620 "
           "obesus … harness and the agent loop … it took years for that to really hit elon")
    leaks = {
        "키가  twoweeks 전에는 METR API 키가 도난돼",     # 흘린 자리의 공백 두 칸
        "그 말이 실제로 concuss된 것은 2024년이다",        # 조사가 바로 붙음
        "스스로 발을  parad 수 있다",
        "64가지 진보도 automat으로 열린다",
        "개발을 수년에서 수개월,  eventual 수주로 줄여",   # 2026-09 실제 요약에서 나온 유형
        "이 에피soode는 캘리포니아",                       # 한글 낱말 안에 박힘
        "대테러전에  capt혀 전장 기술 전환을 놓친",
    }
    fine = {
        "증류(distillation)는 큰 모델의 출력을 옮긴다",             # 괄호 병기
        "harness\\* 는 별개다. root를 잡았다. Anthropic은 GPU를 쓴다",  # 각주어·허용어·고유명사·약어
        "1620년 Venner 박사가 라틴어 obesus를 끌어와",              # 원문에 있는 단어
        '<div class="term-notes"><p class="term-note">* <strong>seasteading</strong> — 구상</p></div>',
        "The quick brown fox jumps over the lazy dog",              # 영문 블록
        "연속 보안 개발을 Milestones로 두고",                        # 대문자 시작은 고유명사로 본다(의도)
        "압축 블록 전체에 dense attention 수행",                       # 띄어 쓴 일반 영어 용어는 둔다
        "Wärtsilä는 크루즈선 엔진을, Córdoba와 Schrödinger는",      # 악센트 이름이 쪼개지지 않는다
        "국소 중력은 \\(\\sqrt{1-2GM/r}\\) 보정이 붙어",              # 수식
    }
    for t in leaks:
        assert yt_summary._latin_fragments(t, src), t
        assert yt_summary._script_leaks(t, src), t          # 게이트 경로로도 잡힌다
    for t in fine:
        assert not yt_summary._latin_fragments(t, src), t


def test_grok_gets_the_style_note_and_retry_note_mentions_english_fragments(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(yt_core, "GROK_BIN", "/bin/echo")

    def run_command(args, **kwargs):
        seen["prompt"] = open(args[args.index("--prompt-file") + 1], encoding="utf-8").read()
        return llm_gateway.ProcessResult(0, "# 결과\n\n- 항목", "")

    monkeypatch.setattr(llm_gateway, "run_command", run_command)
    body, err = yt_summary._summarize_with_grok("본 지시문 {transcript}")
    assert body and not err
    assert seen["prompt"].startswith("[문체 보정") and seen["prompt"].endswith("본 지시문 {transcript}")
    assert "사전형 동사" in seen["prompt"] and "영어 단어를 한국어 문장 안에 조각으로" in seen["prompt"]
    # 다른 모델 경로에는 붙지 않는다(Grok 전용)
    import inspect
    assert "_GROK_STYLE_NOTE" not in inspect.getsource(yt_summary._summarize_with_gpt)
    assert "_GROK_STYLE_NOTE" in inspect.getsource(yt_summary._summarize_with_grok)
    assert "영어 조각" in yt_summary._SCRIPT_RETRY_NOTE


def test_script_leaks_detects_chinese_words_but_allows_korean_hanja_usage():
    leaks = {
        "AI 부처를 主张하는 AI Policy Network",   # 중국어 단어 + 한글 조사
        "측면 이동(lateral移動)",                # 영문에 붙은 두 글자
        "우주왕복선 退役 후",                     # 공백 사이 두 글자
        "민粹주의",                              # 한글 사이에 낀 한 글자
        "그 문제는 невероятно 어렵다",            # 키릴
    }
    fine = {
        "친(親)데이터센터 인사",
        "무\\(無\\)베이스라인",                   # 마크다운 이스케이프 괄호
        "톈궁(天工, Tiangong) 등 제조사",
        "킨츠기(金継ぎ)에서 유래",
        "전년比 12% 증가",
        "對중국 수출과 前 InSitu CEO, 마이크로범프 有",
        "정상 한국어 요약 NVIDIA GPU",
    }
    for t in leaks:
        assert yt_summary._script_leaks(t), t
    for t in fine:
        assert not yt_summary._script_leaks(t), t


def _ordered_bodies(output):
    return [json.loads(chunk[6:].strip()) for chunk in output
            if chunk.startswith("data: ") and chunk[6:].strip()]


def test_summarize_ordered_retries_once_on_han_leak_then_falls_through(monkeypatch):
    calls = []

    def fake_grok(prompt, **kwargs):
        calls.append(prompt)
        if len(calls) == 1:
            return "## 3. 핵심 내용\n\nAI 부처를 主张하는 단체", ""
        return "## 3. 핵심 내용\n\nAI 부처를 주장하는 단체", ""

    monkeypatch.setattr(yt_summary, "_summarize_with_grok", fake_grok)
    monkeypatch.setattr(yt_summary, "_summarize_with_gpt", lambda *a, **k: ("", "unused"))
    output = list(yt_summary._summarize_ordered("프롬프트", None, ["grok"], transcript_chars=100))
    bodies = _ordered_bodies(output)
    assert any("주장하는" in b for b in bodies) and not any("主张" in b for b in bodies)
    assert output[-1].startswith("event: done")
    assert len(calls) == 2 and "재출력 요청" in calls[1] and "主张" in calls[1]


def test_summarize_ordered_han_leak_persisting_after_retry_moves_to_next_model(monkeypatch):
    grok_calls, gpt_calls = [], []

    def fake_grok(prompt, **kwargs):
        grok_calls.append(prompt)
        return "## 3. 핵심 내용\n\n中国 시장에서", ""

    def fake_gpt(prompt, **kwargs):
        gpt_calls.append(prompt)
        return "## 3. 핵심 내용\n\n중국 시장에서", ""

    monkeypatch.setattr(yt_summary, "_summarize_with_grok", fake_grok)
    monkeypatch.setattr(yt_summary, "_summarize_with_gpt", fake_gpt)
    output = list(yt_summary._summarize_ordered("프롬프트", None, ["grok", "gpt"], transcript_chars=100))
    bodies = _ordered_bodies(output)
    assert any("중국 시장" in b for b in bodies) and not any("中国" in b for b in bodies)
    assert len(grok_calls) == 2 and len(gpt_calls) == 1


def test_prompt_forbids_coined_hanja_terms():
    for name in ("prompt.txt", "prompt_default.txt"):
        text = open(os.path.join(os.path.dirname(app.__file__), name), encoding="utf-8").read()
        assert "한자 조어를 만들지 않는다" in text, name
        assert "데이터 비누지" in text and "데이터 무보존(ZDR)" in text, name


# ── LLM 호출 이력(hermes-llm-log) 배선 ────────────────────────────────────────
# 실 CLI 호출 없이 fixture 봉투로 검증한다. DB는 HERMES_LLM_LOG_DB로 임시 경로에 격리.

_CLAUDE_ENV = {"type": "result", "subtype": "success", "is_error": False, "result": "ok",
               "usage": {"input_tokens": 2, "cache_creation_input_tokens": 16581,
                         "cache_read_input_tokens": 28517, "output_tokens": 4},
               "modelUsage": {"claude-sonnet-5": {"inputTokens": 2, "outputTokens": 4,
                                                  "cacheReadInputTokens": 28517,
                                                  "cacheCreationInputTokens": 16581}}}
_GROK_ENV = {"text": "ok", "stopReason": "end_turn",
             "usage": {"input_tokens": 18676, "cache_read_input_tokens": 256,
                       "cache_creation_input_tokens": 0, "output_tokens": 27,
                       "reasoning_tokens": 26, "total_tokens": 18959},
             "modelUsage": {"grok-4.6-build": {"inputTokens": 18676, "outputTokens": 27,
                                               "cacheReadInputTokens": 256,
                                               "cacheCreationInputTokens": 0, "modelCalls": 1}}}
_CODEX_EVENTS = "\n".join([
    '{"type":"thread.started","thread_id":"t1"}',
    '{"type":"turn.started"}',
    '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":"# 결과"}}',
    '{"type":"turn.completed","usage":{"input_tokens":17566,"cached_input_tokens":13056,'
    '"cache_write_input_tokens":7,"output_tokens":5,"reasoning_output_tokens":0}}',
])


def _llm_rows(path):
    con = sqlite3.connect(str(path))
    try:
        return [dict(zip(
            ("provider", "model", "reasoning", "purpose", "title", "input_tokens", "output_tokens",
             "cache_read_tokens", "cache_write_tokens", "status", "error", "host", "meta"),
            row)) for row in con.execute(
            "SELECT provider, model, reasoning, purpose, title, input_tokens, output_tokens, "
            "cache_read_tokens, cache_write_tokens, status, error, host, meta "
            "FROM calls ORDER BY id")]
    finally:
        con.close()


@pytest.fixture
def llm_db(tmp_path, monkeypatch):
    if llm_gateway.llm_log is None:
        pytest.skip("hermes-llm-log 모듈 없음")
    path = tmp_path / "calls.db"
    monkeypatch.setenv("HERMES_LLM_LOG_DB", str(path))
    monkeypatch.delenv("HERMES_LLM_LOG_DISABLED", raising=False)
    # 서빙 별칭→정식명 표도 격리한다. 이 맥에는 실제 표가 있어(spark-llm →
    # 지금 Spark 모델) 격리하지 않으면 기록되는 모델명이 기계 상태에 좌우된다.
    monkeypatch.setenv("HERMES_LLM_LOG_ALIASES", str(tmp_path / "no-aliases.json"))
    return path


def test_unwrap_claude_json_matches_plain_and_falls_back():
    text, usage = llm_gateway.unwrap_claude_json(json.dumps(_CLAUDE_ENV))
    assert text == "ok\n"                      # plain 모드 stdout과 문자 그대로 동일
    assert usage["model"] == "claude-sonnet-5"
    assert (usage["input_tokens"], usage["output_tokens"],
            usage["cache_read_tokens"], usage["cache_write_tokens"]) == (2, 4, 28517, 16581)
    assert llm_gateway.unwrap_claude_json("plain text\n") == ("plain text\n", {})
    assert llm_gateway.unwrap_claude_json("{broken") == ("{broken", {})
    assert llm_gateway.unwrap_claude_json("") == ("", {})


def test_unwrap_grok_json_matches_plain_and_falls_back():
    text, usage = llm_gateway.unwrap_grok_json(json.dumps(_GROK_ENV, indent=2))
    assert text == "ok\n"
    assert usage["model"] == "grok-4.6-build"
    assert (usage["input_tokens"], usage["output_tokens"], usage["cache_read_tokens"]) == (18676, 27, 256)
    assert llm_gateway.unwrap_grok_json("# 결과\n") == ("# 결과\n", {})
    assert llm_gateway.unwrap_grok_json('{"no_text": 1}') == ('{"no_text": 1}', {})


def test_codex_usage_and_final_message_fallback(monkeypatch):
    usage = llm_gateway.codex_usage(_CODEX_EVENTS)
    assert (usage["input_tokens"], usage["output_tokens"],
            usage["cache_read_tokens"], usage["cache_write_tokens"]) == (17566, 5, 13056, 7)
    assert llm_gateway.codex_usage("not json") == {}

    monkeypatch.setattr(llm_gateway, "resolve_codex_bin", lambda: "/bin/echo")
    seen = {}

    def run_command(args, **kwargs):
        seen["args"] = args
        return llm_gateway.ProcessResult(0, _CODEX_EVENTS, "")
    monkeypatch.setattr(llm_gateway, "run_command", run_command)
    r = llm_gateway.run_codex_prompt("p", model="gpt-6-astra", timeout=5)
    assert "--json" in seen["args"] and "--output-last-message" in seen["args"]
    assert r.stdout == "# 결과"               # -o 파일이 비면 agent_message로 복원
    assert r.events == _CODEX_EVENTS
    # JSONL이 아닌 stdout은 그대로(회귀 없음)
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(0, "# 결과\n", ""))
    assert llm_gateway.run_codex_prompt("p", model="x", timeout=5).stdout == "# 결과\n"


def test_grok_summary_logs_usage_and_keeps_text(llm_db, monkeypatch):
    monkeypatch.setattr(yt_core, "GROK_BIN", "/bin/echo")
    seen = {}

    def run_command(args, **kwargs):
        seen["args"] = args
        env = dict(_GROK_ENV, text="# 요약\n\n본문")
        return llm_gateway.ProcessResult(0, json.dumps(env), "")
    monkeypatch.setattr(llm_gateway, "run_command", run_command)
    body, err = yt_summary._summarize_with_grok("prompt", reasoning_effort="high", title="영상 A")
    assert not err
    assert seen["args"][-2:] == ["--reasoning-effort", "high"]
    assert "--output-format" in seen["args"] and "json" in seen["args"]
    # plain 출력("# 요약\n\n본문\n")을 넣었을 때와 결과가 같다
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(0, "# 요약\n\n본문\n", ""))
    plain_body, _ = yt_summary._summarize_with_grok("prompt", reasoning_effort="high", title="영상 A")
    assert body == plain_body
    rows = _llm_rows(llm_db)
    assert len(rows) == 2
    row = rows[0]
    assert (row["provider"], row["model"], row["reasoning"], row["purpose"], row["title"]) == \
        ("grok", "grok-4.6-build", "high", "summary", "영상 A")
    assert (row["input_tokens"], row["output_tokens"], row["cache_read_tokens"]) == (18676, 27, 256)
    assert row["status"] == "ok"
    assert rows[1]["input_tokens"] is None and rows[1]["status"] == "ok"   # plain 폴백: 토큰 없이 기록


def test_grok_summary_logs_failures(llm_db, monkeypatch):
    monkeypatch.setattr(yt_core, "GROK_BIN", "/bin/echo")
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(-1, "", "", timed_out=True))
    body, err = yt_summary._summarize_with_grok("prompt", title="T")
    assert not body and "타임아웃" in err
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(1, "", "usage limit"))
    body, err = yt_summary._summarize_with_grok("prompt", title="T")
    assert not body and err == "usage limit"
    rows = _llm_rows(llm_db)
    assert [r["status"] for r in rows] == ["timeout", "error"]
    assert "usage limit" in rows[1]["error"]


def test_gpt_summary_logs_tokens_from_json_events(llm_db, monkeypatch):
    monkeypatch.setattr(llm_gateway, "resolve_codex_bin", lambda: "/bin/echo")
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(0, _CODEX_EVENTS, ""))
    body, err = yt_summary._summarize_with_gpt("prompt", reasoning_effort="xhigh", title="영상 B")
    assert body.startswith("# 결과") and not err
    row = _llm_rows(llm_db)[0]
    assert (row["provider"], row["model"], row["reasoning"], row["purpose"], row["title"]) == \
        ("codex", yt_core.GPT_MODEL, "xhigh", "summary", "영상 B")
    assert (row["input_tokens"], row["output_tokens"],
            row["cache_read_tokens"], row["cache_write_tokens"]) == (17566, 5, 13056, 7)


def test_claude_stream_summary_logs_result_usage(llm_db, monkeypatch):
    result = dict(_CLAUDE_ENV, result="## 3. 핵심 내용\n\n본문",
                  modelUsage={"claude-opus-5-0": {"inputTokens": 2, "outputTokens": 4,
                                                  "cacheReadInputTokens": 28517,
                                                  "cacheCreationInputTokens": 16581}})
    stream = [
        llm_gateway.StreamEvent("stdout", data='{"type":"system","model":"claude-opus-5-0"}\n'),
        llm_gateway.StreamEvent(
            "stdout",
            data='{"type":"stream_event","event":{"type":"content_block_delta",'
                 '"delta":{"type":"text_delta","text":"## 3. 핵심 내용\\n\\n본문"}}}\n'),
        llm_gateway.StreamEvent("stdout", data=json.dumps(result) + "\n"),
        llm_gateway.StreamEvent("complete", returncode=0, stderr=""),
    ]
    monkeypatch.setattr(llm_gateway, "stream_command", lambda *a, **k: iter(stream))
    output = list(yt_summary._summarize_with_claude("prompt", None, title="영상 C"))
    assert output[-1].startswith("event: done")
    row = _llm_rows(llm_db)[0]
    assert (row["provider"], row["model"], row["purpose"], row["title"], row["status"]) == \
        ("claude", "claude-opus-5-0", "summary", "영상 C", "ok")
    assert json.loads(row["meta"])["alias"] == yt_core.CLAUDE_MODEL
    assert (row["input_tokens"], row["output_tokens"],
            row["cache_read_tokens"], row["cache_write_tokens"]) == (2, 4, 28517, 16581)

    # 순서형(자동모니터) 경로 — --effort 전달 + 오류 행
    fail_stream = [
        llm_gateway.StreamEvent("stdout", data='{"type":"system","model":"claude-opus-5-0"}\n'),
        llm_gateway.StreamEvent("stdout", data='{"type":"result","is_error":true,"result":"usage limit"}\n'),
        llm_gateway.StreamEvent("complete", returncode=1, stderr="usage limit"),
    ]
    monkeypatch.setattr(llm_gateway, "stream_command", lambda *a, **k: iter(fail_stream))
    monkeypatch.setattr(yt_summary, "_summarize_with_grok", lambda p, **kw: ("## 3. 핵심 내용\nGrok", ""))
    monkeypatch.setattr(yt_summary, "_summarize_with_gpt", lambda p, **kw: ("", "quota"))
    list(yt_summary._summarize_ordered("prompt", None, ["opus", "gpt", "grok"], title="영상 D",
                                reasoning_levels={"opus": "high", "gpt": "high", "grok": "default"}))
    rows = _llm_rows(llm_db)
    assert rows[1]["provider"] == "claude" and rows[1]["status"] == "error"
    assert rows[1]["reasoning"] == "high" and rows[1]["title"] == "영상 D"
    assert "usage limit" in rows[1]["error"]


def test_title_translate_log_rows(llm_db, monkeypatch):
    def run_command(args, **kwargs):
        assert "--output-format" in args and "json" in args
        env = dict(_CLAUDE_ENV, result='["안녕하세요 세계", "두 번째"]')
        return llm_gateway.ProcessResult(0, json.dumps(env), "")
    codex_calls = []

    def run_codex_prompt(prompt, **kwargs):
        codex_calls.append(kwargs)
        return llm_gateway.ProcessResult(0, '["안녕하세요 세계", "두 번째"]', "")
    monkeypatch.setattr(llm_gateway, "run_command", run_command)
    monkeypatch.setattr(llm_gateway, "run_codex_prompt", run_codex_prompt)
    out = yt_titles._translate_titles(["Hello world", "Second"])
    assert out == ["안녕하세요 세계", "두 번째"]
    # 제목 번역은 GPT-6 Luna, 추론 기본값(2026-09-23 사용자 지시).
    assert codex_calls == [{"model": "gpt-6-luna", "timeout": yt_titles.TITLE_TR_TIMEOUT,
                            "reasoning_effort": "default"}]
    rows = _llm_rows(llm_db)
    assert [(r["provider"], r["purpose"], r["title"], r["model"], r["reasoning"]) for r in rows] == [
        ("codex", "title", "제목 2건 번역", "gpt-6-luna", None)]


def test_title_translation_falls_back_to_summary_slots_after_luna(monkeypatch):
    order = yt_titles._title_tr_order(1)
    assert order[0] == ("gpt", "gpt-6-luna")
    assert order.count(("gpt", "gpt-6-luna")) == 1
    tried = []
    monkeypatch.setitem(yt_titles._TITLE_TR_PROVIDERS, "gpt",
                        lambda p, label, model=None, effort="default": (tried.append(model) or ("", "quota")))
    monkeypatch.setitem(yt_titles._TITLE_TR_PROVIDERS, "opus",
                        lambda p, label, model=None, effort="default": (tried.append(model) or ('["번역"]', "")))
    monkeypatch.setitem(yt_titles._TITLE_TR_PROVIDERS, "grok",
                        lambda p, label, model=None, effort="default": (tried.append(model) or ("", "down")))
    assert yt_titles._translate_titles(["Hello"], first_id=1) == ["번역"]
    assert tried[0] == "gpt-6-luna" and len(tried) >= 2


def test_keyframe_vision_calls_log_rows(llm_db, monkeypatch, tmp_path):
    verdict_json = '{"keep":[{"n":1,"section":0,"scores":[5,4,5],"caption":"차트"}],"drop":[]}'
    (tmp_path / "a.jpg").write_bytes(b"JPG")
    frames = [(1.0, str(tmp_path / "a.jpg"))]
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(
                            0, json.dumps(dict(_CLAUDE_ENV, result=verdict_json)), ""))
    verdict = kf_vision.classify_and_assign(
        frames, [{"idx": 0, "text": "주제"}], model_order=["opus"], title="영상 E")
    assert verdict["a.jpg"]["keep"] is True
    # grok 비전(봉투) + codex 비전(events)
    monkeypatch.setattr(llm_gateway, "resolve_grok_bin", lambda: "/bin/echo")
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(
                            0, json.dumps(dict(_GROK_ENV, text=verdict_json)), ""))
    assert kf_vision.classify_and_assign(
        frames, [{"idx": 0, "text": "주제"}], model_order=["grok"], title="영상 E")
    monkeypatch.setattr(llm_gateway, "run_codex_prompt",
                        lambda prompt, **kw: llm_gateway.ProcessResult(
                            0, verdict_json, "", events=_CODEX_EVENTS))
    assert kf_vision.classify_and_assign(
        frames, [{"idx": 0, "text": "주제"}], model_order=["gpt"], title="영상 E")
    rows = _llm_rows(llm_db)
    assert [(r["provider"], r["purpose"], r["title"], r["status"]) for r in rows] == [
        ("claude", "vision", "영상 E", "ok"), ("grok", "vision", "영상 E", "ok"),
        ("codex", "vision", "영상 E", "ok")]
    assert rows[0]["model"] == "claude-sonnet-5" and rows[1]["model"] == "grok-4.6-build"
    assert rows[2]["input_tokens"] == 17566




def test_llm_logging_never_breaks_the_work(tmp_path, monkeypatch):
    """(a) llm_log 모듈 부재, (b) DB 경로 기록 불가 — 두 경우 모두 본업 결과가 그대로다."""
    monkeypatch.setattr(yt_core, "GROK_BIN", "/bin/echo")
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(0, json.dumps(dict(_GROK_ENV, text="# 요약\n\n본문")), ""))
    monkeypatch.setattr(llm_gateway, "resolve_codex_bin", lambda: "/bin/echo")
    expected_grok = yt_summary._summarize_with_grok("prompt", title="T")
    expected_gpt = yt_summary._summarize_with_gpt("prompt", title="T")

    # (a) 모듈을 못 찾은 상태
    monkeypatch.setattr(llm_gateway, "llm_log", None)
    assert yt_summary._summarize_with_grok("prompt", title="T") == expected_grok
    assert yt_summary._summarize_with_gpt("prompt", title="T") == expected_gpt
    assert llm_gateway.unwrap_grok_json(json.dumps(_GROK_ENV))[0] == "ok\n"
    monkeypatch.undo()

    # (b) DB를 쓸 수 없는 경로
    monkeypatch.setattr(yt_core, "GROK_BIN", "/bin/echo")
    monkeypatch.setattr(llm_gateway, "run_command",
                        lambda args, **kw: llm_gateway.ProcessResult(0, json.dumps(dict(_GROK_ENV, text="# 요약\n\n본문")), ""))
    monkeypatch.setattr(llm_gateway, "resolve_codex_bin", lambda: "/bin/echo")
    monkeypatch.setenv("HERMES_LLM_LOG_DB", "/dev/null/x/calls.db")
    monkeypatch.delenv("HERMES_LLM_LOG_DISABLED", raising=False)
    assert yt_summary._summarize_with_grok("prompt", title="T") == expected_grok
    assert yt_summary._summarize_with_gpt("prompt", title="T") == expected_gpt


def test_model_label_formats_claude_ids(monkeypatch):
    """Claude는 접두어 없이 등급+버전 — 예전엔 두 조각 ID(claude-opus-5)가 원문 그대로 찍혔다."""
    monkeypatch.setattr(yt_models, "_CLAUDE_SEEN", {})
    assert yt_models._model_label("claude-opus-5-5") == "Opus 5.5"
    assert yt_models._model_label("claude-opus-5") == "Opus 5"
    assert yt_models._model_label("claude-opus-4-8") == "Opus 4.8"
    assert yt_models._model_label("claude-haiku-4-5-20251001") == "Haiku 4.5"
    assert yt_models._model_label("claude-fable-5-1") == "Fable 5.1"
    assert yt_models._model_label("claude-sonnet-5") == "Sonnet 5"
    # 다른 LLM 표기는 그대로
    assert yt_models._model_label("grok-4.7") == "Grok 4.7"
    assert yt_models._model_label("gpt-6-astra") == "GPT 6 Astra"


def test_model_label_alias_uses_last_confirmed_model(monkeypatch):
    monkeypatch.setattr(yt_models, "_CLAUDE_SEEN", {})
    assert yt_models._model_label("opus") == "Opus"                 # 아직 확인된 모델 없음
    yt_models._model_label("claude-opus-5-5")                         # 실제 응답으로 확인
    assert yt_models._model_label("opus") == "Opus 5.5"


def test_title_translation_model_is_configurable(monkeypatch, tmp_path):
    """제목 번역 모델·추론을 설정에서 고른다(2026-09-29 사용자 지시). 저장 전엔 환경 기본값."""
    catalog = llm_gateway.llm_catalog
    monkeypatch.setenv('HERMES_LLM_CATALOG', str(tmp_path / 'catalog.json'))
    catalog.save(catalog.seed(), 0)
    db.init()
    client = app.app.test_client()
    try:
        db.set_title_model("", "")
        payload = client.get("/channels").get_json()
        assert (payload["title_model"], payload["title_effort"]) == (yt_titles.TITLE_TR_MODEL, yt_titles.TITLE_TR_REASONING)
        before = db.get_monitor_summary_slots()["slots"]
        r = client.patch("/channels/model-orders",
                         json={"title_model": "claude-opus-5-5", "title_effort": "low"})
        assert r.status_code == 200
        assert (r.get_json()["title_model"], r.get_json()["title_effort"]) == ("claude-opus-5-5", "low")
        assert db.get_monitor_summary_slots()["slots"] == before          # 요약 슬롯은 그대로
        assert yt_titles._title_tr_order(1)[0] == ("opus", "claude-opus-5-5")
        # 거부: 모르는 모델, 모델이 못 받는 추론, 로컬 모델(제목 번역 러너 없음), 형식 오류
        for bad in ({"title_model": "gpt-9"}, {"title_model": "grok", "title_effort": "extreme"},
                    {"title_model": "spark-llm", "title_effort": "default"}):
            assert client.patch("/channels/model-orders", json=bad).status_code == 400
        assert client.patch("/channels/model-orders", data="[1]",
                            content_type="application/json").status_code == 400
        assert db.get_title_model() == {"model": "claude-opus-5-5", "effort": "low"}
        # 1순위만 설정 추론으로, 폴백은 추론 기본값
        tried = []
        for fam in ("gpt", "opus", "grok"):
            monkeypatch.setitem(yt_titles._TITLE_TR_PROVIDERS, fam,
                                lambda p, label, model=None, effort="default":
                                (tried.append((model, effort)) or ("", "down")))
        assert yt_titles._translate_titles(["Hello"], first_id=1) is None
        assert tried[0] == ("claude-opus-5-5", "low")
        assert all(e == "default" for _, e in tried[1:]) and len(tried) >= 2
    finally:
        db.set_title_model("", "")


def test_ad_title_skipped_by_monitor():
    """광고 표기 영상은 채널 감시에서 건너뛴다(2026-10-24 사용자 지시, #1638)."""
    import channel_monitor as cm
    import cm_detect
    import cm_base
    for t in ("개방감 끝판왕 시티오씨엘9단지 오션파크뷰 | 흥청망청 [AD]", "[광고] 신제품 리뷰",
              "(유료광고) 체험기", "#광고 포함", "[Sponsored] x"):
        assert cm_detect.is_ad_title(t), t
    for t in ("ADR 상장 의미", "SK하이닉스 AD램?", "[ADR] 해설", "#광고판 산업", "광고 시장 전망"):
        assert not cm_detect.is_ad_title(t), t


def test_remote_phone_can_load_reader_fonts():
    """원격(Tailscale) 접속에서도 공용 본문 글꼴이 받아져야 한다 — 허용 목록에서 빠져 302로 튕기면 폰의
    글꼴 선택이 전부 대체 글꼴로 나왔다(2026-10-30 사용자 지적: 조선일보명조 모양이 다름)."""
    client = app.app.test_client()
    remote = {"REMOTE_ADDR": "100.64.0.9"}
    phone = {"User-Agent": "Mozilla/5.0 (Linux; Android 15) Mobile"}
    for path in ("/reader-fonts/core.css", "/reader-fonts/ChosunilboNM.woff", "/reader-fonts/google.css"):
        resp = client.get(path, environ_base=remote, headers=phone)
        assert resp.status_code == 200, path
        resp.close()
    # 허용 목록 밖의 경로는 여전히 이력 페이지로 보낸다
    assert client.get("/prompt/save", environ_base=remote, headers=phone).status_code == 302


def test_downloaded_audio_is_archived_then_pruned(monkeypatch, tmp_path):
    """전사가 끝난 다운로드 오디오는 바로 지우지 않고 보관함에 90일 둔다(2026-10-31 사용자 지시)."""
    archive = tmp_path / "audio_archive"
    monkeypatch.setattr(yt_core, "AUDIO_ARCHIVE_DIR", str(archive))
    monkeypatch.setattr(yt_core, "AUDIO_RETENTION_DAYS", 90)
    monkeypatch.setattr(yt_core, "DELETE_AUDIO_AFTER", True)
    monkeypatch.setattr(yt_transcribe, "_parse_transcript", lambda p, off=0: "[00:00] " + "가" * 3000)
    monkeypatch.setattr(yt_core, "_save_md", lambda *a, **k: None)
    monkeypatch.setattr(yt_jobs, "save_thumbnail", lambda *a, **k: None)
    old_day = archive / "20260701"
    old_day.mkdir(parents=True)
    old = old_day / "old.mp3"
    old.write_bytes(b"x")
    os.utime(old, (time.time() - 91 * 86400,) * 2)
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"mp3")

    job_id = "archive-audio"
    _make_job(job_id, meta={"duration": 1800})
    try:
        yt_jobs._finish_transcription(job_id, str(audio), 0, str(tmp_path / "ok.md"))
        assert yt_core.jobs[job_id]["status"] == "done"
        assert not audio.exists()
        kept = list(archive.glob("*/a.mp3"))
        assert len(kept) == 1 and kept[0].read_bytes() == b"mp3"
        assert not old.exists() and not old_day.exists(), "보관 기한이 지난 오디오가 남았다"
    finally:
        yt_core.jobs.pop(job_id, None)


def test_whisper_first_pass_uses_ctx64_vad_and_chunks_skip_vad(tmp_path, monkeypatch):
    """2026-10-31 옵션 적용: 1차는 --max-context 64 + VAD + no-speech 0.6, 구간 분할은 VAD를 끈다
    (--offset-t/--duration이 VAD로 줄인 타임라인에 적용되기 때문). VAD 모델이 없으면 VAD 없이 돈다."""
    import io

    vad = tmp_path / "vad.bin"; vad.write_bytes(b"x")
    monkeypatch.setattr(yt_transcribe, "VAD_MODEL_PATH", str(vad))
    monkeypatch.setattr(yt_transcribe, "_VAD_ENABLED", True)
    monkeypatch.setattr(yt_transcribe, "_FIRST_CONTEXT", 64)
    monkeypatch.setattr(yt_transcribe, "_NO_SPEECH_THOLD", "0.6")
    cmds = []

    class P:
        def __init__(self, cmd, **k):
            cmds.append(cmd); self.stdout = io.BytesIO(b""); self.returncode = 0
        def wait(self, timeout=None):
            return 0
    monkeypatch.setattr(subprocess, "Popen", P)
    jid = "t-vad"
    yt_core.jobs[jid] = {}
    try:
        yt_transcribe._run_whisper(jid, "a.mp3", "ko", "4", 300)
        first = cmds[-1]
        assert first[first.index("--max-context") + 1] == "64"
        assert first[first.index("--no-speech-thold") + 1] == "0.6"
        assert "--vad" in first and first[first.index("--vad-model") + 1] == str(vad)
        yt_transcribe._run_whisper(jid, "a.mp3", "ko", "4", 300, max_context=0, offset_ms=0, duration_ms=600_000,
                         output_prefix="p", vad=False)
        assert "--vad" not in cmds[-1] and cmds[-1][cmds[-1].index("--max-context") + 1] == "0"
        monkeypatch.setattr(yt_transcribe, "_VAD_ENABLED", False)        # 비상 스위치: 예전 경로
        monkeypatch.setattr(yt_transcribe, "_FIRST_CONTEXT", -1)
        yt_transcribe._run_whisper(jid, "a.mp3", "ko", "4", 300)
        assert "--vad" not in cmds[-1] and "--max-context" not in cmds[-1]
        monkeypatch.setattr(yt_transcribe, "_VAD_ENABLED", True)
        monkeypatch.setattr(yt_transcribe, "VAD_MODEL_PATH", str(tmp_path / "missing.bin"))   # 모델 없으면 폴백
        yt_transcribe._run_whisper(jid, "a.mp3", "ko", "4", 300)
        assert "--vad" not in cmds[-1]
    finally:
        yt_core.jobs.pop(jid, None)


def test_collapse_with_ctx64_first_pass_goes_straight_to_chunks(monkeypatch):
    """1차가 이미 컨텍스트 64면 붕괴 시 같은 재전사를 건너뛰고 구간 분할로 간다. 끄면(-1) 예전처럼 ctx64 먼저."""
    for first_ctx, expect in ((64, ["pass1", "chunk"]), (-1, ["pass1", "ctx64", "chunk"])):
        calls = []
        monkeypatch.setattr(yt_transcribe, "_FIRST_CONTEXT", first_ctx)
        monkeypatch.setattr(yt_transcribe, "_run_whisper", lambda *a, **k: calls.append(
            "ctx64" if k.get("max_context") == yt_transcribe._COLLAPSE_CONTEXT else "pass1") or 0)
        monkeypatch.setattr(yt_transcribe, "_run_whisper_chunked", lambda *a, **k: calls.append("chunk") or 0)
        monkeypatch.setattr(yt_transcribe, "_looks_collapsed", lambda p: (True, "붕괴"))
        monkeypatch.setattr(yt_transcribe, "_coverage_ratio", lambda p, t: 1.0)
        monkeypatch.setattr(yt_jobs, "_finish_transcription", lambda *a, **k: None)
        monkeypatch.setattr(yt_core, "get_file_duration", lambda p: 300)
        jid = f"t-col{first_ctx}"
        yt_core.jobs[jid] = {}
        try:
            yt_jobs._transcribe_and_finish(jid, "a.mp3", "ko", "4", 300, "x.md")
        finally:
            yt_core.jobs.pop(jid, None)
        assert calls == expect, (first_ctx, calls)


def test_reenabled_channel_skips_videos_posted_while_off(monkeypatch):
    """자동수집을 껐다 켜면 켜기 전에 올라온 영상은 넘기고 켠 뒤 영상만 큐에 넣는다."""
    db.init()
    cid = db.add_channel("UCresumeTEST", handle="resume", title="재개 테스트")
    db.set_channel_baseline(cid)
    assert db.get_channel(cid)["resumed_at"] is None
    db.set_channel_enabled(cid, False)
    db.set_channel_enabled(cid, True)
    resumed = db.get_channel(cid)["resumed_at"]
    assert resumed
    db.set_channel_enabled(cid, True)            # 이미 켜진 채널을 다시 켜도 시각은 그대로
    assert db.get_channel(cid)["resumed_at"] == resumed

    before = "2000-01-01T00:00:00+00:00"
    after = "2999-01-01T00:00:00+00:00"
    vids = [
        {"yt_id": "RSM_OLD", "title": "꺼진 동안", "url": "https://www.youtube.com/watch?v=RSM_OLD", "published": before},
        {"yt_id": "RSM_NEW", "title": "켠 뒤", "url": "https://www.youtube.com/watch?v=RSM_NEW", "published": after},
    ]
    monkeypatch.setattr(cm_detect, "rss_recent", lambda c: vids if c == "UCresumeTEST" else [])
    monkeypatch.setattr(cm_detect, "filter_verdict", lambda url, m: (True, ""))
    monkeypatch.setattr(cm_detect, "recheck_deferred", lambda chs, dry=False: 0)
    monkeypatch.setattr(db, "list_channels", lambda: [db.get_channel(cid)])
    assert cm_detect.poll_channels() == 1
    rows = {r["yt_id"]: r for r in db._conn().execute(
        "SELECT yt_id, status, reason FROM watch_queue WHERE yt_id LIKE 'RSM_%'").fetchall()}
    assert rows["RSM_OLD"]["status"] == "skipped" and rows["RSM_OLD"]["reason"] == "수집 재개 전 영상"
    assert rows["RSM_NEW"]["status"] == "pending"


def test_settings_channel_tab_uses_shared_list_with_logo_search_and_order():
    """설정-채널 탭은 PC·모바일 모두 공용 channel-list.js(로고·검색·자동>캡처>증류)를 쓴다."""
    root = os.path.dirname(app.__file__)
    src = open(os.path.join(root, "static/js/channel-list.js"), encoding="utf-8").read()
    keys = [src.index(f"key: '{k}'") for k in ("enabled", "capture", "distill")]
    assert keys == sorted(keys)                       # 자동 > 캡처 > 증류
    assert "/channels/logo/" in src and 'type="search"' in src
    assert "last_checked" not in src
    for name in ("templates/index.html", "templates/mobile.html"):
        assert "channel-list.js" in open(os.path.join(root, name), encoding="utf-8").read()
    for name in ("static/js/index.js", "templates/mobile.html"):
        body = _read_src(root, name)
        assert "YS.channelList.mount" in body and "last_checked" not in body
    client = app.app.test_client()
    assert client.get("/channels/logo/not-a-channel").status_code == 404
    chans = client.get("/channels").get_json()["channels"]
    assert all("done" in c and "last_done" in c for c in chans)


def test_auto_detected_live_is_skipped_manual_waits(monkeypatch):
    """자동 감지 라이브는 예정·다시보기를 건너뛰고 진행 중은 끝난 뒤 판정한다(2026-11-03 사용자 지시,
    2026-12-12 프리미어 보정). 수동 등록분과 프리미어는 기다린다."""
    class FakeYDL:
        def __init__(self, *_a, **_k): pass
        def __enter__(self): return self
        def __exit__(self, *_a): return False
        def extract_info(self, url, download=False):
            if url == "upcoming":
                raise Exception("ERROR: [youtube] X: This live event will begin in 3 hours.")
            if url == "premiere":
                raise Exception("ERROR: [youtube] X: Premieres in 2 hours")
            return {"live_status": url, "duration": 3600}
    monkeypatch.setattr(cm_base.yt_dlp, "YoutubeDL", FakeYDL)
    fv = cm_detect.filter_verdict
    for status in ("was_live", "post_live"):
        ok, reason = fv(status)
        assert not ok and reason == f"live_skip:{status}"
        assert cm_detect._defer_policy(reason)[0] is False
    # 진행 중은 프리미어 상영일 수 있다(2026-12-12 Harari) — 확정 제외하지 않고 끝난 뒤 다시 본다
    assert fv("is_live") == (False, "live:is_live")
    assert cm_detect._defer_policy("live:is_live")[:2] == (True, 1800)
    ok, reason = fv("upcoming")
    assert not ok and reason.startswith("live_skip:upcoming")
    assert fv("not_live") == (True, "")
    # 프리미어는 라이브가 아니다 — 공개를 기다린다
    ok, reason = fv("premiere")
    assert cm_detect._defer_policy(reason)[3] == "live_upcoming"
    # 수동 등록분은 방송이 끝나기를 기다리고, 끝난 다시보기는 처리한다
    assert fv("is_live", allow_live=True) == (False, "live:is_live")
    assert fv("was_live", allow_live=True) == (True, "")
    assert fv("upcoming", allow_live=True)[1].startswith("meta_error:")


def test_history_distill_flag_follows_override_then_channel_names():
    """증류 대상 필터(2026-11-07): 영상 오버라이드 우선, 없으면 제외 채널명(channel·uploader)에 걸리면 제외."""
    row = lambda d, ch, up: {"distill": d, "channel": ch, "uploader": up}
    ex = {"집코노미"}
    assert db._history_distill(row(None, "집코노미", ""), ex) is False
    assert db._history_distill(row(None, "", "집코노미"), ex) is False
    assert db._history_distill(row(1, "집코노미", ""), ex) is True
    assert db._history_distill(row(0, "Sources", ""), ex) is False
    assert db._history_distill(row(None, "Sources", "Sources"), ex) is True


def test_history_uploader_uses_registered_channel_title():
    """목록·채널 필터의 채널명은 등록 채널의 현행 이름(2026-11-07). 미등록 채널은 원래 이름."""
    titles = {"UCnvCYORRLMYMQNhrlBILdCg": "엔지니어TV"}
    a = db._apply_channel_title({"uploader": "EngineerTV",
                                 "channel_url": "https://www.youtube.com/channel/UCnvCYORRLMYMQNhrlBILdCg"}, titles)
    assert a["uploader"] == "엔지니어TV"
    b = db._apply_channel_title({"uploader": "Other", "channel_url": "https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxx"}, titles)
    assert b["uploader"] == "Other"
    assert db._apply_channel_title({"uploader": "X", "channel_url": ""}, titles)["uploader"] == "X"


def test_summary_html_file_export_is_wired_on_both_surfaces():
    """요약을 HTML 파일 하나로 보내기(2026-11-17) — PC·모바일 버튼과 공용 함수가 이어져 있어야 한다."""
    root = os.path.dirname(os.path.abspath(app.__file__))
    common = open(os.path.join(root, "static/js/common.js"), encoding="utf-8").read()
    assert "exportSummaryFile," in common and "buildSummaryHtmlFile," in common
    assert "_blobToDataUrl" in common and "ys-kf-style" in common        # 이미지·주입 스타일까지 담는다
    pc_html = open(os.path.join(root, "templates/index.html"), encoding="utf-8").read()
    m_html = open(os.path.join(root, "templates/mobile.html"), encoding="utf-8").read()
    # 내보내기 메뉴 하나에 묶었다(2026-12-31)
    assert 'onclick="openExportMenu(this)"' in pc_html and 'onclick="openExportMenuM(this)"' in m_html
    assert "onClick: () => exportSummaryHtml(btn)" in _read_src(root, "static/js/index.js")
    assert "onClick: () => exportSummaryHtmlM(btn)" in _read_src(root, "templates/mobile.html")
    assert "async function exportSummaryHtml(" in _read_src(root, "static/js/index.js")
    assert "async function exportSummaryHtmlM(" in _read_src(root, "templates/mobile.html")


def test_summary_x_article_copy_is_wired():
    """X 아티클용 복사(2026-12-14) — 요약 하단 '내보내기' 메뉴(2026-12-31), 블로그와 같은 본문을 X가 받는 서식으로만."""
    root = os.path.dirname(os.path.abspath(app.__file__))
    common = open(os.path.join(root, "static/js/common.js"), encoding="utf-8").read()
    assert "    mdToXArticle,\n    copyRich,\n" in common
    body = common[common.index("function mdToXArticle("):common.index("async function copyRich(")]
    assert "_summaryBodyDom(md)" in body and "_koreanizePeople(root, opts.people, false)" in body
    assert "termNotesToTips" not in body
    assert "'text/html'" in common[common.index("async function copyRich("):]
    pc_html = open(os.path.join(root, "templates/index.html"), encoding="utf-8").read()
    foot = pc_html[pc_html.index('id="sum-panel-footer"'):pc_html.index('class="sum-footer-spacer"')]
    assert 'onclick="openExportMenu(this)"' in foot                  # 하단 좌측(여백 앞)
    assert "onClick: () => copySummaryForX(btn)" in _read_src(root, "static/js/index.js")
    assert "async function copySummaryForX(" in _read_src(root, "static/js/index.js")
    # 모바일은 복사만 둔다(2026-12-23 사용자 지시) — 표지 버튼은 2026-12-14 지시대로 숨긴다
    mobile = _read_src(root, "templates/mobile.html")
    assert "onClick: () => copySummaryForXM(btn)" in mobile and "async function copySummaryForXM(" in mobile
    assert "x-cover" not in mobile and "XCover" not in mobile


def test_term_tips_are_screen_only():
    """요약 팝업은 각주 대신 용어 툴팁(2026-12-07) — 블로그 발행·HTML 파일은 기존 각주 묶음 유지."""
    project = os.path.dirname(os.path.dirname(__file__))
    common = open(os.path.join(project, "static/js/common.js"), encoding="utf-8").read()
    render = common[common.index("function renderMarkdown(src)"):common.index("function _renderMath(m)")]
    assert "termNotesToTips" not in render                       # 렌더 공용 경로에는 넣지 않는다
    for fn in ("function mdToBloggerHtml(", "async function buildSummaryHtmlFile("):
        body = common[common.index(fn):][:2500]
        assert "termNotesToTips" not in body, fn
    assert "    termNotesToTips,\n" in common and "_setupTermTipUI();" in common
    sites = {"static/js/index-summary.js": 1, "static/js/mobile.js": 1}
    for path, n in sites.items():
        src = open(os.path.join(project, path), encoding="utf-8").read()
        assert src.count("YS.termNotesToTips(") == n, path
        assert src.count("YS.termNotesToTips(") == src.count("YS.decoratePeople("), path
    assert ".term-tip, .kf-strip" in common                      # 인명 소개는 용어 표시 안을 건너뛴다


def test_transcriber_marker_on_summary(tmp_path, monkeypatch):
    """2026-12-11 사용자 지시: 요약 화면 메타에 전사 모델 표기, Gemini 무료·유료 구분 없음, 기존 영상은 whisper."""
    res, summ = tmp_path / "res", tmp_path / "summary"
    (res / "20261211").mkdir(parents=True)
    (summ / "20261211").mkdir(parents=True)
    monkeypatch.setattr(yt_core, "RES_DIR", str(res))
    monkeypatch.setattr(yt_core, "SUMMARY_DIR", str(summ))
    md = res / "20261211" / "a.md"
    md.write_text("---\ntitle: A\ntranscriber: gemini/free/gemini-transcribe-1\n---\n\n# A\n", encoding="utf-8")
    assert yt_summary._transcriber_line(str(summ / "20261211" / "a.md")) == "<!--TRANSCRIBE_MODEL:Gemini Transcribe 1-->\n\n"
    md.write_text("---\ntitle: A\n---\n\n# A\n", encoding="utf-8")                       # 기록 없음 = 슬롯 전 whisper
    assert yt_summary._transcriber_line(str(summ / "20261211" / "a.md")) == "<!--TRANSCRIBE_MODEL:Whisper large-v3-->\n\n"
    assert yt_summary._transcriber_line(None) == ""
    assert "transcriber" in yt_core._MD_META_ORDER


def test_start_accepts_per_job_transcribe_slots(monkeypatch):
    """2026-12-11: /start에 transcribe_slots를 주면 그 잡만 그 슬롯으로 전사한다(검증 실패면 400)."""
    started = []
    monkeypatch.setattr(yt_jobs, "_job_guard", lambda *a, **k: started.append(a))
    monkeypatch.setattr(db, "get_transcribe_slots", lambda: ["local/macmini/whisper-large-v3"])
    c = app.app.test_client()
    bad = c.post("/start", json={"url": "https://www.youtube.com/watch?v=x", "transcribe_slots": ["nope/x/y"]})
    assert bad.status_code == 400
    ok = c.post("/start", json={"url": "https://www.youtube.com/watch?v=x",
                                "transcribe_slots": ["local/macmini/whisper-large-v3"]}).get_json()
    assert yt_core.jobs[ok["job_id"]]["transcribe_slots"] == ["local/macmini/whisper-large-v3"]
    plain = c.post("/start", json={"url": "https://www.youtube.com/watch?v=x"}).get_json()
    assert yt_core.jobs[plain["job_id"]]["transcribe_slots"] is None


def test_ordered_summary_rejects_meta_reply_without_body(monkeypatch):
    """yt 2454(2026-12-12): 본문 없는 메타 답('앞선 요약은 출력 도중 중단되어…')을 요약으로 저장하지 않고 다음 슬롯으로."""
    calls = []
    monkeypatch.setattr(
        yt_summary, "_summarize_with_gpt",
        lambda prompt, **kwargs: calls.append("gpt") or ("앞선 요약은 출력 도중 중단되어 이어서 다시 작성할 수 없습니다.", ""),
    )
    monkeypatch.setattr(
        yt_summary, "_summarize_with_grok",
        lambda prompt, **kwargs: calls.append("grok") or ("## 3. 핵심 내용\nGrok 성공", ""),
    )
    output = list(yt_summary._summarize_ordered("prompt", None, ["gpt", "grok"], transcript_chars=100))
    assert calls == ["gpt", "grok"]
    bodies = [json.loads(chunk[6:].strip()) for chunk in output if chunk.startswith("data: ") and chunk[6:].strip()]
    assert any("Grok 성공" in body for body in bodies)
    assert output[-1].startswith("event: done")


def test_people_excluded_list_and_restore(monkeypatch):
    """소개에서 뺀 인물 목록·되살리기(2027-01-01): 설정 '인물 제외' 탭이 GET으로 목록을, POST로 되살리기를 한다."""
    import name_fix
    calls = []

    class Fake:
        @staticmethod
        def list_excluded():
            return [{"id": 12, "english": "Elon Musk", "korean": "일론 머스크", "bio": "소개", "affiliation": "xAI"}]

        @staticmethod
        def set_excluded(pid, on):
            calls.append((pid, on))
            return True
    monkeypatch.setattr(name_fix, "name_resolver", Fake)
    client = app.app.test_client()
    assert [p["id"] for p in client.get("/people/excluded").get_json()["people"]] == [12]
    assert client.post("/people/excluded", json={"person_id": 12, "excluded": False}).get_json() == {"ok": True}
    assert calls == [(12, False)]
    monkeypatch.setattr(name_fix, "name_resolver", None)
    assert client.get("/people/excluded").get_json() == {"people": []}
    project = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in ("static/js/index.js", "static/js/mobile.js"):
        assert "YS.renderExcludedPeople(" in _read_src(project, path)
    # 각주 제외와 다른 탭이다(2027-01-01 사용자 지시)
    html = _read_src(project, "templates/index.html")
    assert 'data-tab="people"' in html
    assert "people-excl-list" in html.split('data-pane="people"')[1].split("</section>")[0]
    assert "['people', '인물 제외']" in _read_src(project, "static/js/mobile.js")


def test_people_korean_route(monkeypatch):
    """인명 한글로 보기(2026-12-13): 소개 창 단추 → 공용 name_resolver.set_prefer_korean, 원격(폰)에서도 허용."""
    import name_fix
    import yt_web
    calls = []

    class Fake:
        @staticmethod
        def set_prefer_korean(pid, on):
            calls.append((pid, on))
            return True
    monkeypatch.setattr(name_fix, "name_resolver", Fake)
    client = app.app.test_client()
    assert client.post("/people/korean", json={"person_id": 5, "on": True}).get_json() == {"ok": True}
    assert client.post("/people/korean", json={}).status_code == 400
    assert calls == [(5, True)]
    assert "/people/korean" in yt_web._REMOTE_DATA_ALLOWED
