#!/usr/bin/env python3
"""자동 편집기 - 내 컴퓨터에서 실행하는 웹 화면.

    python app.py      → 브라우저에서 http://127.0.0.1:7860 이 열립니다.

올리기 → 계획 확인·수정(대본 · 남길 문장 · 컷 · 쇼츠 구간) → 영상 완성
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

from reels import Options, ReviewInfo, wan
from reels.config import IMAGE_EXTS, MODES, VIDEO_EXTS, ensure_dir
from reels.media import grab_frame
from reels.studio import Studio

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
    studio: Studio | None = None
    names: list[str] = field(default_factory=list)      # 사용자가 올린 파일 이름
    status: str = "queued"  # queued | analyzing | ready | rendering | done | error
    progress: float = 0.0
    message: str = "대기 중…"
    logs: list[str] = field(default_factory=list)
    outputs: dict = field(default_factory=dict)
    files: set[str] = field(default_factory=set)        # 내려받아도 되는 파일
    error: str = ""

    def log(self, msg: str) -> None:
        self.logs.append(msg)
        del self.logs[:-200]

    def set_progress(self, frac: float, msg: str = "") -> None:
        self.progress = frac
        if msg:
            self.message = msg

    def link(self, path) -> str | None:
        """결과 파일을 화면에서 열 수 있게 하고 주소에 쓸 이름을 돌려준다."""
        if not path or not Path(path).exists() or not Path(path).stat().st_size:
            return None
        name = Path(path).resolve().relative_to(self.dir.resolve()).as_posix()
        self.files.add(name)
        return name


def _ext_ok(name: str, allowed: set[str]) -> str | None:
    ext = Path(name or "").suffix.lower()
    return ext if ext in allowed else None


def _run_plan(job: Job) -> None:
    try:
        job.status = "analyzing"
        st = job.studio
        if st.decide() == "review":
            st.opt.fit_seconds = 0.0                       # 리뷰의 길이는 대본 분량으로 맞춘다 (목소리를 억지로 빠르게 하지 않음)
        st.plan()
        job.status, job.progress = "ready", 0.3
        job.message = "편집 계획이 준비됐어요. 확인·수정 후 영상을 만드세요."
    except Exception as e:  # 화면에 오류 표시
        job.status, job.error = "error", f"{e}"
        job.log(traceback.format_exc())


def _video(job: Job, o: dict) -> dict:
    return {"video": job.link(o["video"]), "cover": job.link(o["cover"]), "size": f"{o['width']}×{o['height']}"}


def _run_render(job: Job) -> None:
    try:
        job.status = "rendering"
        res = job.studio.render()
        job.files = {"narration.json", "script.json", "publish.json"}
        clips = []
        if res.get("shorts"):
            for d in res["shorts"]:
                clips.append({"title": d["title"] or f"쇼츠 {d['id']}", "duration": round(d["duration"], 1), "srt": job.link(d["srt"]),
                              "qc": d["qc"], "contact": job.link(d["contact"]), "layouts": {k: _video(job, v) for k, v in d["outputs"].items()}})
        else:
            clips.append({"title": res["title"], "duration": round(res["duration"], 1), "srt": job.link(res["srt"]), "qc": res["qc"]["summary"],
                          "contact": job.link(res["contact"]), "layouts": {k: _video(job, v) for k, v in res["outputs"].items()}})
        job.outputs = {"clips": clips, "caption": res["caption"].read_text(encoding="utf-8").strip(), "tts": res["tts_engines"],
                       "publish": job.link(res["publish"]), "report": job.link(res["report"]), "edit": job.link(res.get("edit"))}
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


def _save_bgm(job: Job) -> str | None:
    bgm = request.files.get("bgm")
    ext = _ext_ok(bgm.filename, AUDIO_EXTS) if bgm else None
    if not ext:
        return None
    p = ensure_dir(job.dir / "input") / f"bgm{ext}"
    bgm.save(p)
    return str(p)


@app.post("/api/jobs")
def create_job():
    files = request.files.getlist("media")
    if not files:
        return jsonify(error="사진이나 영상을 하나 이상 올려 주세요."), 400
    job_id = uuid.uuid4().hex[:10]
    job = Job(job_id, ensure_dir(WORKSPACE / job_id))
    in_dir = ensure_dir(job.dir / "input")
    paths = []
    for i, f in enumerate(files):
        ext = _ext_ok(f.filename, IMAGE_EXTS | VIDEO_EXTS)
        if not ext:
            continue
        stem = re.sub(r"[^\w.\-]+", "_", Path(f.filename).stem)[:40].strip("._") or "clip"
        p = in_dir / f"{i + 1:02d}_{stem}{ext}"
        f.save(p)
        paths.append(p)
        job.names.append(f.filename)
    if not paths:
        return jsonify(error="지원하는 형식(jpg, png, heic, mp4, mov 등)이 아닙니다."), 400

    opts = json.loads(request.form.get("options") or "{}")
    opts["bgm"] = _save_bgm(job)
    job.studio = Studio(job.dir, paths, Options.from_dict(opts), info=ReviewInfo.from_dict(json.loads(request.form.get("info") or "{}")),
                        manual=request.form.get("manual_script", ""), log=job.log, progress=job.set_progress)
    with LOCK:
        JOBS[job_id] = job
    EXECUTOR.submit(_run_plan, job)
    return jsonify(id=job_id)


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    job = _job(job_id)
    st = job.studio
    def shown(m) -> str:
        """화면에 보일 이름. 네컷 사진은 '가족.jpg 2번 칸'."""
        name = job.names[m.origin] if 0 <= m.origin < len(job.names) else m.src.name
        return f"{name} {m.src.stem.rsplit('-', 1)[-1]}번 칸" if m.paper == "strip" else name

    media = [{"index": m.index, "file": m.src.name, "name": shown(m), "kind": m.kind,
              "duration": round(m.duration, 1), "flaw": m.flaw, "thumb": f"/api/jobs/{job.id}/file/media/{m.preview.name}" if m.preview else None}
             for m in st.media]
    ready = job.status in ("ready", "done", "rendering", "error")
    return jsonify(
        id=job.id, status=job.status, progress=round(job.progress, 3), message=job.message, logs=job.logs[-30:], error=job.error, media=media,
        mode=st.mode, mode_name=MODES.get(st.mode, ""), script=st.script_data.to_dict() if st.script_data else None,
        plan=st.draft if ready and st.draft else None, options=st.opt.to_dict(), outputs=job.outputs, wan=wan.available(),
    )


@app.post("/api/jobs/<job_id>/render")
def render(job_id: str):
    job = _job(job_id)
    if job.status in ("analyzing", "rendering", "queued"):
        return jsonify(error="아직 작업 중이에요. 잠시 후 다시 시도해 주세요."), 409
    st = job.studio
    payload = json.loads(request.form.get("payload") or "{}")
    script = payload.get("script")
    if st.mode == "review" and script and not any(str(s.get("narration") or "").strip() for s in script.get("scenes") or []):
        return jsonify(error="대본에 장면이 없습니다."), 400
    opts = payload.get("options") or {}
    opts["bgm"] = _save_bgm(job) or (st.opt.bgm if payload.get("keep_bgm", True) else None)
    # 장면별 외부 음성 파일 (직접 녹음·ElevenLabs 등) - 파일 이름의 숫자 = 장면 번호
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
    opts["voice_dir"] = str(vdir) if voices or (payload.get("keep_voices") and vdir.exists()) else None
    st.revise(edits=payload.get("plan"), script=script, options=Options.from_dict({**st.opt.to_dict(), **opts}))
    job.error, job.outputs, job.progress = "", {}, 0.15
    job.status, job.message = "rendering", "영상 만들기 대기 중…"
    EXECUTOR.submit(_run_render, job)
    return jsonify(ok=True)


@app.get("/api/jobs/<job_id>/frame/<int:index>")
def job_frame(job_id: str, index: int):
    """영상의 t초 장면 한 장 (컷 목록의 미리보기)."""
    job = _job(job_id)
    if index >= len(job.studio.media) or job.studio.media[index].kind != "video":
        abort(404)
    m = job.studio.media[index]
    t = max(0.0, min(m.duration - 0.1, request.args.get("t", 0.0, float)))
    out = job.dir / "media" / f"at_{index:02d}_{int(t * 10):05d}.jpg"
    if not out.exists():
        grab_frame(m.path, t, out, 240, m.info)
    return send_from_directory(out.parent, out.name, max_age=3600)


@app.get("/api/jobs/<job_id>/file/<path:name>")
def job_file(job_id: str, name: str):
    job = _job(job_id)
    if name in job.files or name in ("narration.json", "script.json", "edit.json") or re.fullmatch(r"media/[\w.\-]+\.jpg", name):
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
        print("\n  자동 편집기 실행 중 → 브라우저 새 탭이 자동으로 열립니다."
              "\n  안 열리면 아래 '포트' 탭에서 7860 의 🌐 아이콘을 누르세요. (종료: Ctrl+C)\n")
    else:
        print(f"\n  자동 편집기 실행 중 → {url}\n  (종료: Ctrl+C)\n")
        if not os.environ.get("REELS_NO_BROWSER"):
            threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
