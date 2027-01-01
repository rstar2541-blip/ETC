"""ffmpeg / ffprobe 호출 도우미 + 색을 정확히 다루는 프레임 읽기.

폰 영상은 HDR(HLG·HDR10), 가변 프레임, 회전 정보가 섞여 있다. 여기서 한 번에 정리해서
나머지 코드는 항상 "똑바로 선, SDR BT.709, 일정한 프레임 속도" 의 그림만 보게 한다.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

import numpy as np


class FFmpegError(RuntimeError):
    pass


def check_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise FFmpegError(
                f"{tool} 를 찾을 수 없습니다. ffmpeg 를 설치하고 PATH 에 추가해 주세요.\n"
                "  Windows: winget install Gyan.FFmpeg\n"
                "  macOS:   brew install ffmpeg\n"
                "  Linux:   sudo apt install ffmpeg"
            )


def run(args: list[str], cwd: Path | None = None, capture: bool = False, input: bytes | None = None) -> bytes:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    if input is None:
        cmd.insert(1, "-nostdin")
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        input=input,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        tail = "\n".join(err[-15:])
        raise FFmpegError(f"ffmpeg 실패 (code {proc.returncode}):\n{tail}")
    return proc.stdout if capture else b""


def probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        raise FFmpegError(f"파일을 읽을 수 없습니다: {Path(path).name}\n{proc.stderr.decode('utf-8', 'replace')[-500:]}")
    return json.loads(proc.stdout or b"{}")


def duration_of(path: Path) -> float:
    info = probe(path)
    try:
        return float(info["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        for s in info.get("streams", []):
            if s.get("duration"):
                return float(s["duration"])
    return 0.0


def cpu_count() -> int:
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except AttributeError:
        return max(1, os.cpu_count() or 1)


def parallel(fn, items, workers: int | None = None) -> list:
    """ffmpeg 처럼 밖에서 도는 일을 여러 개 동시에. 순서는 그대로 돌려준다."""
    items = list(items)
    if len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=workers or min(len(items), max(2, cpu_count() // 2))) as ex:
        return list(ex.map(fn, items))


@functools.lru_cache(maxsize=None)
def has_filter(name: str) -> bool:
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL).stdout.decode("utf-8", "replace")
    except OSError:
        return False
    return any(line.split()[1:2] == [name] for line in out.splitlines() if line.startswith(" "))


# ---------------------------------------------------------------- 영상 정보

@dataclass
class VideoInfo:
    width: int            # 회전까지 반영한, 눈에 보이는 크기
    height: int
    duration: float
    fps: float            # 실제 평균에 가까운 표준 값 (29.97 → 30000/1001)
    has_audio: bool
    vfr: bool             # 가변 프레임
    hdr: str              # "" | "hlg" | "pq"
    matrix: str           # bt709 | bt601 | bt2020
    full_range: bool
    created: str          # 촬영 시각 (있으면)
    codec: str = ""
    turn: int = 0         # 더 돌릴 방향: 시계 방향 90도 단위 (1 = 오른쪽으로, 3 = 왼쪽으로)
    ai: bool = False      # 우리 도구가 AI 로 만들었다고 적어 둔 영상


AI_MARK = "AI-generated"      # AI 로 만든 영상 파일의 메모(comment)에 적는 말. 릴스에 쓰면 업로드 정보에 AI 표시가 켜진다
_STD_FPS = [24000 / 1001, 24.0, 25.0, 30000 / 1001, 30.0, 48.0, 50.0, 60000 / 1001, 60.0, 120000 / 1001, 120.0, 240.0]


def _frac(s) -> float:
    try:
        return float(Fraction(str(s)))
    except (ValueError, ZeroDivisionError):
        return 0.0


_TURN = {1: "transpose=1,", 2: "hflip,vflip,", 3: "transpose=2,"}


def turned(info: VideoInfo, turn: int) -> VideoInfo:
    """옆으로 누운 영상을 세운다. turn = 시계 방향으로 돌릴 90도 횟수."""
    turn %= 4
    w, h = (info.height, info.width) if turn % 2 else (info.width, info.height)
    return replace(info, width=w, height=h, turn=(info.turn + turn) % 4)


def video_info(path: Path) -> VideoInfo:
    info = probe(path)
    streams = info.get("streams", [])
    vs = next((s for s in streams if s.get("codec_type") == "video"
               and not (s.get("disposition") or {}).get("attached_pic")), None)
    if vs is None:
        raise FFmpegError(f"영상 트랙이 없습니다: {Path(path).name}")
    w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
    sar = _frac((vs.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or 1.0
    if abs(sar - 1.0) > 0.01:
        w = int(round(w * sar / 2)) * 2
    rot = 0
    for sd in vs.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if not rot and (vs.get("tags") or {}).get("rotate"):
        rot = int(float(vs["tags"]["rotate"]))
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = float(vs.get("duration") or 0) or float((info.get("format") or {}).get("duration") or 0)
    avg, nominal = _frac(vs.get("avg_frame_rate")), _frac(vs.get("r_frame_rate"))
    raw = avg or nominal or 30.0
    # 폰은 60fps 를 59.98 처럼 기록한다 → 가까운 표준 값으로
    std = min(_STD_FPS, key=lambda f: abs(f - raw))
    fps = std if abs(std - raw) / raw < 0.03 else raw
    vfr = bool(avg and nominal and abs(avg - nominal) / max(avg, nominal) > 0.005)
    trc = str(vs.get("color_transfer") or "")
    hdr = "pq" if trc == "smpte2084" else "hlg" if trc == "arib-std-b67" else ""
    space = str(vs.get("color_space") or "")
    if "2020" in space:
        matrix = "bt2020"
    elif space in ("smpte170m", "bt470bg", "fcc"):
        matrix = "bt601"
    elif space == "bt709":
        matrix = "bt709"
    else:  # 표시가 없으면 관례대로: HD 이상 709, SD 601
        matrix = "bt709" if min(w, h) >= 700 else "bt601"
    tags = {k.lower(): v for k, v in {**(vs.get("tags") or {}), **((info.get("format") or {}).get("tags") or {})}.items()}
    created = str(tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or "")
    return VideoInfo(w, h, dur, fps, any(s.get("codec_type") == "audio" for s in streams), vfr, hdr, matrix,
                     str(vs.get("color_range") or "") in ("pc", "jpeg"), created, str(vs.get("codec_name") or ""),
                     ai=str(tags.get("comment") or "").startswith(AI_MARK))


# ---------------------------------------------------------------- 프레임 읽기

LUTS = Path(tempfile.gettempdir()) / "reels_luts"


def hdr_to_sdr(rgb: np.ndarray, kind: str = "hlg") -> np.ndarray:
    """HDR 신호(BT.2020, 0~1) → SDR BT.709 신호(0~1). ITU-R BT.2100 공식대로 펼친 뒤 '밝기'만 눌러 담는다.

    색마다 따로 누르면 살색이 주황으로 쏠린다. 밝기 하나로 세 색을 같은 비율로 줄이면 색조가 그대로다."""
    x = np.clip(np.asarray(rgb, np.float64), 0, 1)
    luma = np.array([0.2627, 0.6780, 0.0593])
    if kind == "pq":
        v = x ** (1 / 78.84375)
        light = 10000 * (np.maximum(v - 0.8359375, 0) / (18.8515625 - 18.6875 * v)) ** (1 / 0.1593017578125)
    else:
        a, b, c = 0.17883277, 0.28466892, 0.55991073
        scene = np.where(x <= 0.5, x * x / 3, (np.exp((x - c) / a) + b) / 12)
        light = 1000 * scene * np.maximum(scene @ luma, 1e-9)[..., None] ** 0.2
    light = light / (203 * 1.3)                            # 흰 종이(203nit)가 약 78% 밝기로 온다. HLG 신호를 그대로 본 밝기와 거의 같다
    y = np.maximum(light @ luma, 1e-9)
    knee, peak = 0.15, 1000 / (203 * 1.3)                  # 그 위의 밝은 빛은 부드럽게 눌러 담는다 (얼굴이 하얗게 날아가지 않게)
    a = -knee ** 2 * (peak - 1) / (knee ** 2 - 2 * knee + peak)
    b = (knee ** 2 - 2 * knee * peak + peak) / (peak - 1)
    top = np.minimum(y, peak)
    want = np.where(top <= knee, top, (b * b + 2 * b * knee + knee ** 2) / (b - a) * (top + a) / (top + b))
    out = (light * (want / y)[..., None]) @ np.array([[1.6605, -0.1246, -0.0182], [-0.5876, 1.1329, -0.1006], [-0.0728, -0.0083, 1.1187]])
    gray = want[..., None]                                 # 담을 수 없는 진한 색은 같은 밝기의 회색 쪽으로 조금만
    high, low = out.max(axis=-1, keepdims=True), out.min(axis=-1, keepdims=True)
    k = np.minimum(np.where(high > 1, (1 - gray) / np.maximum(high - gray, 1e-9), 1), np.where(low < 0, gray / np.maximum(gray - low, 1e-9), 1))
    return np.clip(gray + (out - gray) * np.clip(k, 0, 1), 0, 1) ** (1 / 2.4)


@functools.lru_cache(maxsize=None)
def hdr_table(kind: str, n: int = 33) -> str:
    """위 계산을 표(.cube)로 만들어 두고 파일 이름을 돌려준다 (ffmpeg 가 화소마다 빠르게 찾아 쓴다)."""
    name = f"{kind}_{n}_v1.cube"
    if not (LUTS / name).exists():
        LUTS.mkdir(parents=True, exist_ok=True)
        g = np.linspace(0, 1, n)
        b, gr, r = np.meshgrid(g, g, g, indexing="ij")       # 빨강이 가장 빨리 바뀌는 차례
        t = hdr_to_sdr(np.stack([r, gr, b], axis=-1).reshape(-1, 3), kind)
        tmp = LUTS / f"{name}.{os.getpid()}"
        tmp.write_text(f"LUT_3D_SIZE {n}\n" + "\n".join("%.6f %.6f %.6f" % tuple(v) for v in t) + "\n", encoding="ascii")
        tmp.replace(LUTS / name)
    return name


def to_sdr_bgr(info: VideoInfo, w: int, h: int, pix: str = "bgr24", flags: str = "lanczos+accurate_rnd+full_chroma_int",
               sharpen: float = 0.0) -> str:
    """원본 색공간 → SDR BT.709 RGB 로 바꾸면서 w×h 로 맞추는 필터 문자열. HDR 이면 LUTS 폴더에서 실행해야 한다."""
    if info.hdr:
        f = (f"scale={w}:{h}:flags={flags}:in_color_matrix=bt2020:in_range={'pc' if info.full_range else 'tv'}:out_range=pc,format=gbrp10le,"
             f"lut3d=file={hdr_table(info.hdr)}:interp=tetrahedral,format={pix}")
    else:
        rng = "pc" if info.full_range else "tv"
        m = {"bt601": "bt601", "bt2020": "bt2020"}.get(info.matrix, "bt709")
        f = f"scale={w}:{h}:flags={flags}:in_color_matrix={m}:in_range={rng}:out_range=pc,format={pix}"
    if sharpen > 0.01:
        f += f",unsharp=5:5:{sharpen:.2f}:5:5:0"
        if pix != "gray":
            f += f",format={pix}"
    return f


class FrameReader:
    """구간을 순서대로 읽는 프레임 스트림. read() 는 (h, w, 3) uint8 BGR 배열, 끝나면 None."""

    def __init__(self, path: Path, info: VideoInfo, w: int, h: int, start: float = 0.0, length: float | None = None,
                 fps: float | None = None, gray: bool = False, sharpen: float = 0.0, threads: int = 2,
                 flags: str = "lanczos+accurate_rnd+full_chroma_int"):
        self.w, self.h, self.ch = w, h, 1 if gray else 3
        rate = fps or info.fps
        pix = "gray" if gray else "bgr24"
        # 회전·가변 프레임 → 일정한 속도로. start_time=0 이라 첫 칸이 항상 start 시각이다.
        vf = f"fps={rate:.6f}:start_time=0:round=near," + _TURN.get(info.turn, "") + to_sdr_bgr(info, w, h, pix, flags, sharpen)
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", str(threads)]
        if start > 1e-4:
            cmd += ["-ss", f"{start:.5f}"]
        if length is not None:
            cmd += ["-t", f"{length:.5f}"]
        cmd += ["-i", str(Path(path).resolve()), "-map", "0:v:0", "-an", "-sn", "-vf", vf, "-f", "rawvideo", "-pix_fmt", pix, "pipe:1"]
        self.size = w * h * self.ch
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=self.size * 2,
                                     cwd=LUTS if info.hdr else None)           # 변환표는 짧은 이름으로 부른다 (윈도우 경로의 ':' 때문)

    def read(self) -> np.ndarray | None:
        buf = self.proc.stdout.read(self.size)
        if buf is None or len(buf) < self.size:
            return None
        a = np.frombuffer(buf, np.uint8)
        return a.reshape(self.h, self.w) if self.ch == 1 else a.reshape(self.h, self.w, 3)

    def close(self) -> None:
        try:
            self.proc.stdout.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __iter__(self):
        while True:
            f = self.read()
            if f is None:
                return
            yield f


# ---------------------------------------------------------------- 소리

def loudness(path_or_audio, sr: int = 48000) -> tuple[float, float] | None:
    """(통합 음량 LUFS, 트루 피크 dBTP). 파일 경로나 (N,) / (N,2) float32 배열을 받는다. 무음이면 None."""
    af = "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json"
    if isinstance(path_or_audio, np.ndarray):
        x = np.ascontiguousarray(path_or_audio, np.float32)
        ch = 1 if x.ndim == 1 else x.shape[1]
        cmd = ["ffmpeg", "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", "pipe:0",
               "-af", af, "-f", "null", "-"]
        proc = subprocess.run(cmd, input=x.tobytes(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    else:
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path_or_audio), "-vn", "-af", af,
               "-f", "null", "-"]
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    txt = proc.stderr.decode("utf-8", "replace")
    a, b = txt.rfind("{"), txt.rfind("}")
    try:
        d = json.loads(txt[a: b + 1])
        i, tp = float(d["input_i"]), float(d["input_tp"])
    except (ValueError, KeyError):
        return None
    return (i, tp) if i > -70 else None
