#!/usr/bin/env python3
"""리뷰 릴스: plan.json(컷 리스트) → 9:16 초안 영상 + 자막 + 캡컷 타임라인.

사용법:
    python3 review-reels/scripts/render.py review-reels/projects/<프로젝트>/plan.json [--no-burn] [--plan-only]

  --plan-only : 영상은 만들지 않고 자막(srt)과 타임라인(md)만 만든다. (빠름)
  --no-burn   : 자막을 영상에 굽지 않는다. (캡컷에서 자막을 직접 넣을 때)

결과 (<프로젝트>/out/):
  draft.mp4      1080x1920 / 30fps 초안 (크레딧 0, ffmpeg로만 합성)
  subtitles.srt  자막 파일 (캡컷 등에서 불러오기용)
  timeline.md    편집 앱에 그대로 옮길 컷 순서·길이·자막 표

AI 클립(cut.ai.output)이 아직 없으면 원본 사진에 줌/패닝을 넣어 대신 채운다.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# 윈도우 콘솔·파이프 기본 인코딩(cp949)은 ⚠ 같은 기호를 못 찍으므로 UTF-8로 맞춘다.
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
MOTIONS = {"zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "none"}
SS = 2  # 줌 떨림을 줄이려고 사진을 2배로 키운 뒤 줌한다
REPO_ROOT = Path(__file__).resolve().parents[2]


def die(msg):
    sys.exit(f"오류: {msg}")


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print(r.stderr[-3000:], file=sys.stderr)
        die("ffmpeg 실행 실패: " + " ".join(str(c) for c in cmd[:6]) + " ...")
    return r


def probe(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        return None
    d = json.loads(r.stdout)
    v = next((s for s in d["streams"] if s.get("codec_type") == "video"), None)
    a = next((s for s in d["streams"] if s.get("codec_type") == "audio"), None)
    if not v:
        return None
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if "rotate" in (v.get("tags") or {}):
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = float(d.get("format", {}).get("duration") or 0)
    return {"w": w, "h": h, "dur": dur, "audio": a is not None}


def ts_srt(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ts_ass(t):
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def ts_short(t):
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:05.2f}"


# ---------------------------------------------------------------- 소스 준비

def normalized_photo(proj, src):
    """inventory.py가 만든 정리본(work/norm)을 쓰고, 없으면 지금 만든다."""
    norm = proj / "work" / "norm" / (src.stem + ".jpg")
    if norm.exists():
        return norm
    try:
        from PIL import Image, ImageOps
        try:
            import pillow_heif  # type: ignore
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            norm.parent.mkdir(parents=True, exist_ok=True)
            im.save(norm, "JPEG", quality=92)
        return norm
    except Exception as e:  # noqa: BLE001
        die(f"사진을 읽지 못했습니다: {src.name} ({e})")


def resolve(proj, cut):
    """컷이 실제로 쓸 파일과 종류(photo/video)를 정한다."""
    ai = cut.get("ai") or {}
    note = ""
    if ai.get("output"):
        p = proj / ai["output"]
        if p.exists():
            kind = "photo" if p.suffix.lower() in PHOTO_EXT else "video"
            return (normalized_photo(proj, p) if kind == "photo" else p), kind, "AI 생성"
        note = "AI 클립 없음 → 원본 사진 줌으로 대체"
    elif ai:
        note = "AI 미생성 → 원본 사진 줌으로 대체"
    if not cut.get("source"):
        die(f"컷 {cut.get('id')}: source가 없습니다.")
    p = proj / cut["source"]
    if not p.exists():
        die(f"컷 {cut.get('id')}: 파일이 없습니다 → {cut['source']}")
    if p.suffix.lower() in PHOTO_EXT:
        return normalized_photo(proj, p), "photo", note
    return p, "video", note


# ---------------------------------------------------------------- 필터

def blur_chain(boxes):
    """얼굴·번호판 등 고정 영역 흐리기. boxes = [[x, y, w, h], ...] (원본 대비 0~1 비율)."""
    if not boxes:
        return ""
    parts = []
    for i, (x, y, w, h) in enumerate(boxes):
        parts.append(
            f"split[m{i}][c{i}];[c{i}]crop=iw*{w}:ih*{h}:iw*{x}:ih*{y},"
            f"boxblur=luma_radius='min(w,h)/5':luma_power=3[b{i}];"
            f"[m{i}][b{i}]overlay=W*{x}:H*{y}"
        )
    return ",".join(parts) + ","


def fit_chain(fit, sw, sh, W, H, label_in, label_out):
    """원본(sw x sh)을 W x H 캔버스에 맞춘다.
    cover   : 꽉 채우고 넘치는 부분은 가운데 기준으로 잘라냄
    contain : 원본 비율 그대로 넣고 남는 곳은 같은 화면을 흐리게 깔아 채움
    auto    : 세로(가로/세로 ≤ 0.8)는 cover, 그 외는 contain
    """
    if fit == "auto":
        fit = "cover" if sw / sh <= 0.8 else "contain"
    if fit == "cover":
        return (f"[{label_in}]scale={W}:{H}:force_original_aspect_ratio=increase,"
                f"crop={W}:{H},setsar=1[{label_out}]"), fit
    return (
        f"[{label_in}]split[bg_{label_out}][fg_{label_out}];"
        f"[bg_{label_out}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"boxblur=luma_radius=40:luma_power=2,eq=brightness=-0.08[bgb_{label_out}];"
        f"[fg_{label_out}]scale={W}:{H}:force_original_aspect_ratio=decrease[fgs_{label_out}];"
        f"[bgb_{label_out}][fgs_{label_out}]overlay=(W-w)/2:(H-h)/2,setsar=1[{label_out}]"
    ), fit


def zoompan_expr(motion, frames, W, H, fps):
    n = max(frames - 1, 1)
    p = f"(on/{n})"
    zmax = 1.12
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "zoom_in":
        z, x, y = f"1+{zmax - 1}*{p}", cx, cy
    elif motion == "zoom_out":
        z, x, y = f"{zmax}-{zmax - 1}*{p}", cx, cy
    elif motion == "pan_left":   # 화면이 왼쪽으로 흐름 (시점은 오른쪽으로 이동)
        z, x, y = f"{zmax}", f"(iw-iw/zoom)*{p}", cy
    elif motion == "pan_right":
        z, x, y = f"{zmax}", f"(iw-iw/zoom)*(1-{p})", cy
    elif motion == "pan_up":
        z, x, y = f"{zmax}", cx, f"(ih-ih/zoom)*{p}"
    elif motion == "pan_down":
        z, x, y = f"{zmax}", cx, f"(ih-ih/zoom)*(1-{p})"
    else:
        z, x, y = "1", "0", "0"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={fps}"


# ---------------------------------------------------------------- 컷 렌더

def render_cut(proj, cut, idx, src, kind, W, H, FPS, seg_dir, orig_vol):
    dur = float(cut["duration"])
    out = seg_dir / f"seg_{idx:02d}.mp4"
    blur = blur_chain(cut.get("blur_boxes"))
    fit = cut.get("fit", "auto")
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
           "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

    if kind == "photo":
        info = probe(src)
        motion = cut.get("motion", "zoom_in")
        if motion not in MOTIONS:
            die(f"컷 {cut.get('id')}: motion은 {sorted(MOTIONS)} 중 하나여야 합니다.")
        frames = max(int(round(dur * FPS)), 1)
        fc, used_fit = fit_chain(fit, info["w"], info["h"], W * SS, H * SS, "src", "fit")
        fc = (f"[0:v]{blur}format=yuv420p[src];" + fc +
              f";[fit]{zoompan_expr(motion, frames, W, H, FPS)},format=yuv420p,setsar=1[v]")
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src),
               "-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo",
               "-filter_complex", fc, "-map", "[v]", "-map", "1:a", "-t", f"{dur}", *enc, str(out)]
        run(cmd)
        return out, f"사진 · {motion} · {used_fit}"

    info = probe(src)
    if not info:
        die(f"컷 {cut.get('id')}: 영상을 읽지 못했습니다 → {src.name}")
    start = float(cut.get("start", 0))
    vol = float(cut.get("audio_volume", 1.0)) * orig_vol
    fc, used_fit = fit_chain(fit, info["w"], info["h"], W, H, "src", "fit")
    fc = (f"[0:v]{blur}format=yuv420p[src];" + fc +
          f";[fit]fps={FPS},tpad=stop_mode=clone:stop_duration={dur},format=yuv420p[v]")
    if info["audio"] and vol > 0:
        fc += (f";[0:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol},"
               f"apad,atrim=0:{dur}[a]")
        amap = ["-map", "[a]"]
        extra_in = []
    else:
        extra_in = ["-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo"]
        amap = ["-map", "1:a"]
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{start}", "-t", f"{dur}", "-i", str(src), *extra_in,
           "-filter_complex", fc, "-map", "[v]", *amap, "-t", f"{dur}", *enc, str(out)]
    run(cmd)
    if start + dur > info["dur"] + 0.05:
        print(f"  ⚠ 컷 {cut.get('id')}: 원본({info['dur']:.1f}초)보다 길게 잡아 마지막 장면을 멈춰 늘렸습니다.")
    src_range = f"원본 {ts_short(start)}–{ts_short(min(start + dur, info['dur']))}"
    return out, f"영상 · {src_range} · {used_fit}"


# ---------------------------------------------------------------- 자막

FONT_EXT = (".ttf", ".otf", ".ttc")


def font_family(path):
    """글꼴 파일의 family 이름. fc-scan(리눅스·맥) → Pillow(윈도우는 fontconfig가 없다)."""
    if shutil.which("fc-scan"):
        fam = subprocess.run(["fc-scan", "--format", "%{family[0]}", str(path)], capture_output=True,
                             text=True, encoding="utf-8", errors="replace").stdout.strip()
        if fam:
            return fam
    try:
        from PIL import ImageFont
        return ImageFont.truetype(str(path), 10).getname()[0] or None
    except Exception:
        return None


def find_font(plan):
    """자막 글꼴: plan.font → review-reels/fonts/ → 시스템 한글 글꼴.

    (family 이름, ffmpeg에 넘길 글꼴 파일 목록)을 돌려준다. 목록이 비면 fontconfig가 찾게 둔다.
    """
    if plan.get("font"):
        p = Path(plan["font"])
        fam = font_family(p) if p.exists() else None
        if fam:
            return fam, [p]
    fonts_dir = REPO_ROOT / "review-reels" / "fonts"
    if fonts_dir.is_dir():
        files = sorted(p for p in fonts_dir.iterdir() if p.suffix.lower() in FONT_EXT)
        for p in files:
            fam = font_family(p)
            if fam:
                return fam, files
    if shutil.which("fc-match"):
        fam = subprocess.run(["fc-match", "-f", "%{family[0]}", ":lang=ko"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace").stdout.strip()
        if fam:
            return fam, []
    # 윈도우: 맑은 고딕 파일을 직접 넘긴다.
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    malgun = win_fonts / "malgun.ttf"
    if malgun.exists():
        files = [p for p in (malgun, win_fonts / "malgunbd.ttf") if p.exists()]
        return font_family(malgun) or "Malgun Gothic", files
    return "Sans", []


def ass_text(s):
    return s.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def write_subs(plan, timeline, work, out_dir, W, H):
    font, font_files = find_font(plan)
    # 글꼴을 work/fonts/ 에 복사해 상대 경로로 넘긴다.
    # (윈도우 절대 경로 C:\... 의 콜론·역슬래시는 ffmpeg 필터 문법을 깨뜨린다.)
    fontdir = None
    if font_files:
        local = work / "fonts"
        shutil.rmtree(local, ignore_errors=True)
        local.mkdir(parents=True)
        for p in font_files:
            shutil.copy2(p, local / p.name)
        fontdir = "fonts"
    srt, ev = [], []
    n = 0
    for t0, t1, cut in timeline:
        text = (cut.get("subtitle") or "").strip()
        if not text:
            continue
        n += 1
        srt.append(f"{n}\n{ts_srt(t0)} --> {ts_srt(t1)}\n{text}\n")
        style = cut.get("subtitle_style") or ("Hook" if cut.get("section") == "후킹" else "Default")
        ev.append(f"Dialogue: 0,{ts_ass(t0)},{ts_ass(t1)},{style},,0,0,0,,{ass_text(text)}")
    (out_dir / "subtitles.srt").write_text("\n".join(srt), encoding="utf-8")
    # 인스타 릴스 UI(아래 캡션·오른쪽 버튼)를 피하도록 아래 여백을 크게 둔다.
    ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},72,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,0,2,120,120,560,1
Style: Hook,{font},92,&H0000E6FF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,8,0,5,100,100,0,1
Style: Info,{font},58,&H00FFFFFF,&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,3,14,0,8,120,120,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(ev) + "\n"
    (work / "subs.ass").write_text(ass, encoding="utf-8")
    return font, fontdir


def write_timeline(plan, timeline, notes, out_dir, total, W, H, FPS):
    rows = []
    for (t0, t1, cut), note in zip(timeline, notes):
        ai = cut.get("ai") or {}
        src = cut.get("source", "-")
        if ai:
            src = f"{ai.get('output') or '(AI 생성 예정)'} ← {cut.get('source', '-')}"
        rows.append(
            f"| {cut.get('id')} | {cut.get('section', '')} | {ts_short(t0)}–{ts_short(t1)} | {t1 - t0:.1f}초 | "
            f"{src} | {note} | {(cut.get('subtitle') or '').replace(chr(10), ' / ')} | "
            f"{(cut.get('narration') or '').replace(chr(10), ' ')} |"
        )
    bgm = (plan.get("bgm") or {}).get("file") or (plan.get("bgm") or {}).get("idea") or "-"
    md = f"""# 편집 타임라인 — {plan.get('title') or plan.get('project', '')}

- 캔버스: {W}x{H} (9:16) · {FPS}fps · 총 길이 **{total:.1f}초**
- 리뷰 대상: {plan.get('category', '-')} · 톤: {plan.get('tone', '-')} · 광고/협찬: {'예' if plan.get('sponsored') else '아니오'}
- BGM: {bgm}

| 컷 | 구간 | 시간 | 길이 | 파일 | 처리 | 자막 | 내레이션 |
|---|---|---|---|---|---|---|---|
""" + "\n".join(rows) + """

## 캡컷(CapCut)에 옮기는 순서
1. 새 프로젝트 → 비율 **9:16**, 해상도 1080p, 30fps.
2. 위 표 순서대로 클립을 넣고 길이를 '길이' 칸에 맞춘다. 영상은 '처리' 칸의 원본 구간만 남긴다.
3. 사진 컷은 '처리' 칸의 효과(zoom_in = 천천히 확대, pan_left = 왼쪽으로 흐름)를 '키프레임' 또는 '애니메이션 > 줌'으로 준다.
4. 자막: `subtitles.srt`를 불러오거나(데스크톱 캡컷 기준, 모바일은 지원 여부 추측) '자막' 칸 문구를 직접 입력한다.
   글자는 화면 아래 1/4(인스타 캡션·버튼 자리)을 피해서 둔다.
5. 내레이션 녹음 또는 생성 음성을 해당 구간에 놓고, BGM은 내레이션 구간에서 20~30%로 낮춘다.
6. 내보내기: 1080p, 30fps, mp4.
"""
    (out_dir / "timeline.md").write_text(md, encoding="utf-8")


# ---------------------------------------------------------------- 메인

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if len(args) != 1:
        sys.exit(__doc__)
    plan_path = Path(args[0]).resolve()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    proj = plan_path.parent
    work, out_dir = proj / "work", proj / "out"
    seg_dir = work / "segments"
    for d in (work, out_dir, seg_dir):
        d.mkdir(parents=True, exist_ok=True)

    canvas = plan.get("canvas", {})
    W, H, FPS = int(canvas.get("width", 1080)), int(canvas.get("height", 1920)), int(canvas.get("fps", 30))
    cuts = plan.get("cuts") or die("cuts가 비어 있습니다.")

    timeline, t = [], 0.0
    for c in cuts:
        if float(c.get("duration", 0)) <= 0:
            die(f"컷 {c.get('id')}: duration(초)을 넣어 주세요.")
        timeline.append((t, t + float(c["duration"]), c))
        t += float(c["duration"])
    total = t
    if not 15 <= total <= 45:
        print(f"⚠ 총 길이 {total:.1f}초 — 목표(15~45초)를 벗어났습니다.")

    resolved = [resolve(proj, c) for c in cuts]

    if "--plan-only" in flags:
        write_subs(plan, timeline, work, out_dir, W, H)
        notes = [(n or ("사진" if k == "photo" else "영상")) for (_, k, n) in resolved]
        write_timeline(plan, timeline, notes, out_dir, total, W, H, FPS)
        print(f"자막·타임라인만 만들었습니다 → {out_dir}")
        return

    orig_vol = float(plan.get("original_audio_volume", 1.0))
    segs, notes = [], []
    for i, ((t0, t1, cut), (src, kind, pre)) in enumerate(zip(timeline, resolved), 1):
        print(f"[{i}/{len(cuts)}] 컷 {cut.get('id')} {cut.get('section', '')} ({t1 - t0:.1f}초) ← {src.name}"
              + (f"  ({pre})" if pre else ""))
        seg, note = render_cut(proj, cut, i, src, kind, W, H, FPS, seg_dir, orig_vol)
        segs.append(seg)
        notes.append(" · ".join(x for x in (pre, note) if x))

    (work / "concat.txt").write_text("".join(f"file 'segments/{s.name}'\n" for s in segs), encoding="utf-8")
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", "concat.txt",
         "-c", "copy", "joined.mp4"], cwd=work)

    font, fontdir = write_subs(plan, timeline, work, out_dir, W, H)
    write_timeline(plan, timeline, notes, out_dir, total, W, H, FPS)

    # ---- 최종 합성: 자막 굽기 + 내레이션·BGM 믹스
    inputs = ["-i", "joined.mp4"]
    afilters = ["[0:a]anull[a0]"]
    mix = ["[a0]"]
    k = 1
    has_narr = False
    narr_track = (plan.get("narration") or {}).get("file")
    narr_items = []
    if narr_track:
        narr_items.append((narr_track, 0.0, float((plan.get("narration") or {}).get("volume", 1.0))))
    for t0, _, cut in timeline:
        if cut.get("narration_audio"):
            narr_items.append((cut["narration_audio"], t0 + float(cut.get("narration_offset", 0)),
                               float(cut.get("narration_volume", 1.0))))
    for f, start, vol in narr_items:
        p = proj / f
        if not p.exists():
            print(f"  ⚠ 내레이션 파일이 없어 건너뜀: {f}")
            continue
        inputs += ["-i", str(p)]
        ms = int(start * 1000)
        afilters.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,"
                        f"adelay={ms}|{ms},volume={vol}[a{k}]")
        mix.append(f"[a{k}]")
        k += 1
        has_narr = True
    bgm = plan.get("bgm") or {}
    if bgm.get("file"):
        p = proj / bgm["file"]
        if p.exists():
            vol = float(bgm.get("volume", 0.15 if has_narr else 0.35))
            inputs += ["-stream_loop", "-1", "-i", str(p)]
            fade = max(total - 1.5, 0)
            afilters.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total},"
                            f"volume={vol},afade=t=in:d=0.5,afade=t=out:st={fade}:d=1.5[a{k}]")
            mix.append(f"[a{k}]")
            k += 1
        else:
            print(f"  ⚠ BGM 파일이 없어 건너뜀: {bgm['file']}")

    vf = "[0:v]null[v]"
    if "--no-burn" not in flags:
        fd = f":fontsdir='{fontdir}'" if fontdir else ""
        vf = f"[0:v]ass=subs.ass{fd}[v]"
    fc = ";".join([vf, *afilters,
                   "".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.95[a]"])
    final = out_dir / "draft.mp4"
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
         "-t", f"{total}", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
         "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(final)], cwd=work)
    shutil.rmtree(seg_dir, ignore_errors=True)
    (work / "joined.mp4").unlink(missing_ok=True)

    print(f"\n완료: {final}  ({total:.1f}초, 자막 글꼴: {font})")
    print(f"      {out_dir / 'subtitles.srt'}")
    print(f"      {out_dir / 'timeline.md'}")


if __name__ == "__main__":
    main()
