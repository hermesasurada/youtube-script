"""전사 슬롯 — 2026-12-11 사용자 지시.

설정창에서 whisper·Gemini 무료·유료·Cohere를 우선순위로 고르고(1~5칸), 60분 이상 영상은 Gemini 무료를 건너뛴다.
Gemini 결과는 whisper JSON 모양으로 써서 뒤 단계(시각 마커·말 없는 영상·붕괴 판정)가 그대로 탄다.
"""
import json
import queue
import sqlite3
import threading

import app
import db
import yt_asr
import yt_core
import yt_jobs
import yt_transcribe

FREE = "gemini/free/gemini-transcribe-1"
PAID = "gemini/paid/gemini-transcribe-1"
WHISPER = yt_asr.WHISPER_VALUE


def test_plan_skips_free_from_60_minutes():
    use, skipped = yt_asr.plan([FREE, WHISPER], 59 * 60 + 59)
    assert use == [FREE, WHISPER] and skipped == []
    use, skipped = yt_asr.plan([FREE, PAID, WHISPER], 3600)
    assert use == [PAID, WHISPER] and len(skipped) == 1 and "60분" in skipped[0]
    # 무료만 골랐는데 긴 영상이면 whisper로 돈다(전사가 멈추면 안 된다)
    assert yt_asr.plan([FREE], 7200)[0] == [WHISPER]
    # 실행기가 없는 값은 빼고 넘어간다
    use, skipped = yt_asr.plan(["openai/paid/whisper-1", PAID], 60)
    assert use == [PAID] and "실행기 없음" in skipped[0]


def test_normalize_and_validate():
    assert yt_asr.normalize([]) == [WHISPER]
    assert yt_asr.normalize([FREE, FREE, PAID, WHISPER, "x"]) == [FREE, PAID, WHISPER, "x"]
    assert yt_asr.normalize(["a", "b", "c", "d", "e", "f"]) == ["a", "b", "c", "d", "e"]   # 최대 5칸
    assert yt_asr.is_valid([FREE, WHISPER])
    assert not yt_asr.is_valid([])                       # 최소 1칸
    assert not yt_asr.is_valid([FREE, PAID, WHISPER, FREE])   # 중복
    assert yt_asr.is_valid([FREE, PAID, WHISPER, "local/macmini/cohere-transcribe-2.0"],
                           existing=["local/macmini/cohere-transcribe-2.0"])   # 4칸
    assert not yt_asr.is_valid([FREE, PAID, WHISPER, "local/macmini/cohere-transcribe-2.0", "a/b/c", "d/e/f"])  # 최대 5칸
    assert not yt_asr.is_valid([FREE, FREE])             # 중복
    assert not yt_asr.is_valid(["local/macmini/qwen3.8-27b"])   # 전사 실행기 없음
    # 목록에서 빠진 값도 이미 저장돼 있던 것이면 받는다
    assert yt_asr.is_valid(["gemini/free/gemini-transcribe-0"], existing=["gemini/free/gemini-transcribe-0"])


def test_segments_cut_on_utf8_byte_offsets_and_sentence_ends():
    text = "솔리다임은 중단합니다. Next sentence here"
    raw = text.encode("utf-8")
    words, pos = [], 0
    for i, w in enumerate(["솔리다임은", "중단합니다.", "Next", "sentence", "here"]):
        b0 = raw.index(w.encode("utf-8"), pos)
        b1 = b0 + len(w.encode("utf-8"))
        pos = b1
        words.append({"type": "word_info", "text": w, "start_index": b0, "end_index": b1,
                      "start_offset": f"{i * 0.5:.3f}s", "end_offset": f"{i * 0.5 + 0.4:.3f}s"})
    words[3]["start_offset"], words[3]["end_offset"] = "5.0s", "5.4s"     # 1.5초 넘는 쉼 → 새 세그먼트
    words[4]["start_offset"], words[4]["end_offset"] = "5.5s", "5.9s"
    segs = yt_asr.to_segments(text, words)
    assert [s["text"].strip() for s in segs] == ["솔리다임은 중단합니다.", "Next", "sentence here"]
    assert segs[0]["offsets"] == {"from": 0, "to": 900}
    assert segs[2]["offsets"]["from"] == 5000


def test_segments_without_word_times_fall_back_to_whole_text():
    assert yt_asr.to_segments("  본문만 있음  ", []) == [{"text": " 본문만 있음", "offsets": {"from": 0, "to": 0}}]


def test_gemini_json_feeds_existing_parser(tmp_path):
    segs = [{"text": " 첫 문장.", "offsets": {"from": 0, "to": 2000}},
            {"text": " 둘째 문장.", "offsets": {"from": 20000, "to": 22000}}]
    j = tmp_path / "a.mp3.json"
    j.write_text(json.dumps({"transcription": segs, "transcriber": FREE}, ensure_ascii=False))
    assert yt_transcribe._parse_transcript(str(j)) == "[00:00] 첫 문장.\n[00:20] 둘째 문장."
    assert yt_transcribe._looks_collapsed(str(j)) == (False, "")


def test_migration_v30_and_storage(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    db._local.c = None
    try:
        db.init()
        assert db.get_transcribe_slots() == [WHISPER]             # 기본 = 지금까지와 같은 whisper 단독
        assert db.set_transcribe_slots([FREE, WHISPER]) == [FREE, WHISPER]
        conn = sqlite3.connect(path)
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 30
        conn.close()
    finally:
        db._local.c = None


def _job(tmp_path, total=600.0):
    jid = "tr-test"
    yt_core.jobs[jid] = {"queue": queue.Queue(), "stop_event": threading.Event(), "meta": {"title": "t"}}
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    return jid, str(audio)


def test_slot_loop_falls_through_to_next(tmp_path, monkeypatch):
    jid, audio = _job(tmp_path)
    monkeypatch.setattr(db, "get_transcribe_slots", lambda: [PAID, WHISPER])
    monkeypatch.setattr(yt_core, "get_file_duration", lambda p: 600.0)
    calls = []
    monkeypatch.setattr(yt_asr, "run_gemini", lambda j, a, v, title=None: calls.append(v) or (1, "HTTP 429 (한도 초과)"))
    monkeypatch.setattr(yt_jobs, "_whisper_pass", lambda *a: calls.append("whisper") or 0)
    rc = yt_jobs._transcribe_with_slots(jid, audio, "auto", "4", 600.0)
    assert rc == 0 and calls == [PAID, "whisper"]
    assert yt_core.jobs[jid]["transcriber"] == WHISPER
    msgs = []
    while not yt_core.jobs[jid]["queue"].empty():
        msgs.append(yt_core.jobs[jid]["queue"].get())
    assert any("다음 슬롯" in str(m) for m in msgs)


def test_slot_loop_long_video_skips_free(tmp_path, monkeypatch):
    jid, audio = _job(tmp_path)
    monkeypatch.setattr(db, "get_transcribe_slots", lambda: [FREE, PAID])
    monkeypatch.setattr(yt_core, "get_file_duration", lambda p: 2 * 3600.0)
    used = []

    def fake(j, a, v, title=None):
        used.append(v)
        with open(a + ".json", "w") as fh:
            json.dump({"transcription": [{"text": " 내용 " * 400, "offsets": {"from": 0, "to": 1000}}]}, fh)
        return 0, ""
    monkeypatch.setattr(yt_asr, "run_gemini", fake)
    assert yt_jobs._transcribe_with_slots(jid, audio, "auto", "4", 7200.0) == 0
    assert used == [PAID]


def test_settings_api_roundtrip():
    client = app.app.test_client()
    before = db.get_transcribe_slots()
    try:
        d = client.get("/channels").get_json()
        assert d["transcribe_slots"] == before
        assert {o["value"] for o in d["transcribe_options"]} >= {WHISPER, FREE, PAID}
        assert d["transcribe_free_max_min"] == 60
        r = client.patch("/channels/model-orders", json={"transcribe_slots": [FREE, WHISPER]})
        assert r.status_code == 200 and r.get_json()["transcribe_slots"] == [FREE, WHISPER]
        for bad in ([], [FREE, FREE], ["local/macmini/qwen3.8-27b"], [FREE, PAID, WHISPER, "x/y/z"]):
            assert client.patch("/channels/model-orders", json={"transcribe_slots": bad}).status_code == 400, bad
        assert db.get_transcribe_slots() == [FREE, WHISPER]
    finally:
        db.set_transcribe_slots(before)


def test_free_slot_retries_twice_30s_apart(monkeypatch):
    """2026-12-11 사용자 지시: 무료 칸은 실패하면 30초 간격으로 2회 재시도(유료·키 없음은 재시도 없음)."""
    import threading
    import queue as _queue
    import yt_core
    yt_core.jobs["t-free"] = {"queue": _queue.Queue(), "stop_event": threading.Event()}
    waits = []
    monkeypatch.setattr(yt_core.jobs["t-free"]["stop_event"], "wait", lambda s: waits.append(s) or False)
    results = iter([(1, "HTTP 503: high demand"), (1, "HTTP 503: high demand"), (0, "")])
    calls = []
    monkeypatch.setattr(yt_asr, "_gemini_once", lambda j, a, v, title=None: calls.append(v) or next(results))
    assert yt_asr.run_gemini("t-free", "/x.mp3", "gemini/free/gemini-transcribe-1") == (0, "")
    assert len(calls) == 3 and waits == [30.0, 30.0]
    calls.clear(); waits.clear()
    monkeypatch.setattr(yt_asr, "_gemini_once", lambda j, a, v, title=None: calls.append(v) or (1, "HTTP 503"))
    assert yt_asr.run_gemini("t-free", "/x.mp3", "gemini/free/gemini-transcribe-1")[0] == 1
    assert len(calls) == 3                                       # 처음 1번 + 재시도 2번, 그다음은 다음 칸
    calls.clear()
    assert yt_asr.run_gemini("t-free", "/x.mp3", "gemini/paid/gemini-transcribe-1")[0] == 1
    assert len(calls) == 1                                       # 유료는 재시도 없음
    calls.clear()
    monkeypatch.setattr(yt_asr, "_gemini_once", lambda j, a, v, title=None: calls.append(v) or (1, "Gemini 무료 키 없음(x)"))
    yt_asr.run_gemini("t-free", "/x.mp3", "gemini/free/gemini-transcribe-1")
    assert len(calls) == 1                                       # 키가 없으면 기다려도 소용없다
    yt_core.jobs.pop("t-free", None)


# ── 영상별 맞춤 단어장(2026-12-13 사용자 지시) ──────────────────────────────
def _vocab_sources(tmp_path, monkeypatch):
    reg = {"companies": {
        "SpaceX": {"aliases": ["스페이스X", "Starlink"], "chip_aliases": ["spacex", "스페이스엑스"], "products": ["Starship"]},
        "Target": {"aliases": []},
        "Apple Inc.": {"aliases": ["Apple", "애플"]},
        "삼성전자": {"aliases": ["삼성"]},
    }}
    p = tmp_path / "reg.json"
    p.write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(yt_asr, "COMPANY_REGISTRY", str(p))
    g = tmp_path / "glossary.db"
    con = sqlite3.connect(g)
    con.execute("CREATE TABLE terms (term TEXT, full_name TEXT, korean TEXT, forms_json TEXT)")
    con.execute("INSERT INTO terms VALUES ('CXL', 'Compute Express Link', '', '[]'), ('actuator', '', '액추에이터', '[]')")
    con.commit(); con.close()
    monkeypatch.setenv("HERMES_TERM_GLOSSARY_DB", str(g))
    yt_asr._vocab_cache.clear()


def test_vocabulary_picks_names_this_video_mentions(tmp_path, monkeypatch):
    _vocab_sources(tmp_path, monkeypatch)
    v = yt_asr.vocabulary("스페이스X는 왜 IPO를 서두르나", ["스타십 발사와 액추에이터"], [],
                          "We target growth. 애플리케이션 이야기. https://Apple.com/x CXL 메모리")
    assert v[:1] == ["IPO"]                       # 한글 제목에 섞인 라틴 이름이 먼저
    assert "SpaceX" in v                          # 한글 별칭(스페이스X는)으로 찾아 원문 표기
    assert "CXL" in v and "actuator" in v         # 용어집: 약어, 한글 표기로 찾은 라틴 용어
    assert "Target" not in v                      # 'target'은 소문자 일반어 — 대소문자가 맞아야 한다
    assert "Apple" not in v                       # '애플리케이션'·URL 안의 Apple은 언급이 아니다
    assert "Starship" not in v                    # 제품명은 라틴 표기로 나와야 찾는다(스타십은 별칭 아님)
    assert "삼성전자" not in v                     # 원문 표기가 한글뿐인 회사는 넣지 않는다


def test_vocabulary_english_title_case_is_not_a_name(tmp_path, monkeypatch):
    _vocab_sources(tmp_path, monkeypatch)
    v = yt_asr.vocabulary("Why Copper Miners Are Turning to Microbes", ["The Lab", "How OpenAI Works"], [], "")
    assert v == ["OpenAI"]
    assert len(yt_asr.vocabulary("A B", [], [], " ".join(f"스페이스X {i}" for i in range(5)), limit=0)) == 0


def test_vocabulary_missing_sources_never_break(tmp_path, monkeypatch):
    monkeypatch.setattr(yt_asr, "COMPANY_REGISTRY", str(tmp_path / "none.json"))
    monkeypatch.setenv("HERMES_TERM_GLOSSARY_DB", str(tmp_path / "none.db"))
    yt_asr._vocab_cache.clear()
    assert yt_asr.vocabulary("SpaceX 이야기", [], [], "") == ["SpaceX"]
    assert yt_asr.job_vocabulary("no-such-job") == []


def test_interaction_sends_vocabulary_only_when_present(monkeypatch):
    sent = []

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"{}"

    def fake_request(url, *, key, method="GET", body=None, headers=None, timeout=60):
        sent.append(json.loads(body))
        return _Resp()
    monkeypatch.setattr(yt_asr, "_request", fake_request)
    yt_asr._interaction({"type": "audio"}, "k", "gemini-transcribe-1", ["SpaceX"])
    yt_asr._interaction({"type": "audio"}, "k", "gemini-transcribe-1", [])
    cfg = [b["generation_config"]["transcription_config"] for b in sent]
    assert cfg[0]["custom_vocabulary"] == ["SpaceX"] and cfg[0]["mode"]["type"] == "verbatim"
    assert "custom_vocabulary" not in cfg[1]


# ── Cohere 칸(2026-12-13) ──────────────────────────────────────────────
COHERE = "local/macmini/cohere-transcribe-2.0"


def test_cohere_slot_is_runnable_and_selectable():
    assert yt_asr.kind_of(COHERE) == "cohere"
    assert yt_asr.plan([COHERE, WHISPER], 7200)[0] == [COHERE, WHISPER]   # 60분 규칙은 Gemini 무료만
    assert yt_asr.is_valid([COHERE, WHISPER], existing=[COHERE])


def test_cohere_language_falls_back_to_auto():
    assert yt_asr.cohere_language("ko") == "ko"
    assert yt_asr.cohere_language("auto", "en") == "en"      # 감지 실패면 제작자 선언 언어
    assert yt_asr.cohere_language("ru", "") == "auto"       # Cohere가 모르는 언어
    assert yt_asr.cohere_language("", "") == "auto"


def test_cohere_segments_cut_and_skip_music():
    raw = {"segments": [
        {"start": 0, "end": 30, "text": "", "words": []},                       # 음악 구간
        {"start": 30, "end": 60, "text": "안녕하세요. 오늘은 SpaceX 얘기",
         "words": [{"word": "안녕하세요.", "start": 30.1, "end": 30.9},
                   {"word": "오늘은", "start": 31.0, "end": 31.4},
                   {"word": "SpaceX", "start": 34.0, "end": 34.6},           # 1.5초 넘는 쉼 → 새 줄
                   {"word": "얘기", "start": 34.6, "end": 35.0}]},
        {"start": 60, "end": 90, "text": "시각 없는 구간", "words": []}]}
    segs = yt_asr.cohere_segments(raw)
    assert [s["text"] for s in segs] == [" 안녕하세요.", " 오늘은", " SpaceX 얘기", " 시각 없는 구간"]
    assert segs[0]["offsets"] == {"from": 30100, "to": 30900}
    assert segs[3]["offsets"]["from"] == 60000


def test_run_cohere_writes_whisper_json_and_cleans_up(tmp_path, monkeypatch):
    import sys
    jid, audio = _job(tmp_path)
    fake = tmp_path / "fake_cohere.py"
    fake.write_text(
        "import json,sys\n"
        "a,out,lang,model=sys.argv[1:]\n"
        "json.dump({'text':'하나. 둘','language':lang,'load_sec':0.1,'segments':[{'start':0,'end':5,'text':'하나. 둘',"
        "'words':[{'word':'하나.','start':0.0,'end':0.5},{'word':'둘','start':0.6,'end':1.0}]}]},open(out,'w'))\n")
    monkeypatch.setattr(yt_asr, "COHERE_PYTHON", sys.executable)
    monkeypatch.setattr(yt_asr, "COHERE_SCRIPT", str(fake))
    monkeypatch.setattr(yt_asr, "COHERE_MODEL", str(tmp_path))
    assert yt_asr.run_cohere(jid, audio, COHERE, "ko") == (0, "")
    data = json.load(open(audio + ".json", encoding="utf-8"))
    assert data["transcriber"] == COHERE and data["language"] == "ko"
    assert [s["text"] for s in data["transcription"]] == [" 하나.", " 둘"]
    assert not any(p.name.startswith("a.mp3.cohere") for p in tmp_path.iterdir())
    assert "하나. 둘" in yt_transcribe._parse_transcript(audio + ".json").replace("\n", " ")


def test_run_cohere_failure_reports_reason(tmp_path, monkeypatch):
    import sys
    jid, audio = _job(tmp_path)
    fake = tmp_path / "boom.py"
    fake.write_text("import sys\nprint('ValueError: Unsupported language: xx')\nsys.exit(1)\n")
    monkeypatch.setattr(yt_asr, "COHERE_PYTHON", sys.executable)
    monkeypatch.setattr(yt_asr, "COHERE_SCRIPT", str(fake))
    monkeypatch.setattr(yt_asr, "COHERE_MODEL", str(tmp_path))
    rc, reason = yt_asr.run_cohere(jid, audio, COHERE, "ko")
    assert rc == 1 and "Unsupported language" in reason
    monkeypatch.setattr(yt_asr, "COHERE_MODEL", str(tmp_path / "missing"))
    assert "모델 폴더 없음" in yt_asr.run_cohere(jid, audio, COHERE, "ko")[1]


def test_slot_loop_passes_resolved_language_to_cohere(tmp_path, monkeypatch):
    jid, audio = _job(tmp_path)
    yt_core.jobs[jid]["declared_language"] = "en"
    monkeypatch.setattr(db, "get_transcribe_slots", lambda: [COHERE, WHISPER])
    monkeypatch.setattr(yt_core, "get_file_duration", lambda p: 600.0)
    monkeypatch.setattr(yt_transcribe, "resolve_language", lambda j, a, lang, total, thr: "ko")
    got = []

    def fake(j, a, v, language):
        got.append((v, language))
        with open(a + ".json", "w") as fh:
            json.dump({"transcription": [{"text": " 내용 " * 400, "offsets": {"from": 0, "to": 1000}}]}, fh)
        return 0, ""
    monkeypatch.setattr(yt_asr, "run_cohere", fake)
    monkeypatch.setattr(yt_jobs, "_whisper_pass", lambda *a: (_ for _ in ()).throw(AssertionError("whisper 안 돔")))
    assert yt_jobs._transcribe_with_slots(jid, audio, "auto", "4", 600.0) == 0
    assert got == [(COHERE, "ko")] and yt_core.jobs[jid]["transcriber"] == COHERE


def _log_db(tmp_path, monkeypatch):
    path = tmp_path / "calls.db"
    monkeypatch.setenv("HERMES_LLM_LOG_DB", str(path))
    monkeypatch.delenv("HERMES_LLM_LOG_DISABLED", raising=False)
    monkeypatch.setenv("HERMES_LLM_LOG_ALIASES", str(tmp_path / "no-aliases.json"))
    return path


def _rows(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("SELECT provider, model, purpose, title, status, error, backend, meta FROM calls")]


def test_local_slots_leave_llm_log_rows(tmp_path, monkeypatch):
    """whisper·Cohere 칸도 호출 이력에 1행씩(provider local, purpose transcribe, cost 0) — 2026-12-13 사용자 지시."""
    import sys
    db_path = _log_db(tmp_path, monkeypatch)
    jid, audio = _job(tmp_path)
    yt_core.jobs[jid]["resolved_language"] = "ko"
    monkeypatch.setattr(yt_core, "get_file_duration", lambda p: 600.0)
    # whisper 실패 → Cohere 성공
    monkeypatch.setattr(db, "get_transcribe_slots", lambda: [WHISPER, COHERE])
    monkeypatch.setattr(yt_jobs, "_whisper_pass", lambda *a: 3)
    yt_core.jobs[jid]["last_log"] = "whisper 죽음"
    fake = tmp_path / "fake_cohere.py"
    fake.write_text(
        "import json,sys\n"
        "a,out,lang,model=sys.argv[1:]\n"
        "json.dump({'text':'내용 '*400,'language':lang,'load_sec':0.2,'segments':[{'start':0,'end':5,'text':'x',"
        "'words':[{'word':'내용 '*400,'start':0.0,'end':0.5}]}]},open(out,'w'))\n")
    monkeypatch.setattr(yt_asr, "COHERE_PYTHON", sys.executable)
    monkeypatch.setattr(yt_asr, "COHERE_SCRIPT", str(fake))
    monkeypatch.setattr(yt_asr, "COHERE_MODEL", str(tmp_path))
    assert yt_jobs._transcribe_with_slots(jid, audio, "auto", "4", 600.0) == 0
    rows = _rows(db_path)
    assert [(r["provider"], r["model"], r["purpose"], r["status"]) for r in rows] == [
        ("local", "whisper-large-v3", "transcribe", "error"), ("local", "cohere-transcribe-2.0", "transcribe", "ok")]
    w, c = (json.loads(r["meta"]) for r in rows)
    assert rows[0]["error"] == "whisper 죽음" and rows[0]["backend"] == "whisper.cpp"
    assert w["cost_usd"] == 0.0 and w["language"] == "ko" and w["audio_sec"] == 600.0
    assert c["cost_usd"] == 0.0 and c["language"] == "ko" and c["load_sec"] == 0.2 and c["chars"] > 0
    assert rows[1]["backend"] == "mlx-audio" and rows[1]["title"] == "t"


def test_cohere_failure_is_logged(tmp_path, monkeypatch):
    import sys
    db_path = _log_db(tmp_path, monkeypatch)
    jid, audio = _job(tmp_path)
    fake = tmp_path / "bad.py"
    fake.write_text("import sys\nopen(sys.argv[2],'w').write('{broken')\n")       # 깨진 출력도 이력에 남는다
    monkeypatch.setattr(yt_asr, "COHERE_PYTHON", sys.executable)
    monkeypatch.setattr(yt_asr, "COHERE_SCRIPT", str(fake))
    monkeypatch.setattr(yt_asr, "COHERE_MODEL", str(tmp_path))
    rc, reason = yt_asr.run_cohere(jid, audio, COHERE, "en")
    assert rc == 1 and "JSONDecodeError" in reason
    (row,) = _rows(db_path)
    assert row["status"] == "error" and "JSONDecodeError" in row["error"]
