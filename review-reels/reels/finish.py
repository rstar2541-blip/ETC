"""마무리 공정 (모든 편집 방식 공통): 타임라인 → 카메라·자막 자리 → 렌더 → 소리 → 합치기 → 표지·자막 파일."""

from __future__ import annotations

import copy
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import cv2

from . import ff
from .animate import animate
from .camera import View, importance_on_canvas, plan_view
from .compositor import Look, _even, frame_at, measure_paths, plan_views, render_video
from .config import IMAGE_EXTS, Canvas, Options, ensure_dir
from .fonts import Font, find_font
from .media import Media
from .mix import mix, to_aac
from .motion import OutroInfo, render_outro
from .music import Beats
from .phrase import Tok
from .subtitles import build_captions, clean_text, place, place_notes, wrap_title, write_ass, write_srt, write_vtt
from .timeline import FPS, Timeline
from .vision import best_windows

OUTRO_CROSS = 12          # 엔딩 카드로 넘어갈 때 겹치는 프레임
SHAKY = 0.0032            # 보정 뒤에도 이보다 떨리면(화면 폭 비율) 다른 구간을 찾아본다


@dataclass
class Result:
    outputs: dict[str, dict] = field(default_factory=dict)      # 화면비 → video, cover, width, height
    timelines: dict[str, Timeline] = field(default_factory=dict)
    views: dict[str, list[View]] = field(default_factory=dict)
    srt: Path | None = None
    vtt: Path | None = None
    sound: dict = field(default_factory=dict)
    cover_time: float = 0.0


def names_of(product: str) -> list[str]:
    """자막에서 갈라지면 안 되는 상품명 조각들. '이즈니 생메르 AOP 버터' → 'AOP 버터' 도 한 덩어리."""
    parts = clean_text(product).split()
    return [" ".join(parts[i:]) for i in range(len(parts) - 1)]


def steady_choice(tl: Timeline, media: list[Media], cv: Canvas, log=print) -> dict:
    """손떨림을 재고, 보정해도 많이 떨리는 컷은 같은 소재의 더 나은 구간으로 바꾼다. 컷별 카메라 길을 돌려준다."""
    paths = measure_paths(tl, media)
    fixed = 0
    for i, s in enumerate(tl.shots):
        m = media[s.media]
        if m.kind != "video" or m.scan is None or not s.stabilize or s.sync or s.why.startswith("지정"):
            continue
        pre, post = tl.handles(i)
        now = plan_view(s, m, cv, pre, post, paths.get(i)).shake_after
        if now <= SHAKY:
            continue
        taken = [(o.src_in, o.src_in + o.src_len) for o in tl.shots if o.media == s.media]
        best = (now, s.src_in, paths.get(i))
        for w in best_windows(m.scan, m.duration, s.src_len, taken, limit=3):
            if w.length < s.src_len - 0.05 or w.score < 0.25:
                continue
            t = copy.copy(s)
            t.src_in = w.start
            one = Timeline(frames=s.frames, shots=[copy.copy(t)])
            one.shots[0].start = 0
            p = measure_paths(one, media).get(0)
            v = plan_view(t, m, cv, pre, post, p).shake_after
            if v < best[0] * 0.75:
                best = (v, w.start, p)
        if best[1] != s.src_in:
            s.src_in, paths[i] = best[1], best[2]
            s.why = "덜 흔들리는 구간으로 교체"
            for c in tl.sound:                            # 원본 소리도 같은 구간으로
                if abs(c.at - s.t0) < 0.02 and c.path == str(m.path):
                    c.src_in = s.src_in
            fixed += 1
    if fixed:
        paths.update(measure_paths(tl, media))
        log(f"손떨림: 컷 {fixed}개를 덜 흔들리는 구간으로 바꿨습니다")
    return paths


def _music_beats(tl: Timeline) -> Beats | None:
    return getattr(tl, "_beats", None)


def finish(tl: Timeline, media: list[Media], work: Path, opt: Options, *, stem: str = "reel", outro: OutroInfo | None = None,
           log=print, progress=None) -> Result:
    """타임라인 하나로 화면비마다 영상을 만든다."""
    progress = progress or (lambda f, msg="": None)
    work = ensure_dir(Path(work))
    canvases = opt.canvases()
    res = Result()
    font: Font = find_font(log)
    fdir = ensure_dir(work / "_fonts")
    if not (fdir / font.file.name).exists():
        shutil.copy2(font.file, fdir / font.file.name)

    look = Look(opt.look)
    if opt.lut and Path(opt.lut).exists():
        look.lut_name = "look" + Path(opt.lut).suffix.lower()
        shutil.copy2(opt.lut, work / look.lut_name)
    elif opt.lut:
        log(f"⚠ LUT 파일이 없어 건너뜀: {opt.lut}")
    mark, mark_png = opt.watermark, None
    if mark and Path(mark).suffix.lower() in IMAGE_EXTS and Path(mark).exists():
        mark, mark_png = "", Path(mark)
    draft = "_draft" if opt.quality == "draft" else ""

    animate(tl, media, work, use=opt.wan != "off", make=not draft, log=log, progress=progress)     # 초안은 전에 만들어 둔 움직임만 쓴다
    progress(0.0, "카메라 움직임 재는 중… (손떨림 보정)")
    paths = steady_choice(tl, media, canvases[0], log)
    if outro is not None:
        tl.outro_frames = max(1, int(round(opt.outro_seconds * FPS)) - OUTRO_CROSS)
        if tl.title and tl.title_until is None:
            tl.title_until = tl.frames / FPS

    progress(0.06, "소리 섞는 중…")
    wav = work / f"{stem}_mix.wav"
    res.sound = mix(tl, wav, opt.bgm_volume, _music_beats(tl), log)
    aac = work / f"{stem}_mix.m4a"
    res.sound["peak"] = to_aac(wav, aac)

    tl.show_captions = opt.subtitle_style != "off"
    toks = [Tok(w, s, e) for w, s, e in tl.words]
    span = 0.86 / len(canvases)
    for ci, cv in enumerate(canvases):
        p0 = 0.10 + span * ci
        t = copy.deepcopy(tl)
        views = plan_views(t, media, cv, paths)
        cache: dict[int, object] = {}

        def look_at(sec: float, t=t, views=views, cv=cv, cache=cache):
            f = min(t.frames - 1, max(0, int(sec * FPS)))
            key = f // 6
            if key not in cache:
                i = t.shot_at(f / FPS)
                cache[key] = importance_on_canvas(views[i], media[t.shots[i].media], cv,
                                                  min(len(views[i].mats) - 1, f - t.shots[i].start + t.handles(i)[0]))
            return cache[key]

        if opt.subtitle_style != "off" or ci == 0:
            t.captions = build_captions(toks, cv.layout, str(font.file), t.cuts(), t.frames / FPS, t.names, t.breaks,
                                        own=set(t.said))
        lines = len(wrap_title(t.title).split("\\N")) if t.title else 0
        place(t, look_at, cv.layout, lines)
        place_notes(t, [v.region for v in views], look_at, cv.layout, cv.h)
        ass = f"{stem}{cv.suffix}.ass"
        write_ass(work / ass, t, cv.layout, font.family, str(font.file), opt.subtitle_style, mark)

        card = None
        if outro is not None:
            bg = work / f"{stem}_outro_bg{cv.suffix}.jpg"
            cv2.imwrite(str(bg), frame_at(t.shots[-1], media[t.shots[-1].media], views[-1], cv, len(views[-1].mats) - 1),
                        [cv2.IMWRITE_JPEG_QUALITY, 92])
            card = work / f"{stem}_outro{cv.suffix}{draft}.mp4"
            render_outro(outro, bg, card, cv, (t.outro_frames + OUTRO_CROSS) / FPS, font.file, opt.outro, opt.quality, log)

        progress(p0, f"[{cv.layout}] 영상 만드는 중… (컷 {len(t.shots)}개, {t.duration:.1f}초)")
        silent = work / f"{stem}{cv.suffix}_silent.mp4"
        render_video(t, media, views, cv, silent, work, ass, fdir.name, look, mark_png, opt.quality,
                     progress=lambda f, p0=p0: progress(p0 + span * 0.95 * f), outro=card, outro_cross=OUTRO_CROSS)
        out = work / f"{stem}{cv.suffix}.mp4"
        ff.run(["-i", str(silent), "-i", str(aac), "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                "-t", f"{t.duration:.4f}", "-movflags", "+faststart", str(out)])
        silent.unlink(missing_ok=True)
        if card is not None:                               # 본편에 붙였으니 재료는 치운다
            card.unlink(missing_ok=True)
            bg.unlink(missing_ok=True)
        res.cover_time = opt.cover_at if 0 <= opt.cover_at < t.duration - 0.05 else min(1.0, t.duration / 2)
        cover = work / (f"cover{cv.suffix}.jpg" if stem == "reel" else f"{stem}{cv.suffix}.jpg")
        ff.run(["-ss", f"{res.cover_time:.3f}", "-i", str(out), "-frames:v", "1", "-q:v", "2", str(cover)])
        res.outputs[cv.layout] = {"video": out, "cover": cover, "width": _even(cv.w), "height": _even(cv.h)}
        res.timelines[cv.layout], res.views[cv.layout] = t, views

    for junk in (wav, aac):                               # 긴 영상이면 수백 MB 라 다 쓰면 지운다
        junk.unlink(missing_ok=True)

    first = res.timelines[canvases[0].layout]
    res.srt, res.vtt = work / f"{stem}.srt", work / f"{stem}.vtt"
    write_srt(res.srt, spoken_captions(first))
    write_vtt(res.vtt, spoken_captions(first))
    first.save(work / f"{stem}_timeline.json")
    return res


def spoken_captions(tl: Timeline):
    """자막 파일용: 화면에서는 뺀 문장 부호(마침표·쉼표)를 원래대로 넣는다."""
    out = []
    said = [w for w, _, _ in tl.words]
    if len(said) != sum(len(c.words) for c in tl.captions):      # 낱말 수가 다르면 짝을 지을 수 없어 화면 글자를 그대로 쓴다
        return copy.deepcopy(tl.captions)
    k = 0
    for c in tl.captions:                                  # 차례로 짝짓는다 (같은 순간에 시작하는 두 낱말이 섞이지 않게)
        c2 = copy.deepcopy(c)
        c2.lines = [[(said[k + sum(map(len, c.lines[:i])) + j], s, e) for j, (_, s, e) in enumerate(ln)] for i, ln in enumerate(c.lines)]
        k += len(c.words)
        out.append(c2)
    return out
