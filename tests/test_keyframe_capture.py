"""캡처 후보 추출 — 균등 프레임 시각, 같은 초 중복, 다운로드 순서."""
import os
import shutil
import subprocess

import pytest

import kf_base
import kf_frames
import kf_vision
import yt_download


def _gray_video(path, seconds=200):
    """밝기로 시각을 새긴 무손실 영상 — 뽑힌 프레임의 실제 시각을 복원할 수 있다."""
    subprocess.run([kf_base.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=black:s=160x90:r=10:d={seconds},format=gray,geq=lum='floor(T)'",
                    "-pix_fmt", "gray", "-c:v", "ffv1", str(path)], check=True)


def _brightness(jpg):
    out = subprocess.run([kf_base.FFMPEG, "-v", "error", "-i", str(jpg), "-f", "rawvideo",
                          "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    return out[len(out) // 2]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 없음")
def test_uniform_frames_carry_their_real_time(tmp_path, monkeypatch):
    video = tmp_path / "v.mkv"
    _gray_video(video)
    monkeypatch.setattr(kf_base, "FRAME_WIDTH", 160)
    monkeypatch.setattr(kf_base, "SCENE_SETTLE", False)
    monkeypatch.setattr(kf_base, "HOLD_SETTLE", False)
    pairs = kf_frames.extract_candidates(str(video), str(tmp_path / "f"))
    uniform = [(ts, p) for ts, p in pairs if os.path.basename(p).startswith("iv_")]
    assert len(uniform) >= 10
    assert uniform[0][0] == pytest.approx(7.5, abs=0.2)       # 간격 15초의 절반 지점부터
    for ts, path in uniform:
        assert abs(_brightness(path) - ts) <= 2               # 적힌 시각 = 화면의 시각


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 없음")
def test_many_scenes_still_settle_to_scene_end(tmp_path, monkeypatch):
    """장면이 많아도(식 길이 한도) 후보로 뽑힌 장면은 끝 프레임으로 바뀐다."""
    video = tmp_path / "v.mkv"
    subprocess.run([kf_base.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=black:s=64x36:r=10:d=900,format=gray,geq=lum='255*mod(floor(T/3),2)'",
                    "-pix_fmt", "gray", "-c:v", "ffv1", str(video)], check=True)
    monkeypatch.setattr(kf_base, "FRAME_WIDTH", 64)
    pairs = kf_frames.extract_candidates(str(video), str(tmp_path / "f"))
    scenes = [ts for ts, p in pairs if os.path.basename(p).startswith("scene_")]
    assert len(scenes) >= 20
    for ts in scenes:
        assert 2.1 <= ts % 3 <= 2.5                           # 다음 장면 0.7초 전(시작이면 0 근처)


def test_same_second_keeps_best_scored_frame():
    kept = [{"ts": 100.2, "file": "kf_00100.jpg", "_vision_score": 2.0},
            {"ts": 100.8, "file": "kf_00100.jpg", "_vision_score": 4.0},
            {"ts": 50.0, "file": "kf_00050.jpg"}]
    assert [(k["ts"]) for k in kf_vision._dedupe_same_second(kept)] == [50.0, 100.8]


def test_same_second_tie_keeps_first_frame():
    kept = [{"ts": 100.2, "file": "kf_00100.jpg"}, {"ts": 100.8, "file": "kf_00100.jpg"}]
    assert [k["ts"] for k in kf_vision._dedupe_same_second(kept)] == [100.2]


class _FakeYDL:
    calls = []
    outcomes = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def download(self, urls):
        _FakeYDL.calls.append(self.opts.get("extractor_args"))
        out = _FakeYDL.outcomes.pop(0)
        if out:
            raise RuntimeError(out)
        open(self.opts["outtmpl"].replace("%(ext)s", "mp4"), "w").close()


@pytest.fixture
def fake_ydl(monkeypatch):
    import yt_dlp
    _FakeYDL.calls, _FakeYDL.outcomes = [], []
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    sleeps = []
    monkeypatch.setattr(yt_download.time, "sleep", sleeps.append)
    return sleeps


def test_download_starts_with_alternate_client(fake_ydl, tmp_path):
    _FakeYDL.outcomes = [None]
    assert kf_frames.download_video("u", str(tmp_path / "v")).endswith(".mp4")
    assert _FakeYDL.calls[0]["youtube"]["player_client"] == ["tv_simply", "web_embedded"]
    assert fake_ydl == []


def test_download_falls_back_to_default_client_then_waits(fake_ydl, tmp_path):
    _FakeYDL.outcomes = ["HTTP Error 403", "HTTP Error 403", None]
    assert kf_frames.download_video("u", str(tmp_path / "v"))
    assert _FakeYDL.calls[1:] == [None, None]
    assert fake_ydl == [75]


def test_download_permanent_error_is_not_retried(fake_ydl, tmp_path):
    _FakeYDL.outcomes = ["Private video"]
    with pytest.raises(RuntimeError):
        kf_frames.download_video("u", str(tmp_path / "v"))
    assert len(_FakeYDL.calls) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 없음")
def test_target_and_comparison_frames_carry_their_real_time(tmp_path, monkeypatch):
    video = tmp_path / "v.mkv"
    subprocess.run([kf_base.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=black:s=160x90:r=10:d=24,format=gray,geq=lum='floor(T*10+0.01)'",
                    "-pix_fmt", "gray", "-c:v", "ffv1", str(video)], check=True)      # 밝기 = 0.1초 단위 시각
    assert [f[7200] for f in kf_frames._read_gray_seconds(str(video))[:4]] == [0, 10, 20, 30]
    monkeypatch.setattr(kf_base, "FRAME_WIDTH", 160)
    monkeypatch.setattr(kf_base, "SCENE_SETTLE", False)
    monkeypatch.setattr(kf_base, "HOLD_SETTLE", False)
    pairs = kf_frames.extract_candidates(str(video), str(tmp_path / "f"), [10.0])
    targets = [(ts, p) for ts, p in pairs if os.path.basename(p).startswith("target_")]
    assert len(targets) >= 3
    for ts, path in targets:
        assert abs(_brightness(path) / 10 - ts) <= 0.2


def _slide(*boxes, bg=240):
    """배경 위에 어두운 사각형(열 범위, 행 범위)을 그린 160×90 프레임."""
    px = bytearray([bg]) * kf_frames._HOLD_PIXELS
    for x0, x1, y0, y1 in boxes:
        for y in range(y0, y1):
            px[y * kf_frames._HOLD_W + x0:y * kf_frames._HOLD_W + x1] = bytes([30]) * (x1 - x0)
    return bytes(px)


TITLE, LEFT, RIGHT, OTHER = (10, 150, 5, 12), (10, 60, 25, 45), (90, 140, 25, 45), (30, 120, 60, 80)


def _timeline(*spans):
    """(장표, 초) 목록을 이어 붙인다."""
    return [frame for frame, seconds in spans for _ in range(seconds)]


def _holds(frames):
    changes = [kf_frames._block_changes(a, b) for a, b in zip(frames, frames[1:])]
    layout = kf_frames._layout(frames, changes)
    return kf_frames._find_holds(changes, layout.watched), layout


def _settled(ts, frames):
    return kf_frames._settled_second(ts, frames, *_holds(frames))


def test_frame_moves_to_the_finished_slide():
    frames = _timeline((_slide(TITLE), 10), (_slide(TITLE, LEFT), 10),
                       (_slide(TITLE, LEFT, RIGHT), 10), (_slide(OTHER), 10))
    assert _settled(12, frames) == 28        # 오른쪽 패널까지 채워진 뒤, 다음 장표 전
    assert _settled(2, frames) == 28


def test_frame_stays_when_next_screen_is_a_new_slide():
    frames = _timeline((_slide(TITLE, LEFT), 20), (_slide(OTHER), 20))
    assert _settled(5, frames) is None


def test_moving_scene_does_not_jump_to_a_different_slide():
    """사람이 말하는 동안(정지 없음)의 프레임이 뒤에 나오는 다른 슬라이드로 바뀌면 안 된다."""
    moving = [_slide((10 + i, 40 + i, 20, 70)) for i in range(40)]
    frames = moving + _timeline((_slide(OTHER), 20))
    assert _settled(5, frames) is None


def test_finished_screen_held_for_a_long_time_does_not_move():
    frames = _timeline((_slide(TITLE, LEFT), 600))
    assert _settled(10, frames) is None


def test_wait_is_capped(monkeypatch):
    monkeypatch.setattr(kf_base, "HOLD_MAX_WAIT", 30)
    frames = _timeline((_slide(TITLE), 10), (_slide(TITLE, LEFT), 10), (_slide(TITLE, LEFT, RIGHT), 100))
    settled = _settled(0, frames)
    assert settled == 30                                      # 40초 뒤 더 채워지는 것까지 기다리지 않는다


def test_constantly_moving_video_has_no_holds():
    frames = [bytes([(i * 37) % 256]) * kf_frames._HOLD_PIXELS for i in range(30)]
    assert _holds(frames)[0] == []


def test_analysis_failure_keeps_original_frames(tmp_path):
    pairs = [(1.0, "a.jpg"), (2.0, "b.jpg")]
    assert kf_frames._settle_unfinished_frames(str(tmp_path / "없음.mp4"), str(tmp_path), pairs) == pairs


def test_changing_subtitles_do_not_hide_the_finished_slide():
    frames = []
    for sec in range(40):
        boxes = [TITLE, LEFT] + ([RIGHT] if sec >= 10 else [])
        width = 30 + (sec // 2 * 17) % 60                       # 2초마다 바뀌는 자막
        frames.append(_slide(*boxes, (80 - width // 2, 80 + width // 2, 76, 84)))
    assert _settled(5, frames) == 38


def test_presenter_window_does_not_hide_the_finished_slide():
    frames = []
    for sec in range(40):
        boxes = [TITLE, LEFT] + ([(80, 110, 25, 45)] if sec >= 10 else [])
        frames.append(_slide(*boxes, (125 + sec % 2 * 8, 140 + sec % 2 * 8, 50, 70)))   # 늘 움직이는 얼굴
    assert _settled(5, frames) == 38


def test_finished_scene_is_not_swapped_for_the_next_scene():
    """장면 끝 프레임 바로 뒤에 멈춘 다음 장면이 와도 바꿔치기하지 않는다."""
    frames = _timeline((_slide(TITLE, LEFT, RIGHT), 20), (_slide(OTHER), 20))
    assert _settled(19, frames) is None


def test_fixed_side_panel_does_not_make_different_slides_look_the_same():
    panel = [(110, 160, y, y + 6) for y in range(0, 70, 8)]     # 늘 같은 채널 패널
    frames = _timeline((_slide((10, 60, 10, 14), *panel), 20), (_slide((10, 60, 30, 34), *panel), 20))
    assert _settled(5, frames) is None


def test_changing_demo_area_is_not_replaced_by_a_later_moment():
    """가운데 시연 화면이 계속 바뀌면 주변이 멈춰 있어도 다른 순간으로 옮기지 않는다."""
    frames = [_slide((40 + sec % 5 * 14, 54 + sec % 5 * 14, 20, 60)) for sec in range(60)]
    assert _settled(5, frames) is None


def test_scene_files_sort_in_time_order_past_a_thousand(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(kf_frames, "_probe_duration", lambda v: 0.0)

    def fake_run(cmd, **kw):
        seen.append(cmd[-1])
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(kf_frames.subprocess, "run", fake_run)
    kf_frames.extract_candidates("v.mp4", str(tmp_path / "f"))
    pattern = next(os.path.basename(p) for p in seen if "scene_" in p)
    assert sorted([pattern % 1000, pattern % 101]) == [pattern % 101, pattern % 1000]


def test_long_slide_between_fast_cuts_keeps_a_candidate():
    """컷이 잦은 구간에 후보가 몰려도 장표 하나를 오래 띄운 구간이 비지 않는다."""
    scenes = [(float(t), f"scene_{t:05d}.jpg") for t in [*range(0, 40, 2), *range(200, 240, 2)]]
    uniform = [(float(t), f"iv_{t:03d}.jpg") for t in range(10, 240, 20)]
    out = kf_frames._fill_time_gaps(scenes, uniform, 40)
    times = [t for t, _ in out]
    assert len(out) == len(scenes) and times == sorted(times)
    assert max(b - a for a, b in zip(times, times[1:])) <= 40


def test_gap_filling_never_drops_transcript_targets():
    targets = [(float(t), f"target_{t:03d}.jpg") for t in range(0, 20, 2)]
    out = kf_frames._fill_time_gaps(targets + [(200.0, "iv_9.jpg")], [(100.0, "iv_5.jpg")], 40)
    assert [x for x in out if "target_" in x[1]] == targets


# ── 비전 응답 해석(2026-12-29) ─────────────────────────────────────────
def _answer(monkeypatch, *answers):
    """비전 모델이 answers를 차례로 답하게 한다 → 호출마다 받은 이미지 목록."""
    import llm_gateway
    left, seen = list(answers), []

    def run(prompt, **kw):
        seen.append(kw["images"])
        return llm_gateway.ProcessResult(0, left.pop(0), "")
    monkeypatch.setattr(llm_gateway, "run_codex_prompt", run)
    return seen


def _classify(n=3):
    frames = [(float(i), f"/tmp/f{i}.jpg") for i in range(1, n + 1)]
    return kf_vision.classify_and_assign(frames, [{"idx": 0, "text": "주제"}], model_order=["gpt"])


def test_vision_answer_maps_numbers_back_to_files(monkeypatch):
    _answer(monkeypatch, '```json\n{"keep":[{"n":2,"section":0,"scores":[5,4,3],"caption":"차트"}],"drop":[1,3]}\n```')
    res = _classify()
    assert [n for n, v in res.items() if v["keep"]] == ["f2.jpg"] and len(res) == 3
    assert res["f2.jpg"]["scores"] == [5, 4, 3]


def test_vision_asks_again_only_for_missing_frames(monkeypatch):
    """12-23 영상: 40장 중 7장만 답했는데 나머지를 '자료 아님'으로 세어 캡처 0장으로 끝났다."""
    seen = _answer(monkeypatch, '{"keep":[],"drop":[2]}',
                   '{"keep":[{"n":2,"section":0,"scores":[5,5,5],"caption":"표"}],"drop":[1]}')
    res = _classify()
    assert seen[1] == ["/tmp/f1.jpg", "/tmp/f3.jpg"]
    assert [n for n, v in res.items() if v["keep"]] == ["f3.jpg"] and len(res) == 3


def _claude_answers(monkeypatch, answer):
    """비전 Claude가 answer(이미지 목록)로 답하게 한다 → 호출마다 보낸 이미지 수."""
    sent = []

    def run(family, prompt, *, images, finish, **kw):
        import contextlib
        sent.append(len(images))
        with contextlib.nullcontext(None) as call:
            return finish(call, answer(images)), ""
    monkeypatch.setattr(kf_vision.llm_runners, "run_vision", run)
    monkeypatch.setattr(kf_vision.llm_gateway, "llm_fill", lambda *a, **k: None)
    monkeypatch.setattr(kf_vision.time, "sleep", lambda s: None)
    frames = [(float(i), f"/tmp/f{i}.jpg") for i in range(1, 41)]
    assert kf_vision.classify_and_assign(frames, [{"idx": 0, "text": "주제"}], model_order=["claude-sonnet-5-6"]) is None
    return sent


def test_claude_does_not_resend_images_when_repeating_cannot_help(monkeypatch):
    """3회 재시도가 그대로 돌아, 누락이면 40·39장을 세 번씩(237장), 한도면 40장을 세 번 보냈다."""
    from llm_gateway import ProcessResult
    assert _claude_answers(monkeypatch, lambda images: ProcessResult(0, '{"keep":[],"drop":[1]}', "")) == [40, 39]
    limit = "You've hit your 5-hour limit · resets 9:40pm (Asia/Seoul)"
    assert _claude_answers(monkeypatch, lambda images: ProcessResult(1, limit, "")) == [40]
    assert _claude_answers(monkeypatch, lambda images: ProcessResult(1, "", "overloaded")) == [40, 40, 40]   # 일시 장애는 그대로


def test_gpt_limit_message_keeps_its_reset_time(monkeypatch):
    """12-23 실제 문구(169자)를 160자로 잘라 끝의 해제 시각을 잃고 기본 1시간만 쉬었다."""
    import cm_health
    from datetime import datetime
    from llm_gateway import ProcessResult
    msg = ("You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
           "https://chatgpt.com/settings/usage to purchase more credits or try again at 5:46 PM.")
    monkeypatch.setattr("llm_gateway.run_codex_prompt", lambda p, **kw: ProcessResult(1, "", msg))
    assert _classify() is None
    wait = cm_health.hold_seconds(kf_vision._LAST_VISION_ERR, datetime(2026, 12, 23, 15, 16))
    assert wait == (2 * 60 + 32) * 60


@pytest.mark.parametrize("answers", [
    ('{"keep":[],"drop":[1]}', '{"keep":[],"drop":[1]}'),        # 다시 물어도 빠짐
    ('{"keep":[],"drop":[0,1,2]}',),                             # 0부터 셈
    ('{"keep":[{"n":1}],"drop":[1,2,3]}',),                      # 양쪽에 있음
    ('{"keep":[],"drop":[]}',),
    ('[{"name":"f1.jpg","keep":true}]',),                        # 옛 형식
])
def test_vision_incomplete_or_shifted_answer_is_a_failure(monkeypatch, answers):
    _answer(monkeypatch, *answers)
    assert _classify() is None and kf_vision._LAST_VISION_ERR


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 없음")
def test_portrait_frames_are_shrunk_for_vision_only(tmp_path, monkeypatch):
    src = tmp_path / "p.jpg"
    subprocess.run([kf_base.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=300x600", "-frames:v", "1", str(src)],
                   check=True)
    out = tmp_path / "o"
    out.mkdir()
    monkeypatch.setattr(kf_base, "VISION_MAX_SIDE", 600)
    assert kf_frames.fit_for_vision([str(src)], str(out)) == [str(src)]
    monkeypatch.setattr(kf_base, "VISION_MAX_SIDE", 200)
    small = kf_frames.fit_for_vision([str(src)], str(out))[0]
    size = subprocess.run([kf_base.FFPROBE, "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", small],
                          capture_output=True, text=True).stdout.strip()
    assert size == "100,200" and src.exists()
