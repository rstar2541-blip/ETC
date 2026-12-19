"""모션 그래픽 엔딩 카드: 상품명 → 별점(하나씩 튕기며) → 가격·한줄평 → '저장하고 팔로우' 버튼.

- 내장(기본): Pillow 로 프레임을 그려 ffmpeg 로 인코딩. 설치 추가 없음.
  움직임은 감쇠 스프링(살짝 넘쳤다 제자리)으로 계산한다.
- Remotion(선택): review-reels/motion/ 의 Remotion 프로젝트로 같은 카드를 렌더한다.
  Node.js 가 있고 `npm install` 을 한 번 해 두었을 때만 쓰며, 실패하면 내장으로 넘어간다.
  ※ Remotion 은 개인·3인 이하 회사는 무료, 그보다 큰 회사는 회사 라이선스가 필요하다.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import ff
from .config import FPS, Canvas

YELLOW = (255, 230, 0)
MOTION_DIR = Path(__file__).resolve().parent.parent / "motion"


@dataclass
class OutroInfo:
    title: str
    rating: float | None = None
    price: str = ""
    verdict: str = ""
    cta: str = "저장하고 팔로우"


def spring(t: float, delay: float = 0.0, settle: float = 0.45, zeta: float = 0.5) -> float:
    """0 → 1 로 가는 감쇠 스프링 (1 을 살짝 넘었다가 돌아옴). t·delay·settle 은 초."""
    t -= delay
    if t <= 0:
        return 0.0
    w = 2 * math.pi / (settle * 0.9)
    wd = w * math.sqrt(1 - zeta ** 2)
    return 1 - math.exp(-zeta * w * t) * (math.cos(wd * t) + zeta * w / wd * math.sin(wd * t))


# ---------------------------------------------------------------- 그리기 도우미

def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(path), size)
    except Exception:
        return ImageFont.load_default()


def _text_sprite(text: str, font, fill=(255, 255, 255, 255), stroke=0, max_w: int = 10_000) -> Image.Image:
    while True:
        box = font.getbbox(text, stroke_width=stroke)
        if box[2] - box[0] <= max_w or len(text) <= 4:
            break
        text = text[:-2].rstrip() + "…"
    w, h = box[2] - box[0] + 2 * stroke + 8, box[3] - box[1] + 2 * stroke + 8
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((4 + stroke - box[0], 4 + stroke - box[1]), text, font=font, fill=fill,
                            stroke_width=stroke, stroke_fill=(0, 0, 0, 200))
    return im


def _star_poly(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    pts = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rr = r if k % 2 == 0 else r * 0.45
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    return pts


def _star_sprite(size: int, fill_frac: float) -> Image.Image:
    s = size * 4  # 4배로 그려 줄이면 테두리가 매끈함
    base = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    poly = _star_poly(s / 2, s / 2 + s * 0.04, s * 0.48)
    d.polygon(poly, fill=(255, 255, 255, 70))
    if fill_frac > 0:
        full = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ImageDraw.Draw(full).polygon(poly, fill=(*YELLOW, 255))
        cut = int(s * min(1.0, fill_frac))
        base.alpha_composite(full.crop((0, 0, cut, s)), (0, 0))
    return base.resize((size, size), Image.LANCZOS)


def _pill_sprite(text: str, font, pad_x: int, pad_y: int) -> Image.Image:
    t = _text_sprite(text, font, fill=(20, 20, 20, 255))
    w, h = t.width + 2 * pad_x, t.height + 2 * pad_y
    s = 3
    big = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=h * s // 2, fill=(*YELLOW, 255))
    im = big.resize((w, h), Image.LANCZOS)
    im.alpha_composite(t, (pad_x, pad_y))
    return im


def _place(frame: Image.Image, sprite: Image.Image, cx: float, cy: float, scale: float = 1.0,
           alpha: float = 1.0) -> None:
    if scale <= 0.02 or alpha <= 0.01:
        return
    sp = sprite
    if abs(scale - 1) > 1e-3:
        sp = sprite.resize((max(1, int(sprite.width * scale)), max(1, int(sprite.height * scale))), Image.BILINEAR)
    if alpha < 0.999:
        sp = sp.copy()
        sp.putalpha(sp.getchannel("A").point(lambda a: int(a * alpha)))
    frame.alpha_composite(sp, (int(cx - sp.width / 2), int(cy - sp.height / 2)))


# ---------------------------------------------------------------- 내장 렌더러

def render_builtin(info: OutroInfo, bg_image: Path, out: Path, cv: Canvas, seconds: float, font_file: Path,
                   crf: int = 18, preset: str = "veryfast") -> Path:
    W, H = cv.w, cv.h
    u = min(W, H) / 1080  # 크기 단위 (세로 1080 폭 기준)
    n = int(round(seconds * FPS))

    bg = Image.open(bg_image).convert("RGB")
    sc = max(W / bg.width, H / bg.height)
    bg = bg.resize((max(W, int(bg.width * sc)), max(H, int(bg.height * sc))), Image.LANCZOS)
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    bg = bg.filter(ImageFilter.GaussianBlur(28 * u)).point(lambda v: int(v * 0.5)).convert("RGBA")

    title_font = _font(font_file, int(92 * u))
    small_font = _font(font_file, int(50 * u))
    cta_font = _font(font_file, int(56 * u))
    num_font = _font(font_file, int(58 * u))

    title = _text_sprite(info.title, title_font, stroke=int(3 * u), max_w=int(W * 0.86))
    star_size = int(96 * u)
    stars = []
    if info.rating is not None:
        r = max(0.0, min(5.0, float(info.rating)))
        stars = [_star_sprite(star_size, max(0.0, min(1.0, r - k))) for k in range(5)]
        rating_txt = _text_sprite(f"{r:g}", num_font, fill=(*YELLOW, 255))
    line = " · ".join(x for x in (info.price, info.verdict) if x)
    sub = _text_sprite(line, small_font, max_w=int(W * 0.86)) if line else None
    cta = _pill_sprite(info.cta, cta_font, int(46 * u), int(22 * u)) if info.cta else None

    # 세로 배치 (요소 수에 따라 가운데 정렬)
    rows = [("title", title.height)]
    if stars:
        rows.append(("stars", star_size))
    if sub:
        rows.append(("sub", sub.height))
    if cta:
        rows.append(("cta", cta.height))
    gap = 46 * u
    block = sum(h for _, h in rows) + gap * (len(rows) - 1)
    y = (H * (0.44 if cv.vertical else 0.48)) - block / 2
    ys = {}
    for name, h in rows:
        ys[name] = y + h / 2
        y += h + gap

    proc = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0", "-frames:v", str(n), "-c:v", "libx264",
         "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", str(out)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(n):
            t = f / FPS
            fr = bg.copy()
            p = spring(t, 0.05)
            _place(fr, title, W / 2, ys["title"] + (1 - p) * 30 * u, 0.6 + 0.4 * p, min(1.0, p * 1.6))
            if stars:
                total_w = 5 * star_size + 4 * 14 * u + 24 * u + rating_txt.width
                x0 = W / 2 - total_w / 2 + star_size / 2
                for k, st in enumerate(stars):
                    q = spring(t, 0.28 + 0.07 * k, 0.38, 0.42)
                    _place(fr, st, x0 + k * (star_size + 14 * u), ys["stars"], q, min(1.0, q * 2))
                q = spring(t, 0.28 + 0.07 * 5, 0.4)
                _place(fr, rating_txt, x0 + 4 * (star_size + 14 * u) + star_size / 2 + 24 * u + rating_txt.width / 2,
                       ys["stars"], 0.7 + 0.3 * q, min(1.0, q * 2))
            if sub:
                q = spring(t, 0.55, 0.5, 0.7)
                _place(fr, sub, W / 2, ys["sub"] + (1 - q) * 60 * u, 1.0, min(1.0, q * 1.5))
            if cta:
                q = spring(t, 0.8, 0.42, 0.38)
                pulse = 1 + 0.035 * math.sin(max(0.0, t - 1.4) * 2 * math.pi * 1.4) if t > 1.4 else 1.0
                _place(fr, cta, W / 2, ys["cta"], q * pulse, min(1.0, q * 2))
            proc.stdin.write(fr.convert("RGB").tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        if proc.wait() != 0:
            raise ff.FFmpegError(f"엔딩 카드 인코딩 실패: {err[-300:]}")
    finally:
        if proc.poll() is None:
            proc.kill()
    return out


# ---------------------------------------------------------------- Remotion (선택)

def remotion_ready() -> bool:
    return shutil.which("npx") is not None and (MOTION_DIR / "node_modules" / "remotion").is_dir()


def _browser() -> str | None:
    for env in ("REMOTION_BROWSER", "CHROME_PATH"):
        if os.environ.get(env) and Path(os.environ[env]).exists():
            return os.environ[env]
    base = Path("/opt/pw-browsers")  # 클라우드 세션에 미리 설치된 Playwright 브라우저
    if base.is_dir():
        for pat in ("chromium_headless_shell*/chrome-headless-shell*/chrome-headless-shell",
                    "chromium-*/chrome-linux*/chrome"):
            for p in sorted(base.glob(pat)):
                return str(p)
    return None  # 없으면 Remotion 이 알아서 내려받는다


def render_remotion(info: OutroInfo, bg_image: Path, out: Path, cv: Canvas, seconds: float, font_file: Path,
                    crf: int = 18, log=print) -> Path:
    pub = out.parent / "_remotion_public"
    pub.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bg_image, pub / "bg.jpg")
    shutil.copy2(font_file, pub / ("font" + font_file.suffix))
    props = {**asdict(info), "width": cv.w, "height": cv.h, "fps": FPS,
             "durationInFrames": int(round(seconds * FPS)), "font": "font" + font_file.suffix, "bg": "bg.jpg"}
    props_file = out.parent / "outro_props.json"
    props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    cmd = ["npx", "remotion", "render", "src/index.ts", "Outro", str(out.resolve()),
           f"--props={props_file.resolve()}", f"--public-dir={pub.resolve()}", f"--crf={crf}",
           "--log=error", "--concurrency=2", "--pixel-format=yuv420p"]
    b = _browser()
    if b:
        cmd.append(f"--browser-executable={b}")
    log("엔딩 카드: Remotion 으로 렌더 중…")
    proc = subprocess.run(cmd, cwd=str(MOTION_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError((proc.stderr or proc.stdout).decode("utf-8", "replace")[-400:])
    return out


def render_outro(info: OutroInfo, bg_image: Path, out: Path, cv: Canvas, seconds: float, font_file: Path,
                 engine: str = "on", quality: str = "final", log=print) -> Path:
    crf = 18 if quality == "final" else 24
    if engine == "remotion":
        if remotion_ready():
            try:
                return render_remotion(info, bg_image, out, cv, seconds, font_file, crf, log)
            except Exception as e:
                log(f"⚠ Remotion 렌더 실패 → 내장 엔딩 카드로 만듭니다 ({str(e).strip()[:160]})")
        else:
            log("⚠ Remotion 이 준비되지 않아(review-reels/motion 에서 npm install 필요) 내장 엔딩 카드로 만듭니다.")
    return render_builtin(info, bg_image, out, cv, seconds, font_file, crf,
                          "veryfast" if quality == "final" else "ultrafast")
