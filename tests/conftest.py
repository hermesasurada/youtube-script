"""pytest 공통 설정 — 테스트가 실제 데이터/DB를 건드리지 않도록 import 전에 환경 격리.

  - 저장소 루트를 import 경로에 추가
  - DB_PATH를 임시 파일로 지정(db.py가 import 시 DB_PATH를 읽으므로 import보다 먼저 설정해야 함)
"""
import os
# 실 DB(~/.hermes/data/llm_calls.db) 보호: 테스트 중 mock된 LLM 호출이 이력을 남기지 않게 한다.
# 배선 테스트는 monkeypatch로 HERMES_LLM_LOG_DB(임시)와 HERMES_LLM_LOG_DISABLED=""를 켠다.
os.environ.setdefault("HERMES_LLM_LOG_DISABLED", "1")
# 공용 용어집의 통합 제외(db.shared_term_exclusions)가 운영 DB를 읽지 않게 — 없는 파일이면 빈 목록이 온다
os.environ.setdefault("HERMES_TERM_GLOSSARY_DB", "/nonexistent/yt-tests/term_glossary.db")
# wm 알려진 약어(term_glossary.known_forms("wm"))도 실제 wm 파일을 읽지 않게
os.environ.setdefault("TERM_GLOSSARY_WM_TERMS", "/nonexistent/yt-tests/wm_terms.py")
import os
import sys
import tempfile
# 운영 감시기의 한도 보류 기록(cm_health.hold)을 읽거나 쓰지 않게
os.environ.setdefault("MONITOR_HOLD", os.path.join(tempfile.mkdtemp(prefix="yts_hold_"), "hold.json"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(prefix="yts_test_"), "test.db"))
