#!/usr/bin/env python3
"""Cohere Transcribe 2.0 단발 전사 — yt가 작업마다 mlx-audio 전용 venv 파이썬으로 실행하고, 끝나면 종료된다
(whisper-cli처럼 상주하지 않는다. 2026-12-13 사용자 지시 "yt에서 슬롯에 넣으면 바로 쓸 수 있게").

yt 서비스 venv가 아니라 `~/.hermes/venvs/mlx-audio/bin/python -I`로 돈다 — 이 파일은 mlx_audio만 import한다.
사용: cohere_transcribe.py <오디오> <출력.json> <언어(ko·en…·auto)> <모델 폴더>
출력: {"text", "language", "segments": [{"start", "end", "text", "words": [{"word", "start", "end"}]}], "load_sec", "run_sec"}
"""
import json
import os
import sys
import time


def main() -> int:
    if len(sys.argv) != 5:
        print("usage: cohere_transcribe.py <audio> <out.json> <language> <model_dir>", file=sys.stderr)
        return 2
    audio, out, language, model_dir = sys.argv[1:]
    from mlx_audio.stt.utils import load_model

    t0 = time.time()
    model = load_model(model_dir)
    load_sec = time.time() - t0
    print(f"Cohere 모델 적재 {load_sec:.0f}초 — 전사 중(언어 {language})…", flush=True)
    t1 = time.time()
    result = model.generate(audio, language=language, word_timestamps=True)
    run_sec = time.time() - t1
    segments = []
    for s in result.segments or []:
        words = [{"word": w.get("word") or w.get("text") or "", "start": w.get("start"), "end": w.get("end")}
                 for w in s.get("words") or []]
        segments.append({"start": s.get("start"), "end": s.get("end"), "text": s.get("text") or "", "words": words})
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"text": result.text or "", "language": language, "segments": segments,
                   "load_sec": round(load_sec, 1), "run_sec": round(run_sec, 1)}, fh, ensure_ascii=False)
    os.replace(tmp, out)
    print(f"Cohere 전사 끝: {run_sec:.0f}초, {len(result.text or '')}자", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
