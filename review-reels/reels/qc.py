"""완성본 검수: 편집자가 올리기 전에 처음부터 끝까지 보며 확인하는 것들을 자동으로 잰다.

- 화면: 길이, 검은 화면, 멈춘 화면, 번쩍임, 떨림, 너무 짧은 컷, 같은 장면 반복, 말 중간 컷
- 자막: 읽을 시간, 화면 밖, 얼굴 가림
- 소리: 전체 음량(-14 LUFS), 튀는 소리, 말이 비어 있는 곳
결과는 qc.json 과 편집 리포트(report.md), 한눈에 보는 그림(contact.jpg)으로 남긴다.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from . import ff
from .audio import decode, frame_db
from .camera import View, importance_on_canvas
from .media import Media
from .subtitles import LAYOUTS
from .timeline import FPS, Timeline
from .vision import same_view, view_features


def _find(level: str, what: str, t: float | None = None) -> dict:
    return {"level": level, "what": what, **({"t": round(float(t), 2)} if t is not None else {})}


# ---------------------------------------------------------------- 타임라인만 보고 알 수 있는 것

def stays(m: Media, t0: float, t1: float) -> bool:
    """한 영상의 두 순간이 같은 자리·같은 크기로 찍혔나 (카메라가 옮겨 갔으면 이어 붙여도 점프컷이 아니다)."""
    k = 640 / max(m.width, m.height)
    w, h = max(2, round(m.width * k / 2) * 2), max(2, round(m.height * k / 2) * 2)
    pics = []
    for t in (t0, t1):
        with ff.FrameReader(m.path, m.info, w, h, float(np.clip(t, 0, max(0.0, m.duration - 0.15))), 0.3) as rd:
            pics.append(rd.read())
    return any(p is None for p in pics) or same_view(*(view_features(p) for p in pics), share=0.04, shift=0.25)


def check_plan(tl: Timeline, views: list[View], media: list[Media], cv_layout: str, cv) -> list[dict]:
    out: list[dict] = []
    words = tl.words
    for i, s in enumerate(tl.shots):
        m = media[s.media]
        if s.frames < (0.28 if m.paper == "strip" else 0.55) * FPS:      # 네컷 사진은 일부러 빠르게 넘긴다
            own = s.sync and any(abs(c - e) < 0.1 for c in m.cuts for e in (s.src_in, s.src_in + s.src_len))
            out.append(_find("info" if own else "warn", f"컷이 {'원본부터' if own else '너무'} 짧음 ({s.frames / FPS:.2f}초)", s.t0))
        if views[i].shake_after > 0.0045:                  # 말·노래와 함께 찍힌 화면은 다른 구간으로 바꿀 수 없다
            out.append(_find("info" if s.sync else "warn", f"보정 뒤에도 떨림이 남음 (소재 {s.media + 1})", s.t0))
        if m.side and not any(o.media == s.media for o in tl.shots[:i]):
            out.append(_find("info", f"옆으로 누운 것 같음 (소재 {s.media + 1}). 맞다면 --turn 으로 세우기", s.t0))
        if views[i].scale > 2.2:
            out.append(_find("info", f"해상도가 낮아 {views[i].scale:.1f}배로 키움 (소재 {s.media + 1})", s.t0))
        if m.kind == "video" and s.src_in + s.src_len > m.duration + 0.12:
            out.append(_find("warn", f"원본이 모자라 끝에서 멈출 수 있음 (소재 {s.media + 1})", s.t1))
        for o in tl.shots[:i]:
            if o.media == s.media and m.kind == "video":
                both = min(s.src_in + s.src_len, o.src_in + o.src_len) - max(s.src_in, o.src_in)
                if both > 0.5 * min(s.src_len, o.src_len) and s.start - o.end > 0:
                    out.append(_find("info", f"같은 장면이 두 번 나옴 (소재 {s.media + 1})", s.t0))
                    break
        if i and tl.shots[i - 1].media == s.media and s.trans == "cut" and abs(tl.shots[i - 1].zoom - s.zoom) < 0.1 \
                and m.kind == "video" and abs(tl.shots[i - 1].src_in + tl.shots[i - 1].src_len - s.src_in) > 0.2 and tl.mode != "talk" \
                and stays(m, tl.shots[i - 1].src_in + tl.shots[i - 1].src_len, s.src_in):
            out.append(_find("warn", "같은 구도가 튀어 보일 수 있음 (점프컷)", s.t0))
    for t in tl.cuts() if tl.mode == "review" else []:     # 컷은 낱말이 시작되기 0.07초 앞에 놓으므로 그만큼은 경계로 본다
        for w, a, b in words:
            if a + 0.1 < t < b - 0.1:
                out.append(_find("info", f"'{w}' 를 말하는 중에 컷이 바뀜", t))
    L = LAYOUTS[cv_layout]
    for c in tl.captions if tl.show_captions else []:
        n, d = len(c.text.replace(" ", "")), c.end - c.start
        if d < 0.38 and n > 2:
            out.append(_find("warn", f"자막이 너무 빨리 지나감: '{c.text}' ({d:.2f}초)", c.start))
        elif n / max(0.1, d) > 17:
            out.append(_find("info", f"자막을 읽기에 빠름: '{c.text}'", c.start))
    if tl.captions and tl.show_captions:
        y = tl.caption_y.get(cv_layout, L.sub_y) / L.h
        hidden = 0.0
        for c in tl.captions[:: max(1, len(tl.captions) // 30)]:
            f = int((c.start + c.end) / 2 * FPS)
            i = tl.shot_at(f / FPS)
            imp = importance_on_canvas(views[i], media[tl.shots[i].media], cv, min(len(views[i].mats) - 1, max(0, f - tl.shots[i].start)))
            g = imp.shape[0]
            row = imp[max(0, int((y - 0.03) * g)): int(np.ceil((y + 0.03) * g)), int(0.2 * g): int(0.8 * g)]
            hidden += float((row > 1.4).mean() > 0.35)
        if hidden / max(1, len(tl.captions[:: max(1, len(tl.captions) // 30)])) > 0.3:
            out.append(_find("warn", "자막이 얼굴을 자주 가림"))
    return out


# ---------------------------------------------------------------- 완성된 파일을 보고 재는 것

def scan_output(video: Path) -> dict:
    """작은 크기로 모든 프레임을 보며 밝기와 앞 프레임과의 차이를 잰다."""
    info = ff.video_info(video)
    w, h = (180, 320) if info.height >= info.width else (320, 180)
    luma, diff, skip, prev, older = [], [], [], None, None
    with ff.FrameReader(video, info, w, h, gray=True, threads=0, flags="area") as rd:
        for g in rd:
            luma.append(float(g.mean()))
            diff.append(0.0 if prev is None else float(cv2.absdiff(g, prev).mean()))
            skip.append(99.0 if older is None else float(cv2.absdiff(g, older).mean()))    # 두 장 앞과의 차이
            older, prev = prev, g
    return {"info": info, "luma": np.array(luma), "diff": np.array(diff), "skip": np.array(skip), "fps": info.fps}


def _runs(mask: np.ndarray, least: int) -> list[tuple[int, int]]:
    e = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(np.int8), [0]])))
    return [(int(a), int(b)) for a, b in zip(e[::2], e[1::2]) if b - a >= least]


def _source(tl: Timeline, media: list[Media], a: float, b: float, what: str, pct: float) -> float:
    """완성본 a~b 초에 보이는 원본을 훑은 값(what = luma | action). 원본부터 그런 화면인지 가릴 때 쓴다."""
    s = tl.shots[tl.shot_at((a + b) / 2)]
    m = media[s.media]
    if m.kind != "video" or m.scan is None:
        return 999.0
    v = getattr(m.scan, what)[m.scan.idx(s.src_in + max(0.0, a - s.t0) * s.speed, s.src_in + max(0.05, b - s.t0) * s.speed)]
    return float(np.percentile(v, pct)) if len(v) else 999.0


def check_file(video: Path, tl: Timeline, media: list[Media]) -> tuple[list[dict], dict]:
    out: list[dict] = []
    sc = scan_output(video)
    n, fps = len(sc["luma"]), sc["fps"]
    if abs(n - tl.total_frames) > 2:
        out.append(_find("fail", f"영상 길이가 계획과 다름 ({n}프레임, 계획 {tl.total_frames}프레임)"))
    a_len = 0.0
    if sc["info"].has_audio:
        x = decode(video, 16000, 1)
        a_len = len(x) / 16000
        if abs(a_len - n / fps) > 0.12:
            out.append(_find("warn", f"소리({a_len:.2f}초)와 화면({n / fps:.2f}초) 길이가 다름"))
    else:
        out.append(_find("fail", "소리 트랙이 없음"))
        x = np.zeros(1, np.float32)
    for a, b in _runs(sc["luma"] < 9, 2):
        if b < n - 2 or tl.fade_out <= 0:
            own = _source(tl, media, a / fps, b / fps, "luma", 60) < 14
            out.append(_find("info" if own else "warn", f"{'원본에 있는 ' if own else ''}검은 화면 {(b - a) / fps:.2f}초", a / fps))
    # 멈춘 화면: 움직임을 주는 사진 컷도 매 프레임 조금씩 달라야 정상
    still = 0
    for a, b in _runs(sc["diff"][1:] < 0.018, int(0.4 * fps)):
        if media[tl.shots[tl.shot_at((a + b) / 2 / fps)].media].kind == "image":
            continue                                       # 사진은 천천히 움직여 작은 그림에서는 차이가 거의 없다
        if _source(tl, media, a / fps, b / fps, "action", 80) < 0.12:
            out.append(_find("info", f"원본이 {(b - a) / fps:.1f}초 멈춰 있는 장면", a / fps))
            continue
        still += b - a
        out.append(_find("warn", f"화면이 {(b - a) / fps:.1f}초 멈춤", a / fps))
    # 번쩍임: 한두 프레임만 확 바뀌었다 돌아오는 것
    cuts = {s.start for s in tl.shots}
    d = sc["diff"]
    for f in range(2, n - 3):
        if d[f] > 12 and d[f + 1] > 12 and sc["skip"][f + 1] < 0.4 * min(d[f], d[f + 1]) and f not in cuts and f + 1 not in cuts:
            out.append(_find("warn", "한 프레임만 번쩍임", f / fps))
    lu = ff.loudness(video)
    m = {"frames": n, "fps": round(fps, 2), "still_frames": still, "audio_seconds": round(a_len, 2)}
    if lu:
        m.update(lufs=round(lu[0], 1), peak=round(lu[1], 1))
        if abs(lu[0] + 14) > 1.0:
            out.append(_find("warn", f"전체 음량이 기준(-14)과 다름: {lu[0]:.1f} LUFS"))
        if lu[1] > -0.5:
            out.append(_find("warn", f"소리가 튈 수 있음 (최고 {lu[1]:.1f} dBTP)"))
    # 말이 있어야 할 자리가 조용한지
    if tl.words and tl.voice:
        db = frame_db(x, 16000, 0.02)
        quiet = [w for w in tl.words if db[int(w[1] / 0.02): max(int(w[1] / 0.02) + 1, int(w[2] / 0.02))].size
                 and db[int(w[1] / 0.02): max(int(w[1] / 0.02) + 1, int(w[2] / 0.02))].max() < -42]
        if len(quiet) > max(1, 0.05 * len(tl.words)):
            out.append(_find("fail", f"목소리가 빠진 곳이 있음 ({len(quiet)}단어, 예: '{quiet[0][0]}')", quiet[0][1]))
    return out, m


# ---------------------------------------------------------------- 한눈에 보기

def contact_sheet(video: Path, tl: Timeline, out: Path, cols: int = 6, most: int = 36) -> Path:
    """컷마다 앞·가운데 한 장씩 뽑아 시각과 함께 붙인 그림. 만든 사람이 한 번에 훑어볼 수 있게."""
    info = ff.video_info(video)
    want = []
    for s in tl.shots:
        want.append(s.start + min(s.frames - 1, max(2, s.trans_frames)))
        more = 0 if s.frames <= 1.6 * FPS else max(1, round(s.frames / FPS / 4))
        want += [s.start + int(s.frames * (j + 0.67) / (more + 0.34)) for j in range(more)]
    if tl.outro_frames:
        want.append(tl.total_frames - 8)
    want = sorted(set(want))
    if len(want) > most:
        want = [want[int(i)] for i in np.linspace(0, len(want) - 1, most)]
    h = 400 if info.height >= info.width else 170
    w = int(round(info.width * h / info.height / 2)) * 2
    pics, need = [], set(want)
    with ff.FrameReader(video, info, w, h, threads=0, flags="area") as rd:
        for f, im in enumerate(rd):
            if f in need:
                im = im.copy()
                label = f"{f / FPS:.1f}s"
                cv2.rectangle(im, (0, 0), (62, 22), (0, 0, 0), -1)
                cv2.putText(im, label, (5, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
                pics.append(im)
    if not pics:
        return out
    while len(pics) % cols:
        pics.append(np.zeros_like(pics[0]))
    rows = [np.hstack(pics[i:i + cols]) for i in range(0, len(pics), cols)]
    out.write_bytes(cv2.imencode(".jpg", np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes())
    return out


_MOVE = {"in": "다가가기", "out": "물러나기", "left": "왼쪽으로", "right": "오른쪽으로", "up": "위로", "down": "아래로", "hold": "그대로"}
_TRANS = {"cut": "컷", "dissolve": "겹치기", "push_left": "밀기", "push_right": "밀기", "push_up": "밀기", "dip": "어두워졌다 밝아짐", "morph": "움직임 잇기"}
_MARK = {"fail": "❌", "warn": "⚠", "info": "·"}


def write_report(path: Path, tl: Timeline, views: list[View], media: list[Media], finds: list[dict], meas: dict,
                 sound: dict, title: str) -> Path:
    L = [f"# 편집 리포트 — {title.replace(chr(10), ' ').strip() or tl.mode}", "",
         f"- 길이 {tl.duration:.1f}초 · 컷 {len(tl.shots)}개 (평균 {tl.frames / FPS / max(1, len(tl.shots)):.1f}초)"]
    if meas.get("lufs") is not None:
        L.append(f"- 음량 {meas['lufs']} LUFS · 최고 {meas['peak']} dBTP")
    if sound.get("music"):
        mu = sound["music"]
        L.append(f"- 배경음악 {mu['bpm']:.0f} BPM, {mu['from']:.1f}초 지점부터 사용" if mu["bpm"] else "- 배경음악: 이 영상에 맞춰 쓴 곡을 그대로 사용")
    L += [f"- {n}" for n in tl.notes]
    L += ["", "## 검수", ""]
    L += [f"- {_MARK[f['level']]} " + (f"{f['t']:.1f}초: " if "t" in f else "") + f["what"] for f in finds] or ["- 문제 없음"]
    L += ["", "## 컷", "", "| 시각 | 길이 | 소재 | 원본 구간 | 들어올 때 | 카메라 | 떨림 전→후 | 고른 이유 |", "|---|---|---|---|---|---|---|---|"]
    for s, v in zip(tl.shots, views):
        m = media[s.media]
        src = f"{s.src_in:.1f}~{s.src_in + s.src_len:.1f}초" + (f" ({s.speed:.2f}배속)" if abs(s.speed - 1) > 0.02 else "") \
            if m.kind == "video" else "사진"
        cam = _MOVE.get(s.move, s.move) + (f" {s.amount * 100:.0f}%" if s.amount and s.move != "hold" else "")
        cam += f" · {s.zoom:.2f}배" if s.zoom > 1.01 else ""
        shake = f"{v.shake_before * 1080:.1f}→{v.shake_after * 1080:.1f}px" if v.shake_before else "-"
        L.append(f"| {s.t0:.1f} | {s.frames / FPS:.1f} | {m.src.name} | {src} | {_TRANS.get(s.trans, s.trans)} | {cam} | {shake} | {s.why} |")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path


def inspect(res, media: list[Media], work: Path, script_title: str = "", stem: str = "", log=print) -> dict:
    """모든 화면비의 완성본을 검수하고 qc.json · report.md · contact.jpg 를 남긴다."""
    from .config import CANVASES

    work = Path(work)
    pre = f"{stem}_" if stem else ""
    report: dict = {"outputs": {}}
    fails = warns = 0
    for i, (layout, o) in enumerate(res.outputs.items()):
        tl, views = res.timelines[layout], res.views[layout]
        finds = check_plan(tl, views, media, layout, CANVASES[layout])
        more, meas = check_file(o["video"], tl, media)
        finds = sorted(more + finds, key=lambda f: ({"fail": 0, "warn": 1, "info": 2}[f["level"]], f.get("t", 0)))
        sheet = contact_sheet(o["video"], tl, work / f"{pre}contact{'' if i == 0 else '_16x9'}.jpg")
        report["outputs"][layout] = {"findings": finds, "measured": meas}
        fails += sum(f["level"] == "fail" for f in finds)
        warns += sum(f["level"] == "warn" for f in finds)
        if i == 0:
            report["contact"] = sheet
            report["report"] = write_report(work / f"{pre}report.md", tl, views, media, finds, meas, res.sound, script_title)
        for f in finds:
            if f["level"] != "info":
                log(f"  {_MARK[f['level']]} [{layout}] " + (f"{f['t']:.1f}초 " if "t" in f else "") + f["what"])
    report["summary"] = "검수 통과" if not fails and not warns else f"검수: 문제 {fails}개 · 확인할 곳 {warns}개"
    (work / f"{pre}qc.json").write_text(json.dumps({**report, "contact": str(report.get("contact")),
                                                    "report": str(report.get("report"))}, ensure_ascii=False, indent=1), encoding="utf-8")
    return report
