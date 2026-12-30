"""사진 컷에 입체 움직임 붙이기: Wan 2.2 가 설치돼 있으면 타임라인의 사진마다 카메라 움직임을 만들어 붙인다 (모든 편집 방식 공통).

- 움직임만 Wan 에서 가져오고 화면의 화소는 언제나 원본 사진이다 (depth_move.py). 상품의 글자·색·모양이 바뀌지 않는다.
- 사람 얼굴이 있는 사진은 건드리지 않는다. 엔진의 확대·이동만 쓴다.
- 결과가 못 미더우면 쓰지 않는다. Wan 이 없거나 실패해도 릴스는 그대로 만들어진다.
- 만든 움직임은 작업 폴더의 wan/ 에 남겨, 고쳐서 다시 만들 때 기다리지 않는다.
"""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

from . import depth_move, ff, vision, wan
from .camera import ease
from .config import ensure_dir
from .depth_move import Motion
from .media import Media, load_photo
from .timeline import Timeline

MOST = 12                              # 한 번에 움직임을 만들 사진 수 (먼저 나오는 것부터). 나머지는 다음에 다시 만들 때 채운다
AREA, FRAMES, STEPS = 832 * 480, 25, 6  # 움직임만 배우면 되므로 작고 짧고 거칠게 만든다 (화질과 길이는 원본 사진과 컷이 정한다)
SEEDS, GOOD = (7, 8), 0.025            # 화면 폭의 2.5% 넘게 움직였으면 됐고, 아니면 다르게 한 번 더 해 보고 나은 것을 쓴다
VERSION = "2"                          # 만드는 방법을 바꾸면 올린다 (예전에 남긴 움직임을 다시 쓰지 않게)


def frames_of(clip: bytes) -> tuple[list[np.ndarray], float]:
    """(그림들, 초당 장수)"""
    with tempfile.TemporaryDirectory(prefix="wan_") as tmp:
        f = Path(tmp) / "clip.mp4"
        f.write_bytes(clip)
        info = ff.video_info(f)
        out = []
        with ff.FrameReader(f, info, info.width, info.height, 0.0, None) as rd:
            while (fr := rd.read()) is not None:
                out.append(fr)
    return out, info.fps


def rough_road(camera: str, w: int, h: int) -> Motion:
    """카메라가 갈 길의 초안. 아래쪽이 가깝다고만 보고 조금 더 움직인다. 물건마다의 진짜 원근은 Wan 이 고친다."""
    gw = depth_move.GRID_W
    y, x = np.mgrid[0:max(8, round(gw * h / w)), 0:gw].astype(np.float32)
    x, y = x / x.max(), y / y.max()
    near = 0.6 + 0.8 * y
    side, zero = 0.09 * near, np.zeros_like(near)
    go = {"in": (0.16 * near * (x - 0.5), 0.16 * near * (y - 0.45)), "out": (-0.12 * near * (x - 0.5), -0.12 * near * (y - 0.45)),
          "right": (-side, zero), "left": (side, zero), "up": (zero, side), "down": (zero, -side)}[camera]
    return Motion(np.stack(go, axis=2).astype(np.float32), camera)


def road_clip(seen: np.ndarray, camera: str, frames: int, fps: float = 24.0) -> bytes:
    """사진(그 크기의 BGR)을 초안대로 움직인 영상. Wan 이 여기서 출발한다."""
    h, w = seen.shape[:2]
    m, still = rough_road(camera, w, h), np.float64([[1, 0, 0], [0, 1, 0]])
    with tempfile.TemporaryDirectory(prefix="wan_") as tmp:
        return write_clip((m.draw(seen, still, (w, h), k / (frames - 1)) for k in range(frames)), (w, h), fps, Path(tmp) / "road.mp4").read_bytes()


def photo_motion(photo: Path, camera: str, server: wan.Server, log=print) -> Motion | None:
    """사진 한 장의 움직임을 만든다. 쓸 만한 것이 하나도 없으면 None (이유는 depth_move.why())."""
    im = load_photo(photo)
    w, h = wan.size_for(*im.size, AREA, 32)
    seen = cv2.cvtColor(np.asarray(wan.cover_crop(im, w, h)), cv2.COLOR_RGB2BGR)
    best, road = None, road_clip(seen, camera, FRAMES)
    for seed in SEEDS:
        clip = wan.photo_clip(im, camera, size=(w, h), frames=FRAMES, steps=STEPS, seed=seed, road=road, server=server, log=log)
        m = depth_move.learn(seen, frames_of(clip)[0])
        if m is None:
            log(f"  다시 만듭니다: {depth_move.why()}")
            continue
        m.camera = camera
        if best is None or m.info["before"] > best.info["before"]:
            best = m
        if best.info["before"] >= GOOD:
            break
    return best


def write_clip(frames, size: tuple[int, int], fps: float, out: Path) -> Path:
    """그림들을 영상으로. 파일에 'AI 로 만듦' 표시를 남긴다."""
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}", "-r", f"{fps:g}",
            "-i", "pipe:0", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv",
            "-c:v", "libx264", "-preset", "medium", "-crf", "12", "-metadata", f"comment={ff.AI_MARK} (Wan 2.2)", "-movflags", "+faststart", str(Path(out).resolve())]
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for fr in frames:
            p.stdin.write(np.ascontiguousarray(fr).data)
        p.stdin.close()
    except OSError:
        pass
    err = p.stderr.read().decode("utf-8", "replace")
    p.stderr.close()
    if p.wait():
        raise ff.FFmpegError(f"영상을 저장하지 못했습니다:\n{err[-600:]}")
    return Path(out)


def moving_photo(photo: Path, m: Motion, out: Path, seconds: float, *, reverse: bool = False, box: int = 1920) -> Path:
    """사진에 움직임을 입힌 영상 (원본 화소, 30fps)."""
    img = cv2.cvtColor(np.asarray(load_photo(photo)), cv2.COLOR_RGB2BGR)
    h, w = img.shape[:2]
    k = min(1.0, box / max(w, h), 1080 / min(w, h))
    size = (int(w * k / 2) * 2, int(h * k / 2) * 2)
    if k < 1:
        img = cv2.resize(img, size, interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    turns = m.turns(ease(np.linspace(0, 1, max(2, round(seconds * 30)))), seconds, reverse)
    z = m.margin(turns)                                    # 가운데를 중심으로 확대해 사진 바깥이 보이지 않게
    M = np.float64([[z, 0, (1 - z) * (w - 1) / 2], [0, z, (1 - z) * (h - 1) / 2]])
    return write_clip((m.draw(img, M, size, float(u)) for u in turns), size, 30, out)


def same_colors(frames: list[np.ndarray], photo: np.ndarray) -> list[np.ndarray]:
    """AI 가 조금씩 바꾸는 밝기와 색을 사진에 맞춰 되돌린다."""
    q = [1, 10, 25, 50, 75, 90, 99]
    want = np.percentile(photo[::4, ::4].reshape(-1, 3), q, axis=0)
    have = np.stack([np.percentile(f[::4, ::4].reshape(-1, 3), q, axis=0) for f in frames])
    have = np.stack([have[max(0, i - 3): i + 4].mean(axis=0) for i in range(len(have))])       # 깜빡이지 않게
    out, x = [], np.arange(256)
    for f, h in zip(frames, have):
        lut = np.stack([np.interp(x, [0, *np.maximum.accumulate(h[:, c] + np.arange(len(q)) * 1e-3), 255], [0, *want[:, c], 255]) for c in range(3)], axis=1)
        out.append(cv2.LUT(f, np.round(lut).astype(np.uint8).reshape(256, 1, 3)))
    return out


def _cache(m: Media, folder: Path) -> Path:
    """사진마다 하나. 컷의 방향이 나중에 바뀌어도 만들어 둔 것을 쓴다 (또 몇 분 기다리지 않게)."""
    h = hashlib.sha256(Path(m.path).read_bytes())
    h.update(f"{AREA}|{FRAMES}|{STEPS}|{VERSION}".encode())
    return folder / f"{h.hexdigest()[:20]}.npz"


def _load(f: Path) -> Motion | None:
    """남겨 둔 움직임. 빈 파일은 '만들어 봤지만 못 쓴 사진'이라는 표시다."""
    return Motion.load(f) if f.stat().st_size else None


def animate(tl: Timeline, media: list[Media], work: Path, *, use: bool = True, make: bool = True, log=print, progress=None) -> int:
    """사진 컷에 움직임을 붙이고 그 수를 돌려준다. make=False 면 전에 만들어 둔 것만 쓴다 (초안)."""
    todo: dict[int, str] = {}
    for m in media:
        m.motion = None
    tl.ai_motion = any(media[s.media].info is not None and media[s.media].info.ai for s in tl.shots)       # AI 로 만든 영상을 소재로 썼다
    for s in sorted(tl.shots, key=lambda s: -s.frames):    # 가장 길게 보이는 컷의 움직임을 따른다
        if use and media[s.media].kind == "image" and not media[s.media].has_face and s.media not in todo:
            todo[s.media] = "right" if s.move in ("left", "right") else "in"       # 왼쪽·물러나기는 거꾸로 돌려서 (camera.OPPOSITE)
    if not todo:
        return 0
    folder, left = work / "wan", []
    for k, camera in sorted(todo.items(), key=lambda x: min(s.start for s in tl.shots if s.media == x[0])):
        f = _cache(media[k], folder)
        if f.exists():
            media[k].motion = _load(f)
        else:
            left.append((k, camera, f))
    if left and make and wan.available():
        ensure_dir(folder)
        log(f"사진 {min(MOST, len(left))}장의 움직임을 Wan 2.2 로 만듭니다 (처음 한 번만, 사진마다 1분 안팎)"
            + (f" · 나머지 {len(left) - MOST}장은 이번에는 확대·이동만" if len(left) > MOST else ""))
        _make(left[:MOST], media, log, progress or (lambda f, msg="": None))
    done = sum(media[k].motion is not None for k in todo)
    tl.ai_motion |= done > 0
    faces = len({s.media for s in tl.shots if media[s.media].kind == "image" and media[s.media].has_face})
    if done or (make and wan.available()):
        log(f"사진 {done}장을 Wan 2.2 로 입체로 움직였습니다 (화소는 원본 사진 그대로)"
            + (f" · 사람 얼굴이 있는 {faces}장은 확대·이동만" if faces else ""))
    return done


def _make(jobs: list[tuple[int, str, Path]], media: list[Media], log, progress) -> None:
    t0 = time.time()
    try:
        with wan.session(log) as server:
            for n, (k, camera, f) in enumerate(jobs):
                left = f" · 남은 시간 약 {(time.time() - t0) / n * (len(jobs) - n) / 60:.0f}분" if n else ""
                progress(0.0, f"사진 {n + 1}/{len(jobs)} 움직임 만드는 중… (Wan 2.2{left})")
                m = photo_motion(media[k].path, camera, server, lambda *_: None)
                if m is None:
                    log(f"  {media[k].src.name}: 확대·이동으로 둡니다 — {depth_move.why()}")
                    f.write_bytes(b"")
                    continue
                m.save(f.with_suffix(".tmp"))
                f.with_suffix(".tmp").replace(f)           # 쓰다가 꺼져도 반쪽짜리 파일이 남지 않게
                media[k].motion = m
    except (wan.WanError, ff.FFmpegError, OSError) as e:
        log(f"⚠ Wan 2.2 를 쓰지 못해 나머지 사진은 확대·이동으로 둡니다: {e}")


# ---------------------------------------------------------------- 하나씩 만들기 (python -m reels.wan move · scene)

def photo_to_clip(photo: Path, out: Path, camera: str = "in", seconds: float = 3.0, *, live: bool = False, text: str = "", seed: int = 7, log=print) -> Path:
    """사진 한 장을 영상으로. live 가 아니면 원본 화소를 옮기기만 하고, live 면 Wan 이 새로 그린 영상을 쓴다."""
    im = load_photo(photo)
    if live:
        small = im.copy()
        small.thumbnail((640, 640))
        if vision.find_faces(cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2BGR)):
            raise wan.WanError("사람 얼굴이 있는 사진은 AI 로 새로 그리지 않습니다. 실제 사람의 표정과 행동을 지어내게 됩니다.")
        with wan.session(log) as s:
            if text.strip():                               # 사진 속 것이 움직이는 영상: 설명대로 자유롭게
                clip = wan.photo_clip(im, text=text, seconds=seconds, seed=seed, server=s, log=log)
            else:                                          # 카메라만: 시킨 방향으로 고르게
                size, n = wan.size_for(*im.size, wan.AREA["5b"], 32), wan.frames_for(seconds, "5b")
                road = road_clip(cv2.cvtColor(np.asarray(wan.cover_crop(im, *size)), cv2.COLOR_RGB2BGR), camera, n)
                clip = wan.photo_clip(im, camera, size=size, frames=n, seed=seed, road=road, server=s, log=log)
        frames, fps = frames_of(clip)
        h, w = frames[0].shape[:2]
        return write_clip(same_colors(frames, cv2.cvtColor(np.asarray(wan.cover_crop(im, w, h)), cv2.COLOR_RGB2BGR)), (w, h), fps, out)
    back = {"out": "in", "left": "right", "down": "up"}.get(camera)      # 물러나기는 다가가기를 거꾸로 (사진 바깥을 지어낼 필요가 없다)
    with wan.session(log) as s:
        m = photo_motion(photo, back or camera, s, log)
    if m is None:
        raise wan.WanError(f"이 사진은 자연스럽게 움직이지 못했습니다: {depth_move.why()}. --camera 를 바꿔 보거나 엔진의 확대·이동을 쓰세요.")
    return moving_photo(photo, m, out, seconds, reverse=back is not None)


def text_to_clip(text: str, out: Path, seconds: float = 4.0, *, wide: bool = False, seed: int = 7, log=print) -> Path:
    """글로 만든 분위기 영상."""
    with wan.session(log) as s:
        clip = wan.scene_clip(text, wide=wide, seconds=seconds, seed=seed, server=s, log=log)
    frames, fps = frames_of(clip)
    h, w = frames[0].shape[:2]
    return write_clip(frames, (w, h), fps, out)
