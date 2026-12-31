"""본문 검색 · 큐 상태/까닭/대기 시각 · 모델 실행 경로(2026-12-31 UX 검토 반영)."""
import time
from datetime import datetime, timedelta

import app
import channel_monitor
import cm_health
import db
import yt_models
import yt_queue

SUMMARY = """# 전력망 이야기

## 메타정보

| 항목 | 내용 |
|---|---|
| 업로더 | 그리드채널 |

## ✦ 한눈 요약

- **ERCOT**는 추울 때마다 정전된다.

<div class="kf-strip"><figure><img src="/kf/메타낱말/kf_00022.jpg"></figure></div>

### 화력전력 수요 [01:02]

데이터센터가 늘었다.
"""


def _item(yt_id, summary=SUMMARY, transcript="첫 문장입니다. The grid is fragile. 끝."):
    db.init()
    conn = db._conn()
    conn.execute("DELETE FROM items WHERE yt_id = ?", (yt_id,))
    conn.execute(
        "INSERT INTO items (md_path, stem, mtime_md, indexed_at, summary_path, yt_id, title, uploader, date, transcript, summary, mtime_summary)"
        " VALUES (?, 'st', 1, 1, ?, ?, '제목', '그리드채널', '2026-12-31', ?, ?, ?)",
        (f"/x/{yt_id}.md", f"/x/{yt_id}_s.md", yt_id, transcript, summary, time.time()))
    conn.commit()
    return conn.execute("SELECT rowid AS id FROM items WHERE yt_id = ?", (yt_id,)).fetchone()["id"]


def test_search_scopes_and_snippets():
    i = _item("srch1")
    assert "ERCOT" in db.search_text("ercot", "summary")[i]
    assert "**" not in db.search_text("ercot", "summary")[i]
    assert i in db.search_text("전력", "summary")                 # 낱말 가운데도 찾는다
    assert i in db.search_text("수요 ercot", "summary")           # 순서 무관, 모두 포함
    assert i not in db.search_text("ercot 없는말", "summary")
    assert i not in db.search_text("그리드채널", "summary")        # 메타정보 표는 제목·채널 검색의 몫
    assert i not in db.search_text("메타낱말", "summary")          # 캡처 파일 경로
    assert "fragile" in db.search_text("GRID is", "transcript")[i]
    assert i not in db.search_text("100%", "transcript")
    db._conn().execute("INSERT OR REPLACE INTO summary_notes (md_path, section_key, body, updated_at)"
                       " VALUES ('/x/srch1.md', 'k', '전선주를 다시 볼 것', '')")
    assert "전선주" in db.search_text("전선주", "notes")[i]
    assert db.search_text("  ", "summary") == {} and db.search_text("x", "title") == {}


def test_search_route_is_open_to_phone():
    i = _item("srch2")
    c = app.app.test_client()
    r = c.get("/history/search?scope=summary&q=ERCOT", environ_base={"REMOTE_ADDR": "100.64.0.9"})
    assert r.status_code == 200 and str(i) in r.get_json()["hits"]
    assert c.get("/history/search?scope=title&q=x").status_code == 400


def _queue(yt_id, **cols):
    db.init()
    db.enqueue_video(yt_id, f"https://youtu.be/{yt_id}", yt_id, "manual")
    for k, v in cols.items():
        db._conn().execute(f"UPDATE watch_queue SET {k} = ? WHERE yt_id = ?", (v, yt_id))
    db._conn().commit()


def test_processing_phase_follows_saved_results():
    db.init()
    db._conn().execute("DELETE FROM watch_queue")
    db._conn().execute("DELETE FROM items WHERE yt_id = 'phase1'")
    ago = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    _queue("phase1", status="processing", claimed_at=ago)
    phase = lambda: db.queue_overview()["waiting"][0]["phase"]
    assert phase() == "transcribe"
    db._conn().execute("UPDATE watch_queue SET txt_path = '/x/a.txt'")
    assert phase() == "summary"
    i = _item("phase1")
    assert phase() == "capture"
    assert db.queue_overview()["waiting"][0]["item_id"] == i      # 요약이 나오면 눌러서 연다
    assert app.app.test_client().get("/queue/count").get_json() == {"waiting": 1}


def test_model_hold_moves_eta_and_says_why():
    db.init()
    db._conn().execute("DELETE FROM watch_queue")
    _queue("hold1")
    slots = db.get_monitor_summary_slots()["slots"]
    until = cm_health.hold("You've hit your 5-hour limit", slots)
    try:
        o = yt_queue._attach_queue_eta(db.queue_overview())
        v = o["waiting"][0]
        assert v["why"] == "모델 사용량 한도" and v["eta"] >= until.timestamp() - 1
        cm_health.hold("Invalid API key · Please run /login", slots)
        assert yt_queue._attach_queue_eta(db.queue_overview())["waiting"][0]["why"] == "모델 인증 문제"
    finally:
        import os
        import cm_base
        os.unlink(cm_base.HOLD_PATH)
    o = yt_queue._attach_queue_eta(db.queue_overview())
    assert o["hold"] is None and "why" not in o["waiting"][0]


def test_no_capture_reason_is_kept_on_done_rows():
    assert channel_monitor._no_capture({"ok": True, "n_frames": 3}) == ""
    assert channel_monitor._no_capture({"ok": True, "n_frames": 0}) == "적합한 화면 없음"
    assert channel_monitor._no_capture({"ok": False, "reason": "vision_failed"}) == "판정 실패"
    assert db._no_capture_reason({"reason": db.NO_CAPTURE + "적합한 화면 없음", "capture_on": True}) == "적합한 화면 없음"
    assert db._no_capture_reason({"reason": "", "capture_on": False}) == "설정 제외"
    assert db._no_capture_reason({"reason": "", "capture_on": True}) == ""      # 예전 행은 까닭을 모른다


def test_model_path_uses_real_capture_rule(monkeypatch):
    """Opus가 요약해도 캡처는 Sonnet — 설명문이 아니라 실행 규칙에서 만든다."""
    path = lambda models, at=0: {p["label"]: p["steps"] for p in yt_models._monitor_model_path(
        {"slots": [{"model": m, "effort": None} for m in models], "next_index": at})}
    p = path(["claude-opus-5-6"])
    assert p["요약"] == [yt_models._model_label("claude-opus-5-6")]
    assert "Opus" not in p["캡처"][0] and "Sonnet" in p["캡처"][0]
    assert p["전사"] and p["인명"]
    two = path(["claude-opus-5-6", "gpt-6.2-sol"], at=1)
    assert two["요약"][0] == yt_models._model_label("gpt-6.2-sol")       # 다음 차례부터
    assert two["캡처"][0] == yt_models._model_label("gpt-6.2-sol")
