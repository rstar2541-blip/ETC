#!/usr/bin/env python3
"""리뷰 릴스 메이커 - 내 컴퓨터에서 실행하는 웹 화면.

    python app.py      → 브라우저에서 http://127.0.0.1:7860 이 열립니다.
"""

from __future__ import annotations

import json
import re
import threading
import traceback
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from reels import Options, Project, ReviewInfo
from reels.config import IMAGE_EXTS, VIDEO_EXTS, ensure_dir
from reels.script import Script

ROOT = Path(__file__).resolve().parent
WORKSPACE = ensure_dir(ROOT / "workspace")
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac"}

app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3  # 4GB

EXECUTOR = ThreadPoolExecutor(max_workers=1)  # 렌더는 무거우니 한 번에 하나씩
JOBS: dict[str, "Job"] = {}
LOCK = threading.Lock()


@dataclass
class Job:
    id: str
    dir: Path
    project: Project
    names: list[str]
    manual_script: str = ""
    status: str = "queued"  # queued | analyzing | script_ready | rendering | done | error
    progress: float = 0.0
    message: str = "대기 중…"
    logs: list[str] = field(default_factory=list)
    script: Script | None = None
    outputs: dict = field(default_factory=dict)
    error: str = ""

    def log(self, msg: str) -> None:
        self.logs.append(msg)
        del self.logs[:-200]

    def set_progress(self, frac: float, msg: str = "") -> None:
        self.progress = frac
        if msg:
            self.message = msg


def _ext_ok(name: str, allowed: set[str]) -> str | None:
    ext = Path(name or "").suffix.lower()
    return ext if ext in allowed else None


def _run_script(job: Job) -> None:
    try:
        job.status = "analyzing"
        job.project.analyze()
        job.script = job.project.make_script(job.manual_script or None)
        job.status = "script_ready"
        job.progress = 0.15
        job.message = "대본이 준비됐어요. 확인·수정 후 영상을 만드세요."
    except Exception as e:  # 화면에 오류 표시
        job.status, job.error = "error", f"{e}"
        job.log(traceback.format_exc())


def _run_render(job: Job) -> None:
    try:
        job.status = "rendering"
        res = job.project.render(job.script)
        primary = next(o for o in res["outputs"].values() if o["video"] == res["video"])
        wide = res["outputs"].get("16:9")
        job.outputs = {
            "video": res["video"].name,
            "video_wide": wide["video"].name if wide and wide is not primary else None,
            "size": f"{primary['width']}×{primary['height']}",
            "srt": res["srt"].name,
            "cover": res["cover"].name,
            "caption": res["caption"].read_text(encoding="utf-8"),
            "duration": round(res["duration"], 1),
            "tts": res["tts_engines"],
        }
        job.status = "done"
    except Exception as e:
        job.status, job.error = "error", f"{e}"
        job.log(traceback.format_exc())


def _job(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if not job:
        abort(404)
    return job


@app.get("/")
def index():
    return send_from_directory(ROOT / "static", "index.html")


@app.post("/api/jobs")
def create_job():
    files = request.files.getlist("media")
    if not files:
        return jsonify(error="사진이나 영상을 하나 이상 올려 주세요."), 400
    job_id = uuid.uuid4().hex[:10]
    jdir = ensure_dir(WORKSPACE / job_id)
    in_dir = ensure_dir(jdir / "input")
    paths, names = [], []
    for i, f in enumerate(files):
        ext = _ext_ok(f.filename, IMAGE_EXTS | VIDEO_EXTS)
        if not ext:
            continue
        p = in_dir / f"{i:02d}{ext}"
        f.save(p)
        paths.append(p)
        names.append(f.filename)
    if not paths:
        return jsonify(error="지원하는 형식(jpg, png, heic, mp4, mov 등)이 아닙니다."), 400

    info = ReviewInfo.from_dict(json.loads(request.form.get("info") or "{}"))
    opt = Options.from_dict(json.loads(request.form.get("options") or "{}"))
    job = Job(job_id, jdir, None, names, request.form.get("manual_script", ""))  # type: ignore[arg-type]
    job.project = Project(jdir, paths, info, opt, log=job.log, progress=job.set_progress)
    with LOCK:
        JOBS[job_id] = job
    EXECUTOR.submit(_run_script, job)
    return jsonify(id=job_id)


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    job = _job(job_id)
    media = []
    for m in job.project.media:
        media.append({
            "index": m.index,
            "name": job.names[m.index] if m.index < len(job.names) else m.src.name,
            "kind": m.kind,
            "duration": round(m.duration, 1),
            "thumb": f"/api/jobs/{job.id}/file/media/{m.preview.name}" if m.preview else None,
        })
    return jsonify(
        id=job.id, status=job.status, progress=round(job.progress, 3), message=job.message,
        logs=job.logs[-30:], error=job.error, media=media,
        script=job.script.to_dict() if job.script else None,
        options=job.project.opt.to_dict(), outputs=job.outputs,
    )


@app.post("/api/jobs/<job_id>/render")
def render(job_id: str):
    job = _job(job_id)
    if job.status in ("analyzing", "rendering", "queued"):
        return jsonify(error="아직 작업 중이에요. 잠시 후 다시 시도해 주세요."), 409
    payload = json.loads(request.form.get("payload") or "{}")
    if payload.get("script"):
        job.script = Script.from_dict(payload["script"], len(job.project.media))
    if not job.script or not job.script.scenes:
        return jsonify(error="대본에 장면이 없습니다."), 400
    opts = payload.get("options") or {}
    bgm = request.files.get("bgm")
    if bgm and _ext_ok(bgm.filename, AUDIO_EXTS):
        p = job.dir / "input" / f"bgm{_ext_ok(bgm.filename, AUDIO_EXTS)}"
        bgm.save(p)
        opts["bgm"] = str(p)
    elif not opts.get("bgm") and job.project.opt.bgm and payload.get("keep_bgm"):
        opts["bgm"] = job.project.opt.bgm
    # 장면별 외부 음성 파일 (Higgsfield·ElevenLabs·직접 녹음 등) - 파일 이름의 숫자 = 장면 번호
    voices = [f for f in request.files.getlist("voices") if _ext_ok(f.filename, AUDIO_EXTS)]
    vdir = job.dir / "input" / "voices"
    if voices:
        if vdir.exists():
            for old in vdir.iterdir():
                old.unlink()
        ensure_dir(vdir)
        for k, f in enumerate(voices, 1):
            m = re.search(r"\d+", Path(f.filename).stem)
            f.save(vdir / f"{int(m.group()) if m else k:02d}{_ext_ok(f.filename, AUDIO_EXTS)}")
        opts["voice_dir"] = str(vdir)
    elif payload.get("keep_voices") and vdir.exists():
        opts["voice_dir"] = str(vdir)
    job.project.opt = Options.from_dict({**job.project.opt.to_dict(), "bgm": None, "voice_dir": None, **opts})
    job.error, job.outputs, job.progress = "", {}, 0.15
    job.status, job.message = "rendering", "영상 만들기 대기 중…"
    EXECUTOR.submit(_run_render, job)
    return jsonify(ok=True)


@app.get("/api/jobs/<job_id>/file/<path:name>")
def job_file(job_id: str, name: str):
    job = _job(job_id)
    allowed_top = {"reel.mp4", "reel.srt", "cover.jpg", "caption.txt", "script.json", "narration.json", "publish.json"}
    if name in allowed_top or (name.startswith("media/") and name.endswith(".jpg")):
        return send_from_directory(job.dir, name, as_attachment=request.args.get("dl") == "1")
    abort(404)


def main() -> None:
    import os
    import socket

    host, port = "127.0.0.1", 7860
    url = f"http://{host}:{port}"
    with socket.socket() as s:
        if s.connect_ex((host, port)) == 0:
            print(f"\n  이미 실행 중입니다 → {url}  (Codespaces 는 '포트' 탭에서 7860 을 여세요)\n")
            return
    if os.environ.get("CODESPACES"):
        print("\n  리뷰 릴스 메이커 실행 중 → 브라우저 새 탭이 자동으로 열립니다."
              "\n  안 열리면 아래 '포트' 탭에서 7860 의 🌐 아이콘을 누르세요. (종료: Ctrl+C)\n")
    else:
        print(f"\n  리뷰 릴스 메이커 실행 중 → {url}\n  (종료: Ctrl+C)\n")
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
