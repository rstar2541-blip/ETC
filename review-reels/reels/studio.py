"""소재만 넣으면 알아서 편집하는 전체 흐름.

방식 정하기 → 보기·듣기 → 편집 계획(edit.json) → 마무리(finish) → 검수(qc) → 전달(deliver)

방식은 이렇게 정한다.
- 상품 정보나 대본이 있으면            review  (대본 + AI 음성)
- 말하는 영상이 있으면                 talk    (쉼·군말을 덜어 내는 컷편집, 나머지 소재는 설명 화면으로)
- 말하는 영상 하나가 아주 길면         shorts  (좋은 대목 여러 개)
- 노래·풍경·일상·사진이면              montage (음악 박자, 노래 소절, 현장음 중 어울리는 것)
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import replace
from pathlib import Path

from . import edit, ff, narration, plan_montage, plan_talk, qc, shorts, speech, story
from .audio import encode
from .config import MODES, Options, ReviewInfo, ensure_dir
from .finish import finish
from .media import Media, prepare_media
from .motion import OutroInfo
from .pipeline import Project, deliver
from .preview import storyboard
from .script import Script
from .subtitles import clean_text
from .timeline import Clip, Timeline

LONG_TALK = 180.0                  # 이보다 긴 말 영상 하나는 쇼츠 여러 개로
_GENERIC = re.compile(r"^(new ?folder|새 ?폴더|dcim|camera|카메라|downloads?|다운로드|input|media|src|videos?|영상|동영상|사진|uploads?|temp|tmp|"
                      r"outputs?|결과|images?|photos?|clips?|footage|소재|원본|릴스|reels?|test|시험)(\s*(편집|작업|모음|파일|원본|소재))?[\s\d()]*$", re.I)


def title_from(name: str) -> str:
    """폴더 이름이 뜻이 있는 말이면 제목으로 쓴다 ('01_제주도-여행' → '제주도 여행'). 'IMG_0123', '100APPLE', 'test_a' 같은 이름은 쓰지 않는다."""
    n = re.sub(r"^[\d_\-\s.]+", "", name or "").replace("-", " ").replace("_", " ").strip()
    words = re.findall(r"[A-Za-z]{3,}", n)
    return n if n and not _GENERIC.match(n) and (re.search(r"[가-힣]{2}", n) or len(words) >= 2) else ""


class Studio:
    def __init__(self, work_dir: Path, media_paths: list[Path], options: Options | None = None, *, info: ReviewInfo | None = None,
                 manual: str = "", script: dict | None = None, edits: dict | None = None, name: str = "", reviewed: bool | None = None,
                 log=print, progress=None):
        """name = 폴더 이름처럼 제목으로 쓸 만한 말, reviewed = 리뷰 정보를 사용자가 직접 준 것인지 (None 이면 info 를 보고 판단)."""
        self.work = ensure_dir(Path(work_dir).resolve())
        self.paths = [Path(p).resolve() for p in media_paths]
        self.opt = options or Options()
        self.info = info or ReviewInfo()
        self.manual, self.script, self.edits, self.name = manual, script, edits, name
        i = self.info
        self.reviewed = reviewed if reviewed is not None else bool(i.name or i.price or i.rating is not None or i.pros or i.cons or i.verdict)
        self.log = log
        self._progress = progress or (lambda f, msg="": None)
        self.media: list[Media] = []
        self.heard: dict[int, speech.Listening] = {}
        self.mode = ""
        self.timeline: Timeline | None = None
        self.plan_file = self.work / "edit.json"
        self.draft: dict = {}                              # 지금 편집 계획 (edit.json 에 적히는 내용)
        self.engines: list[str] = []                       # 내레이션을 만든 음성 엔진 (올릴 때 AI 표시)
        self._project: Project | None = None
        self._script: Script | None = None
        self._analyses: dict[int, shorts.Analysis] | None = None

    def progress(self, f: float, msg: str = "") -> None:
        self._progress(max(0.0, min(1.0, f)), msg)
        if msg:
            self.log(msg)

    # ------------------------------------------------------------ 1. 보기·듣기·방식
    def analyze(self) -> list[Media]:
        if self.media:
            return self.media
        ff.check_ffmpeg()
        self.progress(0.02, "사진·영상 보는 중… (흔들림·초점·얼굴·좋은 구간)")
        review = self.reviewed or self.manual.strip() or self.script or self.opt.mode == "review"
        self.media = prepare_media(self.paths, self.work, self.log, self.opt.turns(len(self.paths)),
                                   paper=self.opt.prints != "off" and not review)
        return self.media

    def listen(self) -> dict[int, speech.Listening]:
        """소리가 있는 영상마다 말을 듣는다 (말이 없으면 받아쓰기는 건너뛴다)."""
        videos = [m for m in self.analyze() if m.kind == "video" and m.has_audio and m.index not in self.heard]
        if videos:
            self.progress(0.12, "말 듣는 중…")
        for n, m in enumerate(videos):
            self.heard[m.index] = speech.listen(m, self.work / "voice", prompt=self.info.name or self.opt.title, names=self.opt.terms(),
                                                denoise=self.opt.voice_clean, fillers=self.opt.fillers, retakes=self.opt.fillers, log=self.log)
            self._progress(0.12 + 0.14 * (n + 1) / len(videos))
        return self.heard

    def _copies(self) -> dict[int, speech.Listening]:
        """들은 결과의 사본. 문장을 빼고 고치는 일은 사본에 해서, 계획을 몇 번 고쳐도 늘 처음 들은 그대로에서 시작한다."""
        return {k: replace(li, sentences=copy.deepcopy(li.sentences)) for k, li in self.listen().items()}

    def talkers(self) -> list[int]:
        return [k for k, li in sorted(self.listen().items()) if speech.is_talking(li)]

    def decide(self) -> str:
        """편집 방식을 정한다."""
        if self.mode:
            return self.mode
        why = ""
        if self.edits and self.edits.get("mode") in MODES:
            mode, why = self.edits["mode"], "편집 계획표"
        elif self.opt.mode != "auto":
            mode, why = self.opt.mode, "지정한 방식"
        elif self.reviewed or self.manual.strip() or self.script:
            mode, why = "review", "상품 정보나 대본이 있어서"
        else:
            talk = self.talkers()
            if not talk:
                mode, why = "montage", "말하는 영상이 없어서"
            elif len(self.media) == 1 and self.heard[talk[0]].speech > LONG_TALK:
                mode, why = "shorts", f"말하는 영상이 {self.media[0].duration / 60:.0f}분으로 길어서"
            else:
                mode, why = "talk", "말하는 영상이 있어서"
        self.mode = mode
        self.log(f"편집 방식: {MODES[mode]} ({why})")
        return mode

    # ------------------------------------------------------------ 2. 계획
    def _spoken(self, s: speech.Sentence) -> float:
        ws = s.kept
        return sum(w.end - w.start for w in ws) + sum(min(max(0.0, b.start - a.end), 0.24) for a, b in zip(ws, ws[1:]))

    def _title(self, texts: list[str]) -> str:
        if not self.opt.show_title or self.opt.title.strip() == "-":
            return ""
        return self.opt.title or title_from(self.name) or story.headline(texts, weights=story.word_weights(story.nouns_of(texts)))

    def _plan_talk(self) -> Timeline:
        opt, given = self.opt, self.edits or {}
        heard = self._copies()
        talk = self.talkers() or [k for k, li in heard.items() if li.sentences]
        if not talk:
            raise ValueError("말소리를 찾지 못했습니다. 말이 없는 영상이면 편집 방식을 '몽타주'로 바꿔 보세요 (명령줄은 --mode montage).")
        every = [s for k in talk for s in heard[k].sentences]
        spots, pace = None, str(given.get("pace") or opt.pace)
        if given.get("sentences"):
            order, spots = edit.apply_talk(given, every, self.media, self.log)
        else:
            order = [s for s in every if s.kept]
            self._fit(order, pace)
            order = [s for s in order if s.keep]
        if not order:
            raise ValueError("남길 문장이 없습니다.")
        title = str(given["title"]) if given.get("title") is not None else self._title([s.text for s in order if s.text])
        burned = [k for k in talk if (b := self.media[k].burned) is not None and b.changing]
        if burned and opt.subtitle_style != "off":
            self.log("화면에 자막이 이미 있어 자막을 겹쳐 넣지 않습니다 (자막 파일은 만듭니다).")
            opt.subtitle_style = "off"
        broll = [m.index for m in self.media if m.index not in talk]
        tl, voice, pieces = plan_talk.build(order, heard, self.media, title=title, pace=pace, frame=opt.frame_mode, broll=broll,
                                            broll_at=spots, match=opt.match, cv=opt.canvases()[0], log=self.log)
        wav = self.work / "voice" / "talk.wav"
        encode(voice, wav)
        tl.voice = [Clip(str(wav), 0.0, fade_in=0.0, fade_out=0.05)]
        tl.names = opt.terms()
        texts = [s.text for s in order if s.text]
        cap = given.get("post_caption") or title
        tags = given.get("hashtags") or [*story.hashtags(texts), "#릴스"]
        self.draft = edit.talk_plan(order, every, self.media, tl.shots, pieces, title=title, pace=pace, post_caption=cap, hashtags=tags)
        return tl

    def _fit(self, order: list[speech.Sentence], pace: str) -> None:
        """목표 길이가 있으면 덜 중요한 문장을 뺀다 (쉼을 줄인 뒤에도 길 때만)."""
        goal = self.opt.fit_seconds
        if goal <= 0 or not order:
            return
        rest = 0.32 * min(1.5, plan_talk.PACE.get(pace, 1.0))
        size = [self._spoken(s) + rest for s in order]
        if sum(size) <= goal + 0.6:
            return
        gaps = [b.start - a.end if a.media == b.media else 2.0 for a, b in zip(order, order[1:])]
        keep = set(story.condense([s.text for s in order], size, gaps, goal - 0.4))
        for i, s in enumerate(order):
            if i not in keep:
                s.keep, s.why = False, "길이를 맞추려고 뺌"
        self.log(f"{goal:g}초에 맞춤: 문장 {len(order)}개 가운데 {len(keep)}개를 남겼습니다 (말 {sum(size):.0f}초 → {sum(size[i] for i in keep):.0f}초)")

    def _narrate(self, rows: list[dict]):
        """계획표의 컷에 적은 문장(tell)들을 한 호흡으로 읽는다. (내레이션, 음성 파일)"""
        opt, at = self.opt, plan_montage.telling(rows)
        if not at:
            return None, ""
        shown = [clean_text(str(rows[i]["tell"])) for i in at]
        read = [clean_text(str(rows[i].get("speak") or "")) or t for i, t in zip(at, shown)]
        self.progress(0.30, f"내레이션 만드는 중… ({len(at)}개 문장)")
        nar = narration.record(read, shown, self.work / "voice", opt.voice, opt.rate, opt.tts, opt.voice_dir, opt.voice_clean, opt.align, self.log)
        take = nar.build()
        self.engines = nar.engines
        if nar.silent:
            return take, ""
        wav = self.work / "voice" / "narration.wav"
        encode(take.audio, wav)
        return take, str(wav)

    def _plan_montage(self) -> Timeline:
        opt, given = self.opt, self.edits or {}
        title = str(given["title"]) if given.get("title") is not None else ("" if not opt.show_title or opt.title.strip() == "-"
                                                                           else opt.title or title_from(self.name))
        style = str(given.get("style") or opt.style)
        rows = edit.montage_shots(given, self.media, self.log) if given.get("shots") else None
        fixed = float(given["music_from"]) if rows and given.get("music_from") not in (None, "") else None
        take, voice = self._narrate(rows) if rows else (None, "")
        tl = plan_montage.build(self.media, music=opt.bgm if opt.bgm and Path(opt.bgm).exists() else "", length=opt.fit_seconds or None,
                                cv=opt.canvases()[0], title=title, style=style, sound=opt.sound != "off", match=opt.match, chosen=rows,
                                take=take, voice=voice, music_from=fixed, log=self.log)
        if opt.frame_mode != "auto":
            for s in tl.shots:
                s.frame = opt.frame_mode
        if tl.sound:
            self.log("현장 소리를 살렸습니다. 이름이나 아이 목소리가 들려 곤란하면 현장 소리를 끄고 다시 만드세요 (--mute).")
        elif tl.music is None:
            self.log("※ 넣을 소리가 없어 무음입니다. 음악 파일을 주면(--bgm) 컷이 박자에 맞춰집니다.")
        tags = given.get("hashtags") or [*(f"#{w}" for w in story.nouns_of([title])[0]), "#일상", "#릴스"]
        self.draft = edit.montage_plan(tl, self.media, getattr(tl, "_style", style), title=title,
                                        post_caption=given.get("post_caption") or title, hashtags=tags)
        if fixed is not None:
            self.draft = {**{k: v for k, v in self.draft.items() if k != "shots"}, "music_from": fixed, "shots": self.draft["shots"]}
        return tl

    def plan(self) -> Timeline | None:
        """편집 계획을 세워 edit.json 에 적는다 (아직 렌더하지 않는다). review 는 대본(script.json)이 계획표다."""
        mode = self.decide()
        self.analyze()
        if mode == "review":
            self.project()
            return None
        if mode == "shorts":
            self._plan_shorts()
        else:
            self.progress(0.28, "편집 계획 세우는 중…")
            tl = self._plan_talk() if mode == "talk" else self._plan_montage()
            if self.opt.stabilize == "off":
                for s in tl.shots:
                    s.stabilize = False
            if mode == "talk" and self.opt.bgm and Path(self.opt.bgm).exists():
                tl.music = Clip(str(Path(self.opt.bgm).resolve()), 0.0, volume=self.opt.bgm_volume)
            bad = tl.problems()
            if bad:
                raise RuntimeError("편집 계획이 어긋났습니다: " + "; ".join(bad[:3]))
            self.timeline = tl
        edit.save(self.plan_file, self.draft)
        return self.timeline

    def preview(self) -> list[Path]:
        """계획대로 잘랐을 때의 구도를 컷마다 그려 둔다 (plan_1.jpg …). 렌더보다 훨씬 빨라, 얼굴이 자막에 걸리는지 먼저 볼 때 쓴다."""
        if self.timeline is None:
            return []
        self.progress(0.3, "구도 미리보기 그리는 중…")
        return storyboard(self.timeline, self.media, self.opt.canvases()[0], self.work)

    def revise(self, *, edits: dict | None = None, script: dict | None = None, options: Options | None = None) -> None:
        """계획표·대본·설정을 고친다. 소재는 다시 분석하지 않고, 다음 plan()/render() 에서 계획만 새로 세운다."""
        self.edits, self.timeline, self.draft = edits, None, {}
        self.opt = options or self.opt
        if self._project is not None:
            self._project.opt = self.opt
            if script:
                self._script = Script.from_dict(script, len(self.media))
                self._project.save_script(self._script)

    # ------------------------------------------------------------ 3. 만들기
    def project(self) -> Project:
        """리뷰 방식의 작업 (대본 + AI 음성)."""
        if self._project is None:
            p = Project(self.work, self.paths, self.info, self.opt, log=self.log, progress=self._progress)
            p.media = self.analyze()
            if self.script:
                self._script = Script.from_dict(self.script, len(p.media))
                p.save_script(self._script)
            else:
                self._script = p.make_script(self.manual or None)
            self._project = p
        return self._project

    @property
    def script_data(self) -> Script | None:
        return self._script

    def render(self) -> dict:
        mode = self.decide()
        if mode == "review":
            return self.project().render(self._script)
        if mode == "shorts":
            return self._render_shorts()
        opt = self.opt
        tl = self.timeline or self.plan()
        d = self.draft
        outro = OutroInfo(d["title"] or self.info.name or "감사합니다", cta=opt.outro_cta) if opt.outro != "off" else None
        self.log(f"예상 영상 길이: {tl.duration:.1f}초 · 컷 {len(tl.shots)}개" + (" · 엔딩 카드 포함" if outro else ""))
        res = finish(tl, self.media, self.work, opt, stem="reel", outro=outro, log=self.log,
                     progress=lambda f, msg="": self.progress(0.32 + 0.60 * f, msg))
        self.progress(0.94, "완성본 검수 중… (끊김·멈춤·음량·자막)")
        report = qc.inspect(res, self.media, self.work, script_title=d["title"], log=self.log)
        out = deliver(self.work, opt, tl, res, report, title=d["title"], post_caption=d["post_caption"], hashtags=d["hashtags"],
                      info=self.info, engines=self.engines, source="edit.json", mode=mode, log=self.log)
        self.progress(1.0, out["message"])
        return {**out, "edit": self.plan_file, "files": [*out["files"], (self.plan_file, "편집 계획표 (고쳐서 다시 만들 때)")]}

    # ------------------------------------------------------------ 쇼츠
    def _short_options(self) -> shorts.ShortOptions:
        o = self.opt
        most = o.fit_seconds or 45.0
        return shorts.ShortOptions(count=o.count, min_len=min(15.0, most * 0.6), max_len=most, subtitle_style=o.subtitle_style, frame=o.frame_mode,
                                   look=o.look, lut=o.lut, watermark=o.watermark, denoise=o.voice_clean, quality=o.quality,
                                   canvases=o.canvases(), pace=o.pace, fillers=o.fillers, titles=o.show_title and o.title.strip() != "-",
                                   bgm=o.bgm, bgm_volume=o.bgm_volume, names=o.terms())

    def _shorts_of(self) -> dict[int, shorts.Analysis]:
        """쇼츠로 나눌 영상마다 분석 결과를 모은다."""
        if self._analyses is None:
            heard = self._copies()
            ear = plan_montage.listen_all(self.media)
            self._analyses = {}
            for m in self.media:
                if m.kind != "video" or m.duration < 6:
                    continue
                one = copy.copy(m)
                one.index = 0
                li = heard.get(m.index) or shorts.silent(m)
                li.media = 0
                for s in li.sentences:
                    s.media = 0
                kind = "talk" if speech.is_talking(li) else "live" if ear[m.index].live else "scene"
                self._analyses[m.index] = shorts.Analysis(m.duration, one, li, ear[m.index], kind)
            if not self._analyses:
                raise ValueError("쇼츠로 나눌 영상(6초 이상)이 없습니다.")
        return self._analyses

    def _plan_shorts(self) -> None:
        so, picks = self._short_options(), []
        for k, an in self._shorts_of().items():
            picks += [{"clip": self.media[k].src.name, **c} for c in shorts.candidates(an, so)]
        picks.sort(key=lambda c: -c["score"])
        rows = [{"clip": c["clip"], "start": c["start"], "end": c["end"], "seconds": c["edited"], "score": c["score"], "use": i < so.count,
                 "title": c["title"], "text": c["text"]} for i, c in enumerate(picks)]
        self.draft = {"mode": "shorts", "picks": rows}

    def _render_shorts(self) -> dict:
        if self.edits and self.edits.get("picks"):
            self.draft = self.edits
            edit.save(self.plan_file, self.draft)
        elif not self.draft:
            self.plan()
        rows = [r for r in self.draft["picks"] if r.get("use", True)]
        so, all_an, done = self._short_options(), self._shorts_of(), []
        rows = [(k, r) for r in rows if (k := edit.find_media(r.get("clip") or 1, self.media)) in all_an]
        if not rows:
            raise ValueError("쓸 만한 구간을 찾지 못했습니다.")
        rows.sort(key=lambda x: (x[0], x[1]["start"]))
        for n, (k, r) in enumerate(rows, 1):
            self.progress(0.3 + 0.65 * (n - 1) / len(rows), f"쇼츠 {n}/{len(rows)} 만드는 중…")
            done.append(shorts.render_short(self.media[k].src, all_an[k], r, n, self.work, so, self.log))
        (self.work / "shorts.json").write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
        caption = self.work / "caption.txt"
        caption.write_text("\n\n".join(f"── 쇼츠 {d['id']} ({d['duration']:.0f}초) ──\n{d['caption']}" for d in done) + "\n", encoding="utf-8")
        first = done[0]
        rough = [d for d in done if d["qc"] != "검수 통과"]
        qc_line = "검수 통과" if not rough else " / ".join(f"{d['id']}번 {d['qc']}" for d in rough)
        manifest = {"mode": "shorts", "title": first["title"] or f"쇼츠 {len(done)}개", "quality": self.opt.quality,
                    "duration": round(sum(d["duration"] for d in done), 2), "qc": qc_line, "shorts": done}
        (self.work / "publish.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        outs = {k: {**v, "video": Path(v["video"]), "cover": Path(v["cover"])} for k, v in first["outputs"].items()}
        files = [(Path(v["video"]), f"쇼츠 {d['id']} {d['title']}".strip() + (" (16:9)" if k == "16:9" else ""))
                 for d in done for k, v in d["outputs"].items()]
        files += [(Path(d["srt"]), f"쇼츠 {d['id']} 자막 (SRT)") for d in done if Path(d["srt"]).stat().st_size]
        files += [(caption, "게시글 문구"), (self.plan_file, "편집 계획표")]
        message = f"완료! 쇼츠 {len(done)}개 · {qc_line}"
        self.progress(1.0, message)
        return {"video": Path(first["video"]), "cover": Path(first["cover"]), "srt": Path(first["srt"]), "vtt": Path(first["vtt"]),
                "caption": caption, "caption_youtube": None, "outputs": outs, "publish": self.work / "publish.json", "files": files,
                "duration": first["duration"], "tts_engines": [], "mode": "shorts", "title": manifest["title"], "shorts": done,
                "edit": self.plan_file, "contact": Path(first["contact"]), "report": Path(first["report"]), "qc": {"summary": qc_line},
                "message": message}
