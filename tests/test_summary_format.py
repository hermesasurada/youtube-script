"""기본 요약의 본문 전용 응답 → 기존 저장·SSE 형식."""
import json

import pytest

import brief_rebuild
import document_io
import kf_targets
import llm_runners
import summary_format as fmt
import term_senses
import yt_core
import yt_summary
import yt_titles


META = dict(title="경고, 엔비디아 | AI", uploader="채널 | 부제", duration="3800",
            upload_date="20261216", webpage_url="https://www.youtube.com/watch?v=abcdefghijk")
CORE = """## 3. 핵심 내용

### 전력 [00:00]
ERCOT\\*과 ELCC\\*다.
[각주] ERCOT (Electric Reliability Council of Texas) | 전력망 운영 기관
[각주] ELCC | 실효 용량

그다음은 **PPA**\\*다.

[각주] PPA | 전력 구매 계약

### 비용 [02:11]
비용이 줄었다.

### 결론 [1:00:00]
추가 검증이 필요하다."""


def test_meta_from_transcript_only():
    header = fmt.header(META, "fallback")
    assert header.startswith("# 경고, 엔비디아 | AI\n\n## 1. 메타정보\n")
    assert "| --- | --- |\n| 제목 | 경고, 엔비디아 \\| AI |" in header
    assert "| 업로더 | 채널 \\| 부제 |" in header
    assert "| 날짜 | 2026-12-16 |" in header and "| 길이 | 1:03:20 |" in header
    local = fmt.header({"source_file": "녹음.mp3", "duration": "unknown"}, "fallback")
    assert local.startswith("# 녹음.mp3") and "| URL |" not in local and "| 길이 |" not in local


def test_notes_group_by_paragraph_escape_and_keep_html():
    text = yt_summary._prepare_summary_body(CORE)
    assert text.count('<div class="term-notes">') == 2
    assert term_senses.notes_in(text) == [
        ("ERCOT", "전력망 운영 기관"), ("ELCC", "실효 용량"), ("PPA", "전력 구매 계약")]
    assert text.index("</div>") < text.index("그다음") < text.index("<strong>PPA")
    assert yt_summary._prepare_summary_body(text) == text
    prompt, n = brief_rebuild.build_prompt(text)
    assert n == 3 and "전력망 운영 기관" not in prompt and "[각주]" not in prompt
    line = "[각주] R&D | <값> & 조건"
    escaped = fmt.render_notes(line + "\n\n" + line)
    assert escaped.count("<strong>R&amp;D</strong> — &lt;값&gt; &amp; 조건") == 1
    assert fmt.render_notes("~~~\n" + line + "\n~~~") == "~~~\n" + line + "\n~~~"


def test_inspect_clip_absolute_time_and_warnings():
    assert fmt.inspect_body(CORE.replace("[00:00]", "[0:18]"), META)[1] == []
    meta = {"clip_start": 3600, "duration": 60}
    good = "## 3. 핵심 내용\n### 가 [1:00:00]\n가\n### 나 [1:00:02]\n나\n### 다 [1:00:59]\n다"
    assert fmt.inspect_body(good, meta) == (good, [])
    bad = good.replace("1:00:00", "59:59").replace("1:00:59", "1:01:00")
    assert len(fmt.inspect_body(bad, meta)[1]) == 2
    body = good.replace("1:00:02", "1:00:00").replace("\n나\n", "\n").replace("1:00:59", "01:60")
    issues = fmt.inspect_body(body, meta)[1]
    assert len(issues) == 3 and any("빈 섹션" in x for x in issues)
    assert fmt.inspect_body(good + "\n### 라\n본문", meta)[1] == ["4번 시각 형식 오류 또는 누락"]
    assert fmt.inspect_body(good + "\n### 라 [1:00:11]\n역순", meta)[1] == ["4번 시각 중복 또는 역순"]


@pytest.mark.parametrize("reply", ["죄송합니다.", "# 제목만", "## 3. 핵심 내용\n### 제목 [00:00]",
                                   "## 3. 핵심 내용\n[각주] ABC | 설명"])
def test_empty_responses_are_not_rescued_by_header(reply):
    assert not fmt.inspect_body(fmt.render_notes(reply), META)[0]


def test_only_missing_body_triggers_fallback(monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(yt_summary, "_summarize_with_gpt",
                        lambda *a, **kw: calls.append("gpt") or ("# 제목만", ""))
    monkeypatch.setattr(yt_summary, "_summarize_with_grok",
                        lambda *a, **kw: calls.append("grok") or ("## 3. 핵심 내용\n### 주제 [99:99]\n본문", ""))
    output = list(yt_summary._summarize_ordered("전사", None, ["gpt", "grok"], meta=META, brief=False))
    assert calls == ["gpt", "grok"] and output[-1].startswith("event: done")
    assert "요약 구조 경고" in caplog.text and "소제목 1개" in caplog.text and "시각 형식" in caplog.text


@pytest.mark.parametrize("route", ["ordered_opus", "ordered_gpt", "manual_opus", "manual_grok"])
def test_response_reassembled_on_every_path(tmp_path, monkeypatch, route):
    import app
    md = tmp_path / "source.md"
    md.write_text(document_io.render_markdown(META, "[00:00] 전사"), encoding="utf-8")
    dest = tmp_path / "summary.md"
    monkeypatch.setattr(yt_core, "_check_res_path", lambda p: (str(md), None))
    monkeypatch.setattr(yt_summary, "_summary_path_for_md", lambda p: str(dest))
    monkeypatch.setattr(yt_summary, "_reindex_summary", lambda *a: None)
    monkeypatch.setattr(yt_summary.name_fix, "schedule", lambda *a, **kw: None)
    monkeypatch.setattr(yt_core, "GROK_FALLBACK", True)
    family = route.split("_")[1]

    def stream(*a, **kw):
        yield "text", CORE
        return llm_runners.StreamOutcome(text=CORE, chunks=[CORE])

    monkeypatch.setattr(llm_runners, "stream_claude", stream)
    monkeypatch.setattr(yt_summary, "_summarize_with_gpt", lambda *a, **kw: (
        yt_summary._prepare_summary_body("# 잘못된 원제\n## 1. 메타정보\n## 2. 한눈 요약\n" + CORE), ""))
    monkeypatch.setattr(yt_summary, "_summarize_with_grok", lambda *a, **kw: (
        yt_summary._prepare_summary_body(CORE), ""))
    monkeypatch.setitem(yt_titles._TITLE_TR_PROVIDERS, family, lambda *a, **kw: ("- A\n- B\n- C", ""))
    payload = {"txt_path": str(md), "skip_claude": route == "manual_grok"}
    if route.startswith("ordered"):
        payload["models"] = [family]
    stream_text = app.app.test_client().post("/summarize", json=payload).get_data(as_text=True)
    assert "event: done" in stream_text
    final = stream_text.split("event: reset")[-1]
    result = "".join(json.loads(x[6:]) for x in final.splitlines() if x.startswith("data: ") and x[6:].strip())
    assert result == dest.read_text(encoding="utf-8")
    assert result.count("## 1. 메타정보") == result.count("## 2. 한눈 요약") == 1
    assert "잘못된 원제" not in result and "[각주]" not in result and "## 2. 한눈 요약\n\n- A" in result
    assert len(term_senses.notes_in(result)) == 3
    parsed = kf_targets.parse_summary(str(dest))
    assert parsed["title"] == META["title"] and parsed["url"] == META["webpage_url"]
    assert [h["start"] for h in parsed["headings"] if h["level"] == 3] == [0, 131, 3600]
