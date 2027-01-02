"""자동편집도구(review-reels)와 움직이는 자막(caption-motion-sfx)을 이어 준다. 윈도우 PC 와 클라우드(리눅스)에서 똑같이 돈다.

  python reels_motion.py check                                     준비 상태 보기
  python reels_motion.py auto  <소재...> -o 결과 [편집 옵션]        편집 → 자막 계획 → 움직이는 자막까지 한 번에
  python reels_motion.py run   <auto_edit|make_reel|make_shorts> <소재...> -o 결과 [편집 옵션]   편집만
  python reels_motion.py plan  결과 [--force] [--ignore-burned]     자막 계획(motion_*.json) 만들기
  python reels_motion.py apply 결과 [--style 내자막스타일.json]      계획대로 움직이는 자막과 효과음 넣기

두 도구의 코드는 고치지 않는다. 편집 도구의 기본 자막은 항상 끈다 (겹침 방지).
자막 없는 편집본은 *_clean.mp4 로 남고, 원래 이름(reel.mp4, short_01.mp4)은 자막까지 들어간 완성본이 된다.
파이썬 기본 기능과 ffmpeg 만 쓴다.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
WIN = sys.platform == "win32"
BURNED = "[reels-motion] 새겨진 자막: "
ENTRIES = ("auto_edit", "make_reel", "make_shorts")
STYLE = {"default": {"size": 84, "outline": "#222222"},
         "roles": {"기본": {"effect": "없음"},
                   "포인트": {"effect": ["물결 출렁", "팝", "스와이프"], "size": 112, "sfx": "auto"}}}
# 편집 도구를 그대로 실행하되, 화면에 이미 새겨진 글자를 찾으면 알려 준다.
# 도구의 '바뀌는 글자인지' 판정은 잔잔한 배경에서 틀릴 수 있어, 자막이 들어갈 아래쪽에 글자가 있으면 모두 알린다
DRIVER = """
import runpy, sys
entry = sys.argv[1]; sys.argv = sys.argv[1:]
sys.path.insert(0, entry.replace("\\\\", "/").rsplit("/", 1)[0])
from reels import media
seen, real = set(), media.Media.burned.fget
def burned(self):
    b = real(self)
    if b is not None and (b.changing or b.bottom > 0.45) and self.src.name not in seen:
        seen.add(self.src.name); print(%r + self.src.name, flush=True)
    return b
media.Media.burned = property(burned)
runpy.run_path(entry, run_name="__main__")
""" % BURNED


def stop(msg, code=1):
    print("멈춤: " + msg, flush=True)
    raise SystemExit(code)


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(p, d):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


# ------------------------------------------------------------ 찾기
def ancestors(p):
    while True:
        yield p
        up = os.path.dirname(p)
        if up == p:
            return
        p = up


def find_tool():
    """review-reels 폴더 (auto_edit.py 가 있는 최신 엔진만)"""
    spots = [os.environ.get("REELS_TOOL", "")]
    for d in (*ancestors(os.getcwd()), *ancestors(HERE)):
        spots += [d, os.path.join(d, "review-reels")]
    spots += [os.path.join(HOME, *x, "review-reels") for x in (("reels-tool",), ("ETC",), ("Documents", "ETC"), ("문서", "ETC"))]
    spots += sorted(glob.glob("/home/*/ETC/review-reels") + glob.glob("/workspace*/ETC/review-reels"))
    return next((d for d in spots if d and os.path.exists(os.path.join(d, "auto_edit.py"))), None)


def find_captions():
    """caption-motion-sfx 의 apply.py"""
    base = os.path.dirname(os.path.dirname(HERE))                  # 이 스킬이 들어 있는 skills 폴더
    spots = [os.environ.get("CAPTION_MOTION_DIR", ""), os.path.join(base, "caption-motion-sfx")]
    spots += [os.path.join(d, ".claude", "skills", "caption-motion-sfx") for d in ancestors(os.getcwd())]
    spots += [os.path.join(HOME, ".claude", "skills", "caption-motion-sfx")]
    spots += sorted(glob.glob(os.path.join(HOME, ".claude", "skills", "synced", "*", "caption-motion-sfx")))
    for d in spots:
        p = os.path.join(d, "scripts", "apply.py") if d else ""
        if p and os.path.exists(p):
            return p
    return None


def find_python(tool):
    """편집 도구를 돌릴 파이썬 (필요한 부품이 깔린 것)"""
    b = ("Scripts", "python.exe") if WIN else ("bin", "python")
    spots = [os.environ.get("REELS_PYTHON", ""), os.path.join(HOME, "reels-env", *b), "/opt/reels-venv/bin/python",
             os.path.join(tool, ".venv", *b), sys.executable]
    for p in spots:
        if p and os.path.exists(p) and not subprocess.run([p, "-c", "import cv2, numpy, edge_tts, faster_whisper, kiwipiepy"],
                                                         capture_output=True).returncode:
            return p
    return None


def environment(py):
    """받아쓰기가 조용히 빠지지 않게 환경을 맞춘다. (환경 변수, 설명)"""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
    gpu = shutil.which("nvidia-smi") is not None and not subprocess.run(["nvidia-smi", "-L"], capture_output=True).returncode
    if not gpu:
        return env, "CPU"
    if WIN:                                                        # 윈도우는 GPU 부품(DLL) 위치를 알려 줘야 한다
        lib = os.path.join(os.path.dirname(os.path.dirname(py)), "Lib", "site-packages", "torch", "lib")
        if not os.path.exists(os.path.join(lib, "cublas64_12.dll")):
            env["CUDA_VISIBLE_DEVICES"] = "-1"                     # 부품이 없으면 GPU 대신 CPU 로라도 받아쓴다
            return env, "CPU (GPU 부품 cublas64_12.dll 이 없어서)"
        env["PATH"] = lib + os.pathsep + env.get("PATH", "")
    hub = env.get("HF_HUB_CACHE") or os.path.join(env.get("HF_HOME") or os.path.join(HOME, ".cache", "huggingface"), "hub")
    if "REELS_WHISPER_MODEL" not in env and glob.glob(os.path.join(hub, "models--Systran--faster-whisper-large-v3", "snapshots", "*", "model.bin")):
        env["REELS_WHISPER_MODEL"] = "large-v3"
    return env, "GPU"


def need(tool=True, captions=True):
    t, c = find_tool(), find_captions()
    if tool and not t:
        stop("자동편집도구(review-reels)를 찾지 못했어요. ETC 저장소 폴더에서 실행하거나 REELS_TOOL 에 review-reels 경로를 적어 주세요")
    if captions and not c:
        stop("움직이는 자막 스킬(caption-motion-sfx)을 찾지 못했어요. ETC 저장소의 .claude/skills 에 있는지 확인하거나 CAPTION_MOTION_DIR 에 경로를 적어 주세요")
    return t, c


# ------------------------------------------------------------ 편집
def pop_option(args, *names, default=None):
    """args 에서 옵션 하나를 빼서 값을 돌려준다"""
    for i, a in enumerate(args):
        for n in names:
            if a == n and i + 1 < len(args):
                v = args[i + 1]; del args[i:i + 2]
                return v
            if n.startswith("--") and a.startswith(n + "="):
                del args[i]
                return a.split("=", 1)[1]
    return default


def clean_name(p):
    a, b = os.path.splitext(p)
    return a + "_clean" + b


def run(entry, args):
    entry = entry.removesuffix(".py")
    if entry not in ENTRIES:
        stop(f"편집 도구 이름은 {', '.join(ENTRIES)} 중 하나예요: {entry}")
    tool, _ = need()
    args = list(args)
    out = pop_option(args, "-o", "--out") or stop("결과 폴더를 -o 로 적어 주세요")
    out = os.path.abspath(out)
    pop_option(args, "--subs")                                     # 기본 자막은 늘 끈다
    py = find_python(tool) or stop("편집 도구에 필요한 부품이 깔린 파이썬이 없어요. review-reels/requirements.txt 를 설치해 주세요")
    env, how = environment(py)
    print(f"편집 도구: {tool}\n받아쓰기: {how}", flush=True)
    t0, deaf, burned = time.time(), False, []
    p = subprocess.Popen([py, "-c", DRIVER, os.path.join(tool, entry + ".py"), *args, "-o", out, "--subs", "off"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
    for ln in p.stdout:
        deaf |= "받아쓰기를 할 수 없어" in ln
        if ln.startswith(BURNED):
            burned.append(ln[len(BURNED):].strip())
        print(ln, end="", flush=True)
    if p.wait():
        stop("편집 도구가 끝까지 가지 못했어요 (위 내용을 확인해 주세요)", p.returncode)
    pub = os.path.join(out, "publish.json")
    if not os.path.exists(pub) or os.path.getmtime(pub) < t0 - 2:
        return out                                                 # 계획이나 대본만 만든 경우
    for c in clips(out):                                           # 자막 없는 편집본을 따로 남기고, 전에 만든 계획은 치워 둔다
        for v in c["videos"]:
            if os.path.exists(v["final"]):
                os.replace(v["final"], v["clean"])
        if os.path.exists(c["plan"]):
            os.replace(c["plan"], os.path.splitext(c["plan"])[0] + "_old.json")
    save(os.path.join(out, "motion_state.json"), {"burned": burned, "deaf": deaf})
    if deaf:
        stop("받아쓰기가 되지 않아 자막이 비었어요. 편집본만 남겼습니다. 위의 ⚠ 줄에서 이유를 보고 고친 뒤 다시 해 주세요", 3)
    return out


# ------------------------------------------------------------ 계획
def clips(out):
    """결과 폴더의 영상 목록 [{name, srt, timeline, plan, videos:[{layout, clean, final}]}]"""
    pub = os.path.join(out, "publish.json")
    if not os.path.exists(pub):
        stop(f"편집 결과가 없어요: {out}")
    d, res = load(pub), []
    for one in d.get("shorts") or [d]:
        here = lambda p: os.path.join(out, os.path.basename(p.replace("\\", "/")))
        name = os.path.splitext(os.path.basename(one["srt"].replace("\\", "/")))[0]
        tl = next((p for p in (os.path.join(out, f"{name}_timeline.json"), os.path.join(out, "_work", f"{name}_timeline.json")) if os.path.exists(p)), None)
        vids = [{"layout": k, "final": here(v["video"]), "clean": clean_name(here(v["video"]))} for k, v in one["outputs"].items()]
        res.append({"name": name, "title": one.get("title", ""), "srt": here(one["srt"]), "timeline": tl,
                    "plan": os.path.join(out, f"motion_{name}.json"), "videos": vids})
    return res


def seconds(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", p], capture_output=True, text=True)
    d = json.loads(r.stdout or "{}")
    return float(d.get("format", {}).get("duration", 0)), {s["codec_type"] for s in d.get("streams", [])}


UNIT = r"(원|만|천|억|%|퍼센트|프로|도|배|분|초|시간|일|주|개월|달|년|명|개|점|위|쪽|권|장|번|잔|그램|킬로|[gG]|kg|ml|cm|살)"
RULES = [                                                          # 위에 있을수록 먼저 고른다 (움직임, 1분에 넣을 최대 개수)
    (r"무료|공짜|할인|증정|덤으로|이벤트|혜택|선물|쿠폰|당첨", "반짝이 터짐", 2),
    (r"댓글|저장|팔로우|공유|꼭 |기억하", "물결 출렁", 3),
    (r"\d[\d,.]*\s*" + UNIT + r"|[일이삼사오육칠팔구십백천만]{2,}\s*" + UNIT, "팝", 3),
    (r"\?|까요|나요|을까", "글자 웨이브", 2),
]


def points(caps, total):
    """꼭 볼 말 몇 개만 골라 둔다. 첫 제안일 뿐이고, 읽어 보고 다듬는 것이 좋다"""
    most, got = max(1, round(total / 60 * 7)), []
    for rx, eff, cap in RULES:
        left = max(1, round(cap * total / 60))
        for c in caps:
            if left and len(got) < most and c not in got and c["end"] - c["start"] >= 0.9 and len(c["text"]) <= 14 and re.search(rx, c["text"]) \
                    and all(c["start"] - g["end"] >= 1 or g["start"] - c["end"] >= 1 for g in got):
                c["role"], c["effect"] = "포인트", eff
                got.append(c); left -= 1


def tidy(caps, total):
    """너무 짧은 자막은 만들 수 없어서(0.3초) 늘리거나 옆 자막에 붙인다"""
    out = []
    for c in caps:
        c["end"] = min(c["end"], round(total, 2))
        if out and c["end"] - c["start"] < 0.4:
            out[-1]["text"] += " " + c["text"]; out[-1]["end"] = max(out[-1]["end"], c["end"])
        elif c["end"] > c["start"]:
            out.append(c)
    if len(out) > 1 and out[0]["end"] - out[0]["start"] < 0.4:
        out[1]["text"] = out[0]["text"] + " " + out[1]["text"]; out[1]["start"] = out[0]["start"]; del out[0]
    return [c for c in out if c["end"] - c["start"] >= 0.31]


def plan(out, force=False, ignore=False):
    _, cap = need(tool=False)
    out = os.path.abspath(out)
    st = os.path.join(out, "motion_state.json")
    burned = load(st).get("burned") if os.path.exists(st) and not ignore else []
    for c in clips(out):
        if os.path.exists(c["plan"]) and not force:
            print(f"있는 계획을 그대로 씁니다: {c['plan']}")
            continue
        total, _ = seconds(c["videos"][0]["clean"])
        caps = []
        if burned:
            print(f"확인 필요: 원본에 글자가 이미 새겨져 있어요 ({', '.join(burned)}). 겹치지 않게 자막을 비워 두었습니다. 화면을 보고 "
                  f"자막이면 자막 없는 원본이 있는지 묻고, 간판처럼 자막이 아니면 plan --force --ignore-burned 로 다시 해 주세요")
        elif os.path.exists(c["srt"]) and os.path.getsize(c["srt"]):
            tmp = c["plan"] + ".tmp"
            if os.path.exists(tmp):
                os.remove(tmp)
            r = subprocess.run([sys.executable, cap, "--srt", c["srt"], tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode:
                stop((r.stdout + r.stderr).strip())
            for ln in r.stdout.splitlines():
                if ln.startswith("확인 필요"):
                    print(f"[{c['name']}] {ln}")
            caps = load(tmp)["captions"]; os.remove(tmp)
            caps = [{k: v for k, v in q.items() if k != "y"} for q in caps]
            caps = tidy(caps, total); points(caps, total)
        else:
            print(f"[{c['name']}] 말이 없는 영상이라 자막이 없어요. 넣을 문구가 있으면 captions 에, 효과음만 넣으려면 sounds 에 적어 주세요")
        with open(c["plan"], "w", encoding="utf-8") as f:
            f.write('{"captions": [\n' + ",\n".join(" " + json.dumps(q, ensure_ascii=False) for q in caps) + '\n],\n"sounds": []}\n')
        n = sum(q.get("role") == "포인트" for q in caps)
        print(f"계획: {c['plan']} (영상 {total:.1f}초, 자막 {len(caps)}개, 포인트 {n}개)")


# ------------------------------------------------------------ 자막 넣기
def style_for(out, given):
    """쓸 스타일. 적어 준 것 > 결과 폴더 > 작업 폴더 > 기본"""
    if given and not os.path.exists(given):
        stop(f"스타일 파일이 없어요: {given}")
    tool = find_tool()
    for p in (given, os.path.join(out, "내자막스타일.json"), os.path.join(os.getcwd(), "내자막스타일.json"),
              os.path.join(os.path.dirname(tool), "내자막스타일.json") if tool else None):
        if p and os.path.exists(p):
            print(f"스타일: {p}")
            st, base = load(p), os.path.dirname(os.path.abspath(p))
            for q in (st.setdefault("default", {}), *st.get("roles", {}).values()):
                f = q.get("font", "")
                if re.search(r"\.(ttf|otf)$", f, re.I) and not os.path.isabs(f):
                    q["font"] = os.path.join(base, f)
            return st
    return json.loads(json.dumps(STYLE))


def fit_style(st, c, layout, out):
    """영상에 맞는 글꼴(제목과 같은 것), 얼굴을 피한 자막 자리, 가로 영상 크기를 채운다"""
    st = json.loads(json.dumps(st)); d = st.setdefault("default", {}); st.setdefault("roles", {}).setdefault("기본", {"effect": "없음"})
    st["roles"].setdefault("포인트", dict(STYLE["roles"]["포인트"]))
    if "font" not in d:
        got = glob.glob(os.path.join(out, "_fonts", "*.[ot]tf")) + glob.glob(os.path.join(out, "_work", "_fonts", "*.[ot]tf"))
        if got:
            d["font"] = got[0]
    wide = layout == "16:9"
    if "y" not in d:
        y = (load(c["timeline"]).get("caption_y") or {}).get(layout) if c["timeline"] else None
        d["y"] = round((y or (945 if wide else 1335)) / (1080 if wide else 1920), 4)
    if wide:
        for q in (d, *st["roles"].values()):
            if "size" in q:
                q["size"] = round(q["size"] * 0.8)
    return st


def one(job):
    c, v, st, cap, out = job
    tag = os.path.splitext(os.path.basename(v["final"]))[0]
    if not os.path.exists(v["clean"]):
        return tag, 1, f"자막 없는 편집본이 없어요: {v['clean']}"
    p = load(c["plan"])
    total, kinds = seconds(v["clean"])
    if not p.get("captions") and not p.get("sounds"):
        shutil.copy2(v["clean"], v["final"])
        return tag, 0, "넣을 자막과 효과음이 없어 편집본 그대로 완성본으로 두었어요"
    sf, tmp = os.path.join(out, f"_motion_style_{tag}.json"), os.path.join(out, f"_{tag}_motion.mp4")
    save(sf, fit_style(st, c, v["layout"], out))
    try:
        r = subprocess.run([sys.executable, cap, v["clean"], c["plan"], tmp, "--style", sf], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        msg = (r.stdout + r.stderr).strip().replace(tmp, os.path.basename(v["final"]))
        if r.returncode or not os.path.exists(tmp):
            return tag, 1, msg
        t2, k2 = seconds(tmp)
        if abs(t2 - total) > 0.15 or not kinds <= k2:
            return tag, 1, f"{msg}\n완성본 길이나 소리가 편집본과 달라요 ({total:.2f}초 → {t2:.2f}초, {sorted(k2)})"
        os.replace(tmp, v["final"])
        if p.get("captions"):
            sd = os.path.join(out, "motion_check", tag)
            shutil.rmtree(sd, ignore_errors=True)
            s = subprocess.run([sys.executable, cap, "--shots", v["final"], c["plan"], sd, "--style", sf], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            pics = sorted(glob.glob(os.path.join(sd, "*.png")))[:12]
            if s.returncode or not pics:
                return tag, 1, msg + "\n확인 그림을 뽑지 못했어요\n" + s.stderr[-400:]
            sheet = os.path.join(out, f"motion_check_{tag}.jpg")
            n = len(pics); cols = min(n, 6); rows = -(-n // cols); w, h = (270, 480) if v["layout"] != "16:9" else (480, 270)
            fc = "".join(f"[{i}:v]scale={w}:{h},setsar=1[s{i}];" for i in range(n)) + "".join(f"[s{i}]" for i in range(n))
            pos = "|".join(f"{i % cols * w}_{i // cols * h}" for i in range(n))
            fc += f"xstack=inputs={n}:layout={pos}:fill=black[o]" if n > 1 else "null[o]"
            g = subprocess.run(["ffmpeg", "-v", "error", "-y", *sum((["-i", q] for q in pics), []), "-filter_complex", fc, "-map", "[o]", "-frames:v", "1", sheet],
                               capture_output=True, text=True, errors="replace")
            msg += f"\n확인 그림: {sheet}" if not g.returncode else "\n확인 그림을 모으지 못했어요: " + g.stderr[-300:]
        return tag, 0, msg
    finally:
        for q in (sf, tmp):
            if os.path.exists(q):
                os.remove(q)


def apply(out, style=None):
    _, cap = need(tool=False)
    out = os.path.abspath(out); jobs, st = [], style_for(out, style)
    for c in clips(out):
        if not os.path.exists(c["plan"]):
            stop("자막 계획이 없어요. 먼저 plan 을 실행해 주세요")
        jobs += [(c, v, st, cap, out) for v in c["videos"]]
    bad = 0
    with ThreadPoolExecutor(min(3, len(jobs))) as ex:
        for (c, v, *_), (tag, code, msg) in zip(jobs, ex.map(one, jobs)):
            bad += bool(code)
            print(f"{'❌' if code else '✅'} {v['final']}\n   " + msg.replace("\n", "\n   "), flush=True)
    for c in clips(out):
        pts = [q for q in load(c["plan"]).get("captions", []) if q.get("role", "기본") != "기본" or q.get("sfx")]
        if pts:
            print(f"[{c['name']}] 포인트")
            for q in pts:
                print(f"   {q['start']:6.2f}초  {q['text']}  ({q.get('effect') or '스타일 순서대로'})")
    if bad:
        stop(f"{bad}개를 만들지 못했어요. 편집본(*_clean.mp4)은 그대로 있습니다")


# ------------------------------------------------------------ 점검
def check():
    tool, cap = find_tool(), find_captions(); ok = True
    print("자동편집도구 :", tool or "❌ 없음"); print("움직이는 자막:", cap or "❌ 없음")
    py = find_python(tool) if tool else None
    print("파이썬       :", py or "❌ 편집 부품이 깔린 파이썬 없음")
    if py:
        env, how = environment(py)
        print("받아쓰기     :", how, "/ 모델", env.get("REELS_WHISPER_MODEL") or "도구 기본(turbo, 처음 한 번 내려받음)")
    ok = bool(tool and cap and py)
    for t in ("ffmpeg", "ffprobe"):
        p = shutil.which(t); ok &= bool(p); print(f"{t:<13}:", p or "❌ 없음")
    if cap:
        r = subprocess.run([sys.executable, cap, "--check"], capture_output=True, text=True, encoding="utf-8", errors="replace"); ok &= not r.returncode
        print("자막 그리기  :", "가능" if not r.returncode else "❌ " + (r.stdout + r.stderr).strip()[-300:])
    print("준비 완료" if ok else "준비가 덜 됐어요")
    return 0 if ok else 1


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__); return 0
    cmd, rest = a[0], a[1:]
    if cmd == "check":
        return check()
    style = pop_option(rest, "--style-file") if cmd == "auto" else pop_option(rest, "--style") if cmd == "apply" else None
    if cmd == "run" and len(rest) > 1:
        out = run(rest[0], rest[1:])
        print(f"\n편집 단계 끝: {out}")
    elif cmd == "auto" and rest:
        out = run("auto_edit", rest)
        if "--plan-only" not in rest:
            plan(out); apply(out, style)
    elif cmd == "plan" and rest:
        flags = ("--force", "--ignore-burned")
        plan([x for x in rest if x not in flags][0], *(f in rest for f in flags))
    elif cmd == "apply" and rest:
        apply(rest[0], style)
    else:
        print(__doc__); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
