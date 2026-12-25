"""긴 영상 → 쇼츠·릴스 여러 개 (하이라이트 자동 추출).

1. 듣고 보기: 받아쓰기·쉼·군말(speech) · 장면 전환·화질·얼굴(vision) · 이미 박힌 자막이 있는지
2. 후보: 말하는 영상은 문장 단위로, 노래·풍경은 소절과 장면 단위로 min~max 초 구간마다 점수를 매긴다
   (첫 문장이 눈길을 끄는지 · 이야기가 온전히 끝나는지 · 핵심 낱말이 많은지 · 목소리에 힘이 있는지 · 화면이 좋은지)
3. 고르기: 겹치지 않게 점수 순서로 N개 (또는 Claude 가 candidates.json 을 보고 구간과 제목을 정한다)
4. 만들기: 토크 편집 두뇌(plan_talk)로 쉼·군말을 덜고, 공통 마무리(finish)와 검수(qc)를 거친다
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import ff, plan_talk, qc
from .audio import SR, encode
from .config import Canvas, Options, ReviewInfo, ensure_dir
from .finish import finish
from .media import Media, prepare_media
from .pipeline import manifest_of
from .plan_montage import Sounding, even_volume, listen_all, sound_windows
from .speech import HOP, Listening, Sentence, is_talking, listen
from .story import closing, hashtags, headline, nouns_of, opening, word_weights
from .timeline import FPS, Clip, Timeline


@dataclass
class ShortOptions:
    count: int = 5
    min_len: float = 15.0
    max_len: float = 45.0
    cut_silence: float = 0.0       # >0 이면 쉼을 이 길이(초)보다 길게 두지 않는다
    copy_cuts: bool = False        # 원본 화질 무손실 컷(-c copy)도 저장
    subtitle_style: str = "highlight"
    frame: str = "auto"            # auto(잘리면 안 되는 게 있으면 전체) | fill(꽉 채우기) | fit(흐린 배경 위 전체)
    look: str = "none"
    lut: str | None = None
    watermark: str = ""
    denoise: str = "auto"          # auto | on | off  (원본 소리 잡음 제거)
    quality: str = "final"
    canvases: list[Canvas] = field(default_factory=list)
    pace: str = "natural"          # calm | natural | fast | none(쉼을 덜지 않고 원본 그대로)
    fillers: bool = True           # 군말·다시 말한 부분 빼기
    titles: bool = True            # 제목을 안 주면 말한 내용에서 골라 넣기
    bgm: str | None = None
    bgm_volume: float = 0.18
    names: list[str] = field(default_factory=list)   # 자막에서 갈라지면 안 되는 이름·상품명

    @property
    def raw(self) -> bool:
        return self.pace == "none" and self.cut_silence <= 0

    @property
    def tempo(self) -> float:
        return plan_talk.PACE.get(self.pace, 1.0)


@dataclass
class Analysis:
    duration: float
    media: Media
    heard: Listening
    ear: Sounding
    kind: str                      # talk(말) | live(노래·공연) | scene(말 없는 장면)

    @property
    def cuts(self) -> list[float]:
        return self.media.cuts

    @property
    def has_audio(self) -> bool:
        return self.media.has_audio

    @property
    def transcript_source(self) -> str:
        return self.heard.source

    @property
    def segments(self) -> list[dict]:
        return [{"start": s.start, "end": s.end, "text": s.text, "words": [(w.start, w.end, w.text) for w in s.kept]}
                for s in self.heard.sentences if s.kept]


# ---------------------------------------------------------------- 분석

def silent(m: Media) -> Listening:
    """소리가 없는 영상을 들은 결과."""
    return Listening(0, m.path, m.duration, np.zeros(1, bool), np.full(1, -90.0), source="none")


def analyze(path: Path, work: Path, log=print, *, turn: int = 0, denoise: str = "auto", fillers: bool = True, prompt: str = "",
            names: list[str] | None = None) -> Analysis:
    ff.check_ffmpeg()
    work = ensure_dir(Path(work))
    log(f"영상 보는 중… ({ff.duration_of(path):.0f}초)")
    m = prepare_media([Path(path)], work, log, {0: turn})[0]
    if m.has_audio:
        log("말 듣는 중… (긴 영상은 몇 분 걸릴 수 있어요)")
        heard = listen(m, work / "voice", prompt=prompt, names=names, denoise=denoise, fillers=fillers, retakes=fillers, log=log)
    else:
        heard = silent(m)
    ear = listen_all([m])[0]
    kind = "talk" if is_talking(heard) else "live" if ear.live else "scene"
    names = {"talk": "말하는 영상", "live": "노래·공연 영상", "scene": "말 없는 영상"}
    log(f"{names[kind]} · 문장 {sum(1 for s in heard.sentences if s.kept)}개 ({heard.source}) · 장면 전환 {len(m.scan.cuts)}곳"
        + (" · 자막이 이미 박혀 있음" if m.burned and m.burned.changing else ""))
    return Analysis(m.duration, m, heard, ear, kind)


# ---------------------------------------------------------------- 후보·점수

def _talk_candidates(an: Analysis, opt: ShortOptions, limit: int) -> list[dict]:
    li, sc = an.heard, an.media.scan
    ss = [s for s in li.sentences if s.kept]
    n = len(ss)
    if not n:
        return []
    raw = opt.raw
    gap_max = opt.cut_silence if opt.cut_silence > 0 else 0.36 * opt.tempo
    inner = [sum(w.end - w.start for w in s.kept) + sum(min(max(0.0, b.start - a.end), 0.24) for a, b in zip(s.kept, s.kept[1:])) for s in ss]
    gaps = [max(0.0, b.start - a.end) for a, b in zip(ss, ss[1:])]
    near_cut = lambda t: any(abs(t - c) < 0.6 for c in an.cuts)  # noqa: E731
    first = [opening(s.text, gaps[i - 1] if i else 2.0, near_cut(s.start)) for i, s in enumerate(ss)]
    last = [closing(s.text, gaps[i] if i < n - 1 else 2.0, near_cut(s.end)) for i, s in enumerate(ss)]
    ns = nouns_of([s.text for s in ss])
    weight = word_weights(ns)
    info = [sum(weight[w] for w in x) for x in ns]
    level = [float(np.percentile(li.db[int(s.start / HOP): max(int(s.start / HOP) + 1, int(s.end / HOP))], 80)) for s in ss]
    mid, spread = float(np.median(level)), max(2.0, float(np.percentile(level, 90) - np.percentile(level, 10)))
    look = [float(sc.quality[sc.idx(s.start, s.end)].mean()) + 0.25 * sc.face_ratio(s.start, s.end) for s in ss] if sc is not None else [0.6] * n
    ideal, room = (opt.min_len + opt.max_len) / 2, max(1.0, (opt.max_len - opt.min_len) / 2)
    got = []
    for i in range(n):
        size = info_sum = lev = vis = 0.0
        for j in range(i, n):
            size += inner[j] if not raw else ss[j].end - ss[j].start
            if j > i:
                size += gaps[j - 1] if raw else min(gaps[j - 1], gap_max)
            total = size + 0.6
            if total > opt.max_len:
                break
            info_sum += info[j]
            lev += (level[j] - mid) / spread
            vis += look[j]
            whole = i == 0 and j == n - 1
            if total < opt.min_len and not whole:
                continue
            k = j - i + 1
            span = ss[j].end - ss[i].start
            v = 0.85 * first[i] + 0.65 * last[j]
            v += 0.55 * min(1.0, info_sum / max(1.0, size) / 0.45)              # 초당 핵심 낱말
            v += 0.35 * float(np.clip(0.5 + lev / k * 0.5, 0, 1)) + 0.45 * vis / k
            v += 0.25 * size / max(size, span) - 0.18 * ((total - ideal) / room) ** 2
            got.append((v, i, j, total))
    got.sort(reverse=True)
    out, taken = [], []
    for v, i, j, total in got:
        if all(j < a or i > b for a, b in taken):
            taken.append((i, j))
            texts = [s.text for s in ss[i: j + 1] if s.text]
            out.append({"start": max(0.0, ss[i].start - 0.12), "end": min(an.duration, ss[j].end + 0.35), "score": v,
                        "edited": round(total, 1), "title": headline(texts, weights=weight) if opt.titles else "",
                        "first_line": texts[0] if texts else "", "text": " ".join(texts)})
            if len(out) >= limit:
                break
    return out


def candidates(an: Analysis, opt: ShortOptions, limit: int = 40) -> list[dict]:
    """쇼츠 후보 구간들 (좋은 순서). start·end 는 원본 시각, edited 는 쉼을 덜어낸 뒤의 길이."""
    if an.kind == "talk":
        out = _talk_candidates(an, opt, limit)
    else:
        want = float(np.clip(an.duration * 0.6, opt.min_len, (opt.min_len + opt.max_len) / 2))
        out = [{"start": a, "end": z, "score": v, "edited": round(z - a, 1), "title": "", "first_line": "", "text": ""}
               for v, a, z, _ in sound_windows(an.media, want, opt.min_len, opt.max_len, limit, music=an.kind == "live")]
    for k, c in enumerate(out, 1):
        c.update(id=k, duration=round(c["end"] - c["start"], 2), start=round(c["start"], 2), end=round(c["end"], 2),
                 score=round(c["score"], 3))
    return out


# ---------------------------------------------------------------- 만들기

def _within(an: Analysis, a: float, b: float) -> list[Sentence]:
    """a~b 초 안에 있는 문장들. 거의 다 들어온 문장은 온전히, 끝자락만 걸친 문장은 뺀다."""
    out = []
    for s in an.heard.sentences:
        inside = [w for w in s.words if a - 0.02 <= (w.start + w.end) / 2 <= b + 0.02]
        if not inside:
            continue
        size = lambda ws: sum(w.end - w.start for w in ws)  # noqa: E731
        part = size(inside) / max(0.01, size(s.words))
        if part > 0.8:
            out.append(s)
        elif len(inside) >= 3 and size(inside) >= 1.0:      # 긴 문장을 일부러 가운데서 자른 경우
            out.append(Sentence(s.media, inside, s.keep, s.why))
    return out


def plan_short(an: Analysis, a: float, b: float, title: str, opt: ShortOptions, wav: Path, cv: Canvas, log=print) -> Timeline:
    """고른 구간 하나의 타임라인."""
    a, b = max(0.0, a), min(an.duration, b)
    if b - a < 1.0:
        raise ValueError(f"구간이 너무 짧습니다: {a:.1f}~{b:.1f}초")
    m, inside = an.media, _within(an, a, b)
    talk = an.kind == "talk" and any(s.kept for s in inside)
    if talk and not opt.raw:
        tl, voice, _ = plan_talk.build(
            inside, {0: an.heard}, [m], title=title, pace=opt.pace, cut_silence=opt.cut_silence or None, frame=opt.frame, cv=cv, log=log)
        encode(voice, wav, SR)
        tl.voice = [Clip(str(wav), 0.0, fade_in=0.0, fade_out=0.05)]
    else:                                                    # 원본 그대로 이어 간다 (노래·풍경·--pace none)
        frames = int(round((b - a) * FPS))
        piece = plan_talk.Piece(0, a, a + frames / FPS, 0, [w for s in inside for w in s.kept], 0, frames, True)
        shots, _ = plan_talk.lay_shots([piece], [m], cv, opt.frame)
        tl = Timeline("talk" if talk else "montage", frames, shots, title=title)
        if talk:
            k, tl.breaks = 0, []
            for s in inside:
                if s.kept:
                    tl.breaks.append(k)
                    k += len(s.kept)
            tl.words = [(w.text, max(0.0, w.start - a), min(frames / FPS, w.end - a)) for w in piece.words if w.text]
            tl.voice = [Clip(str(an.heard.track), 0.0, a, frames / FPS, fade_in=0.08, fade_out=0.25)]
        elif m.has_audio:
            tl.sound = [Clip(str(m.path), 0.0, a, frames / FPS, even_volume(m, a, a + frames / FPS), 0.12, 0.6)]
        tl.fade_out = 0.0 if talk else 0.5
        tl.notes.append(f"원본 {a:.1f}~{b:.1f}초를 그대로 이어 씀")
    if opt.bgm and Path(opt.bgm).exists():
        tl.music = Clip(str(Path(opt.bgm).resolve()), 0.0, volume=opt.bgm_volume)
    return tl


def render_short(src: Path, an: Analysis, pick: dict, idx: int, out_dir: Path, opt: ShortOptions, log=print) -> dict:
    a, b = float(pick["start"]), float(pick["end"])
    out_dir = ensure_dir(Path(out_dir).resolve())
    work = ensure_dir(out_dir / "_work")
    title = str(pick.get("title") or "").strip()
    if not title and opt.titles and an.kind == "talk":
        title = headline([s.text for s in _within(an, a, b) if s.kept])
    names = {c.layout for c in opt.canvases} or {"9:16"}
    burned = an.media.burned
    style = "off" if burned is not None and burned.changing else opt.subtitle_style
    o = Options.from_dict({"aspect": "both" if len(names) > 1 else next(iter(names)), "quality": opt.quality, "look": opt.look,
                           "lut": opt.lut, "watermark": opt.watermark, "subtitle_style": style, "bgm_volume": opt.bgm_volume})
    stem = f"short_{idx:02d}"
    tl = plan_short(an, a, b, title, opt, work / f"{stem}_voice.wav", o.canvases()[0], log)
    tl.names = opt.names
    log(f"[{idx}] {a:.1f}~{b:.1f}초 → {tl.duration:.1f}초 · 컷 {len(tl.shots)}개" + (f" · 제목 “{title}”" if title else ""))
    if style == "off" and opt.subtitle_style != "off":
        tl.notes.append("화면에 자막이 이미 있어 자막을 겹쳐 넣지 않음")
    res = finish(tl, [an.media], work, o, stem=stem, log=log)
    report = qc.inspect(res, [an.media], work, title, stem, log)

    def out(p) -> Path | None:
        return Path(p).replace(out_dir / Path(p).name) if p else None

    for v in res.outputs.values():
        v["video"], v["cover"] = out(v["video"]), out(v["cover"])
    res.srt, res.vtt = out(res.srt), out(res.vtt)
    contact, about = out(report.get("contact")), out(report.get("report"))
    raw = None
    if opt.copy_cuts:  # 원본 화질 그대로(-c copy). 키프레임에 맞춰 잘리므로 시작이 조금 앞당겨질 수 있음
        raw = ensure_dir(out_dir / "raw") / f"{stem}_원본.mp4"
        ff.run(["-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                "-avoid_negative_ts", "make_zero", str(raw)])
    (work / f"{stem}_voice.wav").unlink(missing_ok=True)
    said = [s.text for s in _within(an, a, b) if s.kept]
    post = str(pick.get("post_caption") or title or (said[0] if said else ""))
    up = manifest_of(res, tl, o, report["summary"], title=title or post, post_caption=post, info=ReviewInfo(), engines=[], source="shorts",
                     hashtags=pick.get("hashtags") or [*hashtags(said), "#쇼츠", "#릴스"], mode="shorts")
    publish = out_dir / f"{stem}.json"                     # 한 편씩 따로 올릴 수 있게 (reels.publish --manifest)
    publish.write_text(json.dumps(up, ensure_ascii=False, indent=2), encoding="utf-8")
    joins = sum(1 for x, y in zip(tl.shots, tl.shots[1:]) if abs(x.src_in + x.src_len - y.src_in) > 0.05)
    return {"id": idx, "start": a, "end": b, "duration": round(tl.duration, 2), "title": title, "jump_cuts": joins, "outputs": up["outputs"],
            "video": up["video"], "cover": up["cover"], "srt": up["srt"], "vtt": up["vtt"], "raw_copy": str(raw.resolve()) if raw else None,
            "text": pick.get("text") or " ".join(said), "caption": up["caption"], "publish": str(publish),
            "qc": report["summary"], "contact": str(contact or ""), "report": str(about or "")}


def save_candidates(path: Path, src: Path, an: Analysis, cands: list[dict]) -> None:
    path.write_text(json.dumps({"source": str(src), "duration": round(an.duration, 2), "kind": an.kind,
                                "transcript": an.transcript_source, "candidates": cands}, ensure_ascii=False, indent=2), encoding="utf-8")
