"""실제 화면(PC `/`, 폰 `/m`)을 Chrome으로 띄워 보는 시험 — tools/test_late_responses.cjs(2026-12-31).

늦게 온 저장·읽음·증류 응답이 그사이 연 다른 영상을 바꾸던 결함은 문자열 배선 검사로 잡히지 않았다.
node·playwright·Chrome이 없으면 건너뛴다.
"""
import os
import subprocess
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server

import app

ROOT = Path(__file__).resolve().parent.parent
NODE = Path.home() / ".hermes/node/bin/node"
MODULES = Path.home() / ".hermes/hermes-agent/node_modules/.pnpm/node_modules"


@pytest.mark.skipif(not (NODE.exists() and (MODULES / "playwright").exists()
                         and Path("/Applications/Google Chrome.app").exists()), reason="node·playwright·Chrome 없음")
def test_late_responses_do_not_touch_another_video():
    server = make_server("127.0.0.1", 0, app.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        r = subprocess.run([str(NODE), str(ROOT / "tools/test_late_responses.cjs")], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "BASE": f"http://127.0.0.1:{server.server_port}", "NODE_PATH": str(MODULES), "PW_CHANNEL": "chrome"})
    finally:
        server.shutdown()
    assert r.returncode == 0, r.stdout + r.stderr
