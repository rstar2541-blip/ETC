"""Wan 2.2 설치: 내 그래픽카드를 확인하고, 필요한 것을 모두 받아, 시험 영상까지 만들어 본다.

윈도우는 install_wan.bat 을 두 번 클릭하면 된다. 다른 운영체제(리눅스)나 옵션을 줄 때:

  python -m reels.wan_setup               확인 → 물어보고 설치 → 시험 영상
  python -m reels.wan_setup --check       되는 PC 인지 확인만 (아무것도 받지 않음)
  python -m reels.wan_setup --big         큰 모델(14B)도 함께 (그래픽 메모리 24GB 이상)
  python -m reels.wan_setup --dir D:\\wan  다른 곳에 설치
  python -m reels.wan_setup --remove      지우기

도중에 꺼지거나 인터넷이 끊겨도 다시 실행하면 이어서 받는다. 받은 파일은 정해 둔 지문(SHA-256)과 같은지 확인한 뒤에만 쓴다.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import wan
from .wan import COMFY_COMMIT, FILES, MODELS, File, WanError

UV = "uv==0.14.0"                      # Python·패키지를 받아 주는 도구
PYTHON = "3.12"
TORCH = ("torch==2.16.0", "torchvision==0.29.2")
CUDA = "cu132"                          # PyTorch 2.16 의 기본 빌드. cu130 은 이 버전부터 없다
PACKAGES_UNTIL = "2026-12-30T00:00:00Z"     # 이날까지 나온 패키지만 쓴다 → 나중에 설치해도 시험한 것과 같은 조합
COMFY_ZIP = f"https://codeload.github.com/Comfy-Org/ComfyUI/zip/{COMFY_COMMIT}"
PROGRAM_GB = 8                         # Python·PyTorch·ComfyUI 가 차지하는 자리 (받는 동안의 여유 포함)
DRIVER = 580                           # CUDA 13 이 도는 가장 낮은 그래픽 드라이버
ARCH = 7.5                             # CUDA 13 이 지원하는 가장 오래된 세대 (RTX 20 시리즈)


# ---------------------------------------------------------------- 이 PC 살펴보기

@dataclass
class Card:
    index: int
    name: str
    gb: float
    driver: str
    arch: float


def cards() -> list[Card]:
    """NVIDIA 그래픽카드 목록 (메모리 큰 순서)."""
    spots = (shutil.which("nvidia-smi"), r"C:\Windows\System32\nvidia-smi.exe", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe")
    exe = next((p for p in spots if p and Path(p).exists()), None)
    if exe is None:
        return []
    try:
        r = subprocess.run([exe, "--query-gpu=index,name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return read_cards(r.stdout)


def read_cards(text: str) -> list[Card]:
    out = []
    for line in text.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 5 and p[0].isdigit():
            num = [float(m[0]) if (m := re.match(r"\d+(\.\d+)?", x)) else 0.0 for x in (p[2], p[4])]
            out.append(Card(int(p[0]), p[1].removeprefix("NVIDIA "), num[0] / 1024, p[3], num[1]))
    return sorted(out, key=lambda c: -c.gb)


def ram_gb() -> float:
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *[(k, ctypes.c_ulonglong) for k in ("total", "a", "b", "c", "d", "e", "f")]]
        s = Status()
        s.size = ctypes.sizeof(s)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        return s.total / 2 ** 30
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30


def judge(card: Card | None, ram: float, big: bool | None = None) -> tuple[list[str], list[str]]:
    """(받을 모델, 알려 둘 점). 안 되는 PC 면 이유를 담아 WanError."""
    if card is None:
        raise WanError("NVIDIA 그래픽카드를 찾지 못했습니다. Wan 2.2 는 RTX 20 시리즈 이상, 그래픽 메모리 8GB 이상이 필요합니다.\n"
                       "  (카드가 있는데 이 말이 나오면 그래픽 드라이버를 설치하세요: https://www.nvidia.com/drivers)")
    if 0 < card.arch < ARCH:
        raise WanError(f"{card.name} 은(는) 지금의 PyTorch 가 지원하지 않는 세대입니다. RTX 20 시리즈 이상이 필요합니다.")
    if card.gb < 7.5:
        raise WanError(f"{card.name} 의 그래픽 메모리가 {card.gb:.0f}GB 입니다. 8GB 이상이어야 합니다.")
    if ram < 15:
        raise WanError(f"메모리(RAM)가 {ram:.0f}GB 입니다. 16GB 이상이어야 합니다.")
    major = int(re.match(r"\d+", card.driver)[0]) if re.match(r"\d+", card.driver) else 0
    if major < DRIVER:
        raise WanError(f"그래픽 드라이버가 {card.driver} 입니다. {DRIVER} 이상으로 업데이트한 뒤 다시 실행하세요: https://www.nvidia.com/drivers")
    notes, roomy = [], card.gb >= 23 and ram >= 47
    if ram < 31:
        notes.append(f"메모리가 {ram:.0f}GB 라 만드는 동안 PC 가 느려질 수 있습니다. 브라우저 같은 큰 프로그램은 닫아 두세요 (32GB 이상 권장).")
    if big and not roomy:
        notes.append("큰 모델(14B)은 그래픽 메모리 24GB, 메모리 48GB 이상에서 제 속도가 납니다. 이 PC 에서는 아주 느리거나 실패할 수 있습니다.")
    if big is None and roomy:
        notes.append("이 PC 는 큰 모델(14B)도 쓸 수 있습니다. 함께 받으려면 --big 을 붙여 다시 실행하세요.")
    return ["5b", "14b"] if big else ["5b"], notes


def files_of(models: list[str]) -> list[File]:
    return [FILES[k] for k in dict.fromkeys(f for m in models for f in MODELS[m])]


# ---------------------------------------------------------------- 어디에 둘까

def _free_gb(p: Path) -> float:
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 2 ** 30
    except OSError:
        return 0.0


def pick_folder(need: float, given: str | None) -> Path:
    """설치할 폴더. 정해 주지 않으면 기본 위치, 자리가 모자라면 다른 드라이브를 찾는다."""
    if given:
        spot = Path(given).expanduser().resolve()
        if not str(spot).isascii():
            raise WanError("설치 폴더 이름에는 영어와 숫자만 써 주세요 (한글이 있으면 모델을 읽지 못하는 프로그램이 있습니다).")
        return spot
    spot = wan.home()
    if (spot / "wan.json").exists() or _free_gb(spot) >= need or os.name != "nt":
        return spot
    fixed = [Path(f"{c}:\\") for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") == 3]
    best = max(fixed, key=_free_gb, default=spot)
    return best / "review-reels-wan" if _free_gb(best) >= need else spot


# ---------------------------------------------------------------- 받기

PIECE = 32 << 20
WAYS = 8
PAUSE = 1.5                            # 끊겼을 때 다시 해 보기까지 쉬는 시간(초). 할 때마다 두 배


def _bar(done: int, size: int, t0: float, base: int) -> str:
    speed = (done - base) / max(1e-3, time.time() - t0)
    left = (size - done) / speed if speed > 1e4 else 0
    return f"{done / size * 100:3.0f}%  {done / 1e9:.1f}/{size / 1e9:.1f}GB  {speed / 1e6:.0f}MB/s" + (f"  남은 시간 {left // 60:.0f}분 {left % 60:.0f}초" if left else "")


class Line:
    """진행 상황 한 줄. 화면이면 같은 줄을 고쳐 쓰고, 파일로 남길 때는 가끔만 적는다."""

    def __init__(self, head: str):
        self.head, self.tty, self.last, self.wide = head, sys.stdout.isatty(), 0.0, 0

    def show(self, text: str, end: bool = False) -> None:
        now = time.time()
        if not end and now - self.last < (0.5 if self.tty else 15):
            return
        self.last = now
        line = f"  {self.head}  {text}"
        print(("\r" + line.ljust(self.wide)) if self.tty else line, end="" if self.tty and not end else "\n", flush=True)
        self.wide = max(self.wide, len(line))


def download(f: File, to: Path, line: Line | None = None) -> None:
    """큰 파일을 여러 조각으로 동시에 받는다. 끊기면 받은 조각은 두고, 다음에 이어서 받는다. 지문이 맞아야 제 이름을 붙인다."""
    line = line or Line(to.name[:34].ljust(34))
    if to.exists() and to.stat().st_size == f.size:
        line.show("이미 받아 두었습니다", end=True)
        return
    to.parent.mkdir(parents=True, exist_ok=True)
    part, note = to.with_name(to.name + ".part"), to.with_name(to.name + ".pieces")
    try:
        have = set(json.loads(note.read_text())) if part.exists() else set()
    except (OSError, ValueError):
        have = set()
    if not part.exists():
        part.touch()
    with open(part, "r+b") as h:
        h.truncate(f.size)
    todo = [a for a in range(0, f.size, PIECE) if a not in have][::-1]
    base = f.size - sum(min(PIECE, f.size - a) for a in todo)
    got, lock, stop, trouble = [base], threading.Lock(), threading.Event(), []

    def one(h, a: int) -> None:
        b = min(f.size, a + PIECE)
        req = urllib.request.Request(f.url, headers={"Range": f"bytes={a}-{b - 1}", "User-Agent": "review-reels"})
        with urllib.request.urlopen(req, timeout=60) as r:
            if r.status != 206 and not (a == 0 and b == f.size):
                raise OSError(f"조각으로 받을 수 없는 서버입니다 ({r.status})")
            h.seek(a)
            at = a
            while at < b and not stop.is_set():
                d = r.read(min(1 << 20, b - at))
                if not d:
                    raise OSError("도중에 끊겼습니다")
                h.write(d)
                at += len(d)
                got[0] += len(d)
            h.flush()

    def work() -> None:
        with open(part, "r+b") as h:
            while not stop.is_set():
                with lock:
                    if not todo:
                        return
                    a = todo.pop()
                for k in range(6):
                    before = got[0]
                    try:
                        one(h, a)
                        break
                    except (OSError, urllib.error.URLError, TimeoutError) as e:
                        got[0] = min(got[0], before)
                        if k == 5:
                            trouble.append(str(getattr(e, "reason", e)))
                            stop.set()
                            return
                        if stop.wait(PAUSE * 2 ** k):
                            return
                if stop.is_set():
                    return
                with lock:
                    have.add(a)
                    note.write_text(json.dumps(sorted(have)))

    t0, crew = time.time(), [threading.Thread(target=work, daemon=True) for _ in range(min(WAYS, max(1, len(todo))))]
    for t in crew:
        t.start()
    try:
        while any(t.is_alive() for t in crew):
            line.show(_bar(min(got[0], f.size), f.size, t0, base))
            crew[0].join(0.2) if crew[0].is_alive() else time.sleep(0.2)
    except BaseException:
        stop.set()
        for t in crew:
            t.join(5)
        raise
    if trouble:
        line.show("멈춤", end=True)
        raise WanError(f"{to.name} 을 받다가 인터넷 연결이 끊겼습니다 ({trouble[0]}). 다시 실행하면 이어서 받습니다.")
    line.show("확인 중…")
    if sha256(part) != f.sha256:
        part.unlink(missing_ok=True)
        note.unlink(missing_ok=True)
        line.show("지문이 다릅니다", end=True)
        raise WanError(f"{to.name} 이 원래 파일과 다릅니다. 받은 것을 지웠으니 다시 실행해 주세요.")
    part.replace(to)
    note.unlink(missing_ok=True)
    line.show(f"받음 ({f.size / 1e9:.1f}GB, 지문 확인)", end=True)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while d := f.read(8 << 20):
            h.update(d)
    return h.hexdigest()


# ---------------------------------------------------------------- 설치 단계

def venv_python(h: Path) -> Path:
    return h / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _uv(h: Path, *args: str) -> None:
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(h / "python"), "UV_CACHE_DIR": str(h / "cache"), "UV_NO_CONFIG": "1"}
    env.pop("VIRTUAL_ENV", None)
    r = subprocess.run([sys.executable, "-m", "uv", *args], env=env)
    if r.returncode:
        raise WanError("프로그램을 받지 못했습니다 (위의 영어 메시지 참고). 인터넷 연결을 확인하고 다시 실행하면 이어서 합니다.")


def put_programs(h: Path, cuda: str) -> None:
    """Python · PyTorch · ComfyUI. 이미 끝난 단계는 건너뛴다."""
    done, want = h / "programs.txt", f"{COMFY_COMMIT} {' '.join(TORCH)} {cuda} {PACKAGES_UNTIL}"
    if done.exists() and done.read_text() == want and venv_python(h).exists():
        print("  이미 받아 두었습니다")
        return
    comfy = h / "ComfyUI"
    fresh, pack = h / "comfy-new", h / "comfy.zip"
    shutil.rmtree(fresh, ignore_errors=True)
    print("  ComfyUI …", flush=True)
    try:
        with urllib.request.urlopen(urllib.request.Request(COMFY_ZIP, headers={"User-Agent": "review-reels"}), timeout=120) as r, open(pack, "wb") as f:
            shutil.copyfileobj(r, f)
        with zipfile.ZipFile(pack) as z:
            z.extractall(fresh)
    except (OSError, zipfile.BadZipFile) as e:
        raise WanError(f"ComfyUI 를 받지 못했습니다 ({e}). 인터넷 연결을 확인하고 다시 실행해 주세요.") from e
    shutil.rmtree(comfy, ignore_errors=True)
    (fresh / f"ComfyUI-{COMFY_COMMIT}").replace(comfy)
    shutil.rmtree(fresh, ignore_errors=True)
    pack.unlink(missing_ok=True)

    print("  Python · PyTorch … (몇 분 걸립니다)", flush=True)
    have = subprocess.run([sys.executable, "-m", "uv", "--version"], capture_output=True, text=True).stdout.split()
    if have[1:2] != [UV.split("==")[1]] and subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", UV]).returncode:
        raise WanError("설치 도구(uv)를 받지 못했습니다. 인터넷 연결을 확인하고 다시 실행해 주세요.")
    _uv(h, "venv", "--quiet", "--clear", "--managed-python", "--python", PYTHON, str(h / "venv"))
    py = str(venv_python(h))
    _uv(h, "pip", "install", "--python", py, "--torch-backend", cuda, *TORCH)
    _uv(h, "pip", "install", "--python", py, "--exclude-newer", PACKAGES_UNTIL, "-r", str(comfy / "requirements.txt"))
    shutil.rmtree(h / "cache", ignore_errors=True)
    done.write_text(want)


def check_torch(h: Path, cpu: bool) -> None:
    code = "import torch; print(torch.__version__, torch.cuda.is_available())"
    r = subprocess.run([str(venv_python(h)), "-c", code], capture_output=True, text=True, errors="replace")
    if r.returncode:
        tail = (r.stderr.strip().splitlines() or ["?"])[-1]
        if os.name == "nt" and "WinError" in tail:
            raise WanError("PyTorch 가 켜지지 않습니다. 'Microsoft Visual C++ 재배포 가능 패키지'를 설치하고 다시 실행하세요:\n"
                           f"  https://aka.ms/vs/17/release/vc_redist.x64.exe\n  ({tail})")
        raise WanError(f"PyTorch 가 켜지지 않습니다: {tail}")
    if not cpu and "True" not in r.stdout:
        raise WanError("PyTorch 가 그래픽카드를 쓰지 못합니다. 그래픽 드라이버를 업데이트하고 PC 를 다시 켠 뒤 실행해 주세요: https://www.nvidia.com/drivers")


def install(h: Path, models: list[str], card: Card | None, cpu: bool = False) -> None:
    h.mkdir(parents=True, exist_ok=True)
    print("\n[1/3] 프로그램")
    put_programs(h, "cpu" if cpu else CUDA)
    check_torch(h, cpu)
    data = h / "data"
    for sub in ("input", "output", "temp", "user", "custom_nodes"):
        (data / sub).mkdir(parents=True, exist_ok=True)
    print("\n[2/3] 모델")
    for f in files_of(models):
        download(f, data / "models" / f.folder / f.name)
    args = ["--cpu", "--cache-none", "--bf16-unet"] if cpu else ["--cuda-device", str(card.index)] if card and card.index else []
    note = {"python": str(venv_python(h)), "comfy": str(h / "ComfyUI"), "data": str(data), "args": args, "models": models,
            "card": card.name if card else "CPU", "tested": False}
    (h / "wan.json").write_text(json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8")
    wan.POINTER.write_text(str(h), encoding="utf-8")


KEEP = {"python", "venv", "ComfyUI", "comfy-new", "comfy.zip", "cache", "data", "programs.txt", "wan.json", "server.log", "server.pid", "시험.mp4"}


def remove(h: Path, yes: bool = False) -> bool:
    """설치 프로그램이 만든 것만 지운다. 같은 폴더의 다른 파일은 건드리지 않는다."""
    ours = [h / k for k in sorted(KEEP) if (h / k).exists()]
    if not ours:
        print("설치된 것이 없습니다.")
        return False
    print(f"지울 것 ({h}):  " + ", ".join(p.name for p in ours))
    if not yes and not ask("모두 지울까요?", False):
        return False
    wan.stop(log=lambda *_: None)
    for p in ours:
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    if not any(h.iterdir()):
        h.rmdir()
    wan.POINTER.unlink(missing_ok=True)
    print("지웠습니다. 릴스는 이제 사진에 엔진의 확대·이동만 씁니다.")
    return True


def ask(q: str, yes: bool) -> bool:
    try:
        a = input(f"{q} [{'Y/n' if yes else 'y/N'}] ").strip().lower()
    except EOFError:
        return False
    return yes if not a else a[0] in "yㅛ예네응"


# ---------------------------------------------------------------- 시험 영상

def sample_photo():
    """시험에 쓸 그림: 탁자 위의 상자 (사용자 사진을 쓰지 않는다)."""
    from PIL import Image, ImageDraw, ImageFilter

    im = Image.new("RGB", (704, 1280), (196, 188, 176))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 820, 704, 1280), fill=(150, 112, 78))
    d.ellipse((150, 940, 580, 1040), fill=(112, 82, 56))
    im = im.filter(ImageFilter.GaussianBlur(9))
    d = ImageDraw.Draw(im)
    d.polygon([(210, 470), (480, 440), (480, 960), (210, 985)], fill=(46, 92, 140))
    d.polygon([(480, 440), (560, 480), (560, 930), (480, 960)], fill=(30, 62, 98))
    d.rectangle((250, 600, 440, 760), fill=(238, 232, 220))
    return im


def try_out(h: Path, cpu: bool) -> Path:
    """설치한 것으로 짧은 영상을 하나 만들어 본다. 릴스에서 사진 한 장을 움직일 때와 같은 크기라, 이 PC 에서 걸리는 시간도 알 수 있다."""
    from .animate import AREA, FRAMES, STEPS

    im, size = sample_photo(), wan.size_for(704, 1280, AREA, 32)
    frames, steps = FRAMES, STEPS
    if cpu:
        size, frames, steps = (256, 448), 9, 4
    t0 = time.time()
    clip = wan.photo_clip(im, "in", size=size, frames=frames, steps=steps, model="5b", log=lambda m: print(f"  {m.strip()}", flush=True))
    out = h / "시험.mp4"
    out.write_bytes(clip)
    note = {**(wan.config() or {}), "tested": True}        # 시험까지 끝나야 릴스가 쓰기 시작한다
    (h / "wan.json").write_text(json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  시험 영상 완성: {out}\n  이 PC 에서는 사진 한 장에 {time.time() - t0:.0f}초쯤 걸립니다 (프로그램을 켜는 시간 포함, 두 번째 사진부터는 더 짧음)")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Wan 2.2 설치 (메인 AI 영상 도구)")
    ap.add_argument("--check", action="store_true", help="이 PC 에서 되는지만 확인")
    ap.add_argument("--big", action="store_true", help="큰 모델(14B)도 함께 받기 (그래픽 메모리 24GB 이상)")
    ap.add_argument("--dir", help="설치할 폴더 (영어 이름)")
    ap.add_argument("--yes", action="store_true", help="묻지 않고 진행")
    ap.add_argument("--remove", action="store_true", help="설치한 것을 모두 지우기")
    ap.add_argument("--cpu", action="store_true", help=argparse.SUPPRESS)      # 개발용: 그래픽카드 없이 작은 크기로 시험
    a = ap.parse_args()
    try:
        if a.remove:
            return 0 if remove(wan.home(), a.yes) else 1
        print("Wan 2.2 설치 — 멈춘 사진을 움직이는 영상으로 (무료 · 이 PC 안에서만)\n")
        card, ram = next(iter(cards()), None), ram_gb()
        print(f"  그래픽카드  {f'{card.name} ({card.gb:.0f}GB, 드라이버 {card.driver})' if card else '없음'}\n  메모리      {ram:.0f}GB")
        models, notes = (["5b"], []) if a.cpu else judge(card, ram, a.big or None)
        have = wan.config()
        if have and "14b" in have.get("models", []) and "14b" not in models:
            models.append("14b")                           # 예전에 받은 큰 모델은 계속 쓴다
        files = files_of(models)
        need = sum(f.size for f in files) / 2 ** 30 + PROGRAM_GB
        h = pick_folder(need, a.dir)
        left = need - sum(p.stat().st_size for p in h.rglob("*") if p.is_file()) / 2 ** 30 if h.exists() else need
        print(f"  설치 위치   {h} (빈 공간 {_free_gb(h):.0f}GB)\n")
        print(f"  프로그램 (ComfyUI v0.50.0 · PyTorch · Python {PYTHON})   약 {PROGRAM_GB}GB")
        print(f"  Wan 2.2 {' + '.join(m.upper() for m in models)} 모델   {sum(f.size for f in files) / 1e9:.0f}GB   Apache-2.0 (상업적으로 써도 됨)")
        for n in notes:
            print(f"\n  ※ {n}")
        if left > _free_gb(h):
            raise WanError(f"자리가 모자랍니다. {left:.0f}GB 가 필요한데 {_free_gb(h):.0f}GB 남았습니다. 파일을 정리하거나 --dir 로 다른 드라이브를 정해 주세요.")
        if a.check:
            print("\n설치할 수 있는 PC 입니다.")
            return 0
        if not a.yes and not ask("\n설치할까요?", True):
            return 1
        wan.stop(log=lambda *_: None)                      # 켜져 있으면 파일을 바꿀 수 없다
        install(h, models, card, a.cpu)
        print("\n[3/3] 시험 영상")
        try_out(h, a.cpu)
        print("\n✅ 다 됐습니다. 이제 릴스를 만들면 사진 컷이 알아서 움직입니다. (끄고 싶으면 --wan off)")
        return 0
    except WanError as e:
        print(f"\n[!] {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n멈췄습니다. 다시 실행하면 이어서 받습니다.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
