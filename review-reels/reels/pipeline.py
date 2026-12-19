"""전체 흐름: 미디어 분석 → 대본 → AI 음성 → 타임라인 → 컷 렌더 → 합성."""

from __future__ import annotations

import json
import math
import shutil
from datetime import datetime
from pathlib import Path

from . import ff
from .align import align_speech, energy_words
from .config import FPS, IMAGE_EXTS, Canvas, Options, ReviewInfo, ensure_dir
from .fonts import find_font
from .media import Media, choose_segment, prepare_media, track_points
from .motion import OutroInfo, render_outro
from .render import XFADE_FRAMES, AudioClip, color_filter, compose, effective_mode, render_shot
from .script import Script, generate_script, parse_manual
from .subtitles import LAYOUTS, SceneSubs, Token, clean_text, make_cues, token_times, write_ass, write_srt, write_vtt
from .tts import Speech, synthesize_all


SLOWEST = 0.6  # 짧은 영상 컷을 늘일 때 가장 느린 배속


def _timeline(durs: list[float], xf: int, pause: float = 0.30, end: float = 0.7):
    """장면별 프레임 수·시작 시각·음성 시작 시각·전체 길이. pause = 대사 뒤 쉼, end = 마지막 장면 여운."""
    n, xf_s = len(durs), xf / FPS
    frames, starts, voice_at, t_frames = [], [], [], 0
    for i, d in enumerate(durs):
        lead = 0.15 if i == 0 else xf_s * 0.7 + 0.05
        tail = pause + (xf_s if i < n - 1 else end)
        f = int(math.ceil(max(1.4, lead + d + tail) * FPS))
        start = (t_frames - xf * i) / FPS
        frames.append(f)
        starts.append(start)
        voice_at.append(start + lead)
        t_frames += f
    return frames, starts, voice_at, (sum(frames) - xf * (n - 1)) / FPS


class Project:
    def __init__(self, work_dir: Path, media_paths: list[Path], info: ReviewInfo, options: Options,
                 log=print, progress=None):
        # ffmpeg 를 work_dir 에서 실행하므로 상대 경로(-o output 등)를 절대 경로로 바꿔 둔다
        self.work_dir = ensure_dir(Path(work_dir).resolve())
        self.media_paths = [Path(p).resolve() for p in media_paths]
        self.info = info
        self.opt = options
        self.log = log
        self._progress = progress or (lambda f, msg="": None)
        self.media: list[Media] = []

    def progress(self, frac: float, msg: str = "") -> None:
        self._progress(max(0.0, min(1.0, frac)), msg)
        if msg:
            self.log(msg)

    # ------------------------------------------------------------ 1. 분석
    def analyze(self) -> list[Media]:
        ff.check_ffmpeg()
        self.progress(0.02, "사진·영상 분석 중…")
        self.media = prepare_media(self.media_paths, self.work_dir, self.log)
        return self.media

    # ------------------------------------------------------------ 2. 대본
    def make_script(self, manual_text: str | None = None) -> Script:
        if not self.media:
            self.analyze()
        self.progress(0.12, "대본 만드는 중…")
        if manual_text and manual_text.strip():
            sc = parse_manual(manual_text, self.info, len(self.media))
        else:
            sc = generate_script(self.info, self.media, self.opt.script_mode, self.opt.model, self.log)
        self.save_script(sc)
        return sc

    def save_script(self, sc: Script) -> None:
        """script.json + narration.json(장면별 대사 - 외부 TTS 로 음성 파일 만들 때 사용)."""
        (self.work_dir / "script.json").write_text(json.dumps(sc.to_dict(), ensure_ascii=False, indent=2),
                                                   encoding="utf-8")
        lines = [{"scene": i + 1, "file": f"{i + 1:02d}.mp3", "text": clean_text(s.speak or s.narration)}
                 for i, s in enumerate(x for x in sc.scenes if clean_text(x.narration))]
        (self.work_dir / "narration.json").write_text(json.dumps(lines, ensure_ascii=False, indent=2),
                                                      encoding="utf-8")

    # ------------------------------------------------------------ 3. 렌더
    def _fit(self, speeches: list[Speech], xf: int, target: float):
        """목표 길이에 맞추기: 먼저 문장 사이 쉼을 줄이고, 그래도 길면 목소리를 빠르게(최대 1.35배)."""
        durs = [sp.duration for sp in speeches]
        end = 0.45
        tight = _timeline(durs, xf, 0.10, end)[3]
        tempo, pause = 1.0, 0.10
        if tight <= target:  # 쉼만 줄여도 충분하면 목소리는 그대로, 쉼은 남는 만큼만 줄인다
            lo, hi = 0.10, 0.30
            for _ in range(20):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if _timeline(durs, xf, mid, end)[3] <= target else (lo, mid)
            pause = lo
        else:
            lo, hi = 1.0, 1.35
            if _timeline([d / hi for d in durs], xf, pause, end)[3] > target:
                tempo = hi
            else:
                for _ in range(24):
                    mid = (lo + hi) / 2
                    lo, hi = (lo, mid) if _timeline([d / mid for d in durs], xf, pause, end)[3] <= target else (mid, hi)
                tempo = hi
        if tempo == 1.0:
            return speeches, pause, end, tempo
        out = []
        for sp in speeches:
            if not sp.path:
                out.append(Speech(sp.text, None, sp.duration / tempo, [], sp.engine))
                continue
            p = sp.path.with_name(f"{sp.path.stem}_x{tempo:.3f}.wav")
            ff.run(["-i", str(sp.path), "-filter:a", f"atempo={tempo:.4f}", "-ac", "2", str(p)])
            words = [(a / tempo, b / tempo, w) for a, b, w in sp.words]
            out.append(Speech(sp.text, p, ff.duration_of(p), words, sp.engine))
        return out, pause, end, tempo

    def _align(self, scenes, speeches: list[Speech]) -> list[Speech]:
        """단어 타이밍이 없는 음성(외부 파일·gTTS)과 읽는 문장이 다른 장면(speak)의 자막 타이밍을 맞춘다."""
        opt, out, used = self.opt, [], {}
        for sc, sp in zip(scenes, speeches):
            words, how = sp.words, "tts" if sp.words else "none"
            if sc.speak:  # 자막(narration)과 음성(speak)이 다르면 TTS 단어 타이밍을 쓸 수 없다
                words, how = [], "none"
                if sp.path and opt.align != "off":
                    words, how = energy_words(sp.path, sc.narration), "energy"
            elif sp.path and not sp.words and opt.align != "off":
                words, how = align_speech(sp.path, sp.text, sp.duration, opt.align, log=self.log)
            used[how] = used.get(how, 0) + 1
            out.append(Speech(sp.text, sp.path, sp.duration, words, sp.engine))
        names = {"tts": "TTS 단어 타이밍", "whisper": "Whisper", "energy": "음성 구간", "none": "글자 수 비례",
                 "off": "글자 수 비례"}
        self.log("자막 타이밍: " + " · ".join(f"{names[k]} {v}개" for k, v in used.items()))
        return out

    def _plan_shots(self, scenes, frames, starts, speed):
        """컷마다 쓸 원본 구간을 한 번만 정한다 (9:16·16:9 가 같은 장면을 쓰도록)."""
        opt = self.opt
        used: dict[int, list[tuple[float, float]]] = {}
        plan, originals = [], []
        for i, sc in enumerate(scenes):
            k = len(sc.media)
            base = frames[i] // k
            sizes = [base] * (k - 1) + [frames[i] - base * (k - 1)]
            cursor, row = 0, []
            for j, (mi, fr) in enumerate(zip(sc.media, sizes)):
                m = self.media[mi]
                at, length = starts[i] + cursor / FPS, fr / FPS
                shot = {"mi": mi, "frames": fr, "j": j}
                if m.kind == "video":
                    s0, src_len = choose_segment(m, length * speed, used.setdefault(mi, []))
                    used[mi].append((s0, s0 + src_len))
                    # 원본이 컷 길이보다 짧으면 마지막 프레임에서 멈추는 대신 천천히 재생 (최대 0.6배속)
                    shot_speed = speed
                    if src_len < length * speed - 0.05:
                        shot_speed = max(SLOWEST, src_len / length)
                    shot.update(start=s0, src_len=src_len, speed=shot_speed)
                    if opt.original_audio > 0 and m.has_audio and shot_speed == 1.0:
                        originals.append(AudioClip(m.path, at, opt.original_audio, s0, min(src_len, length)))
                row.append(shot)
                cursor += fr
            plan.append(row)
        return plan, originals

    def _render_shots(self, plan, cv: Canvas, prog0: float, prog1: float) -> list[list[Path]]:
        opt = self.opt
        shot_dir = ensure_dir(self.work_dir / f"shots{cv.suffix}{'_draft' if opt.quality == 'draft' else ''}")
        total = sum(len(r) for r in plan)
        done, variant, scene_shots = 0, 0, []
        for i, row in enumerate(plan):
            paths = []
            for shot in row:
                m = self.media[shot["mi"]]
                mode = effective_mode(m, opt.frame_mode, cv)
                out = shot_dir / f"sc{i:02d}_{shot['j']}.mp4"
                if m.kind == "video":
                    wider = m.aspect > cv.aspect
                    track = track_points(m, shot["start"], shot["src_len"]) if mode == "fill" and wider else None
                    render_shot(m, out, shot["frames"], mode, start=shot["start"], src_len=shot["src_len"],
                                track=track, speed=shot["speed"], cv=cv, quality=opt.quality)
                else:
                    render_shot(m, out, shot["frames"], mode, variant=variant, cv=cv, quality=opt.quality)
                    variant += 1
                paths.append(out)
                done += 1
                self.progress(prog0 + (prog1 - prog0) * done / total,
                              f"[{cv.layout}] 장면 {i + 1}/{len(plan)} 편집 중… ({m.src.name})")
            scene_shots.append(paths)
        return scene_shots

    def render(self, script: Script, out_name: str = "reel.mp4") -> dict:
        if not self.media:
            self.analyze()
        opt = self.opt
        script.fill_missing_media(len(self.media))
        scenes = [s for s in script.scenes if clean_text(s.narration)]
        if not scenes:
            raise ValueError("대본에 장면이 없습니다.")
        n = len(scenes)
        canvases = opt.canvases()
        outro = opt.outro != "off"

        # AI 음성 (외부 음성 파일은 잡음 제거 → 긴 쉼 줄이기 → 음량 맞추기)
        self.progress(0.12, f"AI 음성 만드는 중… ({n}개 장면)")
        speeches = synthesize_all([clean_text(s.speak or s.narration) for s in scenes], self.work_dir / "voice",
                                  opt.voice, opt.rate, opt.tts, self.log, voice_dir=opt.voice_dir,
                                  voice_clean=opt.voice_clean)
        speeches = self._align(scenes, speeches)

        # 타임라인 (프레임 단위로 계산해서 오차 없음)
        xf = XFADE_FRAMES if (opt.transition != "none" and n > 1) else 0
        end_hold = 0.45 if outro else 0.7
        frames, starts, voice_at, total = _timeline([sp.duration for sp in speeches], xf, end=end_hold)
        speed = 1.0  # 영상 배속
        if opt.fit_seconds and total > opt.fit_seconds + 0.05:
            natural = total
            speeches, pause, end, tempo = self._fit(speeches, xf, opt.fit_seconds)
            frames, starts, voice_at, total = _timeline([sp.duration for sp in speeches], xf, pause, end)
            speed = min(1.6, natural / total)
            self.log(f"{opt.fit_seconds:g}초에 맞춤: {natural:.1f}초 → {total:.1f}초 "
                     f"(목소리 {tempo:.2f}배 · 문장 사이 쉼 {pause + 0.28:.2f}초 · 영상 {speed:.2f}배속)")
            if total > opt.fit_seconds + 0.1:
                self.log(f"⚠ 목소리를 최대한 빠르게 해도 {total:.1f}초입니다. 대사를 줄여야 {opt.fit_seconds:g}초가 됩니다.")
            if opt.original_audio > 0 and speed != 1.0:
                self.log("⚠ 배속을 바꾸면 원본 영상 소리는 넣지 않습니다.")
        if opt.jcut > 0:  # J컷: 다음 장면 목소리를 화면 전환보다 먼저 (앞 대사와는 겹치지 않게)
            for i in range(1, n):
                earliest = voice_at[i - 1] + speeches[i - 1].duration + 0.08
                voice_at[i] = max(earliest, voice_at[i] - opt.jcut)
        outro_frames = int(round(opt.outro_seconds * FPS)) if outro else 0
        xf_outro = XFADE_FRAMES if outro else 0
        if outro:
            total = (sum(frames) + outro_frames - xf * (n - 1) - xf_outro) / FPS
        self.log(f"예상 영상 길이: {total:.1f}초" + (f" (엔딩 카드 {opt.outro_seconds:g}초 포함)" if outro else ""))
        if total > 90:
            self.log("⚠ 90초가 넘습니다. 릴스는 짧을수록 끝까지 보는 비율이 높아요.")

        plan, originals = self._plan_shots(scenes, frames, starts, speed)

        # 자막 재료 (화면 크기와 무관)
        subs = []
        for i, (sc, sp) in enumerate(zip(scenes, speeches)):
            toks = token_times(sc.narration if sc.speak else sp.text, sp.words, sp.duration)
            subs.append(SceneSubs(starts[i], starts[i] + frames[i] / FPS, voice_at[i], toks, sc.emphasis))
        wm_text, wm_png = opt.watermark, None
        if wm_text and Path(wm_text).suffix.lower() in IMAGE_EXTS and Path(wm_text).exists():
            wm_text, wm_png = "", Path(wm_text)
        needs_ass = (opt.subtitle_style != "off" or opt.show_title or any(s.emphasis for s in scenes)
                     or bool(clean_text(wm_text)))
        font = find_font(self.log)
        fonts_rel = None
        if needs_ass:
            fdir = ensure_dir(self.work_dir / "_fonts")
            target = fdir / font.file.name
            if not target.exists():
                shutil.copy2(font.file, target)
            fonts_rel = fdir.name
        lut_name = None
        if opt.lut and Path(opt.lut).exists():
            lut_name = "look" + Path(opt.lut).suffix.lower()
            shutil.copy2(opt.lut, self.work_dir / lut_name)
        elif opt.lut:
            self.log(f"⚠ LUT 파일이 없어 건너뜀: {opt.lut}")
        color = color_filter(opt.look, lut_name)
        voices = [AudioClip(sp.path, voice_at[i]) for i, sp in enumerate(speeches) if sp.path]
        bgm = None
        if opt.bgm and Path(opt.bgm).exists():
            bgm = AudioClip(Path(opt.bgm).resolve(), 0.0, opt.bgm_volume)
        # 엔딩 카드가 시작되는 순간 (마지막 장면과 겹치는 페이드 시작) → 상단 제목은 여기서 사라짐
        outro_at = (sum(frames) - xf * (n - 1) - xf_outro) / FPS if outro else None

        outputs: dict[str, dict] = {}
        all_cues = []
        span = 0.70 / len(canvases)
        for ci, cv in enumerate(canvases):
            p0 = 0.18 + span * ci
            scene_shots = self._render_shots(plan, cv, p0, p0 + span * 0.75)
            scene_frames = list(frames)
            if outro:
                bg = self.work_dir / f"outro_bg{cv.suffix}.jpg"
                ff.run(["-sseof", "-0.1", "-i", str(scene_shots[-1][-1]), "-frames:v", "1", "-q:v", "2", str(bg)])
                card = self.work_dir / f"outro{cv.suffix}{'_draft' if opt.quality == 'draft' else ''}.mp4"
                oi = OutroInfo(self.info.name or clean_text(script.title.replace(" / ", " ")), self.info.rating,
                               self.info.price, self.info.verdict, opt.outro_cta)
                render_outro(oi, bg, card, cv, opt.outro_seconds, font.file, opt.outro, opt.quality, self.log)
                scene_shots.append([card])
                scene_frames.append(outro_frames)

            ass_name = None
            if needs_ass:
                ass_path = self.work_dir / f"reel{cv.suffix}.ass"
                cues = write_ass(ass_path, font.family, script.title, subs, total, opt.subtitle_style,
                                 opt.show_title, cv.layout, wm_text,
                                 title_end=(outro_at + xf_outro / FPS) if outro else None)
                ass_name = ass_path.name
            else:
                L = LAYOUTS[cv.layout]
                cues = []
                for s_ in subs:
                    cues += make_cues([Token(t.text, t.start + s_.voice_at, t.end + s_.voice_at) for t in s_.tokens],
                                      L.max_chars, L.max_words)
            if ci == 0:
                all_cues = cues

            self.progress(p0 + span * 0.8, f"[{cv.layout}] 영상 합치는 중… (전환 효과 · 자막 · 음성 · 배경음악)")
            out = self.work_dir / (Path(out_name).stem + cv.suffix + Path(out_name).suffix)
            compose(self.work_dir, scene_shots, scene_frames, opt.transition, voices, originals, bgm,
                    ass_name, fonts_rel, out, cv=cv, quality=opt.quality, color=color, watermark_png=wm_png,
                    last_transition="fade" if outro else None, color_skip_last=outro)
            cover = self.work_dir / f"cover{cv.suffix}.jpg"
            cover_t = opt.cover_at if 0 <= opt.cover_at < total - 0.05 else min(1.0, total / 2)
            ff.run(["-ss", f"{cover_t:.3f}", "-i", str(out), "-frames:v", "1", "-q:v", "2", str(cover)])
            outputs[cv.layout] = {"video": out, "cover": cover, "width": cv.w, "height": cv.h}

        # 부가 파일 (자막 시각은 화면 크기와 무관하므로 첫 화면 기준 한 벌)
        srt = self.work_dir / "reel.srt"
        vtt = self.work_dir / "reel.vtt"
        write_srt(srt, all_cues)
        write_vtt(vtt, all_cues)
        caption = self.work_dir / "caption.txt"
        caption.write_text(script.caption_text() + "\n", encoding="utf-8")
        yt_caption = None
        if "16:9" in outputs:
            yt_caption = self.work_dir / "caption_youtube.txt"
            yt_caption.write_text(script.youtube_caption() + "\n", encoding="utf-8")
        self.save_script(script)
        engines = sorted({sp.engine for sp in speeches})
        primary = outputs.get("9:16") or next(iter(outputs.values()))
        cover_t = opt.cover_at if 0 <= opt.cover_at < total - 0.05 else min(1.0, total / 2)
        # 업로드·예약용 정보 (reels/publish.py → Metricool 등)
        manifest = {
            "product": self.info.name, "category": self.info.category, "title": script.title,
            "caption": script.caption_text(), "post_caption": script.post_caption, "hashtags": script.hashtags,
            "video": str(primary["video"].resolve()), "cover": str(primary["cover"].resolve()),
            "srt": str(srt.resolve()), "vtt": str(vtt.resolve()),
            "duration": round(total, 2), "cover_ms": int(cover_t * 1000),
            "width": primary["width"], "height": primary["height"], "quality": opt.quality,
            "outputs": {k: {"video": str(v["video"].resolve()), "cover": str(v["cover"].resolve()),
                            "width": v["width"], "height": v["height"]} for k, v in outputs.items()},
            "youtube_caption": script.youtube_caption() if yt_caption else None,
            "tts_engines": engines, "ai_voice": any(e in ("edge", "gtts") for e in engines),
            "sponsored": self.info.sponsored, "script_source": script.source,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        (self.work_dir / "publish.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
        if opt.quality == "draft":
            self.log("※ 초안(절반 크기 빠른 렌더)입니다. 확인 후 --quality final 로 다시 만들어 올리세요.")
        names = ", ".join(v["video"].name for v in outputs.values())
        self.progress(1.0, f"완료! {names} ({total:.1f}초, 음성: {', '.join(engines)})")
        return {
            "video": primary["video"], "srt": srt, "vtt": vtt, "cover": primary["cover"], "caption": caption,
            "caption_youtube": yt_caption, "outputs": outputs,
            "script": self.work_dir / "script.json", "publish": self.work_dir / "publish.json",
            "duration": total, "tts_engines": engines,
        }
