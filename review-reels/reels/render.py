"""ffmpeg 렌더링: 컷(사진/영상) → 장면 → 전환 효과 + 자막 + 음성/배경음악 합성."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import ff
from .config import CANVASES, FPS, LOOKS, Canvas
from .media import Media

DEFAULT = CANVASES["9:16"]

# 품질: final = 올리는 본편, draft = 절반 크기 빠른 미리보기(540p 프록시)
SHOT_ENC = {"final": ["-preset", "veryfast", "-crf", "16"], "draft": ["-preset", "ultrafast", "-crf", "23"]}
FINAL_ENC = {"final": ["-preset", "slow", "-crf", "18"], "draft": ["-preset", "veryfast", "-crf", "26"]}

TRANSITIONS = {
    "fade": ["fade"],
    "slide": ["slideleft"],
    "mix": ["fade", "slideleft", "smoothup", "smoothleft"],
}
XFADE_FRAMES = 10  # 0.33초


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def effective_mode(m: Media, opt: str, cv: Canvas = DEFAULT) -> str:
    """auto: 화면과 비율이 비슷하면 꽉 채우기, 많이 다르면 블러 배경 위에 전체 보이기.

    (9:16 기준: 세로 사진·영상은 꽉 채우기, 가로/정사각형은 블러 배경. 16:9 는 그 반대)
    """
    r = m.aspect / cv.aspect
    q = max(r, 1 / max(r, 1e-6))  # 비율 차이 (1 = 같음)
    if q <= 1.13:
        return "fill"
    if opt in ("fill", "fit"):
        return opt
    return "fill" if q <= 1.45 else "fit"


def _blur_bg(src: str, out: str, w: int, h: int) -> str:
    bw, bh = (270, 480) if h >= w else (480, 270)
    return (f"[{src}]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},boxblur=12:2,"
            f"scale={w}:{h},eq=brightness=-0.10:saturation=1.15[{out}]")


def _fit_box(cv: Canvas, k: int = 1) -> tuple[int, int, int]:
    """블러 배경 위 전체 보이기: 앞 그림 최대 크기와 세로 위치 보정(자막 자리를 비우려고 살짝 위로)."""
    if cv.vertical:
        fw, fh, dy = cv.w - 60 * cv.w / 1080, cv.h * 1300 / 1920, -cv.h * 60 / 1920
    else:
        fw, fh, dy = cv.w * 0.92, cv.h * 0.86, -cv.h * 0.035
    return _even(fw * k), _even(fh * k), int(dy * k)


def _zoompan(frames: int, variant: int, strength: float, focus: tuple[float, float] | None = None,
             cv: Canvas = DEFAULT) -> str:
    """켄 번즈 효과. focus(자른 화면 안의 0~1 좌표)가 있으면 그 점(얼굴)을 향해 줌하고 좌우 패닝은 하지 않는다."""
    n = max(1, frames)
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if focus is not None:
        fx, fy = focus
        cx = f"clip({fx:.4f}*iw-iw/zoom/2,0,iw-iw/zoom)"
        cy = f"clip({fy:.4f}*ih-ih/zoom/2,0,ih-ih/zoom)"
        variant %= 2
    v = variant % 4
    if v == 0:
        z, x, y = f"1+{strength:.3f}*on/{n}", cx, cy
    elif v == 1:
        z, x, y = f"{1 + strength:.3f}-{strength:.3f}*on/{n}", cx, cy
    elif v == 2:
        z, x, y = f"{1 + strength * 0.8:.3f}", f"(iw-iw/zoom)*on/{n}", cy
    else:
        z, x, y = f"{1 + strength * 0.8:.3f}", f"(iw-iw/zoom)*(1-on/{n})", cy
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={cv.w}x{cv.h}:fps={FPS}"


def _image_filter(m: Media, mode: str, frames: int, variant: int, cv: Canvas = DEFAULT) -> str:
    W, H = cv.w, cv.h
    if mode == "fill":
        w, h = m.width, m.height
        target = W / H
        if w / h > target:
            cw, ch = _even(h * target), h - h % 2
            cx = int(min(max(0, m.center[0] * w - cw / 2), w - cw))
            cy = 0
        else:
            cw, ch = w - w % 2, _even(w / target)
            cx = 0
            cy = int(min(max(0, m.center[1] * h - ch / 2), h - ch))
        focus = None
        if m.has_face:
            focus = (min(1.0, max(0.0, (m.center[0] * w - cx) / cw)),
                     min(1.0, max(0.0, (m.center[1] * h - cy) / ch)))
        return (f"[0:v]crop={cw}:{ch}:{cx}:{cy},scale={2 * W}:{2 * H}:flags=lanczos,setsar=1,"
                f"{_zoompan(frames, variant, 0.10, focus, cv)},format=yuv420p[v]")
    fw, fh, dy = _fit_box(cv, 2)
    return (f"[0:v]split=2[a][b];{_blur_bg('a', 'bg', 2 * W, 2 * H)};"
            f"[b]scale={fw}:{fh}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2{dy:+d},setsar=1,{_zoompan(frames, variant % 2, 0.06, None, cv)},"
            f"format=yuv420p[v]")


def _pan_expr(points: list[tuple[float, float]], sw: int, W: int) -> str:
    xs = [(t, min(max(0.0, c * sw - W / 2), sw - W)) for t, c in points]
    if len(xs) == 1:
        return f"{xs[0][1]:.1f}"
    expr = f"{xs[-1][1]:.1f}"
    for k in range(len(xs) - 2, -1, -1):
        (t0, x0), (t1, x1) = xs[k], xs[k + 1]
        seg = f"{x0:.1f}+({x1 - x0:.1f})*(t-{t0:.3f})/{t1 - t0:.3f}"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    return expr


def _video_filter(m: Media, mode: str, src_len: float, frames: int, track, speed: float = 1.0,
                  cv: Canvas = DEFAULT) -> str:
    W, H = cv.w, cv.h
    if mode == "fill":
        if m.aspect > W / H:
            sh, sw = H, _even(m.width * H / m.height)
        else:
            sw, sh = W, _even(m.height * W / m.width)
        x = _pan_expr(track, sw, W) if sw > W else "0"
        y = int(min(max(0, m.center[1] * sh - H / 2), sh - H)) if sh > H else 0
        f = f"[0:v]scale={sw}:{sh}:flags=bicubic,crop={W}:{H}:x='{x}':y={y},setsar=1"
    else:
        fw, fh, dy = _fit_box(cv)
        f = (f"[0:v]split=2[a][b];{_blur_bg('a', 'bg', W, H)};"
             f"[b]scale={fw}:{fh}:force_original_aspect_ratio=decrease[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2{dy:+d},setsar=1")
    if abs(speed - 1.0) > 1e-3:  # 배속 (crop 의 t 는 원본 시간 기준이라 crop 뒤에 둔다)
        f += f",setpts=(PTS-STARTPTS)/{speed:.4f}"
    f += f",fps={FPS}"
    pad = frames / FPS - src_len / speed
    if pad > 0.01:
        f += f",tpad=stop_mode=clone:stop_duration={pad + 0.2:.3f}"
    return f + ",format=yuv420p[v]"


def render_shot(m: Media, out: Path, frames: int, mode: str, variant: int = 0,
                start: float = 0.0, src_len: float = 0.0, track=None, speed: float = 1.0,
                cv: Canvas = DEFAULT, quality: str = "final") -> None:
    if m.kind == "video":
        inputs = ["-ss", f"{start:.3f}", "-t", f"{src_len + 0.25:.3f}", "-i", str(m.path)]
        filt = _video_filter(m, mode, src_len, frames, track or [(0.0, m.center[0])], speed, cv)
    else:
        inputs = ["-i", str(m.path)]
        filt = _image_filter(m, mode, frames, variant, cv)
    ff.run([*inputs, "-filter_complex", filt, "-map", "[v]", "-an", "-frames:v", str(frames),
            "-r", str(FPS), "-c:v", "libx264", *SHOT_ENC.get(quality, SHOT_ENC["final"]),
            "-pix_fmt", "yuv420p", str(out)])


def color_filter(look: str = "none", lut_name: str | None = None) -> str:
    """시리즈 색감: LUT 파일(.cube)이 있으면 그것, 없으면 프리셋. 자막보다 먼저 적용해 글자색은 그대로 둔다.

    lut_name 은 작업 폴더 안의 단순한 파일 이름이어야 한다 (ffmpeg 를 작업 폴더에서 실행 → 경로 이스케이프 문제 없음).
    """
    if lut_name:
        return f"lut3d=file={lut_name}"
    return LOOKS.get(look or "none", "")


@dataclass
class AudioClip:
    path: Path
    at: float               # 타임라인 위치 (초)
    volume: float = 1.0
    src_start: float = 0.0  # 원본 영상 소리일 때 시작점
    length: float = 0.0     # 0 이면 전체
    fade: bool = False


def compose(work_dir: Path, scene_shots: list[list[Path]], scene_frames: list[int], transition: str,
            voices: list[AudioClip], originals: list[AudioClip], bgm: AudioClip | None,
            ass_name: str | None, fonts_dir: str | None, out: Path, cv: Canvas = DEFAULT,
            quality: str = "final", color: str = "", watermark_png: Path | None = None,
            last_transition: str | None = None, color_skip_last: bool = False) -> float:
    n = len(scene_shots)
    xf = XFADE_FRAMES if (transition != "none" and n > 1) else 0
    total_frames = sum(scene_frames) - xf * (n - 1)
    total = total_frames / FPS

    args: list[str] = []
    idx = 0
    parts: list[str] = []
    scene_labels = []
    for i, shots in enumerate(scene_shots):
        labels = []
        for p in shots:
            args += ["-i", str(p)]
            labels.append(f"[{idx}:v]")
            idx += 1
        # 색감은 장면마다 입힌다 (엔딩 카드는 제 색 그대로)
        col = f",{color}" if color and not (color_skip_last and i == n - 1) else ""
        if len(labels) == 1:
            parts.append(f"{labels[0]}settb=AVTB,setpts=PTS-STARTPTS{col}[sc{i}]")
        else:
            parts.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0,settb=AVTB,setpts=PTS-STARTPTS{col}[sc{i}]")
        scene_labels.append(f"[sc{i}]")

    if n == 1:
        vlast = "[sc0]"
    elif xf == 0:
        parts.append(f"{''.join(scene_labels)}concat=n={n}:v=1:a=0[vcat]")
        vlast = "[vcat]"
    else:
        names = TRANSITIONS.get(transition, TRANSITIONS["mix"])
        cur = "[sc0]"
        elapsed = scene_frames[0]
        for i in range(1, n):
            offset = (elapsed - xf * i) / FPS
            name = names[(i - 1) % len(names)]
            if i == n - 1 and last_transition:  # 엔딩 카드는 항상 부드러운 페이드로
                name = last_transition
            parts.append(f"{cur}[sc{i}]xfade=transition={name}:duration={xf / FPS:.4f}:offset={offset:.4f}[x{i}]")
            cur = f"[x{i}]"
            elapsed += scene_frames[i]
        vlast = cur

    if watermark_png and Path(watermark_png).exists():
        args += ["-i", str(Path(watermark_png).resolve())]
        ww = _even(cv.w * (0.20 if cv.vertical else 0.12))
        # 글자 워터마크(자막 파일 Mark)와 같은 자리: 세로는 제목 아래 오른쪽, 가로는 오른쪽 위
        mx, my = (int(cv.w * 0.042), int(cv.h * 0.205)) if cv.vertical else (int(cv.w * 0.021), int(cv.h * 0.033))
        parts.append(f"[{idx}:v]scale={ww}:-2,format=rgba,colorchannelmixer=aa=0.7[wm]")
        parts.append(f"{vlast}[wm]overlay=W-w-{mx}:{my}[vwm]")
        vlast = "[vwm]"
        idx += 1
    if ass_name:
        fd = f":fontsdir={fonts_dir}" if fonts_dir else ""
        parts.append(f"{vlast}subtitles=filename={ass_name}{fd},format=yuv420p[vout]")
    else:
        parts.append(f"{vlast}format=yuv420p[vout]")

    # ---- 오디오
    norm = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    voice_labels, other_labels = [], []
    for k, c in enumerate(voices):
        args += ["-i", str(c.path)]
        ms = int(round(c.at * 1000))
        parts.append(f"[{idx}:a]{norm},volume={c.volume:.3f},adelay={ms}|{ms}[nv{k}]")
        voice_labels.append(f"[nv{k}]")
        idx += 1
    for k, c in enumerate(originals):
        args += ["-ss", f"{c.src_start:.3f}", "-t", f"{c.length:.3f}", "-i", str(c.path)]
        ms = int(round(c.at * 1000))
        fo = max(0.0, c.length - 0.2)
        parts.append(f"[{idx}:a]{norm},afade=t=in:d=0.12,afade=t=out:st={fo:.3f}:d=0.2,"
                     f"volume={c.volume:.3f},adelay={ms}|{ms}[og{k}]")
        other_labels.append(f"[og{k}]")
        idx += 1

    narr = None
    if voice_labels:
        if len(voice_labels) == 1:
            parts.append(f"{voice_labels[0]}anull[narr]")
        else:
            parts.append(f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:normalize=0:dropout_transition=0[narr]")
        narr = "[narr]"

    if bgm:
        args += ["-stream_loop", "-1", "-i", str(bgm.path)]
        fo = max(0.0, total - 1.5)
        parts.append(f"[{idx}:a]{norm},atrim=0:{total:.3f},volume={bgm.volume:.3f},"
                     f"afade=t=in:d=0.5,afade=t=out:st={fo:.3f}:d=1.5[bgmraw]")
        idx += 1
        if narr:
            parts.append(f"{narr}asplit=2[narrA][narrSC]")
            parts.append("[bgmraw][narrSC]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[bgm]")
            narr = "[narrA]"
        else:
            parts.append("[bgmraw]anull[bgm]")
        other_labels.append("[bgm]")

    mix_inputs = ([narr] if narr else []) + other_labels
    if mix_inputs:
        if len(mix_inputs) == 1:
            parts.append(f"{mix_inputs[0]}anull[mix]")
        else:
            parts.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:normalize=0:dropout_transition=0[mix]")
        parts.append(f"[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,apad,atrim=0:{total:.3f}[aout]")
    else:
        parts.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{total:.3f}[aout]")

    graph = ";".join(parts)
    (work_dir / f"filter_graph{cv.suffix}.txt").write_text(graph.replace(";", ";\n"), encoding="utf-8")  # 디버깅용
    ff.run([*args, "-filter_complex", graph,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", *FINAL_ENC.get(quality, FINAL_ENC["final"]), "-profile:v", "high",
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", "-t", f"{total:.3f}", str(out)], cwd=work_dir)
    return total
