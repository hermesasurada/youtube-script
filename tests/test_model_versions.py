"""요약 슬롯별 모델 버전(모니터 모델 선택기) — 2026-09-23."""
import llm_gateway
import yt_core
import yt_models
import yt_summary


def test_choices_include_new_models():
    assert "claude-opus-5-5" in llm_gateway.MODEL_VERSION_CHOICES["opus"]
    assert {"gpt-6-sol", "gpt-6-luna"} <= set(llm_gateway.MODEL_VERSION_CHOICES["gpt"])


def test_slots_drop_unknown_models_and_cap_at_five():
    d = [{"model": "opus", "effort": "default"}]
    out = llm_gateway.normalize_summary_slots(
        [{"model": "claude-opus-5-5", "effort": "HIGH"}, {"model": "gpt-9"}], d)
    assert out == [{"model": "claude-opus-5-5", "effort": "high"}]
    assert llm_gateway.normalize_summary_slots([], d) == d
    assert len(llm_gateway.normalize_summary_slots([{"model": "grok"}] * 9, d)) == 5


def test_summary_attempts_follow_slots():
    """요약 실행이 슬롯의 모델·추론을 그대로 쓴다(같은 계열 두 슬롯도 각각)."""
    import app
    att = yt_summary._summary_attempts(slots=[{"model": "gpt-6-sol", "effort": "low"},
                                       {"model": "gpt-6-luna", "effort": "high"},
                                       {"model": "claude-opus-5-5", "effort": "default"}])
    assert [(a["family"], a["model"], a["effort"]) for a in att] == [
        ("gpt", "gpt-6-sol", "low"), ("gpt", "gpt-6-luna", "high"),
        ("opus", "claude-opus-5-5", "default")]


def test_shared_selector_files_match_website_monitor():
    """선택기 JS·CSS는 공용 hermes-reader-fonts/ui 정본을 함께 쓴다."""
    import os
    here = os.path.dirname(os.path.dirname(__file__))
    canonical_dir = os.path.expanduser("~/projects/hermes-reader-fonts/ui")
    for name in ("model-selector.js", "model-selector.css"):
        assert os.path.isfile(os.path.join(canonical_dir, name)), f"공용 정본 없음: {name}"
    for tpl in ("templates/index.html", "templates/mobile.html"):
        with open(os.path.join(here, tpl), encoding="utf-8") as fh:
            html = fh.read()
        assert "/reader-fonts/ui/model-selector.js?" in html, tpl
        assert "/reader-fonts/ui/model-selector.css?" in html, tpl
    assert not os.path.exists(os.path.join(here, "static/js/model-selector.js"))
    assert not os.path.exists(os.path.join(here, "static/css/model-selector.css"))


def test_catalog_changes_validation_and_preserves_legacy(monkeypatch, tmp_path):
    c = llm_gateway.llm_catalog
    monkeypatch.setenv('HERMES_LLM_CATALOG', str(tmp_path / 'catalog.json'))
    data = c.seed()
    data['models'].append(c.entry('gpt-text-only', 'codex', levels=['default', 'low']))
    c.save(data, 0)
    assert llm_gateway.is_valid_summary_slots([{'model': 'gpt-text-only', 'effort': 'low'}])
    assert not llm_gateway.is_valid_summary_slots([{'model': 'gpt-text-only', 'effort': 'high'}])
    legacy = [{'model': 'retired-model', 'effort': 'high'}]
    assert llm_gateway.normalize_summary_slots(legacy, [], preserve_unknown=True) == legacy
    assert llm_gateway.is_valid_summary_slots(legacy, existing=legacy)
    assert not llm_gateway.is_valid_summary_slots(legacy)


def test_grok_catalog_options_and_vision_filter(monkeypatch, tmp_path):
    import app
    c = llm_gateway.llm_catalog
    monkeypatch.setenv('HERMES_LLM_CATALOG', str(tmp_path / 'catalog.json'))
    data = c.seed()
    data['models'].append(c.entry('grok-4.7', 'grok', levels=['default']))
    data['models'].append(c.entry('grok-vision-test', 'grok', levels=['default'], vision=True))
    c.save(data, 0)
    monkeypatch.setattr(app.db, 'get_monitor_summary_slots', lambda: {'slots': [], 'next_index': 0})
    payload = yt_models._monitor_model_payload()
    assert 'grok-4.7' in {x['value'] for x in payload['model_options']}
    assert 'capture_models' not in payload and 'capture_options' not in payload   # 캡처 설정은 없다
    assert llm_gateway.is_valid_summary_slots([{'model': 'grok-4.7', 'effort': 'default'}])
    assert not llm_gateway.is_valid_summary_slots([{'model': 'grok-4.7', 'effort': 'high'}])
    assert llm_gateway.grok_call_model('grok-4.7', 'old-model') == 'grok-4.7'


def test_grok_summary_passes_selected_model(monkeypatch):
    import app
    from contextlib import nullcontext
    commands = []
    monkeypatch.setattr(yt_core, 'GROK_BIN', '/bin/echo')
    monkeypatch.setattr(llm_gateway, 'llm_track', lambda *a, **kw: nullcontext(None))
    monkeypatch.setattr(llm_gateway, 'llm_fill', lambda *a, **kw: None)
    monkeypatch.setattr(llm_gateway, 'run_command', lambda cmd, **kw: commands.append(cmd) or llm_gateway.ProcessResult(0, '요약', '', False))
    yt_summary._summarize_with_grok('test', model='grok-4.7')
    assert commands[0][commands[0].index('-m') + 1] == 'grok-4.7'
