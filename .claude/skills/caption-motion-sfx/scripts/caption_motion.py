"""자막 애니메이션 70종. 자막 한 줄에 움직임을 입혀 ASS 줄 목록을 돌려준다. 글꼴·색·위치는 부르는 쪽(apply.py)이 정한다."""
import math, os, random, re, shutil, subprocess, sys, tempfile

VW, VH = 1080, 1920
POINT = "&H0033D6FF"
WHITE = "&H00FFFFFF"
def header():
    return """[Script Info]
PlayResX: %d
PlayResY: %d
YCbCr Matrix: None
ScaledBorderAndShadow: yes
WrapStyle: 2
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: D,Arial,50,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" % (VW, VH)


NAMES = {
    "없음": "none", "움직임 없음": "none",
    "페이드": "fade", "팝": "pop", "슬라이드": "slide", "슬라이드 업": "slide", "타자": "type",
    "글자 웨이브": "wave", "웨이브": "wave", "블러 선명": "blur", "컬러 채우기": "fill", "색 채우기": "fill",
    "스와이프": "swipe", "3D 뒤집기": "flip", "뒤집기": "flip", "쾅 착지": "slam",
    "형광펜": "highlight", "글리치": "glitch", "흔들기": "shake", "글자 팝": "charpop", "네온 깜빡임": "neon", "네온": "neon",
    "바운스": "bounce", "회전 등장": "spin", "회전": "spin", "글자 모으기": "gather", "젤리": "jelly", "박스 펼치기": "boxopen",
    "단어씩 등장": "word", "단어": "word", "글자 해독": "scramble", "스크램블": "scramble", "빛 반사": "shine", "반짝 지나가기": "shine",
    "반반 합체": "split", "두근두근": "heartbeat", "하트비트": "heartbeat", "글자 낙하": "drop", "윤곽 채우기": "outline", "테두리 채우기": "outline",
    "마스크 리빌": "reveal", "솟아오르기": "reveal", "말풍선": "bubble", "흩어지며 퇴장": "scatter", "흩어지기": "scatter",
    "자간 모으기": "spacing", "밑줄 긋기": "underline", "밑줄": "underline", "줌 블러": "zoom", "줌 인": "zoom",
    "도미노 뒤집기": "domino", "도미노": "domino", "입체 그림자": "shadow3d", "롱 섀도": "shadow3d", "단어 강조": "emphasis", "강조": "emphasis",
    "스포트라이트": "spotlight", "박스 그리기": "boxdraw", "테두리 그리기": "boxdraw", "둥실둥실": "float", "둥둥": "float",
    "지우며 퇴장": "wipeout", "지우개": "wipeout",
    "잔상 슬라이드": "trail", "잔상": "trail", "도장 쾅": "stamp", "도장": "stamp", "그라데이션 흐름": "gradient", "그라데이션": "gradient",
    "대롱대롱": "swing", "진자": "swing", "박스 스윕": "sweep", "반짝이 터짐": "sparkle", "반짝이": "sparkle",
    "물결 출렁": "ripple", "출렁": "ripple", "취소선 긋기": "strike", "취소선": "strike", "슬롯 롤링": "slot", "슬롯": "slot",
    "빨려들며 퇴장": "suck", "빨려들기": "suck",
    "줌 아웃": "shrink", "가로 열림": "openh", "글자 페이드": "charfade", "메아리": "echo", "단어 밀어오기": "wordslide",
    "꾸물꾸물": "wiggle", "서서히 확대": "slowzoom", "낙서 동그라미": "doodlecircle", "고무줄": "rubber", "떠오르며 퇴장": "fadeup",
    "세로 펼침": "stretchy", "랜덤 등장": "randomfade", "흐물흐물": "melt", "커지며 퇴장": "zoomout", "낙서 밑줄": "squiggle",
    "숨쉬기": "breathe", "펜으로 쓰기": "penwrite", "세로 열림": "openv", "낙서 강조선": "doodlemarks", "흐려지며 퇴장": "blurout",
}
ALL = ["none", "fade", "pop", "slide", "type", "wave", "blur", "fill", "swipe", "flip", "slam",
       "highlight", "glitch", "shake", "charpop", "neon",
       "bounce", "spin", "gather", "jelly", "boxopen",
       "word", "scramble", "shine", "split", "heartbeat", "drop", "outline", "reveal", "bubble", "scatter",
       "spacing", "underline", "zoom", "domino", "shadow3d", "emphasis", "spotlight", "boxdraw", "float", "wipeout",
       "trail", "stamp", "gradient", "swing", "sweep", "sparkle", "ripple", "strike", "slot", "suck",
       "shrink", "openh", "charfade", "echo", "wordslide", "wiggle", "slowzoom", "doodlecircle", "rubber", "fadeup",
       "stretchy", "randomfade", "melt", "zoomout", "squiggle", "breathe", "penwrite", "openv", "doodlemarks", "blurout"]
KOR = {v: k for k, v in reversed(list(NAMES.items()))}


def ts(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def ass_color(c):
    """'#FFD633' 또는 '&H0096FF73' → ASS 색 (&H00BBGGRR)"""
    if c is None:
        return POINT
    c = c.strip()
    if c.startswith("&H"):
        return c if len(c) == 10 else "&H00" + c[2:].rstrip("&")[-6:]
    c = c.lstrip("#")
    return f"&H00{c[4:6]}{c[2:4]}{c[0:2]}".upper()


def _plain(text):
    return re.sub(r"\{[^}]*\}", "", text)


def _chars(text):
    """글자 층 text → [(글자, 그 글자에 걸린 색 태그 문자열)]"""
    out, cur, i = [], "", 0
    while i < len(text):
        if text[i] == "{":
            j = text.index("}", i)
            m = re.findall(r"\\1c&H[0-9A-Fa-f]+&", text[i:j])
            if m:
                cur = m[-1]
            i = j + 1
            continue
        out.append((text[i], cur)); i += 1
    return out


def _alpha(tags, default="00"):
    m = re.findall(r"\\1a&H([0-9A-Fa-f]{2})&", tags)
    return m[-1].upper() if m else default


def _alpha3(tags, default=None):
    m = re.findall(r"\\3a&H([0-9A-Fa-f]{2})&", tags)
    return m[-1].upper() if m else (default or _alpha(tags))


def _c1(tags, default=WHITE):
    m = re.findall(r"\\1c(&H[0-9A-Fa-f]+)&?", tags)
    return m[-1] if m else default


def _num(tags, key, default):
    m = re.findall(r"\\" + key + r"([0-9.]+)", tags)
    return float(m[-1]) if m else default


def _fa(tags, p):
    """프레임별 줄에서 서서히 보이게: p=0 안 보임 → 1 원래 불투명도 (그림자 층의 옅은 알파를 지킴, \\alpha 쓰면 그림자가 진해짐)"""
    a1, a3 = int(_alpha(tags), 16), int(_alpha3(tags), 16)
    f = lambda a: "%02X" % int(round(a + (255 - a) * (1 - max(0.0, min(1.0, p)))))
    return rf"\1a&H{f(a1)}&\3a&H{f(a3)}&"


def _blur(tags, default=0.0):
    m = re.findall(r"\\blur([0-9.]+)", tags)
    return float(m[-1]) if m else default


def _pos(base):
    m = re.search(r"\\pos\(([-0-9.]+),([-0-9.]+)\)", base)
    if not m:
        raise ValueError("base에 \\pos(x,y)가 있어야 해요")
    return float(m.group(1)), float(m.group(2))


def _repos(base, x, y):
    return re.sub(r"\\pos\([^)]*\)", rf"\\pos({x:.1f},{y:.1f})", base, count=1)


_boxes = {}


def ink_box(base, text, fontsdir, tmp=None):
    """글씨가 실제로 차지하는 영역 (x0, y0, x1, y1): 한 번 그려서 잰다"""
    k = (VW, VH, base, text, fontsdir)
    if k in _boxes:
        return _boxes[k]
    line = header() + f"Dialogue: 0,0:00:00.00,0:00:01.00,D,,0,0,0,,{{{base}\\bord0\\shad0\\blur0\\1c&H000000&\\1a&H00&}}{text}\n"
    raw = render_gray(line, fontsdir).translate(bytes([1] * 128 + [0] * 128))
    x0, y0, x1, y1 = VW, None, 0, 0
    for r in range(VH):
        row = raw[r * VW:(r + 1) * VW]
        a = row.find(1)
        if a >= 0:
            y0 = r if y0 is None else y0
            y1 = r + 1; x0 = min(x0, a); x1 = max(x1, row.rfind(1) + 1)
    if y0 is None:
        raise ValueError(f"글자가 화면에 안 보여요: {text!r} (글꼴에 없는 글자이거나 위치가 화면 밖)")
    _boxes[k] = (x0, y0, x1, y1)
    return _boxes[k]


def ff_path(p):
    """ffmpeg 필터 안에 쓰는 파일 경로 (윈도우 C:\\ 포함)"""
    return "'" + os.path.abspath(p).replace("\\", "/").replace(":", r"\:") + "'"


def render_gray(ass_text, fontsdir):
    d = tempfile.mkdtemp()
    try:
        a = os.path.join(d, "m.ass"); open(a, "w", encoding="utf-8").write(ass_text)
        vf = "ass=" + ff_path(a) + (":fontsdir=" + ff_path(fontsdir) if fontsdir else "") + ",format=gray"
        return subprocess.run([ffmpeg(), "-v", "error", "-f", "lavfi", "-i", f"color=white:s={VW}x{VH}:d=1", "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    finally:
        shutil.rmtree(d, ignore_errors=True)


_ff = None


def ffmpeg():
    """자막을 그릴 수 있는(libass가 든) ffmpeg 찾기"""
    global _ff
    if _ff:
        return _ff
    for c in [os.environ.get("FFMPEG"), "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg", "/usr/local/opt/ffmpeg-full/bin/ffmpeg", shutil.which("ffmpeg")]:
        if c and (os.path.exists(c) or shutil.which(c)):
            r = subprocess.run([c, "-hide_banner", "-filters"], capture_output=True, text=True, encoding="utf-8", errors="ignore")
            if re.search(r"^ *[A-Z.|]+ +ass +", r.stdout, re.M):
                _ff = c
                return c
    raise SystemExit("자막을 그릴 수 있는 ffmpeg가 없어요. 맥: brew install ffmpeg-full / 윈도우: winget install Gyan.FFmpeg / 리눅스: apt install ffmpeg")


def _places(base, chars, groups, fontsdir, x, y):
    """글자(또는 단어) 묶음마다 줄 안에서의 가운데 자리 → [(본문, 색 뺀 글자, fx, fy)]"""
    tmp, out = tempfile.mkdtemp(), []
    for g in groups:
        masked = "".join(("{\\1a&H00&}" + cc) if j in g else ("{\\1a&HFF&}" + cc) for j, (cc, _) in enumerate(chars))
        lx0, ly0, lx1, ly1 = ink_box(base, masked, fontsdir, tmp)
        alone = "".join(chars[j][0] for j in g)
        sx0, sy0, sx1, sy1 = ink_box(base, alone, fontsdir, tmp)
        body, cur = "", None
        for j in g:
            if chars[j][1] != cur and chars[j][1]:
                body += "{" + chars[j][1] + "}"; cur = chars[j][1]
            body += chars[j][0]
        out.append((body, alone, x + (lx0 + lx1 - sx0 - sx1) / 2, y + (ly0 + ly1 - sy0 - sy1) / 2))
    shutil.rmtree(tmp, ignore_errors=True)
    return out


def _dir(d, choices, default):
    if not d:
        return default
    d = str(d).strip().replace("으로", "").replace("로", "").replace("쪽", "쪽")
    table = {"위": "up", "up": "up", "아래": "down", "down": "down", "왼쪽": "left", "left": "left", "왼": "left",
             "오른쪽": "right", "right": "right", "오른": "right", "좌우": "lr", "lr": "lr", "상하": "ud", "위아래": "ud", "ud": "ud"}
    v = table.get(d, d)
    if v not in choices:
        raise ValueError(f"방향은 {choices} 중 하나: {d}")
    return v


def _circle(cx, cy, r):
    k = 0.5523 * r
    p = [(cx - r, cy), (cx - r, cy - k), (cx - k, cy - r), (cx, cy - r), (cx + k, cy - r), (cx + r, cy - k), (cx + r, cy),
         (cx + r, cy + k), (cx + k, cy + r), (cx, cy + r), (cx - k, cy + r), (cx - r, cy + k), (cx - r, cy)]
    f = lambda q: f"{q[0]:.0f} {q[1]:.0f}"
    return f"m {f(p[0])} b " + " ".join(f(q) for q in p[1:4]) + " b " + " ".join(f(q) for q in p[4:7]) + \
        " b " + " ".join(f(q) for q in p[7:10]) + " b " + " ".join(f(q) for q in p[10:13])


def _mix(col, w):
    """흰색 → col 사이 색 (w=0 흰색, 1 col)"""
    b, g, r = int(col[4:6], 16), int(col[6:8], 16), int(col[8:10], 16)
    f = lambda c: int(round(255 + (c - 255) * max(0.0, min(1.0, w))))
    return f"&H00{f(b):02X}{f(g):02X}{f(r):02X}"


def _rect(a, b, c, d):
    return f"m {a:.0f} {b:.0f} l {c:.0f} {b:.0f} {c:.0f} {d:.0f} {a:.0f} {d:.0f} "


def events(effect, s, e, base, sh, fr, text, *, direction=None, color=None, layers=(0, 1), fontsdir=None, seed=7, key=None):
    """효과 하나를 입힌 Dialogue 줄 목록. s·e는 초, base에는 \\pos(x,y)가 들어 있어야 한다"""
    eff = NAMES.get(effect, effect)
    if eff not in ALL:
        raise ValueError(f"모르는 효과: {effect}")
    L0, L1 = layers

    rainbow = isinstance(color, str) and color.strip().lower() in ("rainbow", "무지개")
    col = ass_color("#FFD633" if rainbow else color)
    RAINBOW = [ass_color(h) for h in ("#FF7373", "#FFB973", "#FFEC73", "#FFD633", "#73B9FF", "#B973FF", "#FF73B9")]
    plain = _plain(text)
    x, y = _pos(base)
    D = lambda L, t0, t1, tags, body: f"Dialogue: {L},{ts(t0)},{ts(t1)},D,,0,0,0,,{{{tags}}}{body}"
    simple = lambda extra, b=base: [D(L0, s, e, b + sh + extra, plain), D(L1, s, e, b + fr + extra, text)]

    if eff == "none":
        return simple("")
    if eff == "fade":
        return simple(r"\fad(500,300)")
    if eff == "pop":
        return simple(r"\fscx0\fscy0\t(0,170,\fscx118\fscy118)\t(170,300,\fscx100\fscy100)\fad(0,150)")
    if eff == "slam":
        return simple(r"\fscx140\fscy140\t(0,150,\fscx100\fscy100)\t(150,200,\frz4)\t(200,250,\frz-4)\t(250,300,\frz2.5)\t(300,360,\frz0)\fad(80,150)")
    if eff == "flip":
        d = _dir(direction, ("lr", "ud"), "lr")
        return simple(r"\fscx0\t(0,420,0.6,\fscx100)\fad(120,150)" if d == "lr" else r"\frx90\t(0,420,0.6,\frx0)\fad(120,150)")
    if eff == "slide":
        d = _dir(direction, ("up", "down", "left", "right"), "up")
        dx, dy = {"up": (0, 150), "down": (0, -150), "left": (150, 0), "right": (-150, 0)}[d]
        b = re.sub(r"\\pos\([^)]*\)", "", base, count=1)
        return simple(rf"\move({x + dx:.0f},{y + dy:.0f},{x:.0f},{y:.0f},0,380)\fad(180,150)", b)
    if eff == "blur":
        return [D(L0, s, e, base + sh + rf"\fscx108\fscy108\t(0,450,\fscx100\fscy100)\fad(300,150)\blur22\t(0,450,\blur{_blur(sh, 0.5)})", plain),
                D(L1, s, e, base + fr + rf"\fscx108\fscy108\t(0,450,\fscx100\fscy100)\fad(300,150)\blur22\t(0,450,\blur{_blur(fr, 0.3)})", text)]
    if eff == "fill":
        kar = r"{\k25}" + "".join(("{\\kf7}" + c) if c != " " else " " for c in plain)
        return [D(L0, s, e, base + sh + r"\fad(150,150)", plain),
                D(L1, s, e, base + fr + rf"\1c{col}\2c{WHITE}\fad(150,150)", kar)]
    if eff == "swipe":
        d = _dir(direction, ("up", "down", "left", "right"), "right")
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        x0, y0, x1, y1 = x0 - 20, y0 - 20, x1 + 20, y1 + 20
        a, b = {"right": ((x0, y0, x0, y1), (x0, y0, x1, y1)), "left": ((x1, y0, x1, y1), (x0, y0, x1, y1)),
                "down": ((x0, y0, x1, y0), (x0, y0, x1, y1)), "up": ((x0, y1, x1, y1), (x0, y0, x1, y1))}[d]
        return simple(rf"\clip({a[0]},{a[1]},{a[2]},{a[3]})\t(0,420,0.6,\clip({b[0]},{b[1]},{b[2]},{b[3]}))\fad(0,150)")
    if eff == "highlight":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        x0, x1 = x0 - 14, x1 + 14
        bt, bb = int(y0 + (y1 - y0) * 0.38), y1 + 8
        bar = D(L0, s, e, rf"\an7\pos(0,0)\1c{col}\1a&H40&\bord0\shad0\blur0\clip({x0},0,{x0},{VH})\t(150,600,0.7,\clip({x0},0,{x1},{VH}))\fad(0,150)\p1",
                f"m {x0} {bt} l {x1} {bt} {x1} {bb} {x0} {bb}{{\\p0}}")
        return [bar] + simple(r"\fad(120,150)")
    if eff == "neon":
        fl = r"\alpha&HFF&\t(80,80,\alpha&H00&)\t(140,140,\alpha&HFF&)\t(220,220,\alpha&H00&)\t(260,260,\alpha&HFF&)\t(330,330,\alpha&H40&)\t(380,380,\alpha&HFF&)\t(430,430,\alpha&H00&)"
        return [D(L0, s, e, base + rf"\1c{col}\3c{col}\bord7\blur9\shad0{fl}\fad(0,150)", plain),
                D(L1, s, e, base + fr + fl + r"\fad(0,150)", text)]

    if eff == "spin":
        return simple(r"\fscx0\fscy0\frz-200\t(0,450,2.5,\fscx100\fscy100)\t(0,450,0.4,\frz0)\fad(100,150)")
    if eff == "jelly":
        return simple(r"\fscx40\fscy160\t(0,140,\fscx125\fscy80)\t(140,260,\fscx92\fscy110)\t(260,360,\fscx104\fscy97)\t(360,450,\fscx100\fscy100)\fad(80,150)")
    if eff == "boxopen":
        bc = ass_color(color) if color else "&H00111111"
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        x0, y0, x1, y1 = x0 - 30, y0 - 18, x1 + 30, y1 + 18
        cx = (x0 + x1) // 2
        box = D(L0, s, e, rf"\an7\pos(0,0)\1c{bc}\bord0\shad0\blur0\clip({cx},{y0},{cx},{y1})\t(0,280,0.5,\clip({x0},{y0},{x1},{y1}))\fad(0,150)\p1",
                f"m {x0} {y0} l {x1} {y0} {x1} {y1} {x0} {y1}{{\\p0}}")
        return [box, D(L0, s + 0.22, e, base + sh + r"\fad(160,150)", plain), D(L1, s + 0.22, e, base + fr + r"\fad(160,150)", text)]


    if eff == "stamp":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        w, h = (x1 - x0) + 56, (y1 - y0) + 40
        an = r"\fscx180\fscy180\t(0,180,0.6,\fscx100\fscy100)\frz-6\t(180,230,\frz-3.5)\t(230,290,\frz-7.5)\t(290,350,\frz-6)\fad(100,150)"
        box = D(L0, s, e, rf"\an5\pos({(x0 + x1) / 2:.1f},{(y0 + y1) / 2:.1f})\1a&HFF&\3c{col}\bord5\shad0\blur0.6" + an + r"\p1",
                _rect(0, 0, w, h) + "{\\p0}")
        dark = re.sub(r"\{\\1c&H[0-9A-Fa-f]+&?\}", "", text)
        return [box, D(L0, s, e, base + sh + an, plain), D(L1, s, e, base + fr + rf"\1c{col}" + an, dark)]
    if eff == "swing":
        return simple(rf"\org({x:.0f},{y - 260:.0f})\frz8\t(0,320,\frz-6)\t(320,640,\frz4)\t(640,940,\frz-2.2)\t(940,1240,\frz1)\t(1240,1500,\frz0)\fad(150,150)")
    if eff == "sweep":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        X0, Y0, X1, Y1 = x0 - 18, y0 - 14, x1 + 18, y1 + 14
        box = D(L1, s, s + 0.55, rf"\an7\pos(0,0)\1c{col}\bord0\shad0\clip({X0},0,{X0},{VH})\t(0,250,0.6,\clip({X0},0,{X1},{VH}))\t(260,520,1.6,\clip({X1},0,{X1},{VH}))\p1",
                _rect(X0, Y0, X1, Y1) + "{\\p0}")
        return [D(L0, s + 0.25, e, base + sh + r"\fad(0,150)", plain), D(L1, s + 0.25, e, base + fr + r"\fad(0,150)", text), box]
    if eff == "sparkle":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        cx, cy, rw, rh = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + 30, (y1 - y0) / 2 + 34
        star = "m 22 0 l 27 17 44 22 27 27 22 44 17 27 0 22 17 17{\\p0}"
        out = simple(r"\fscx80\fscy80\t(0,160,\fscx100\fscy100)\fad(120,150)")
        rnd = random.Random(seed)
        for k in range(8):
            th = -math.pi + k * (2 * math.pi / 8) + 0.2
            px, py = cx + rw * math.cos(th), min(cy + rh * math.sin(th), y1 + 4)
            dx, dy = 34 * math.cos(th), min(34 * math.sin(th), 4)
            sc = rnd.uniform(70, 120); d0 = int(k % 3 * 40)
            c_ = col if k % 2 == 0 else WHITE
            out.append(D(L1, s + d0 / 1000, s + d0 / 1000 + 0.6, rf"\an5\move({px:.0f},{py:.0f},{px + dx:.0f},{py + dy:.0f},0,500)\1c{c_}\bord0\shad0\blur0.6"
                         rf"\fscx0\fscy0\frz{rnd.uniform(-30, 30):.0f}\t(0,160,\fscx{sc:.0f}\fscy{sc:.0f})\t(320,560,\fscx0\fscy0)\p1", star))
        return out
    if eff == "strike":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        ym = (y0 + y1) / 2 + 3
        line = D(L1, s, e, rf"\an7\pos(0,0)\1c{col}\bord0\shad0\blur0.5\clip({x0 - 12},0,{x0 - 12},{VH})\t(300,600,0.6,\clip({x0 - 12},0,{x1 + 12},{VH}))\fad(0,150)\p1",
                 _rect(x0 - 12, ym - 5, x1 + 12, ym + 5) + "{\\p0}")
        return [D(L0, s, e, base + sh + r"\fad(150,150)\t(600,760,\1a&HE8&\3a&HE8&)", plain),
                D(L1, s, e, base + fr + r"\fad(150,150)\t(600,760,\1a&H70&\3a&H70&)", text), line]
    if eff == "suck":
        t_ = r"\fad(150,0)\t(1000,1400,\fscx0\fscy0)\t(1000,1400,3,\frz-160)"
        return [D(L0, s, s + 1.42, base + sh + t_, plain), D(L1, s, s + 1.42, base + fr + t_, text)]

    if eff == "spacing":
        m = re.findall(r"\\fsp(-?[0-9.]+)", base); f0 = float(m[-1]) if m else 0.0
        return simple(rf"\fsp{f0 + 32:.1f}\t(0,520,0.45,\fsp{f0:g})\fad(220,150)")
    if eff == "zoom":
        z = r"\fscx200\fscy200\t(0,380,0.5,\fscx100\fscy100)\fad(250,150)\blur14"
        return [D(L0, s, e, base + sh + z + rf"\t(0,380,\blur{_blur(sh, 0.5)})", plain),
                D(L1, s, e, base + fr + z + rf"\t(0,380,\blur{_blur(fr, 0.3)})", text)]
    if eff == "underline":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        bar = D(L0, s, e, rf"\an7\pos(0,0)\1c{col}\bord0\shad0\blur0.5\clip({x0},0,{x0},{VH})\t(200,560,0.6,\clip({x0},0,{x1},{VH}))\fad(0,150)\p1",
                _rect(x0, y1 + 12, x1, y1 + 20) + "{\\p0}")
        return simple(r"\fad(150,150)") + [bar]
    if eff == "shadow3d":
        N, STEP = 10, 1.3
        b = re.sub(r"\\pos\([^)]*\)", "", base, count=1)
        bb, gg, rr = int(col[4:6], 16), int(col[6:8], 16), int(col[8:10], 16)
        cps = []
        for k in range(N, 0, -1):
            f = 1 - 0.4 * k / N
            ck = f"&H00{int(bb * f):02X}{int(gg * f):02X}{int(rr * f):02X}"
            cps.append(D(L0, s + 0.15, e, b + rf"\move({x:.0f},{y:.0f},{x + k * STEP:.1f},{y + k * STEP:.1f},0,300)\1c{ck}\3c{ck}\1a&H00&\3a&H00&\bord1.5\shad0\blur0\fad(0,150)", plain))
        return [D(L0, s, e, base + sh + r"\fad(150,150)", plain)] + cps + [D(L1, s, e, base + fr + r"\fad(150,150)", text)]
    if eff == "spotlight":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        END, cy = 0.95, (y0 + y1) / 2
        out = [D(L1, s, s + END, base + fr + r"\1a&HC8&\3a&HC8&\fad(150,0)", text)]
        for i in range(int(round(END * 30))):
            t0, t1, u = s + i / 30, s + (i + 1) / 30, i / 30
            m_ = min(1.0, max(0.0, (u - 0.1) / 0.6)); m_ = m_ * m_ * (3 - 2 * m_)
            cx, r = x0 - 60 + (x1 - x0 + 120) * m_, 110
            if u > 0.7:
                g = (u - 0.7) / (END - 0.7); r = 110 + 700 * g * g
            cl = rf"\clip({_circle(cx, cy, r)})"
            out += [D(L0, t0, t1, base + sh + cl, plain), D(L1, t0, t1, base + fr + cl, text)]
        return out + [D(L0, s + END, e, base + sh + r"\fad(0,150)", plain), D(L1, s + END, e, base + fr + r"\fad(0,150)", text)]
    if eff == "boxdraw":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        X0, Y0, X1, Y1, T, LEN = x0 - 26, y0 - 18, x1 + 26, y1 + 18, 5, 0.55
        segs = [((X0, Y0), (X1, Y0)), ((X1, Y0), (X1, Y1)), ((X1, Y1), (X0, Y1)), ((X0, Y1), (X0, Y0))]
        lens = [abs(b_[0] - a_[0]) + abs(b_[1] - a_[1]) for a_, b_ in segs]
        tot = sum(lens)
        def path(p):
            left, out_ = p * tot, ""
            for (a_, b_), L_ in zip(segs, lens):
                if left <= 0: break
                f = min(1.0, left / L_); left -= L_
                ex, ey = a_[0] + (b_[0] - a_[0]) * f, a_[1] + (b_[1] - a_[1]) * f
                out_ += _rect(min(a_[0], ex) - T / 2, min(a_[1], ey) - T / 2, max(a_[0], ex) + T / 2, max(a_[1], ey) + T / 2)
            return out_
        tag = rf"\an7\pos(0,0)\1c{col}\bord0\shad0\blur0.4\p1"
        nf = int(math.ceil(LEN * 30)); out = []
        for i in range(nf):
            out.append(D(L0, s + i / 30, s + (i + 1) / 30, tag, path(min(1.0, (i + 1) / 30 / LEN)) + "{\\p0}"))
        out.append(D(L0, s + nf / 30, e, tag + r"\fad(0,150)", path(1.0) + "{\\p0}"))
        return out + [D(L0, s + 0.25, e, base + sh + r"\fad(200,150)", plain), D(L1, s + 0.25, e, base + fr + r"\fad(200,150)", text)]
    if eff == "wipeout":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        H, W = 1.0, 0.45
        cl = rf"\clip({x0 - 24},0,{VW},{VH})\t({H * 1000:.0f},{(H + W) * 1000:.0f},\clip({x1 + 24},0,{VW},{VH}))\fad(150,0)"
        end = s + H + W + 0.05
        bar = D(L1, s + H, s + H + W, rf"\an7\move({x0 - 29},{y0 - 14},{x1 + 19},{y0 - 14},0,{W * 1000:.0f})\1c{col}\bord0\shad0\blur0.6\p1",
                _rect(0, 0, 10, (y1 - y0) + 28) + "{\\p0}")
        return [D(L0, s, end, base + sh + cl, plain), D(L1, s, end, base + fr + cl, text), bar]

    if eff == "heartbeat":
        return simple(r"\fscx0\fscy0\t(0,180,\fscx106\fscy106)\t(180,260,\fscx100\fscy100)"
                      r"\t(480,560,\fscx110\fscy110)\t(560,660,\fscx100\fscy100)\t(720,790,\fscx106\fscy106)\t(790,900,\fscx100\fscy100)\fad(0,150)")
    if eff == "outline":
        fa, fb = _alpha(fr), _num(fr, "bord", 2)
        f3 = re.findall(r"\\3c(&H[0-9A-Fa-f]+)&?", fr); f3 = f3[-1] if f3 else "&H222222"
        return [D(L0, s, e, base + sh + rf"\1a&HFF&\3a&HFF&\t(380,700,\1a&H{_alpha(sh)}&\3a&H{_alpha3(sh)}&)\fad(150,150)", plain),
                D(L1, s, e, base + fr + rf"\1a&HFF&\3c{col}\bord{max(3.0, fb * 2):.1f}\t(380,700,\1a&H{fa}&\3c{f3}&\bord{fb:g})\fad(150,150)", text)]
    if eff == "shine":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        c0, c1 = rf"\clip({x0 - 150},0,{x0 - 40},{VH})", rf"\clip({x1 + 40},0,{x1 + 150},{VH})"
        mv = rf"{c0}\t(250,800,{c1})\fad(150,150)"
        return [D(L0, s, e, base + sh + r"\fad(150,150)", plain),
                D(L1, s, e, base + rf"\1c{col}\3c{col}\1a&H00&\3a&H00&\bord8\blur8\shad0" + mv, plain),
                D(L1, s, e, base + fr + r"\fad(150,150)", text),
                D(L1, s, e, base + fr + rf"\1c{col}" + mv, plain)]
    if eff == "bubble":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        PX_, PY_, T_ = 30, 24, 28
        w, h = (x1 - x0) + 2 * PX_, (y1 - y0) + 2 * PY_
        r = min(34, h // 2); k = round(r * 0.45); tx = round(w * 0.24)
        path = (f"m {r} 0 l {w - r} 0 b {w - k} 0 {w} {k} {w} {r} l {w} {h - r} b {w} {h - k} {w - k} {h} {w - r} {h} "
                f"l {tx + 36} {h} l {tx - 4} {h + T_} l {tx} {h} l {r} {h} b {k} {h} 0 {h - k} 0 {h - r} l 0 {r} b 0 {k} {k} 0 {r} 0")
        cx, cy = x0 - PX_ + w / 2, y0 - PY_ + (h + T_) / 2
        bub = D(L0, s, e, rf"\an5\pos({cx:.1f},{cy:.1f})\1c{col}\bord0\shad0\blur0.6\fscx0\fscy0\t(0,160,\fscx112\fscy112)\t(160,260,\fscx100\fscy100)\fad(0,150)\p1", path + "{\\p0}")
        dark = re.sub(r"\{\\1c&H[0-9A-Fa-f]+&?\}", "", text)
        return [bub, D(L1, s + 0.12, e, base + fr + r"\1c&H000000&\3c&H000000&\bord0\fscx80\fscy80\t(0,150,\fscx100\fscy100)\fad(100,150)", dark)]

    chars = _chars(text)
    sa = _alpha(sh)
    if eff == "trail":
        d = _dir(direction, ("left", "right"), "left")
        DX, LEN, LAG = 320 * (-1 if d == "left" else 1), 0.42, 0.045
        px = lambda u: x + DX * (1 - min(1.0, max(0.0, u) / LEN)) ** 3
        nf, out = int(math.ceil((LEN + 3 * LAG) * 30)), []
        for i in range(nf):
            t0, t1, u = s + i / 30, s + (i + 1) / 30, i / 30
            for k, ga in ((3, 0xD0), (2, 0xA8), (1, 0x80)):
                gx = px(u - k * LAG)
                if abs(gx - px(u)) < 3: continue
                a_ = "%02X" % int(ga + (255 - ga) * max(0.0, 1 - u / 0.1))
                out.append(D(L0, t0, t1, _repos(base, gx, y) + rf"\1c{col}\3c{col}\1a&H{a_}&\3a&HFF&\bord0\shad0\blur1.5", plain))
            b = _repos(base, px(u), y)
            out += [D(L0, t0, t1, b + sh + _fa(sh, u / 0.1), plain), D(L1, t0, t1, b + fr + _fa(fr, u / 0.1), text)]
        return out + [D(L0, s + nf / 30, e, base + sh + r"\fad(0,150)", plain), D(L1, s + nf / 30, e, base + fr + r"\fad(0,150)", text)]
    if eff == "gradient":
        dur, out, n_ = e - s, [], 0
        idx = {k: o for o, k in enumerate(k for k, (ch, _) in enumerate(chars) if ch != " ")}
        for i in range(int(math.ceil(dur * 30))):
            t0, t1, u = s + i / 30, min(e, s + (i + 1) / 30), i / 30
            p = min(u / 0.15, (dur - u) / 0.15)
            body = "".join(ch if ch == " " else "{" + rf"\1c{_mix(col, (0.5 + 0.5 * math.sin(2 * math.pi * 0.7 * u - idx[k] * 0.55)) ** 1.4)}" + "}" + ch
                           for k, (ch, _) in enumerate(chars))
            out += [D(L0, t0, t1, base + sh + _fa(sh, p), plain), D(L1, t0, t1, base + fr + _fa(fr, p), body)]
        return out
    if eff in ("ripple", "slot"):
        groups = [[k] for k, (ch, _) in enumerate(chars) if ch != " "]
        pl = _places(base, chars, groups, fontsdir, x, y)
        out = []
        if eff == "ripple":
            dur = e - s
            for i in range(int(math.ceil(dur * 30))):
                t0, t1, u = s + i / 30, min(e, s + (i + 1) / 30), i / 30
                p = min(u / 0.2, (dur - u) / 0.15)
                amp = 11 * min(1.0, u / 0.3)
                for o, (body, alone, fx, fy) in enumerate(pl):
                    b = _repos(base, fx, fy + amp * math.sin(2 * math.pi * 1.1 * u - o * 0.6))
                    out += [D(L0, t0, t1, b + sh + _fa(sh, p), alone), D(L1, t0, t1, b + fr + _fa(fr, p), body)]
            return out

        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        H_, rnd = (y1 - y0) + 26, random.Random(seed)
        POOL = "가나다라마바사아자차카타파하꿀템짱뿅덕쿵왕콕탁팡"
        reels = [[None] + [rnd.choice(POOL) for _ in range(5 + o)] for o in range(len(pl))]
        cl = rf"\clip(0,{y0 - 10},{VW},{y1 + 10})"
        T = lambda o: 0.3 + o * 0.07
        nf = int(math.ceil(T(len(pl) - 1) * 30)) + 1
        for i in range(nf):
            t0, t1, u = s + i / 30, s + (i + 1) / 30, i / 30
            for o, (body, alone, fx, fy) in enumerate(pl):
                N = len(reels[o]) - 1
                v = N * (1 - min(1.0, u / T(o))) ** 2
                j = int(v); fr_ = v - j
                for jj, yy in ((j, fy - fr_ * H_), (j + 1, fy + (1 - fr_) * H_)):
                    if jj > N or abs(yy - fy) > H_ - 1: continue
                    g = reels[o][jj]
                    b = _repos(base, fx, yy) + cl
                    if g is None:
                        out += [D(L0, t0, t1, b + sh, alone), D(L1, t0, t1, b + fr, body)]
                    else:
                        out += [D(L0, t0, t1, b + sh, g), D(L1, t0, t1, b + fr + rf"\1c{col}", g)]
        return out + [D(L0, s + nf / 30, e, base + sh + r"\fad(0,150)", plain), D(L1, s + nf / 30, e, base + fr + r"\fad(0,150)", text)]
    if eff == "float":
        dur, out = e - s, []
        for i in range(int(math.ceil(dur * 30))):
            t0, t1, u = s + i / 30, min(e, s + (i + 1) / 30), i / 30
            w = min(1.0, u / 0.3)
            dy = 30 * (1 - w) ** 2 - 12 * math.sin(2 * math.pi * 0.8 * u) * w
            rz = 1.6 * math.sin(2 * math.pi * 0.55 * u + 0.5) * w
            p = min(u / 0.2, (dur - u) / 0.15)
            b = _repos(base, x, y + dy) + rf"\frz{rz:.2f}"
            out += [D(L0, t0, t1, b + sh + _fa(sh, p), plain), D(L1, t0, t1, b + fr + _fa(fr, p), text)]
        return out
    if eff in ("domino", "emphasis"):
        if eff == "domino":
            groups = [[k] for k, (ch, _) in enumerate(chars) if ch != " "]
            out = []
            for o, (body, alone, fx, fy) in enumerate(_places(base, chars, groups, fontsdir, x, y)):
                b = _repos(base, fx, fy) + r"\fry-90\t(0,260,0.6,\fry0)\fad(60,150)"
                out += [D(L0, s + o * 0.06, e, b + sh, alone), D(L1, s + o * 0.06, e, b + fr, body)]
            return out

        groups, g = [], []
        for k, (ch, _) in enumerate(chars):
            if ch == " ":
                if g: groups.append(g); g = []
            else:
                g.append(k)
        if g: groups.append(g)
        pl = _places(base, chars, groups, fontsdir, x, y)
        words = [a for _, a, _, _ in pl]
        ki = (words.index(key) if key in words else int(key) if isinstance(key, int) else max(range(len(words)), key=lambda i: len(words[i])))
        out = []
        for o, (body, alone, fx, fy) in enumerate(pl):
            b = _repos(base, fx, fy)
            if o == ki:
                up = r"\t(300,450,\fscx108\fscy108)\t(450,560,\fscx103\fscy103)"
                out += [D(L0, s, e, b + sh + r"\fad(150,150)" + up, alone),
                        D(L1, s, e, b + fr + r"\fad(150,150)" + up.replace(r"\fscx108\fscy108", rf"\fscx108\fscy108\1c{col}"), alone)]
            else:
                out += [D(L0, s, e, b + sh + r"\fad(150,150)", alone), D(L1, s, e, b + fr + r"\fad(150,150)", body)]
        return out
    F = lambda i: (s + i / 30, s + (i + 1) / 30, i / 30)
    still = lambda t0: [D(L0, t0, e, base + sh + r"\fad(0,150)", plain), D(L1, t0, e, base + fr + r"\fad(0,150)", text)]

    def _stroke(pts, T):
        o_ = ""
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            dx, dy = bx - ax, by - ay; L_ = math.hypot(dx, dy) or 1; nx, ny = -dy / L_ * T / 2, dx / L_ * T / 2
            o_ += f"m {ax + nx:.1f} {ay + ny:.1f} l {bx + nx:.1f} {by + ny:.1f} {bx - nx:.1f} {by - ny:.1f} {ax - nx:.1f} {ay - ny:.1f} "
        return o_
    def _draw(pts, t_start, LEN, T=6):
        tag = rf"\an7\pos(0,0)\1c{col}\3c{col}\bord1.2\shad0\blur0.5\p1"
        nf, o_ = max(1, int(math.ceil(LEN * 30))), []
        for i in range(nf):
            k = max(2, int(round(len(pts) * min(1.0, (i + 1) / nf))))
            o_.append(D(L1, s + t_start + i / 30, s + t_start + (i + 1) / 30, tag, _stroke(pts[:k], T) + "{\\p0}"))
        o_.append(D(L1, s + t_start + nf / 30, e, tag + r"\fad(0,150)", _stroke(pts, T) + "{\\p0}"))
        return o_
    def _words():
        groups, g = [], []
        for k, (ch, _) in enumerate(chars):
            if ch == " ":
                if g: groups.append(g); g = []
            else:
                g.append(k)
        if g: groups.append(g)
        return groups
    one = lambda: [[k] for k, (ch, _) in enumerate(chars) if ch != " "]
    if eff == "shrink":
        return simple(r"\fscx125\fscy125\t(0,420,0.5,\fscx100\fscy100)\fad(250,150)")
    if eff == "slowzoom":
        return simple(rf"\fad(300,150)\t(0,{int((e - s) * 1000)},\fscx108\fscy108)")
    if eff == "stretchy":
        return simple(r"\fscy0\t(0,260,\fscy112)\t(260,380,\fscy100)\fad(100,150)")
    if eff == "rubber":
        return simple(r"\fscx130\fscy75\t(0,120,\fscx90\fscy110)\t(120,230,\fscx106\fscy96)\t(230,330,\fscx98\fscy102)\t(330,420,\fscx100\fscy100)\fad(60,150)")
    if eff == "breathe":
        ms, tg, t0 = int((e - s) * 1000), r"\fad(250,150)", 250
        while t0 + 600 < ms:
            tg += rf"\t({t0},{t0 + 600},0.8,\fscx104\fscy104)\t({t0 + 600},{t0 + 1200},0.8,\fscx100\fscy100)"; t0 += 1200
        return simple(tg)
    if eff in ("openh", "openv"):
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir); x0, y0, x1, y1 = x0 - 20, y0 - 20, x1 + 20, y1 + 20
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        a = (cx, y0, cx, y1) if eff == "openh" else (x0, cy, x1, cy)
        return simple(rf"\clip({a[0]},{a[1]},{a[2]},{a[3]})\t(0,420,0.6,\clip({x0},{y0},{x1},{y1}))\fad(0,150)")
    if eff in ("fadeup", "blurout", "zoomout"):
        if eff == "fadeup":
            b = re.sub(r"\\pos\([^)]*\)", "", base, count=1)
            t_ = rf"\move({x:.0f},{y:.0f},{x:.0f},{y - 70:.0f},1000,1450)\fad(150,0)\t(1000,1450,\1a&HFF&\3a&HFF&)"
            return [D(L0, s, s + 1.47, b + sh + t_, plain), D(L1, s, s + 1.47, b + fr + t_, text)]
        t_ = r"\fad(150,0)\t(1000,1450,\blur16\1a&HFF&\3a&HFF&)" if eff == "blurout" else r"\fad(150,0)\t(1000,1400,0.7,\fscx130\fscy130\1a&HFF&\3a&HFF&)"
        return [D(L0, s, s + 1.47, base + sh + t_, plain), D(L1, s, s + 1.47, base + fr + t_, text)]
    if eff in ("charfade", "randomfade"):
        n_ = len(one()); order = list(range(n_))
        if eff == "randomfade": random.Random(seed).shuffle(order)
        STEP, FD = (0.07, 0.35) if eff == "charfade" else (0.06, 0.3)
        def build(use_col, a1, a3):
            out_, o = "", 0
            for ch, c_ in chars:
                if ch == " ":
                    out_ += " "; continue
                st = int(order[o] * STEP * 1000); o += 1
                out_ += "{" + (c_ if use_col else "") + rf"\1a&HFF&\3a&HFF&\t({st},{st + int(FD * 1000)},\1a&H{a1}&\3a&H{a3}&)" + "}" + ch
            return out_
        return [D(L0, s, e, base + sh + r"\fad(0,150)", build(False, _alpha(sh), _alpha3(sh))),
                D(L1, s, e, base + fr + r"\fad(0,150)", build(True, _alpha(fr), _alpha3(fr)))]
    if eff == "wordslide":
        d = _dir(direction, ("left", "right"), "right")
        pl = _places(base, chars, _words(), fontsdir, x, y)
        GAP, LEN, DX = 0.16, 0.4, 140 * (1 if d == "right" else -1)
        nf, out = int(math.ceil(((len(pl) - 1) * GAP + LEN) * 30)), []
        for i in range(nf):
            t0, t1, u = F(i)
            for o, (body, alone, fx, fy) in enumerate(pl):
                v = (u - o * GAP) / LEN
                if v <= 0: continue
                v = min(1.0, v); q = 1 - (1 - v) ** 3
                b = _repos(base, fx + DX * (1 - q), fy)
                out += [D(L0, t0, t1, b + sh + _fa(sh, v / 0.6), alone), D(L1, t0, t1, b + fr + _fa(fr, v / 0.6), body)]
        return out + still(s + nf / 30)
    if eff == "echo":
        out = simple(r"\fscx90\fscy90\t(0,150,\fscx100\fscy100)\fad(120,150)")
        for rep in (0.05, 0.85):
            for k in range(3):
                st = rep + k * 0.14
                out.append(D(L0, s + st, s + st + 0.56, base + rf"\1a&HFF&\3c&HFFFFFF&\3a&H30&\bord2.5\shad0\blur0.8\t(0,550,0.7,\fscx135\fscy135\3a&HFF&)", plain))
        return out
    if eff in ("wiggle", "melt"):
        pl = _places(base, chars, one(), fontsdir, x, y)
        dur, out, rnd = e - s, [], random.Random(seed)
        if eff == "wiggle":
            for i in range(0, int(math.ceil(dur * 30)), 3):
                t0, t1, u = s + i / 30, min(e, s + (i + 3) / 30), i / 30
                p = min(u / 0.2, (dur - u) / 0.15)
                for o, (body, alone, fx, fy) in enumerate(pl):
                    b = _repos(base, fx + rnd.uniform(-4, 4), fy + rnd.uniform(-4, 4)) + rf"\frz{rnd.uniform(-5, 5):.1f}\fscy{rnd.uniform(95, 106):.0f}"
                    out += [D(L0, t0, t1, b + sh + _fa(sh, p), alone), D(L1, t0, t1, b + fr + _fa(fr, p), body)]
            return out
        X0, Y0, X1, Y1 = ink_box(base, plain, fontsdir); hh = Y1 - Y0
        for i in range(int(math.ceil(dur * 30))):
            t0, t1, u = s + i / 30, min(e, s + (i + 1) / 30), i / 30
            p = min(u / 0.2, (dur - u) / 0.15); w = min(1.0, u / 0.4)
            for o, (body, alone, fx, fy) in enumerate(pl):
                m_ = 0.5 + 0.5 * math.sin(2 * math.pi * 0.9 * u - o * 0.7)
                sy, sx = 100 + 28 * w * m_, 100 - 9 * w * m_
                fax = 0.18 * w * math.sin(2 * math.pi * 0.9 * u - o * 0.7 + 1.2)
                b = _repos(base, fx, fy + (sy - 100) / 100 * hh / 2) + rf"\fscx{sx:.1f}\fscy{sy:.1f}\fax{fax:.3f}"
                out += [D(L0, t0, t1, b + sh + _fa(sh, p), alone), D(L1, t0, t1, b + fr + _fa(fr, p), body)]
        return out
    if eff in ("doodlecircle", "squiggle", "doodlemarks"):
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        cx, cy, rnd = (x0 + x1) / 2, (y0 + y1) / 2, random.Random(seed)
        out = simple(r"\fad(150,150)")
        if eff == "doodlecircle":
            rx, ry = (x1 - x0) / 2 + 30, (y1 - y0) / 2 + 30
            N, pts = 90, []
            for k in range(N + 1):
                th = math.radians(-160) + 2 * math.pi * 1.15 * k / N
                g = 1 + 0.035 * math.sin(3 * th + 0.7) + 0.05 * k / N
                pts.append((cx + rx * g * math.cos(th), cy + ry * g * math.sin(th) + 6 * k / N))
            return out + _draw(pts, 0.2, 0.6, 6)
        if eff == "squiggle":
            yb, L_ = y1 + 22, x1 - x0
            p1 = [(x0 + L_ * k / 60, yb + 8 * math.sin(k / 60 * 2 * math.pi * 6)) for k in range(61)]
            p2 = [(x1 - L_ * 0.9 * k / 50, yb + 16 + 6 * math.sin(k / 50 * 2 * math.pi * 5 + 1)) for k in range(51)]
            return out + _draw(p1, 0.15, 0.4, 5) + _draw(p2, 0.6, 0.35, 5)
        ay = y0 + (y1 - y0) * 0.15
        for side, ax in ((-1, x0 - 6), (1, x1 + 6)):
            for k, (vx, vy) in enumerate(((1.0, 0.25), (0.8, -0.75), (0.15, -1.0))):
                L_ = math.hypot(vx, vy); vx, vy = side * vx / L_, vy / L_
                pts = [(ax + vx * (26 + 30 * j / 8), ay + vy * (26 + 30 * j / 8)) for j in range(9)]
                out += _draw(pts, 0.2 + k * 0.1, 0.12, 6)
        return out
    if eff == "penwrite":
        pl = _places(base, chars, one(), fontsdir, x, y)
        STEP, out, tmp_ = 0.1, [], tempfile.mkdtemp()
        for o, (body, alone, fx, fy) in enumerate(pl):
            a0, b0, a1, b1 = ink_box(_repos(base, fx, fy), alone, fontsdir, tmp_)
            st = int(o * STEP * 1000); cl = rf"\clip({a0 - 4},0,{a0 - 4},{VH})\t({st},{st + 95},\clip({a0 - 4},0,{a1 + 6},{VH}))"
            b = _repos(base, fx, fy)
            out += [D(L0, s, e, b + sh + cl + r"\fad(0,150)", alone), D(L1, s, e, b + fr + cl + r"\fad(0,150)", body)]
            out.append(D(L1, s + st / 1000, s + st / 1000 + 0.1, rf"\an5\move({a0:.0f},{b1 - 8:.0f},{a1:.0f},{(b0 + b1) / 2:.0f})\1c{col}\bord0\shad0\blur0.6\p1", _circle(0, 0, 7) + "{\\p0}"))
        return out
    if eff == "split":
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        ym, LEN, DX = (y0 + y1) // 2, 0.42, 1000
        nf, out = int(math.ceil(LEN * 30)), []
        for i in range(nf):
            t0, t1, u = F(i); q = 1 - (1 - min(1.0, u / LEN)) ** 3
            for cl, sx in ((rf"\clip(0,0,{VW},{ym})", -DX), (rf"\clip(0,{ym},{VW},{VH})", DX)):
                b = _repos(base, x + sx * (1 - q), y)
                out += [D(L0, t0, t1, b + sh + cl, plain), D(L1, t0, t1, b + fr + cl, text)]
        return out + still(s + nf / 30)
    if eff == "reveal":
        d = _dir(direction, ("down", "up"), "down")
        x0, y0, x1, y1 = ink_box(base, plain, fontsdir)
        hgt, LEN = (y1 - y0) + 30, 0.45
        cl = rf"\clip(0,0,{VW},{y1 + 6})" if d == "down" else rf"\clip(0,{y0 - 6},{VW},{VH})"
        nf, out = int(math.ceil(LEN * 30)), []
        for i in range(nf):
            t0, t1, u = F(i); q = 1 - (1 - min(1.0, u / LEN)) ** 3
            b = _repos(base, x, y + (hgt if d == "down" else -hgt) * (1 - q))
            out += [D(L0, t0, t1, b + sh + cl, plain), D(L1, t0, t1, b + fr + cl, text)]
        return out + still(s + nf / 30)
    if eff == "scramble":
        rnd = random.Random(seed)
        POOL = "가나다라마바사아자차카타파하꿀템짱뿅덕쿵왕콕탁팡"
        idx = [k for k, (ch, _) in enumerate(chars) if ch != " "]
        ST, STEP = 0.15, 0.06
        nf, out, c1 = int(math.ceil((ST + (len(idx) - 1) * STEP + 0.04) * 30)), [], _c1(fr)
        rmap = {}
        for i in range(nf):
            t0, t1, u = F(i)
            gl, fl = "", ""
            for k, (ch, c) in enumerate(chars):
                if ch == " ":
                    gl += " "; fl += " "; continue
                o = idx.index(k)
                if u >= ST + o * STEP:
                    gl += ch; fl += "{" + (c or rf"\1c{c1}&") + "}" + ch
                else:
                    g = rmap.setdefault((i // 2, k), rnd.choice(POOL))
                    gc = RAINBOW[(o + i // 2) % len(RAINBOW)] if rainbow else col
                    gl += g; fl += "{" + rf"\1c{gc}" + "}" + g
            out += [D(L0, t0, t1, base + sh, gl), D(L1, t0, t1, base + fr, fl)]
        return out + still(s + nf / 30)
    if eff in ("word", "drop", "scatter"):
        if eff == "word":
            groups, g = [], []
            for k, (ch, _) in enumerate(chars):
                if ch == " ":
                    if g: groups.append(g); g = []
                else:
                    g.append(k)
            if g: groups.append(g)
            out = []
            for o, (body, alone, fx, fy) in enumerate(_places(base, chars, groups, fontsdir, x, y)):
                b = re.sub(r"\\pos\([^)]*\)", "", base, count=1) + rf"\move({fx:.1f},{fy + 36:.1f},{fx:.1f},{fy:.1f},0,220)"
                out += [D(L0, s + o * 0.25, e, b + sh + r"\fad(140,150)", alone), D(L1, s + o * 0.25, e, b + fr + r"\fad(140,150)", body)]
            return out
        groups = [[k] for k, (ch, _) in enumerate(chars) if ch != " "]
        pl = _places(base, chars, groups, fontsdir, x, y)
        rnd, out = random.Random(seed), []
        if eff == "drop":
            def oy(t):
                if t < 0.28: return -220 * (1 - (t / 0.28) ** 2)
                t -= 0.28
                return -14 * math.sin(math.pi * t / 0.14) if t < 0.14 else 0.0
            STEP, LEN = 0.06, 0.42
            nf = int(math.ceil(((len(pl) - 1) * STEP + LEN) * 30))
            for i in range(nf):
                t0, t1, u = F(i)
                for o, (body, alone, fx, fy) in enumerate(pl):
                    v = u - o * STEP
                    if v < 0: continue
                    b = _repos(base, fx, fy + oy(v))
                    out += [D(L0, t0, t1, b + sh + _fa(sh, v / 0.08), alone), D(L1, t0, t1, b + fr + _fa(fr, v / 0.08), body)]
            return out + still(s + nf / 30)

        H, STEP, LEN = 1.0, 0.03, 0.55
        out = [D(L0, s, s + H, base + sh + r"\fad(150,0)", plain), D(L1, s, s + H, base + fr + r"\fad(150,0)", text)]
        mv = []
        for body, alone, fx, fy in pl:
            dx, dy, rz = rnd.uniform(-220, 220), rnd.uniform(-280, -110), rnd.uniform(-60, 60)
            dx = min(max(fx + dx, 80), VW - 80) - fx
            mv.append((dx, dy, rz))
        nf = int(math.ceil(((len(pl) - 1) * STEP + LEN) * 30))
        for i in range(nf):
            t0, t1, u = s + H + i / 30, s + H + (i + 1) / 30, i / 30
            for o, ((body, alone, fx, fy), (dx, dy, rz)) in enumerate(zip(pl, mv)):
                q = min(1.0, max(0.0, (u - o * STEP) / LEN)); q = q * q
                b = _repos(base, fx + dx * q, fy + dy * q) + rf"\frz{rz * q:.1f}"
                out += [D(L0, t0, t1, b + sh + _fa(sh, 1 - q), alone), D(L1, t0, t1, b + fr + _fa(fr, 1 - q), body)]
        return out
    if eff == "type":
        def build(alpha_to, use_color):
            out, i = "", 0
            for ch, c in chars:
                if ch == " ":
                    out += " "; continue
                t0 = i * 70
                out += "{" + (c if use_color else "") + rf"\1a&HFF&\3a&HFF&\t({t0},{t0 + 1},\1a&H{alpha_to}&\3a&H{alpha_to}&)" + "}" + ch
                i += 1
            return out
        return [D(L0, s, e, base + sh + r"\fad(0,150)", build(sa, False)),
                D(L1, s, e, base + fr + r"\fad(0,150)", build(_alpha(fr), True))]

    if eff == "wave":

        idx = [k for k, (ch, _) in enumerate(chars) if ch != " "]
        STEP, HOP, AMP, FADE = 0.045, 0.36, 38, 0.08
        nf = int(math.ceil(((len(idx) - 1) * STEP + HOP) * 30))
        out = []

        def one(k, a, use_color):
            return "".join(("{" + (c if use_color else "") + f"\\1a&H{a}&\\3a&H{a}&" + "}" + ch) if j == k else ("{\\1a&HFF&\\3a&HFF&}" + ch)
                           for j, (ch, c) in enumerate(chars))
        for fr_i in range(nf):
            t0, t1, u = s + fr_i / 30, s + (fr_i + 1) / 30, fr_i / 30
            for order, k in enumerate(idx):
                st = order * STEP
                if u < st:
                    continue
                p = min(1.0, (u - st) / FADE)
                dy = -AMP * math.sin(math.pi * min(1.0, (u - st) / HOP))
                b = _repos(base, x, y + dy)
                ga = "%02X" % int(round(int(sa, 16) + (255 - int(sa, 16)) * (1 - p)))
                fa = "%02X" % int(round(int(_alpha(fr), 16) + (255 - int(_alpha(fr), 16)) * (1 - p)))
                out.append(D(L0, t0, t1, b + sh, one(k, ga, False)))
                out.append(D(L1, t0, t1, b + fr, one(k, fa, True)))
        out += [D(L0, s + nf / 30, e, base + sh + r"\fad(0,150)", plain), D(L1, s + nf / 30, e, base + fr + r"\fad(0,150)", text)]
        return out

    if eff in ("glitch", "shake"):
        rnd = random.Random(seed)
        LEN = 0.6 if eff == "glitch" else 0.7
        nf = int(math.ceil(LEN * 30))
        out = []
        for fr_i in range(nf):
            t0, t1, u = s + fr_i / 30, s + (fr_i + 1) / 30, fr_i / 30
            if eff == "shake":
                amp = 26 * (1 - u / LEN) ** 1.5
                dx = amp * math.sin(2 * math.pi * 9 * u)
                b = _repos(base, x + dx, y) + rf"\frz{-dx * 0.08:.2f}"
                out += [D(L0, t0, t1, b + sh, plain), D(L1, t0, t1, b + fr, text)]
            else:
                k = 1 - u / LEN
                off = (rnd.choice([-1, 1]) * rnd.uniform(6, 22) * k) if fr_i % 3 != 2 else 0
                jx, jy = rnd.uniform(-8, 8) * k, rnd.uniform(-4, 4) * k
                vis = "00" if fr_i not in (1, 4) else "80"
                for c2, sx in (("&H0000FF&", off), ("&HFFFF00&", -off)):
                    out.append(D(L0, t0, t1, _repos(base, x + jx + sx, y + jy) + rf"\1c{c2}\3c{c2}\1a&H60&\3a&HFF&\bord0\shad0\blur0.5", plain))
                out.append(D(L1, t0, t1, _repos(base, x + jx, y + jy) + fr + rf"\1a&H{vis}&\3a&H{vis}&", text))
        st = s + nf / 30
        out += [D(L0, st, e, base + sh + r"\fad(0,150)", plain), D(L1, st, e, base + fr + r"\fad(0,150)", text)]
        if eff == "shake":
            out[0] = out[0].replace("{" + _repos(base, x, y), "{" + _repos(base, x, y) + r"\fad(60,0)", 1)
        return out

    if eff == "bounce":

        def oy(t):
            if t < 0.3: return -260 * (1 - (t / 0.3) ** 2)
            t -= 0.3
            if t < 0.22: return -50 * math.sin(math.pi * t / 0.22)
            t -= 0.22
            if t < 0.14: return -16 * math.sin(math.pi * t / 0.14)
            return 0.0
        nf, out = int(math.ceil(0.66 * 30)), []
        for fr_i in range(nf):
            t0, t1, u = s + fr_i / 30, s + (fr_i + 1) / 30, fr_i / 30
            a = "%02X" % int(255 * max(0.0, 1 - u / 0.1))
            b = _repos(base, x, y + oy(u))
            out += [D(L0, t0, t1, b + sh + (rf"\alpha&H{a}&" if a != "00" else ""), plain),
                    D(L1, t0, t1, b + fr + (rf"\alpha&H{a}&" if a != "00" else ""), text)]
        out += [D(L0, s + nf / 30, e, base + sh + r"\fad(0,150)", plain), D(L1, s + nf / 30, e, base + fr + r"\fad(0,150)", text)]
        return out

    if eff in ("charpop", "gather"):

        tmp = tempfile.mkdtemp()
        out, order = [], 0
        rnd = random.Random(seed)
        for k, (ch, c) in enumerate(chars):
            if ch == " ":
                continue
            masked = "".join(("{\\1a&H00&}" + cc) if j == k else ("{\\1a&HFF&}" + cc) for j, (cc, _) in enumerate(chars))
            lx0, ly0, lx1, ly1 = ink_box(base, masked, fontsdir, tmp)
            sx0, sy0, sx1, sy1 = ink_box(base, ch, fontsdir, tmp)
            fx, fy = x + (lx0 + lx1 - sx0 - sx1) / 2, y + (ly0 + ly1 - sy0 - sy1) / 2
            body = "{" + c + "}" + ch if c else ch
            if eff == "gather":

                dx, dy, rz = rnd.uniform(-330, 330), rnd.uniform(-280, 50), rnd.uniform(-70, 70)
                dx = min(max(fx + dx, 80), VW - 80) - fx
                st, LEN = order * 0.03, 0.55
                nf = int(math.ceil((st + LEN) * 30))
                for fr_i in range(nf):
                    t0, t1, u = s + fr_i / 30, s + (fr_i + 1) / 30, fr_i / 30
                    q = min(1.0, max(0.0, (u - st) / LEN)); q = 1 - (1 - q) ** 3
                    a = "%02X" % int(255 * (1 - min(1.0, q * 2.5)))
                    b = _repos(base, fx + dx * (1 - q), fy + dy * (1 - q)) + rf"\frz{rz * (1 - q):.1f}\alpha&H{a}&"
                    out += [D(L0, t0, t1, b + sh, ch), D(L1, t0, t1, b + fr, body)]
                b = _repos(base, fx, fy)
                out += [D(L0, s + nf / 30, e, b + sh + r"\fad(0,150)", ch), D(L1, s + nf / 30, e, b + fr + r"\fad(0,150)", body)]
                order += 1
                continue
            b = _repos(base, fx, fy)
            st = order * 70
            anim = rf"\fscx0\fscy0\t({st},{st + 130},\fscx125\fscy125)\t({st + 130},{st + 230},\fscx100\fscy100)\fad(0,150)"
            out += [D(L0, s, e, b + sh + anim, ch), D(L1, s, e, b + fr + anim, body)]
            order += 1
        shutil.rmtree(tmp, ignore_errors=True)
        return out
    raise ValueError(effect)
