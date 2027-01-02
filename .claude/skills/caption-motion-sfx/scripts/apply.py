"""영상에 움직이는 자막과 효과음을 넣는다.

사용:
  python apply.py 영상.mp4 계획.json 결과.mp4
  python apply.py 영상.mp4 계획.json 결과.mp4 --style 내자막스타일.json   저장한 스타일로 만들기
  python apply.py --srt 자막.srt 계획.json                               자막 파일로 계획 만들기 (짧게 끊긴 자막은 붙임)
  python apply.py --shots 결과.mp4 계획.json 확인 --style 스타일.json   자막이 나온 화면을 그림으로 뽑기
  python apply.py --list            고를 수 있는 자막 움직임과 효과음 보기
  python apply.py --check           이 컴퓨터에서 쓸 수 있는지 확인

계획.json 모양은 SKILL.md에 있다. 파이썬 기본 기능과 ffmpeg만 쓴다.
"""
import difflib, json, os, re, shutil, struct, subprocess, sys, tempfile
import caption_motion as M

HERE = os.path.dirname(os.path.abspath(__file__)); SFX = os.path.join(HERE, "..", "sfx")
LIST = json.load(open(os.path.join(SFX, "list.json"), encoding="utf-8"))
SOUND = {q["name"]: q for q in LIST["sounds"]}
for _k, _v in LIST["pairs"].items():    # 자막 이름으로 불러도 짝 소리를 찾음 (예: 슬라이드 업)
    SOUND.setdefault(_k, SOUND[_v["sfx"]])
EXIT = ("scatter", "wipeout", "suck", "fadeup", "zoomout", "blurout")      # 사라지는 움직임
LEAVE = 1.0                                                                # 이 움직임들은 시작하고 1초 뒤에 사라지기 시작
DEFAULT_FONT = {"darwin": "Apple SD Gothic Neo", "win32": "Malgun Gothic"}.get(sys.platform, "Noto Sans CJK KR")


def stop(msg):
    raise SystemExit("멈춤: " + msg)


def font_names(path):
    """글꼴 파일 안에 적힌 이름 후보들"""
    b = open(path, "rb").read()
    if b[:4] == b"ttcf":
        stop("ttc 글꼴은 파일 대신 글꼴 이름을 적어 주세요 (컴퓨터에 설치된 글꼴)")
    for i in range(struct.unpack(">H", b[4:6])[0]):
        tag, _, off, _ = struct.unpack(">4sIII", b[12 + i * 16:28 + i * 16])
        if tag == b"name":
            _, n, so = struct.unpack(">HHH", b[off:off + 6]); found = {}
            for k in range(n):
                pid, _, _, nid, ln, o = struct.unpack(">6H", b[off + 6 + k * 12:off + 18 + k * 12])
                raw = b[off + so + o:off + so + o + ln]
                if nid in (1, 4, 6):
                    found.setdefault(nid, raw.decode("utf-16-be" if pid in (0, 3) else "latin-1", "ignore"))
            if found:
                return [found[k] for k in ((6, 4, 1) if b[:4] == b"OTTO" else (4, 6, 1)) if k in found]
    stop(f"글꼴 이름을 읽지 못했어요: {path}")


def picked(name, fonts):
    """이 이름으로 실제로 잡히는 글꼴들 [(파일 경로 또는 이름, 글꼴 이름)]. 숫자·영어·한글을 모두 그려 본다"""
    a = os.path.join(fonts, "..", "f.ass"); open(a, "w", encoding="utf-8").write(M.header().replace("Style: D,Arial,", f"Style: D,{name},") + rf"Dialogue: 0,0:00:00.00,0:00:01.00,D,,0,0,0,,{{\fn{name}\b0}}가나 AB 12" + "\n")
    r = subprocess.run([M.ffmpeg(), "-v", "verbose", "-f", "lavfi", "-i", "color=black:s=320x180:d=0.1", "-vf", f"ass={M.ff_path(a)}:fontsdir={M.ff_path(fonts)}", "-frames:v", "1", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    return re.findall(r"fontselect: \(.*?\) -> (.*), -?\d+, (.*)", r.stderr)


_fonts = {}


def use_font(f, fonts):
    """글꼴 파일 경로나 설치된 글꼴 이름 → 자막에 쓸 이름. 다른 글꼴로 바뀌어 나오면 알려 준다"""
    if f in _fonts:
        return _fonts[f]
    if re.search(r"\.(ttf|otf|ttc)$", f, re.I):
        if not os.path.exists(f):
            stop(f"글꼴 파일이 없어요: {f}")
        names = font_names(f); shutil.copy(f, fonts)
        name = next((n for n in names if len(picked(n, fonts)) == 1 and not os.path.isabs(picked(n, fonts)[0][0])), None)
        if not name:
            name = names[0]; print(f"확인 필요: {os.path.basename(f)}에 없는 글자(한글, 영어, 숫자 중 일부)는 다른 글꼴로 나와요")
    else:
        name = f; got = picked(f, fonts); key = lambda t: re.sub(r"[^0-9a-z가-힣]", "", t.lower())
        if len(got) != 1 or (key(f).isascii() and key(f) not in key(got[0][1])):
            print(f"확인 필요: '{f}' 글꼴이 {', '.join(sorted({g[1] for g in got})) or '알 수 없는 글꼴'}(으)로 나와요. 이름이 맞는지, 설치되어 있는지 확인해 주세요")
    _fonts[f] = name
    return name


def probe(path):
    """영상 크기(돌려 찍은 것 반영), 길이, 소리 유무"""
    p = os.path.join(os.path.dirname(M.ffmpeg()), "ffprobe") if os.path.dirname(M.ffmpeg()) else "ffprobe"
    p = p if os.path.exists(p) or os.path.exists(p + ".exe") else (shutil.which("ffprobe") or stop("ffprobe가 없어요 (ffmpeg와 같이 설치돼요)"))
    d = json.loads(subprocess.run([p, "-v", "error", "-show_streams", "-show_format", "-of", "json", path], capture_output=True, check=True).stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None) or stop("영상이 들어 있지 않은 파일이에요")
    w, h = v["width"], v["height"]
    rot = next((s["rotation"] for s in v.get("side_data_list", []) if "rotation" in s), 0)
    if abs(int(rot)) % 180 == 90:
        w, h = h, w
    return w, h, float(d["format"]["duration"]), any(s["codec_type"] == "audio" for s in d["streams"])


def hdr_fix(path):
    """아이폰 HDR 영상은 그대로 두면 색이 뿌옇게 나와서 보통 영상 색으로 바꿈. HDR이 아니면 빈 글자"""
    r = subprocess.run([M.ffmpeg(), "-hide_banner", "-i", path], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if not re.search(r"Video:.*(arib-std-b67|smpte2084)", r.stderr):
        return ""
    have = subprocess.run([M.ffmpeg(), "-hide_banner", "-filters"], capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
    if not re.search(r" zscale ", have):
        print("확인 필요: HDR로 찍은 영상이라 색이 뿌옇게 나올 수 있어요. 보통 색(SDR)으로 바꾼 영상으로 다시 해 주세요")
        return ""
    print("알림: HDR로 찍은 영상이라 보통 영상 색으로 바꿔서 만들었어요")
    return "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,"


def sound_file(name):
    if name in SOUND:
        return os.path.join(SFX, SOUND[name]["file"])
    stop(f"없는 효과음이에요: {name} (--list 로 이름 확인)")


def with_style(caps, path):
    """저장한 스타일을 자막에 입힌다. 순서: 공통(default) < 역할(roles) < 자막에 직접 적은 값"""
    if not os.path.exists(path):
        stop(f"스타일 파일이 없어요: {path}")
    st = json.load(open(path, encoding="utf-8")); roles = st.get("roles", {}); used, out = {}, []
    for c in caps:
        r = c.get("role", "기본")
        if r not in roles and "role" in c:
            stop(f"스타일에 없는 역할이에요: {r} (있는 역할: {', '.join(roles)})")
        q = {**st.get("default", {}), **roles.get(r, {}), **c}
        if isinstance(q.get("effect"), list):              # 움직임을 여러 개 적어 두면 차례로 돌려 씀
            k = used.get(r, 0); used[r] = k + 1; q["effect"] = q["effect"][k % len(q["effect"])]
        f = q.get("font", "")
        if re.search(r"\.(ttf|otf)$", f, re.I) and not os.path.isabs(f):
            q["font"] = os.path.join(os.path.dirname(os.path.abspath(path)), f)
        out.append(q)
    return out


def read_srt(p):
    """자막 파일 → 계획. 두 줄 자막은 y를 다르게 해서 둘로 나눈다"""
    with open(p, "rb") as f: b = f.read()
    try: t = b.decode("utf-8-sig")
    except UnicodeDecodeError: t = b.decode("cp949", "ignore")
    sec = lambda x: sum(float(v.replace(",", ".")) * m for v, m in zip(x.split(":"), (3600, 60, 1))); out = []
    for m in re.finditer(r"(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)[^\n]*\n(.*?)(?=\n\s*\n|\Z)", t.replace("\r\n", "\n"), re.S):
        ls = [x.strip() for x in re.sub(r"<[^>]*>", "", m[3]).split("\n") if x.strip()]
        for i, x in enumerate(ls): out.append(dict(start=sec(m[1]), end=sec(m[2]), text=x, effect="없음", y=.7 + 110 / M.VH * i))
    if not out: stop(f"자막 파일에서 자막을 찾지 못했어요: {p}")
    return dict(captions=out)


def srt_plan(src, dst):
    """자막 파일 → 계획.json. 너무 짧게 지나가는 조각은 다음 자막과 붙인다"""
    if os.path.exists(dst):
        stop(f"이미 있는 파일이에요. 다른 이름으로 해 주세요: {dst}")
    raw = [dict(c, text=c["text"]) for c in read_srt(src)["captions"]]; out = []
    for c in raw:
        p = out[-1] if out else None
        if p and p["y"] == c["y"] == .7 and c["start"] - p["end"] < .25 and min(p["end"] - p["start"], c["end"] - c["start"]) < 1 and len(p["text"] + c["text"]) < 14 and not re.search(r"([요죠다까.?!]|[가-힣][고데]|는데|지만)$", p["text"]):
            p["text"] += " " + c["text"]; p["end"] = c["end"]
        else:
            out.append(c)
    for a, b in zip(out, out[1:]):                         # 바로 이어지는 자막 사이가 깜빡이지 않게
        if 0 < b["start"] - a["end"] < .3: a["end"] = b["start"]
    for c in out:
        c["start"], c["end"], c["role"] = round(c["start"], 2), round(c["end"], 2), "기본"; del c["effect"]
        if c["y"] == .7: del c["y"]
    with open(dst, "w", encoding="utf-8") as f:
        f.write('{"captions": [\n' + ",\n".join(" " + json.dumps(c, ensure_ascii=False) for c in out) + "\n]}\n")
    print(f"계획을 만들었어요: {dst} (자막 {len(raw)}개를 {len(out)}개로 정리)"); repeats(out)


def repeats(caps):
    """같은 말이 가까이에서 되풀이되면 컷 편집을 안 한 영상일 수 있다"""
    key = [re.sub(r"\W", "", str(c.get("text", ""))) for c in caps]
    like = lambda a, b: len(a) > 4 and len(b) > 4 and difflib.SequenceMatcher(None, a, b).ratio() >= .75
    hit = [caps[i]["text"] for i in range(len(caps)) if any(like(key[i], k) for k in key[max(0, i - 8):i])]
    n = list(dict.fromkeys(hit))
    if len(hit) >= 2:
        print(f"확인 필요: 같은 말이 가까이에서 되풀이돼요 ({', '.join(n[:3])}). 컷 편집을 안 한 영상 같으니 사용자에게 먼저 물어보세요")


def caption(c, fonts, dur):
    """자막 하나 → (ASS 줄들, 짝 효과음 또는 None)"""
    for k in ("start", "end", "text", "effect"):
        if k not in c:
            stop(f"자막에 {k}가 빠졌어요: {c}")
    s, e, text = float(c["start"]), min(float(c["end"]), dur), str(c["text"]).strip()
    if "\n" in text or "\\N" in text:
        stop(f"한 번에 한 줄만 돼요. 두 줄이면 y를 다르게 해서 두 개로 나눠 주세요: {text!r}")
    if e - s < 0.3:
        stop(f"자막 시간이 너무 짧거나 영상 길이를 넘어요: {text!r}")
    if c["effect"] not in M.NAMES and c["effect"] not in M.ALL:
        stop(f"없는 움직임이에요: {c['effect']} (--list 로 이름 확인)")
    eff = M.NAMES.get(c["effect"], c["effect"]); text = text.replace("{", "(").replace("}", ")").replace("\\", "/")
    f = c.get("font") or DEFAULT_FONT
    name = use_font(f, fonts)
    x, y = float(c.get("x", 0.5)) * M.VW, float(c.get("y", 0.7)) * M.VH
    lean = max(-40.0, min(40.0, float(c.get("slant") or 0))) / 100; fax = rf"\fax{-lean:g}" if lean else ""          # 밑선은 그대로 두고 글자만 비스듬히
    size = float(c.get("size", 84)); mk = lambda z: rf"\q2\an5\pos({x:.0f},{y:.0f})\fn{name}\b0{fax}\fs{z:.0f}\fsp0"
    z = size; x0, _, x1, _ = M.ink_box(mk(z), text, fonts)
    while (x0 <= 1 or x1 >= M.VW - 1) and z > size / 16:   # 화면 밖으로 나가면 폭을 잴 수 없어서, 작게 재서 늘려 계산
        z /= 2; x0, _, x1, _ = M.ink_box(mk(z), text, fonts)
    x0, x1 = x - (x - x0) * size / z, x + (x1 - x) * size / z
    half = min(x, M.VW - x) - M.VW * 0.05
    if x0 < x - half or x1 > x + half:                    # 화면 폭을 넘으면 글자를 줄임
        size *= max(0.15, 2 * half / max(1, 2 * max(x - x0, x1 - x))) * 0.98
    base = mk(size); w = max(2.0, min(3.0, size * 0.03)); white = M.ass_color(c.get("textColor", "#FFFFFF")); line = M.ass_color(c.get("outline", "#000000"))
    sh = rf"\shad0\bord0\1c{line}\3c{line}\3a&HFF&\1a&HFF&\blur0"
    if c.get("shadow") in (True, 1, "있음", "켜기", "true"):   # 글자 뒤에 번지는 그림자
        sh = rf"\shad0\bord{w * 2:.1f}\1c{line}\3c{line}\3a&H60&\1a&H60&\blur6"
    fr = rf"\1c{white}\bord{w:.1f}\3c{line}\shad0\blur0.3"
    kw = dict(direction=c.get("direction"), color=c.get("color"), key=c.get("key"), fontsdir=fonts)
    if eff == "none" and c.get("sfx") in ("auto", "자동"):  # 움직임이 없으면 짝 소리도 없음
        c = {**c, "sfx": None}
    pair = LIST["pairs"].get(M.KOR[eff]) or LIST["pairs"].get(next((k for k, v in M.NAMES.items() if v == eff and k in LIST["pairs"]), ""))
    if eff in EXIT and e - s < 1.45:                      # 너무 짧으면 사라지는 효과가 끝나지 못함
        print(f"확인 필요: {text!r}는 1.5초보다 짧아서 '{c['effect']}' 대신 페이드로 넣었어요 (효과음은 뺐어요)")
        eff = "fade"; c = {**c, "sfx": None}
    out, s1 = [], s
    lead = 1.6 + 0.03 * len(text) if eff == "scatter" else 1.5   # 사라지는 데 걸리는 시간까지
    if eff in EXIT and e - s > lead + 0.1:                # 길게 보여 주다가 끝에서 사라지게
        s1 = e - lead
        still = M.events("fade", s, s1, base, sh, fr, text)
        out += [q.replace(r"\fad(500,300)", r"\fad(150,0)") for q in still]
    ev = M.events(eff, s1, e, base, sh, fr, text, **kw)
    if eff == "fade" and e - s < 3:                       # 짧은 자막은 흐릿하게만 보이지 않게 빨리 나타남
        ev = [q.replace(r"\fad(500,300)", rf"\fad({min(500, round((e - s) * 150))},{min(300, round((e - s) * 80))})") for q in ev]
    if s1 != s:
        ev = [q.replace(r"\fad(150,0)", "") for q in ev]
    if lean:                                              # 움직임이 스스로 기울이는 것(흐물흐물)은 정한 기울기에 더함
        def add(m):
            t = m.group(0).split(r"\fax"); return r"\fax".join(t[:2] + [re.sub(r"^-?[\d.]+", lambda v: f"{float(v.group(0)) - lean:.3f}", z) for z in t[2:]])
        ev = [re.sub(r"\{[^}]*\}", add, q) for q in ev]
    snd = None
    if c.get("sfx"):
        snd = dict(time=s1 + pair["delay"], name=pair["sfx"]) if c["sfx"] in ("auto", "자동") else dict(time=s1 + (LEAVE if eff in EXIT else 0), name=c["sfx"])
        snd["volume"] = c.get("volume", 0)
    return out + ev, snd


def mono(src):
    """소리가 한 줄(모노)인 영상인지"""
    r = subprocess.run([M.ffmpeg(), "-hide_banner", "-i", src], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    return bool(re.search(r"Audio:.*\bmono\b", next((x for x in r.stderr.split("\n") if "Audio:" in x), "")))


def shots(video, plan, folder, style=None):
    """포인트와 효과음이 붙은 자막이 다 나온 순간, 그리고 보통 자막 몇 개를 그림으로 뽑는다"""
    caps = json.load(open(plan, encoding="utf-8"))["captions"]; os.makedirs(folder, exist_ok=True)
    if style:
        caps = with_style(caps, style)
    top = lambda c: str(c.get("role", "")).endswith("윗줄")
    big = [c for c in caps if not top(c) and (c.get("sfx") or c.get("role", "기본") != "기본")]; rest = [c for c in caps if c not in big and not top(c)]
    if not caps:
        stop("계획에 자막이 없어요")
    for c in sorted(big + rest[::max(1, len(rest) // 4)][:4], key=lambda c: c["start"]):
        s, e = c["start"], c["end"]; t = s + (e - s) * (.5 if "퇴장" in c.get("effect", "") else .75)
        out = os.path.join(folder, f"{t:06.2f}초.png")
        subprocess.run([M.ffmpeg(), "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1", "-vf", "scale=540:-2", out], check=True); print(out, c["text"])


def quieter(src):
    """영상 소리가 작게 녹음됐으면 효과음도 그만큼 줄일 크기(dB). 보통 크기면 0"""
    r = subprocess.run([M.ffmpeg(), "-hide_banner", "-i", src, "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"max_volume: (-?[\d.]+) dB", r.stderr)
    top = float(m.group(1)) if m else 0
    return 0 if top < -40 else max(-14, min(0, top + 4))   # -40보다 작으면 말소리가 없는 영상


def main(src, plan, dst, style=None):
    if not os.path.exists(src):
        stop(f"영상이 없어요: {src}")
    if os.path.abspath(src) == os.path.abspath(dst):
        stop("원본을 덮어쓰지 않게 결과 이름을 다르게 해 주세요")
    P = json.load(open(plan, encoding="utf-8"))
    if style:
        P["captions"] = with_style(P.get("captions", []), style)
    w, h, dur, has_audio = probe(src)
    k = 1080 / min(w, h); M.VW, M.VH = round(w * k), round(h * k)
    repeats(P.get("captions", []))
    tmp = tempfile.mkdtemp(); fonts = os.path.join(tmp, "fonts"); os.makedirs(fonts)
    try:
        lines, snds = [], [dict(q) for q in P.get("sounds", [])]
        for c in P.get("captions", []):
            ev, sn = caption(c, fonts, dur); lines += ev
            if sn:
                snds.append(sn)
        a = os.path.join(tmp, "c.ass"); open(a, "w", encoding="utf-8").write(M.header() + "\n".join(lines) + "\n")
        cmd = [M.ffmpeg(), "-v", "error", "-y", "-i", src]
        for q in snds:
            cmd += ["-i", sound_file(q["name"])]
        fc = [f"[0:v]{hdr_fix(src)}ass={M.ff_path(a)}:fontsdir={M.ff_path(fonts)}[v]"]; tail = ["-map", "[v]"]
        if snds:
            low = quieter(src) if has_audio else 0
            if low <= -1:
                print(f"알림: 영상 소리가 작아서 효과음도 {-low:.0f}dB 줄여 맞췄어요. 영상 소리를 먼저 키우면 더 좋아요")
            both = "[0:a:0]" + ("pan=stereo|c0=c0|c1=c0," if mono(src) else "") if has_audio else ""   # 소리 한 줄짜리 영상을 두 줄로 바꿀 때 작아지지 않게
            fc.append((both or f"anullsrc=r=48000:cl=stereo,atrim=0:{dur},") + "aformat=sample_rates=48000:channel_layouts=stereo[a0]")
            for i, q in enumerate(snds, 1):
                fc.append(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={float(q.get('volume', 0)) + low:.1f}dB,adelay={max(0, round(float(q['time']) * 1000))}:all=1[a{i}]")
            fc.append("".join(f"[a{i}]" for i in range(len(snds) + 1)) + f"amix=inputs={len(snds) + 1}:normalize=0:duration=first,alimiter=limit=0.95:level=0[a]")
            tail += ["-map", "[a]", "-c:a", "aac", "-b:a", "256k"]
        elif has_audio:
            tail += ["-map", "0:a:0", "-c:a", "copy"]
        g = os.path.join(tmp, "g.txt"); open(g, "w", encoding="utf-8").write(";\n".join(fc))
        r = subprocess.run(cmd + ["-filter_complex_script", g] + tail + ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst], capture_output=True, text=True, encoding="utf-8", errors="ignore")
        if r.returncode:                                   # 새 ffmpeg는 옵션 이름이 다름
            r = subprocess.run(cmd + ["-/filter_complex", g] + tail + ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst], capture_output=True, text=True, encoding="utf-8", errors="ignore")
        if r.returncode:
            stop("영상을 만들지 못했어요\n" + r.stderr[-1500:])
        print(f"완성: {dst} (자막 {len(P.get('captions', []))}개, 효과음 {len(snds)}개)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--list"]:
        print("자막 움직임:", " · ".join(LIST["pairs"])); print("\n효과음:"); [print(f"  {q['name']} ({q['sec']}초) {q['use']}") for q in LIST["sounds"]]
    elif sys.argv[1:] == ["--check"]:
        print("ffmpeg 준비됨:", M.ffmpeg()); print("기본 글꼴:", DEFAULT_FONT)
    elif len(sys.argv) == 5 and sys.argv[1] == "--shots":
        shots(*sys.argv[2:])
    elif len(sys.argv) == 7 and sys.argv[1] == "--shots" and sys.argv[5] == "--style":
        shots(*sys.argv[2:5], sys.argv[6])
    elif len(sys.argv) == 4 and sys.argv[1] == "--srt":
        srt_plan(*sys.argv[2:])
    elif len(sys.argv) == 4:
        main(*sys.argv[1:])
    elif len(sys.argv) == 6 and sys.argv[4] == "--style":
        main(*sys.argv[1:4], sys.argv[5])
    else:
        print(__doc__)
