"""ffmpeg 렌더링: 컷(사진/영상) → 장면 → 전환 효과 + 자막 + 음성/배경음악 합성."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import ff
from .config import FPS, H, W
from .media import Media

TRANSITIONS = {
    "fade": ["fade"],
    "slide": ["slideleft"],
    "mix": ["fade", "slideleft", "smoothup", "smoothleft"],
}
XFADE_FRAMES = 10  # 0.33초


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def effective_mode(m: Media, opt: str) -> str:
    """auto: 세로 사진·영상은 꽉 채우기, 가로/정사각형은 블러 배경 위에 전체 보이기."""
    if m.aspect <= 0.62:
        return "fill"
    if opt in ("fill", "fit"):
        return opt
    return "fill" if m.aspect <= 0.8 else "fit"


def _blur_bg(src: str, out: str, w: int, h: int) -> str:
    return (f"[{src}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=12:2,"
            f"scale={w}:{h},eq=brightness=-0.10:saturation=1.15[{out}]")


def _zoompan(frames: int, variant: int, strength: float, focus: tuple[float, float] | None = None) -> str:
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
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={W}x{H}:fps={FPS}"


def _image_filter(m: Media, mode: str, frames: int, variant: int) -> str:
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
                f"{_zoompan(frames, variant, 0.10, focus)},format=yuv420p[v]")
    return (f"[0:v]split=2[a][b];{_blur_bg('a', 'bg', 2 * W, 2 * H)};"
            f"[b]scale={2 * (W - 60)}:{2 * 1300}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2-120,setsar=1,{_zoompan(frames, variant % 2, 0.06)},format=yuv420p[v]")


def _pan_expr(points: list[tuple[float, float]], sw: int) -> str:
    xs = [(t, min(max(0.0, c * sw - W / 2), sw - W)) for t, c in points]
    if len(xs) == 1:
        return f"{xs[0][1]:.1f}"
    expr = f"{xs[-1][1]:.1f}"
    for k in range(len(xs) - 2, -1, -1):
        (t0, x0), (t1, x1) = xs[k], xs[k + 1]
        seg = f"{x0:.1f}+({x1 - x0:.1f})*(t-{t0:.3f})/{t1 - t0:.3f}"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    return expr


def _video_filter(m: Media, mode: str, src_len: float, frames: int, track, speed: float = 1.0) -> str:
    if mode == "fill":
        if m.aspect > W / H:
            sh, sw = H, _even(m.width * H / m.height)
        else:
            sw, sh = W, _even(m.height * W / m.width)
        x = _pan_expr(track, sw) if sw > W else "0"
        y = int(min(max(0, m.center[1] * sh - H / 2), sh - H)) if sh > H else 0
        f = f"[0:v]scale={sw}:{sh}:flags=bicubic,crop={W}:{H}:x='{x}':y={y},setsar=1"
    else:
        f = (f"[0:v]split=2[a][b];{_blur_bg('a', 'bg', W, H)};"
             f"[b]scale={W - 60}:1300:force_original_aspect_ratio=decrease[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2-60,setsar=1")
    if abs(speed - 1.0) > 1e-3:  # 배속 (crop 의 t 는 원본 시간 기준이라 crop 뒤에 둔다)
        f += f",setpts=(PTS-STARTPTS)/{speed:.4f}"
    f += f",fps={FPS}"
    pad = frames / FPS - src_len / speed
    if pad > 0.01:
        f += f",tpad=stop_mode=clone:stop_duration={pad + 0.2:.3f}"
    return f + ",format=yuv420p[v]"


def render_shot(m: Media, out: Path, frames: int, mode: str, variant: int = 0,
                start: float = 0.0, src_len: float = 0.0, track=None, speed: float = 1.0) -> None:
    if m.kind == "video":
        inputs = ["-ss", f"{start:.3f}", "-t", f"{src_len + 0.25:.3f}", "-i", str(m.path)]
        filt = _video_filter(m, mode, src_len, frames, track or [(0.0, m.center[0])], speed)
    else:
        inputs = ["-i", str(m.path)]
        filt = _image_filter(m, mode, frames, variant)
    ff.run([*inputs, "-filter_complex", filt, "-map", "[v]", "-an", "-frames:v", str(frames),
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", str(out)])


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
            ass_name: str | None, fonts_dir: str | None, out: Path) -> float:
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
        if len(labels) == 1:
            parts.append(f"{labels[0]}settb=AVTB,setpts=PTS-STARTPTS[sc{i}]")
        else:
            parts.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0,settb=AVTB,setpts=PTS-STARTPTS[sc{i}]")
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
            parts.append(f"{cur}[sc{i}]xfade=transition={name}:duration={xf / FPS:.4f}:offset={offset:.4f}[x{i}]")
            cur = f"[x{i}]"
            elapsed += scene_frames[i]
        vlast = cur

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
    (work_dir / "filter_graph.txt").write_text(graph.replace(";", ";\n"), encoding="utf-8")  # 디버깅용
    ff.run([*args, "-filter_complex", graph,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-profile:v", "high",
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", "-t", f"{total:.3f}", str(out)], cwd=work_dir)
    return total
