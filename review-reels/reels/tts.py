"""AI 음성 (TTS).

기본: edge-tts (Microsoft 신경망 음성, 무료, API 키 불필요, 인터넷 필요)
      → 단어별 타이밍까지 받아서 자막을 음성에 정확히 맞춤
대체: gTTS (설치되어 있으면) → 그래도 안 되면 무음 + 글자 수 기반 타이밍
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import ff


@dataclass
class Speech:
    text: str
    path: Path | None
    duration: float
    words: list[tuple[float, float, str]] = field(default_factory=list)  # (시작, 끝, 텍스트)
    engine: str = "none"


def _estimate_duration(text: str, rate: int) -> float:
    chars = len(re.sub(r"\s+", "", text))
    base = chars / 6.8 + 0.25 * len(re.findall(r"[.!?,]", text))
    return max(0.9, base / (1 + rate / 100.0))


def _edge_rate(rate: int) -> str:
    return f"{'+' if rate >= 0 else ''}{int(rate)}%"


async def _edge_one(text: str, voice: str, rate: int, out: Path) -> list[tuple[float, float, str]]:
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=_edge_rate(rate), boundary="WordBoundary")
    words = []
    with open(out, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                s = chunk["offset"] / 1e7
                words.append((s, s + chunk["duration"] / 1e7, chunk["text"]))
    if out.stat().st_size == 0:
        raise RuntimeError("edge-tts 가 빈 오디오를 반환했습니다.")
    return words


async def _edge_many(items, voice, rate):
    sem = asyncio.Semaphore(4)

    async def one(text, out):
        async with sem:
            return await _edge_one(text, voice, rate, out)

    return await asyncio.gather(*(one(t, o) for t, o in items), return_exceptions=True)


def _gtts(text: str, out: Path, rate: int) -> None:
    from gtts import gTTS

    raw = out.with_suffix(".raw.mp3")
    gTTS(text, lang="ko").save(str(raw))
    tempo = max(0.5, min(2.0, 1.0 + rate / 100.0 + 0.1))  # gTTS 는 기본 속도가 느린 편
    ff.run(["-i", str(raw), "-filter:a", f"atempo={tempo:.3f}", str(out)])
    raw.unlink(missing_ok=True)


def synthesize_all(texts: list[str], out_dir: Path, voice: str, rate: int, engine: str = "auto",
                   log=print) -> list[Speech]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Speech | None] = [None] * len(texts)
    targets = [(i, t.strip()) for i, t in enumerate(texts)]
    for i, t in targets:
        if not t:
            results[i] = Speech(t, None, 0.6, [], "none")
    pending = [(i, t) for i, t in targets if results[i] is None]

    if engine in ("auto", "edge") and pending:
        try:
            outs = [out_dir / f"voice_{i:02d}.mp3" for i, _ in pending]
            got = asyncio.run(_edge_many([(t, o) for (_, t), o in zip(pending, outs)], voice, rate))
            failed, errors = [], []
            for (i, t), o, res in zip(pending, outs, got):
                if isinstance(res, BaseException):
                    failed.append((i, t))
                    errors.append(res)
                else:
                    results[i] = Speech(t, o, ff.duration_of(o), res, "edge")
            if errors:
                e = errors[0]
                log(f"edge-tts 실패 {len(errors)}건 ({e.__class__.__name__}: {str(e)[:120]})")
            pending = failed
        except ImportError:
            log("edge-tts 가 설치되어 있지 않습니다 (pip install edge-tts).")
        except Exception as e:
            log(f"edge-tts 사용 불가: {e.__class__.__name__}: {str(e)[:160]}")

    if engine in ("auto", "gtts") and pending:
        try:
            import gtts  # noqa: F401
        except ImportError:
            if engine == "gtts":
                log("gTTS 가 설치되어 있지 않습니다 (pip install gTTS).")
        else:
            still = []
            for i, t in pending:
                o = out_dir / f"voice_{i:02d}.mp3"
                try:
                    _gtts(t, o, rate)
                    results[i] = Speech(t, o, ff.duration_of(o), [], "gtts")
                except Exception as e:
                    log(f"gTTS 실패: {e.__class__.__name__}")
                    still.append((i, t))
            pending = still

    if pending:
        if engine != "none":
            log("⚠ AI 음성을 만들지 못해 해당 장면은 무음(자막만)으로 만듭니다. 인터넷 연결을 확인해 주세요.")
        for i, t in pending:
            results[i] = Speech(t, None, _estimate_duration(t, rate), [], "none")

    return [r for r in results if r is not None]
