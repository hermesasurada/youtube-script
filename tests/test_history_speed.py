"""이력 목록 조회가 큰 전사 본문을 훑지 않는지 확인한다(2026-12-22, DB v32 덮개 색인).

쿼리가 읽는 items 열이 늘었는데 색인에 넣지 않으면 조용히 느려지므로 실행 계획으로 잡는다.
"""
import app
import db


def _plans(call) -> str:
    conn, seen = db._conn(), []
    conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        conn.set_trace_callback(None)
    selects = [q for q in seen if q.lstrip().upper().startswith("SELECT")]
    assert selects
    return "\n".join(r[3] for q in selects for r in conn.execute("EXPLAIN QUERY PLAN " + q))


def test_revision_and_excluded_names_use_covering_indexes():
    db.init()
    assert "COVERING INDEX idx_items_revision" in _plans(db.history_revision)
    assert "COVERING INDEX idx_items_channel_names" in _plans(db.distill_excluded_names)


def test_history_returns_current_revision_and_short_reply():
    c = app.app.test_client()
    full = c.get("/history").get_json()
    assert full["revision"] == db.history_revision() and "items" in full
    again = c.get("/history", query_string={"revision": full["revision"]}).get_json()
    assert again == {"revision": full["revision"], "unchanged": True}
