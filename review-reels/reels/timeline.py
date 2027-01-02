"""편집 결정 목록(EDL). 모든 편집 방식(리뷰·토크·몽타주·쇼츠)이 이 구조 하나를 만들고,
합성기(compositor)·음향(mix)·검수(qc)는 이 구조만 읽는다.

시간 규칙
- 그림은 프레임 번호, 소리와 자막은 초 단위.
- shot.start = 앞 컷과 바뀌는 순간. 전환이 있으면 그 순간을 가운데 두고 양쪽으로 겹친다.
  겹치는 만큼(pre·post)은 원본에서 앞뒤로 더 읽는다.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

FPS = 30


@dataclass
class Shot:
    media: int                      # 소재 번호
    start: int                      # 타임라인 시작 프레임
    frames: int                     # 길이 (프레임)
    src_in: float = 0.0             # 원본 시작 시각(초). 사진이면 0
    speed: float = 1.0              # 1보다 작으면 느리게
    move: str = "hold"              # hold | in | out | left | right | up | down
    amount: float = 0.0             # 움직임 크기 (0.06 = 6%)
    zoom: float = 1.0               # 기본 확대 (점프컷 가리기 등)
    focus: tuple | None = None      # 보여 줄 점을 직접 지정: (가로, 세로) 0~1, 움직이면 ((컷이 시작되고 몇 초, 가로, 세로), …)
    frame: str = "auto"             # auto | fill | fit(전체) | fit:0.72(가로 또는 세로의 72%만 보이게)
    link: bool = False              # 앞 컷과 같은 촬영이 이어짐 → 기준 크기를 똑같이 맞춘다
    stabilize: bool = True
    sync: bool = False              # 소리(말·노래)와 함께 찍힌 화면 → 다른 구간으로 바꾸면 안 된다
    trans: str = "cut"              # 이 컷으로 들어오는 전환: cut | dissolve | push_left | push_right | push_up | dip | morph
    trans_frames: int = 0
    gain: tuple[float, float, float] = (1.0, 1.0, 1.0)   # B G R 색 맞춤
    gamma: float = 1.0
    sound: float = 0.0              # 원본 소리 크기 0~1
    scene: int = 0                  # 대본 장면 번호 (0부터)
    why: str = ""                   # 고른 이유 (편집 리포트용)

    @property
    def end(self) -> int:
        return self.start + self.frames

    @property
    def t0(self) -> float:
        return self.start / FPS

    @property
    def t1(self) -> float:
        return self.end / FPS

    @property
    def src_len(self) -> float:
        return self.frames / FPS * self.speed


@dataclass
class Caption:
    start: float
    end: float
    lines: list[list[tuple[str, float, float]]]   # 줄 → (단어, 시작, 끝)
    live: bool = False                            # 내레이션이 있는 영상에서, 내레이션이 아니라 현장에서 들리는 말

    @property
    def words(self) -> list[tuple[str, float, float]]:
        return [w for ln in self.lines for w in ln]

    @property
    def text(self) -> str:
        return " ".join(w[0] for w in self.words).replace("\u00a0", " ")


@dataclass
class Badge:
    """화면에 잠깐 뜨는 글."""
    start: float
    end: float
    text: str
    y: dict[str, int] = field(default_factory=dict)   # 화면별 세로 위치
    kind: str = "box"                                 # box = 노란 강조 박스 · note = 사진 아래의 작은 글 (날짜·장소) · title = 위쪽 제목 자리의 장 제목 · big = 화면 가운데 큰 글 (3·2·1, D-3) · stamp = 쾅 찍히는 빨간 도장 (완료)
    plate: bool = False                               # note 가 사진 위에 겹쳐 어두운 바탕이 필요함
    x: dict[str, int] = field(default_factory=dict)   # 화면별 가로 위치 (stamp)


@dataclass
class Clip:
    """타임라인 위의 소리 조각."""
    path: str
    at: float                       # 놓을 시각(초)
    src_in: float = 0.0
    length: float = 0.0             # 0 이면 끝까지
    volume: float = 1.0
    fade_in: float = 0.01
    fade_out: float = 0.01
    speed: float = 1.0


@dataclass
class Timeline:
    mode: str = "review"
    frames: int = 0
    shots: list[Shot] = field(default_factory=list)
    captions: list[Caption] = field(default_factory=list)
    badges: list[Badge] = field(default_factory=list)
    title: str = ""
    title_until: float | None = None        # None 이면 끝까지
    voice: list[Clip] = field(default_factory=list)
    sound: list[Clip] = field(default_factory=list)      # 원본 소리
    music: Clip | None = None
    scored: bool = False                    # 이 영상에 맞춰 쓴 음악이라 박자를 재거나 밀지 않고 적은 자리부터 그대로 쓴다
    words: list[tuple[str, float, float]] = field(default_factory=list)  # 말한 단어 전부 (자막 재료)
    breaks: list[int] = field(default_factory=list)      # 새 자막으로 시작할 단어 번호 (장면·문장이 바뀌는 곳)
    said: list[int] = field(default_factory=list)        # 그 가운데 사람이 컷에 적은 현장 말(say)이 시작되는 곳 (그 컷 안에서만 보인다)
    names: list[str] = field(default_factory=list)       # 자막에서 갈라지면 안 되는 말 (상품명)
    show_captions: bool = True              # False 면 화면에는 안 넣고 자막 파일만 만든다
    caption_y: dict[str, int] = field(default_factory=dict)
    fade_out: float = 0.0                   # 마지막에 화면을 어둡게 (초)
    outro_frames: int = 0                   # 마지막 컷 뒤에 붙는 엔딩 카드 길이 (겹치는 부분 제외)
    ai_motion: bool = False                 # 사진 움직임을 AI(Wan 2.2)로 만들었다 (올릴 때 AI 표시)
    notes: list[str] = field(default_factory=list)

    @property
    def total_frames(self) -> int:
        return self.frames + self.outro_frames

    @property
    def duration(self) -> float:
        return self.total_frames / FPS

    def shot_at(self, t: float) -> int:
        """t초에 보이는 컷 번호."""
        f = int(t * FPS)
        for i, s in enumerate(self.shots):
            if f < s.end:
                return i
        return len(self.shots) - 1

    # ---- 전환에 필요한 여분
    def handles(self, i: int) -> tuple[int, int]:
        """i번 컷이 전환 때문에 앞·뒤로 더 보여야 하는 프레임 수."""
        s = self.shots[i]
        pre = s.trans_frames // 2 if i > 0 and s.trans != "cut" else 0
        post = 0
        if i + 1 < len(self.shots):
            n = self.shots[i + 1]
            if n.trans != "cut":
                post = n.trans_frames - n.trans_frames // 2
        return pre, post

    def cuts(self) -> list[float]:
        return [s.t0 for s in self.shots[1:]]

    def problems(self) -> list[str]:
        """구조가 맞는지 (프로그램 오류 잡기용)."""
        bad, at = [], 0
        for i, s in enumerate(self.shots):
            if s.start != at:
                bad.append(f"컷 {i + 1} 시작이 {at} 가 아니라 {s.start}")
            if s.frames < 1:
                bad.append(f"컷 {i + 1} 길이가 {s.frames}")
            at = s.end
        if self.shots and at != self.frames:
            bad.append(f"컷 합계 {at} != 전체 {self.frames}")
        for a, b in zip(self.captions, self.captions[1:]):
            if b.start < a.end - 1e-3:
                bad.append(f"자막이 겹침: '{a.text}' / '{b.text}'")
        return bad

    # ---- 저장·불러오기
    def to_dict(self) -> dict:
        d = asdict(self)
        for s in d["shots"]:
            s["src_in"] = round(s["src_in"], 3)
        return d

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def from_dict(cls, d: dict) -> "Timeline":
        d = dict(d)
        shots = []
        for s in d.pop("shots", []):
            s = dict(s)
            s["focus"] = tuple(tuple(p) if isinstance(p, list) else p for p in s["focus"]) if s.get("focus") else None
            s["gain"] = tuple(s.get("gain") or (1.0, 1.0, 1.0))
            shots.append(Shot(**s))
        caps = [Caption(c["start"], c["end"], [[tuple(w) for w in ln] for ln in c["lines"]], bool(c.get("live"))) for c in d.pop("captions", [])]
        badges = [Badge(**b) for b in d.pop("badges", [])]
        voice = [Clip(**c) for c in d.pop("voice", [])]
        sound = [Clip(**c) for c in d.pop("sound", [])]
        music = d.pop("music", None)
        words = [tuple(w) for w in d.pop("words", [])]
        return cls(shots=shots, captions=caps, badges=badges, voice=voice, sound=sound,
                   music=Clip(**music) if music else None, words=words, **d)

    @classmethod
    def load(cls, path: Path) -> "Timeline":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
