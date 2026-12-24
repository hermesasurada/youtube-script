"""라우트: 메인 화면·전사 작업(/, /m, /start, /stop, /stream, /result).

2026-11-16 리팩토링 2단계에서 app.py에서 옮겨 왔다(동작 변경 없음).
"""
import json
import os
import queue
import threading
import time
import uuid
from flask import Response, jsonify, render_template, request
from yt_web import app
import db
import yt_asr
import yt_core
import yt_web
import yt_jobs
import yt_queue

# ── Routes ────────────────────────────────────────────────────────────

@app.route("/health")
def health():
    try:
        db._conn().execute("SELECT 1").fetchone()
    except Exception:
        return jsonify({"ok": False}), 500
    resp = jsonify({"ok": True})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/")
def index():
    # 원격 접속이면 서버 파일 경로 버튼처럼 이 맥에서만 뜻이 있는 것을 숨긴다(remote-mode)
    return render_template("index.html", default_prompt=yt_core.DEFAULT_PROMPT, remote=yt_web._is_remote())


@app.route("/m")
def mobile_history():
    return render_template("mobile.html")


@app.route("/start", methods=["POST"])
def start():
    data   = request.get_json(force=True)
    source = data.get("source", "url")

    if source == "file":
        file_path = (data.get("file_path") or "").strip()
        if not file_path or not os.path.exists(file_path):
            return yt_core._json({"error": "파일을 찾을 수 없습니다."}, 400)
    else:
        url = (data.get("url") or "").strip()
        if not url:
            return yt_core._json({"error": "URL을 입력해주세요."}, 400)
        if not data.get("start_sec"):
            data["start_sec"] = yt_queue._extract_start_sec(url)

    # 이 잡만 쓸 전사 슬롯(2026-12-11 — 모델별 재전사 시험). 없으면 설정창 슬롯을 따른다.
    tr_slots = data.get("transcribe_slots")
    if tr_slots is not None and not yt_asr.is_valid(tr_slots, db.get_transcribe_slots()):
        return yt_core._json({"error": "유효하지 않은 전사 슬롯입니다."}, 400)

    job_id = str(uuid.uuid4())
    with yt_core.jobs_lock:
        yt_core.jobs[job_id] = {
            "status":         "running",
            "queue":          queue.Queue(),
            "result":         None,
            "output_file":    None,
            "start_time":     time.time(),
            "total_duration": 0,
            "proc":           None,
            "stop_event":     threading.Event(),
            "meta":           {},
            "error_stage":    "",
            "error_message":  "",
            "last_log":       "",
            "transcribe_slots": list(tr_slots) if tr_slots is not None else None,
        }

    target = yt_jobs.run_file_job if source == "file" else yt_jobs.run_job
    args   = (job_id, file_path, data) if source == "file" else (job_id, data)
    threading.Thread(target=yt_jobs._job_guard, args=(target,) + args, daemon=True).start()
    return yt_core._json({"job_id": job_id})


@app.route("/stop/<job_id>", methods=["POST"])
def stop_job(job_id: str):
    job = yt_core.jobs.get(job_id)
    if job is None:
        return yt_core._json({"error": "Not found"}, 404)
    job["stop_event"].set()
    proc = job.get("proc")
    if proc and proc.poll() is None:
        proc.kill()
    return yt_core._json({"ok": True})


@app.route("/stream/<job_id>")
def stream(job_id: str):
    job = yt_core.jobs.get(job_id)
    if job is None:
        return "Not found", 404

    def generate():
        q = job["queue"]
        while True:
            try:
                item = q.get(timeout=60)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is None:
                yield "event: done\ndata: \n\n"
                break
            if isinstance(item, dict):
                yield f"event: {item['type']}\ndata: {json.dumps(item)}\n\n"
            else:
                yield f"data: {str(item).replace(chr(10), ' ')}\n\n"

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/result/<job_id>")
def result(job_id: str):
    job = yt_core.jobs.get(job_id)
    if job is None:
        return yt_core._json({"error": "Not found"}, 404)
    return yt_core._json({
        "status":   job["status"],
        "result":   job["result"],
        "filename": os.path.basename(job["output_file"]) if job["output_file"] else None,
        "txt_path": job["output_file"],  # 요약은 이 경로 기반(잡 생명주기와 분리)
        "error_stage": job.get("error_stage") or "",
        "error_message": job.get("error_message") or "",
    })
