"""긴 영상 → 쇼츠·릴스 여러 개 (하이라이트 자동 추출).

1. 분석: 받아쓰기(Whisper, 있으면) · 장면 전환(컷) · 소리 크기 · 화면 선명도/움직임
2. 후보: 문장 경계·컷 경계에서 시작/끝나는 min~max 초 구간마다 점수
   (말 많은 곳 + 소리 큰 곳 + 화면 좋은 곳 + 첫 3초 훅)
3. 고르기: 겹치지 않게 점수 높은 순서로 N개 (또는 Claude 가 candidates.json 을 보고 picks.json 으로 지정)
4. 만들기: (선택) 0.3초 넘는 무음 자르기(점프컷) → 얼굴 따라 9:16 자르기 → 단어 자막 → 음량 -14 LUFS
   → 표지 0초 · SRT/VTT · (선택) 원본 화질 무손실 컷(-c copy)
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import ff
from .align import transcribe, whisper_available
from .audio import decode, frame_db, noise_stats, speech_mask
from .config import FPS, Canvas, ensure_dir
from .fonts import find_font
from .media import Media, _prepare_video, face_track
from .render import FINAL_ENC, color_filter, render_shot
from .subtitles import LAYOUTS, SceneSubs, Token, make_cues, write_ass, write_srt, write_vtt

HOP = 0.05  # 분석 칸 (초)


@dataclass
class ShortOptions:
    count: int = 5
    min_len: float = 15.0
    max_len: float = 45.0
    cut_silence: float = 0.0       # >0 이면 이 길이(초)보다 긴 무음을 잘라 점프컷
    copy_cuts: bool = False        # 원본 화질 무손실 컷(-c copy)도 저장
    subtitle_style: str = "highlight"
    frame: str = "fill"            # fill = 얼굴 따라 꽉 채우기 / fit = 블러 배경 위 전체
    look: str = "none"
    lut: str | None = None
    watermark: str = ""
    denoise: str = "auto"          # auto | on | off  (원본 소리 잡음 제거)
    quality: str = "final"
    canvases: list[Canvas] = field(default_factory=list)


@dataclass
class Analysis:
    duration: float
    segments: list[dict]           # 문장: {"start","end","text","words"}
    cuts: list[float]              # 장면 전환 시각
    speech: np.ndarray             # HOP 칸마다 말소리 여부
    loud: np.ndarray               # HOP 칸마다 0~1 음량
    visual: np.ndarray             # HOP 칸마다 0~1 화면 점수
    media: Media
    has_audio: bool
    transcript_source: str


# ---------------------------------------------------------------- 분석

def scene_cuts(path: Path, threshold: float = 0.32) -> list[float]:
    """화면이 확 바뀌는 시각 (PySceneDetect 의 내용 변화 감지와 같은 원리, ffmpeg scene 점수)."""
    import subprocess

    proc = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
                           f"scale=160:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stderr.decode("utf-8", "replace")
    return [float(m.group(1)) for m in re.finditer(r"pts_time:([\d.]+)", out)]


def _resample(arr: np.ndarray, src_hop: float, n: int) -> np.ndarray:
    if len(arr) == 0:
        return np.zeros(n)
    idx = np.minimum(len(arr) - 1, (np.arange(n) * HOP / src_hop).astype(int))
    return arr[idx]


def _pause_segments(speech: np.ndarray, min_pause: float = 0.35) -> list[dict]:
    """받아쓰기가 없을 때: 쉼으로 나눈 말 덩어리를 문장 대신 쓴다."""
    segs, i, n = [], 0, len(speech)
    gap = int(min_pause / HOP)
    while i < n:
        if not speech[i]:
            i += 1
            continue
        j = i
        quiet = 0
        while j < n and quiet < gap:
            quiet = quiet + 1 if not speech[j] else 0
            j += 1
        segs.append({"start": i * HOP, "end": (j - quiet) * HOP, "text": "", "words": []})
        i = j
    return segs


def analyze(path: Path, work: Path, log=print) -> Analysis:
    ensure_dir(work)
    info = ff.probe(path)
    duration = float(info.get("format", {}).get("duration") or 0.0)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    n = max(1, int(duration / HOP))
    log(f"영상 분석 중… ({duration:.0f}초)")
    media = _prepare_video(0, path, ensure_dir(work / "media"))

    # 화면 점수 (선명도·움직임)
    vis = media.scores if media.scores is not None else np.zeros(1)
    vis = vis / (np.percentile(vis, 90) + 1e-6) if len(vis) else vis
    visual = np.clip(_resample(vis, 1 / media.sample_fps, n), 0, 1.2)

    # 소리
    speech, loud = np.zeros(n, bool), np.zeros(n)
    if has_audio:
        x = decode(path, 16000, 1)
        db = frame_db(x, 16000, 0.01)
        m = speech_mask(db, 0.01)
        floor, peak = noise_stats(db)
        speech = _resample(m.astype(float), 0.01, n) > 0.5
        loud = np.clip((_resample(db, 0.01, n) - floor) / max(1.0, peak - floor), 0, 1)

    # 받아쓰기
    segments, source = [], "pause"
    if has_audio and whisper_available():
        try:
            log("Whisper 로 받아쓰는 중… (긴 영상은 몇 분 걸릴 수 있어요)")
            wav = work / "audio16k.wav"
            ff.run(["-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
            segments, source = transcribe(wav, log=log), "whisper"
            (work / "transcript.json").write_text(json.dumps(segments, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:
            log(f"⚠ Whisper 를 쓸 수 없어 쉼 기준으로 나눕니다 ({e.__class__.__name__}: {str(e)[:120]})")
    if not segments:
        segments = _pause_segments(speech)
    cuts = scene_cuts(path)
    log(f"문장 {len(segments)}개 ({source}) · 장면 전환 {len(cuts)}곳")
    return Analysis(duration, segments, cuts, speech, loud, visual, media, has_audio, source)


# ---------------------------------------------------------------- 후보·점수

def _score(an: Analysis, a: float, b: float, target: float, span: float) -> float:
    i, j = int(a / HOP), max(int(a / HOP) + 1, int(b / HOP))
    sp = float(an.speech[i:j].mean())
    ld = an.loud[i:j]
    loud = float(np.sort(ld)[-max(1, len(ld) // 3):].mean()) if len(ld) else 0.0
    vis = float(an.visual[i:j].mean())
    h = min(j, i + int(3 / HOP))
    hook = float(an.speech[i:h].mean()) * 0.5 + float(an.loud[i:h].mean()) * 0.5
    length = 1 - min(1.0, abs((b - a) - target) / max(1.0, span))
    return 1.0 * sp + 0.6 * loud + 0.8 * vis + 0.5 * hook + 0.1 * length


def candidates(an: Analysis, opt: ShortOptions, limit: int = 40) -> list[dict]:
    segs = an.segments
    starts = sorted({round(s["start"], 2) for s in segs} | {round(c, 2) for c in an.cuts} | {0.0})
    ends = sorted({round(s["end"], 2) for s in segs} | {round(c, 2) for c in an.cuts} | {round(an.duration, 2)})
    if len(starts) > 300:
        starts = starts[:: len(starts) // 300 + 1]
    if len(ends) > 300:
        ends = ends[:: len(ends) // 300 + 1]
    target = (opt.min_len + opt.max_len) / 2
    out = []
    for a in starts:
        for b in ends:
            if b - a < opt.min_len:
                continue
            if b - a > opt.max_len:
                break
            # 끝을 문장 끝보다 살짝 뒤로 (말 끝이 잘리지 않게)
            b2 = min(an.duration, b + 0.25)
            out.append({"start": max(0.0, a - 0.05), "end": b2, "score": _score(an, a, b2, target, opt.max_len - opt.min_len)})
    out.sort(key=lambda c: -c["score"])
    picked: list[dict] = []
    for c in out:  # 서로 겹치지 않는 후보만 (리스트로 보여 줄 때 다양하게)
        if all(c["end"] <= p["start"] + 0.5 or c["start"] >= p["end"] - 0.5 for p in picked):
            picked.append(c)
        if len(picked) >= limit:
            break
    for k, c in enumerate(picked, 1):
        lines = [s["text"] for s in segs if s["text"] and s["start"] >= c["start"] - 0.1 and s["end"] <= c["end"] + 0.3]
        c.update(id=k, duration=round(c["end"] - c["start"], 2), start=round(c["start"], 2), end=round(c["end"], 2),
                 score=round(c["score"], 3), first_line=lines[0] if lines else "", text=" ".join(lines))
    return picked


# ---------------------------------------------------------------- 만들기

def _keep_intervals(an: Analysis, a: float, b: float, cut_silence: float) -> list[tuple[float, float]]:
    """점프컷: 구간 안에서 cut_silence 초보다 긴 무음을 잘라 낸다 (앞뒤로 0.1초씩 남김)."""
    if cut_silence <= 0 or not an.has_audio:
        return [(a, b)]
    i0, i1 = int(a / HOP), int(b / HOP)
    sp = an.speech[i0:i1]
    keep, cur, k = [], a, 0
    while k < len(sp):
        if sp[k]:
            k += 1
            continue
        j = k
        while j < len(sp) and not sp[j]:
            j += 1
        if k > 0 and j < len(sp) and (j - k) * HOP > cut_silence:
            s0, s1 = a + k * HOP + 0.1, a + j * HOP - 0.1
            if s0 - cur > 0.2:
                keep.append((cur, s0))
            cur = s1
        k = j
    keep.append((cur, b))
    return keep


def _map_time(t: float, keep: list[tuple[float, float]]) -> float | None:
    acc = 0.0
    for s, e in keep:
        if t < s:
            return None
        if t <= e:
            return acc + t - s
        acc += e - s
    return None


def _cut(src: Path, keep: list[tuple[float, float]], out: Path, has_audio: bool) -> float:
    ss = max(0.0, keep[0][0] - 1.0)
    parts, labels = [], []
    for k, (s, e) in enumerate(keep):
        parts.append(f"[0:v]trim=start={s - ss:.3f}:end={e - ss:.3f},setpts=PTS-STARTPTS[v{k}]")
        labels.append(f"[v{k}]")
        if has_audio:
            parts.append(f"[0:a]atrim=start={s - ss:.3f}:end={e - ss:.3f},asetpts=PTS-STARTPTS[a{k}]")
            labels.append(f"[a{k}]")
    a = 1 if has_audio else 0
    parts.append(f"{''.join(labels)}concat=n={len(keep)}:v=1:a={a}[v]" + ("[a]" if has_audio else ""))
    maps = ["-map", "[v]"] + (["-map", "[a]"] if has_audio else [])
    ff.run(["-ss", f"{ss:.3f}", "-t", f"{keep[-1][1] - ss + 0.5:.3f}", "-i", str(src),
            "-filter_complex", ";".join(parts), *maps, "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", str(out)])
    return ff.duration_of(out)


def render_short(src: Path, an: Analysis, pick: dict, idx: int, out_dir: Path, opt: ShortOptions, log=print) -> dict:
    a, b = float(pick["start"]), float(pick["end"])
    title = str(pick.get("title") or "").strip()
    work = ensure_dir(out_dir / f"_work_{idx:02d}")
    keep = _keep_intervals(an, a, b, opt.cut_silence)
    removed = (b - a) - sum(e - s for s, e in keep)
    cut = work / "cut.mp4"
    dur = _cut(src, keep, cut, an.has_audio)
    log(f"[{idx}] {a:.1f}~{b:.1f}초 → {dur:.1f}초" + (f" (무음 {removed:.1f}초 잘라 점프컷 {len(keep) - 1}번)" if removed > 0.05 else ""))

    # 자막: 받아쓴 단어를 잘린 시간에 맞춰 옮긴다
    tokens = []
    for seg in an.segments:
        for s, e, w in seg.get("words", []):
            ts, te = _map_time(s, keep), _map_time(e, keep)
            if ts is None or te is None:
                continue
            tokens.append(Token(w, ts, max(te, ts + 0.05)))
    if not tokens and opt.subtitle_style != "off" and idx == 1:
        log("  (받아쓰기가 없어 자막 없이 만듭니다. Whisper 를 쓰면 단어 자막이 들어갑니다)")
    m = _prepare_video(idx, cut, ensure_dir(work / "media"))
    font = find_font(lambda *_: None)
    fdir = ensure_dir(work / "_fonts")
    if not (fdir / font.file.name).exists():
        shutil.copy2(font.file, fdir / font.file.name)
    lut_name = None
    if opt.lut and Path(opt.lut).exists():
        lut_name = "look" + Path(opt.lut).suffix.lower()
        shutil.copy2(opt.lut, work / lut_name)
    color = color_filter(opt.look, lut_name)

    results = {}
    for cv in opt.canvases:
        frames = int(round(dur * FPS))
        framed = work / f"framed{cv.suffix}.mp4"
        mode = "fill" if opt.frame == "fill" else "fit"
        track = None
        if mode == "fill" and m.aspect > cv.aspect:
            track = face_track(cut, 0.0, dur, (m.width, m.height))
        render_shot(m, framed, frames, mode, start=0.0, src_len=dur, track=track, cv=cv, quality=opt.quality)

        ass = work / f"short{cv.suffix}.ass"
        sc = SceneSubs(0.0, dur, 0.0, tokens if opt.subtitle_style != "off" else [], "")
        cues = write_ass(ass, font.family, title, [sc], dur, opt.subtitle_style, bool(title), cv.layout, opt.watermark)
        if opt.subtitle_style == "off":
            L = LAYOUTS[cv.layout]
            cues = make_cues(tokens, L.max_chars, L.max_words)

        vf = f"[0:v]{color + ',' if color else ''}subtitles=filename={ass.name}:fontsdir={fdir.name},format=yuv420p[v]"
        parts, maps = [vf], ["-map", "[v]"]
        if an.has_audio:
            den = ""
            if opt.denoise != "off":
                floor, peak = noise_stats(frame_db(decode(cut, 16000, 1), 16000))
                if opt.denoise == "on" or (floor > -66 and peak - floor < 58):
                    den = f"highpass=f=70,afftdn=nr=12:nf={max(-80, min(-25, floor)):.0f}:tn=1,"
            parts.append(f"[1:a]{den}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]")
            maps += ["-map", "[a]"]
        name = f"short_{idx:02d}{cv.suffix}"
        out = out_dir / f"{name}.mp4"
        ff.run(["-i", str(framed), "-i", str(cut), "-filter_complex", ";".join(parts), *maps,
                "-c:v", "libx264", *FINAL_ENC.get(opt.quality, FINAL_ENC["final"]), "-profile:v", "high",
                "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-movflags", "+faststart", "-t", f"{dur:.3f}", str(out.resolve())], cwd=work)
        cover = out_dir / f"{name}.jpg"
        ff.run(["-i", str(out), "-frames:v", "1", "-q:v", "2", str(cover)])
        results[cv.layout] = {"video": str(out.resolve()), "cover": str(cover.resolve()), "width": cv.w, "height": cv.h}

    srt, vtt = out_dir / f"short_{idx:02d}.srt", out_dir / f"short_{idx:02d}.vtt"
    write_srt(srt, cues)
    write_vtt(vtt, cues)
    raw = None
    if opt.copy_cuts:  # 원본 화질 그대로(-c copy). 키프레임에 맞춰 잘리므로 시작이 조금 앞당겨질 수 있음
        raw = ensure_dir(out_dir / "raw") / f"short_{idx:02d}_원본.mp4"
        ff.run(["-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src), "-c", "copy", "-map", "0",
                "-avoid_negative_ts", "make_zero", str(raw)])
    shutil.rmtree(work, ignore_errors=True)
    return {"id": idx, "start": a, "end": b, "duration": round(dur, 2), "title": title,
            "jump_cuts": len(keep) - 1, "outputs": results, "srt": str(srt.resolve()), "vtt": str(vtt.resolve()),
            "raw_copy": str(raw.resolve()) if raw else None, "text": pick.get("text", "")}
