"""리뷰 릴스 전체 흐름: 소재 분석 → 대본 → 한 호흡 내레이션 → 편집 계획(타임라인) → 마무리(렌더) → 검수."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import ff, narration, plan_review, qc
from .audio import encode
from .config import Options, ReviewInfo, ensure_dir
from .finish import Result, finish, names_of
from .media import Media, prepare_media
from .motion import OutroInfo
from .script import Script, generate_script, parse_manual, tidy_tags
from .subtitles import clean_text
from .timeline import Clip, Timeline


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
        self.engines: list[str] = []
        self.timeline: Timeline | None = None

    def progress(self, frac: float, msg: str = "") -> None:
        self._progress(max(0.0, min(1.0, frac)), msg)
        if msg:
            self.log(msg)

    # ------------------------------------------------------------ 1. 분석
    def analyze(self) -> list[Media]:
        ff.check_ffmpeg()
        self.progress(0.02, "사진·영상 분석 중… (흔들림·초점·얼굴·좋은 구간)")
        self.media = prepare_media(self.media_paths, self.work_dir, self.log, self.opt.turns(len(self.media_paths)))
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

    # ------------------------------------------------------------ 3. 편집 계획
    def _fit(self, nar: narration.Narrator, target: float, tail: float):
        """목표 길이에 맞추기: 문장 사이 쉼 → 목소리 빠르기(최대 1.35배) → 영상 배속 순서로 줄인다."""
        def length(take):
            return plan_review.LEAD_IN + take.lines[-1].end + tail

        take = nar.build()
        natural = length(take)
        if natural <= target + 0.05:
            return take, tail, 1.0
        tail, pace, tempo = 0.45, 1.0, 1.0
        tight = nar.build(0.35)
        if length(tight) <= target:                       # 쉼만 줄여도 되면 남는 만큼만 줄인다
            lo, hi = 0.35, 1.0
            for _ in range(5):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if length(nar.build(mid)) <= target else (lo, mid)
            pace, take = lo, nar.build(lo)
        else:
            room = max(1.0, target - plan_review.LEAD_IN - tail)
            pace, tempo = 0.35, min(1.35, tight.lines[-1].end / room)
            take = nar.build(pace, tempo)
        total = length(take)
        speed = min(1.6, natural / total)
        self.log(f"{target:g}초에 맞춤: {natural:.1f}초 → {total:.1f}초 "
                 f"(문장 사이 쉼 {pace * 100:.0f}% · 목소리 {tempo:.2f}배 · 영상 {speed:.2f}배속)")
        if total > target + 0.15:
            self.log(f"⚠ 목소리를 최대한 빠르게 해도 {total:.1f}초입니다. 대사를 줄여야 {target:g}초가 됩니다.")
        return take, tail, speed

    def plan(self, script: Script) -> Timeline:
        """음성을 만들고 컷·자막·강조·소리를 모두 정한다 (아직 렌더하지 않음)."""
        if not self.media:
            self.analyze()
        opt = self.opt
        script.fill_missing_media(len(self.media), [m.grade for m in self.media])
        scenes = [s for s in script.scenes if clean_text(s.narration)]
        if not scenes:
            raise ValueError("대본에 장면이 없습니다.")
        self.progress(0.14, f"내레이션 만드는 중… ({len(scenes)}개 문장)")
        nar = narration.record([clean_text(s.speak or s.narration) for s in scenes], [clean_text(s.narration) for s in scenes],
                               self.work_dir / "voice", opt.voice, opt.rate, opt.tts, opt.voice_dir, opt.voice_clean,
                               opt.align, self.log)
        self.engines = nar.engines
        tail, speed = (0.45 if opt.outro != "off" else plan_review.TAIL), 1.0
        if opt.fit_seconds:
            limit = opt.fit_seconds - (opt.outro_seconds - 0.4 if opt.outro != "off" else 0.0)
            take, tail, speed = self._fit(nar, max(3.0, limit), tail)
        else:
            take = nar.build()
        voice = self.work_dir / "voice" / "narration.wav"
        encode(take.audio, voice)

        self.progress(0.20, "컷 나누는 중… (말·소재에 맞춰 고르기)")
        tl, _ = plan_review.build(
            scenes, take, self.media, voice_path="" if nar.silent else str(voice), transition=opt.transition,
            frame=opt.frame_mode, original_audio=opt.original_audio, speed=speed, jcut=opt.jcut, tail=tail,
            title=script.title if opt.show_title else "", match=opt.match, cv=opt.canvases()[0], log=self.log)
        tl.names = names_of(self.info.name)
        if opt.stabilize == "off":
            for s in tl.shots:
                s.stabilize = False
        if opt.bgm and Path(opt.bgm).exists():
            tl.music = Clip(str(Path(opt.bgm).resolve()), 0.0, volume=opt.bgm_volume)
        bad = tl.problems()
        if bad:
            raise RuntimeError("편집 계획이 어긋났습니다: " + "; ".join(bad[:3]))
        self.timeline = tl
        return tl

    # ------------------------------------------------------------ 4. 렌더
    def render(self, script: Script, out_name: str = "reel.mp4") -> dict:
        opt = self.opt
        tl = self.plan(script)
        outro = None
        if opt.outro != "off":
            outro = OutroInfo(self.info.name or clean_text(script.title.replace(" / ", " ").replace("\n", " ")),
                              self.info.rating, self.info.price, self.info.verdict, opt.outro_cta)
        extra = f" (엔딩 카드 {opt.outro_seconds:g}초 포함)" if outro else ""
        total = tl.duration + (max(0.0, opt.outro_seconds - 0.4) if outro else 0.0)
        self.log(f"예상 영상 길이: {total:.1f}초{extra} · 컷 {len(tl.shots)}개")
        if total > 90:
            self.log("⚠ 90초가 넘습니다. 릴스는 짧을수록 끝까지 보는 비율이 높아요.")
        res = finish(tl, self.media, self.work_dir, opt, stem=Path(out_name).stem, outro=outro, log=self.log,
                     progress=lambda f, msg="": self.progress(0.22 + 0.70 * f, msg))
        self.progress(0.94, "완성본 검수 중… (끊김·멈춤·음량·자막)")
        report = qc.inspect(res, self.media, self.work_dir, script_title=script.title, log=self.log)
        return self._deliver(script, tl, res, report)

    def _deliver(self, script: Script, tl: Timeline, res: Result, report: dict) -> dict:
        self.save_script(script)
        out = deliver(self.work_dir, self.opt, tl, res, report, title=script.title, post_caption=script.post_caption,
                      hashtags=script.hashtags, info=self.info, engines=self.engines, source=script.source, mode="review",
                      log=self.log)
        self.progress(1.0, out["message"])
        return {**out, "script": self.work_dir / "script.json"}


def youtube_text(title: str, post_caption: str, hashtags: list[str]) -> str:
    return Script(title, [], hashtags, post_caption).youtube_caption()


def manifest_of(res: Result, tl: Timeline, opt: Options, summary: str, *, title: str, post_caption: str, hashtags: list[str], info: ReviewInfo,
                engines: list[str], source: str, mode: str) -> dict:
    """업로드·예약에 쓰는 정보 (publish.json → reels/publish.py → Metricool 등)."""
    primary = res.outputs.get("9:16") or next(iter(res.outputs.values()))
    return {
        "product": info.name, "category": info.category, "title": title, "mode": mode,
        "caption": f"{post_caption}\n\n{' '.join(hashtags)}".strip(), "post_caption": post_caption, "hashtags": hashtags,
        "video": str(primary["video"].resolve()), "cover": str(primary["cover"].resolve()),
        "srt": str(res.srt.resolve()), "vtt": str(res.vtt.resolve()),
        "duration": round(tl.duration, 2), "cover_ms": int(res.cover_time * 1000),
        "width": primary["width"], "height": primary["height"], "quality": opt.quality,
        "outputs": {k: {"video": str(v["video"].resolve()), "cover": str(v["cover"].resolve()),
                        "width": v["width"], "height": v["height"]} for k, v in res.outputs.items()},
        "youtube_caption": youtube_text(title, post_caption, hashtags) if "16:9" in res.outputs else None,
        "tts_engines": engines, "ai_voice": any(e in ("edge", "gtts") for e in engines), "ai_motion": tl.ai_motion,
        "sponsored": info.sponsored, "script_source": source, "qc": summary, "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def deliver(work: Path, opt: Options, tl: Timeline, res: Result, report: dict, *, title: str, post_caption: str, hashtags: list[str],
            info: ReviewInfo, engines: list[str], source: str, mode: str, log=print) -> dict:
    """게시글 문구와 업로드 정보(publish.json)를 쓰고, 모든 편집 방식이 똑같은 모양으로 결과를 돌려준다."""
    hashtags = tidy_tags(hashtags)
    d = manifest_of(res, tl, opt, report["summary"], title=title, post_caption=post_caption, hashtags=hashtags, info=info,
                    engines=engines, source=source, mode=mode)
    (work / "publish.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    caption, yt_caption = work / "caption.txt", None
    caption.write_text(d["caption"] + "\n", encoding="utf-8")
    if d["youtube_caption"] is not None:
        yt_caption = work / "caption_youtube.txt"
        yt_caption.write_text(d["youtube_caption"] + "\n", encoding="utf-8")
    if opt.quality == "draft":
        log("※ 초안(절반 크기 빠른 렌더)입니다. 확인 후 초안 설정을 빼고 다시 만들어 올리세요.")
    primary = res.outputs.get("9:16") or next(iter(res.outputs.values()))
    files = []                                             # 사용자가 받을 파일과 이름표
    for k, v in res.outputs.items():
        wide = " (16:9)" if k == "16:9" else ""
        files += [(v["video"], f"영상 (MP4){wide}"), (v["cover"], f"표지 이미지{wide}")]
    files += [(res.srt, "자막 (SRT)"), (caption, "게시글 문구")] + ([(yt_caption, "유튜브 설명")] if yt_caption else [])
    files = [(p, label) for p, label in files if Path(p).stat().st_size]   # 자막이 없는 영상의 빈 자막 파일은 뺀다
    names = ", ".join(v["video"].name for v in res.outputs.values())
    voice = f", 음성: {', '.join(engines) or '없음'}" if mode == "review" or engines else ""
    return {
        "video": primary["video"], "srt": res.srt, "vtt": res.vtt, "cover": primary["cover"], "caption": caption,
        "caption_youtube": yt_caption, "outputs": res.outputs, "publish": work / "publish.json",
        "duration": tl.duration, "tts_engines": engines, "mode": mode, "title": title, "files": files,
        "contact": report.get("contact"), "report": report.get("report"), "qc": report,
        "message": f"완료! {names} ({tl.duration:.1f}초{voice}) · {report['summary']}",
    }
