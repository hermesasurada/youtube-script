"""youtube-script 타임존(6시간 재시도)·/health·v28 인덱스·마크다운 XSS 새니타이징 회귀 테스트."""
from __future__ import annotations

import logging
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import db
import yt_web


def test_translation_candidates_uses_local_time_for_6h_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "index.db"))
    db.close_conn()
    db.init()
    try:
        conn = db._conn()
        now = datetime.now()
        # 7시간 전(로컬 KST) 실패: 6시간 지났으므로 재시도 대상이어야 한다.
        old_ts = (now - timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")
        # 2시간 전(로컬 KST) 실패: 아직 6시간 안 지났으므로 제외되어야 한다.
        recent_ts = (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        for yt_id, ts in (("vid_old", old_ts), ("vid_recent", recent_ts)):
            conn.execute(
                """INSERT INTO items(md_path, date, stem, title, yt_id, mtime_md, indexed_at)
                   VALUES(?, '20261129', ?, ?, ?, 1.0, 1.0)""",
                (f"20261129/{yt_id}.md", yt_id, yt_id, yt_id),
            )
            conn.execute(
                """INSERT INTO transcript_translation(yt_id, status, error, updated_at)
                   VALUES(?, 'failed', 'Connection timeout', ?)""",
                (yt_id, ts),
            )
        conn.commit()
        cands = [r["yt_id"] for r in db.translation_candidates(limit=10)]
        assert "vid_old" in cands
        assert "vid_recent" not in cands
    finally:
        db.close_conn()


def test_v28_indexes_created_on_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "index.db"))
    db.close_conn()
    db.init()
    try:
        conn = db._conn()
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
        assert ver >= 28
        indexes = {r[1] for r in conn.execute("PRAGMA index_list(items)").fetchall()}
        assert "idx_items_yt_id" in indexes
        assert "idx_items_summary_path" in indexes
    finally:
        db.close_conn()


def test_health_endpoint_and_remote_public_render_block(tmp_path, monkeypatch):
    import app as _app  # noqa: F401 — 라우트 등록

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "index.db"))
    db.close_conn()
    db.init()
    client = yt_web.app.test_client()

    # 로컬 및 원격(Tailscale) 모두 /health 200 JSON 반환
    for addr in ("127.0.0.1", "100.109.86.85"):
        resp = client.get("/health", environ_base={"REMOTE_ADDR": addr})
        assert resp.status_code == 200
        assert resp.get_json() == {"ok": True}
        assert resp.headers.get("Cache-Control") == "no-store"

    # 원격에서 내부용 /collection/<slug>/public-render는 차단(리다이렉트)
    resp_pub = client.get(
        "/collection/test-slug/public-render",
        environ_base={"REMOTE_ADDR": "100.109.86.85"},
    )
    assert resp_pub.status_code == 302

    # werkzeug 필터가 200 /health 로그만 억제
    flt = yt_web._QuietHealthFilter()
    rec_health = logging.LogRecord("werkzeug", logging.INFO, "", 0, '100.109.86.85 - - "GET /health HTTP/1.1" 200 -', (), None)
    rec_err = logging.LogRecord("werkzeug", logging.INFO, "", 0, '100.109.86.85 - - "GET /health HTTP/1.1" 500 -', (), None)
    rec_root = logging.LogRecord("werkzeug", logging.INFO, "", 0, '100.109.86.85 - - "GET / HTTP/1.1" 200 -', (), None)
    assert flt.filter(rec_health) is False
    assert flt.filter(rec_err) is True
    assert flt.filter(rec_root) is True


def test_common_js_sanitizes_markdown_xss_while_keeping_summary_markup():
    root = Path(__file__).resolve().parent.parent
    common_js = root / "static/js/common.js"
    marked_js = root / "static/vendor/marked.min.js"
    script = f"""
const fs = require('fs');
const vm = require('vm');
const ctx = {{
  addEventListener() {{}},
  removeEventListener() {{}},
  document: {{ addEventListener() {{}}, documentElement: {{}}, readyState: 'complete' }},
  MutationObserver: class {{ observe() {{}} }},
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
  location: {{ protocol: 'file:' }},
  console,
}};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.runInNewContext(fs.readFileSync({str(marked_js)!r}, 'utf8'), ctx);
vm.runInNewContext(fs.readFileSync({str(common_js)!r}, 'utf8'), ctx);
delete ctx.document;
const md = [
  '# 제목',
  '',
  '안전 링크: [YouTube](https://youtu.be/abc) / 악성 링크: [클릭](javascript:alert(1))',
  '',
  '<script>alert(1)</script><img src="/sframe/a.jpg" onerror="alert(2)">',
  '',
  '<div class="term-notes"><p class="term-note"><strong>HBM</strong> — 고대역폭 메모리</p></div>',
].join('\\n');
const html = ctx.YS.renderMarkdown(md);
if (html.includes('<script')) throw new Error('script survived: ' + html);
if (/onerror=/i.test(html)) throw new Error('onerror survived: ' + html);
if (/javascript:/i.test(html)) throw new Error('javascript href survived: ' + html);
if (!html.includes('href="https://youtu.be/abc"')) throw new Error('safe link lost: ' + html);
if (!html.includes('term-notes')) throw new Error('term-notes lost: ' + html);
if (!html.includes('/sframe/a.jpg')) throw new Error('sframe img lost: ' + html);
console.log('SANITIZE_OK');
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr + res.stdout
    assert "SANITIZE_OK" in res.stdout
