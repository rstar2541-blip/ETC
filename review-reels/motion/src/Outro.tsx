import {useEffect, useState} from 'react';
import {
  AbsoluteFill,
  Img,
  continueRender,
  delayRender,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';

export type OutroProps = {
  title: string;
  rating: number | null;
  price: string;
  verdict: string;
  cta: string;
  width: number;
  height: number;
  fps: number;
  durationInFrames: number;
  font: string; // public 폴더 안 글꼴 파일 이름
  bg: string; // public 폴더 안 배경(마지막 장면) 이미지 이름
};

const YELLOW = 'rgb(255,230,0)';
const FONT = 'ReelsFont';

// 내장 엔딩 카드(reels/motion.py)와 같은 감쇠 스프링 느낌
const pop = {damping: 11, stiffness: 170, mass: 0.6};

const Star: React.FC<{size: number; fill: number; id: string}> = ({size, fill, id}) => {
  const pts: string[] = [];
  for (let k = 0; k < 10; k++) {
    const a = -Math.PI / 2 + (k * Math.PI) / 5;
    const r = k % 2 === 0 ? 48 : 21.6;
    pts.push(`${50 + r * Math.cos(a)},${54 + r * Math.sin(a)}`);
  }
  const poly = pts.join(' ');
  return (
    <svg width={size} height={size} viewBox="0 0 100 100">
      <defs>
        <clipPath id={id}>
          <rect x="0" y="0" width={100 * Math.max(0, Math.min(1, fill))} height="100" />
        </clipPath>
      </defs>
      <polygon points={poly} fill="rgba(255,255,255,0.28)" />
      <polygon points={poly} fill={YELLOW} clipPath={`url(#${id})`} />
    </svg>
  );
};

export const Outro: React.FC<OutroProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const u = Math.min(width, height) / 1080;
  const vertical = height > width;

  // 글꼴 불러오기 (다 불러올 때까지 렌더를 기다림)
  const [handle] = useState(() => (p.font ? delayRender('font') : null));
  useEffect(() => {
    if (!p.font || handle === null) return;
    const face = new FontFace(FONT, `url(${staticFile(p.font)})`);
    face
      .load()
      .then((f) => {
        document.fonts.add(f);
        continueRender(handle);
      })
      .catch(() => continueRender(handle));
  }, [p.font, handle]);

  const s = (delayFrames: number, config = pop) =>
    spring({frame: frame - delayFrames, fps, config});

  const title = s(2);
  const line = s(16, {damping: 16, stiffness: 120, mass: 0.7});
  const cta = s(24, {damping: 9, stiffness: 160, mass: 0.6});
  const pulse = frame > 42 ? 1 + 0.035 * Math.sin(((frame - 42) / fps) * 2 * Math.PI * 1.4) : 1;
  const sub = [p.price, p.verdict].filter(Boolean).join(' · ');
  const rating = p.rating === null || p.rating === undefined ? null : Math.max(0, Math.min(5, p.rating));

  return (
    <AbsoluteFill style={{backgroundColor: 'black', fontFamily: `${FONT}, sans-serif`, fontWeight: 800}}>
      {p.bg ? (
        <Img
          src={staticFile(p.bg)}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            filter: `blur(${28 * u}px) brightness(0.5)`,
            transform: 'scale(1.08)',
          }}
        />
      ) : null}
      <AbsoluteFill
        style={{
          alignItems: 'center',
          justifyContent: 'center',
          gap: 46 * u,
          paddingBottom: vertical ? height * 0.12 : height * 0.04,
          color: 'white',
          textAlign: 'center',
        }}
      >
        <div
          style={{
            fontSize: 92 * u,
            maxWidth: width * 0.86,
            opacity: Math.min(1, title * 1.6),
            transform: `translateY(${(1 - title) * 30 * u}px) scale(${0.6 + 0.4 * title})`,
            textShadow: `0 ${4 * u}px ${12 * u}px rgba(0,0,0,0.6)`,
          }}
        >
          {p.title}
        </div>
        {rating !== null ? (
          <div style={{display: 'flex', alignItems: 'center', gap: 14 * u}}>
            {[0, 1, 2, 3, 4].map((k) => {
              const q = s(8 + 2 * k, {damping: 8, stiffness: 180, mass: 0.5});
              return (
                <div key={k} style={{transform: `scale(${q})`, opacity: Math.min(1, q * 2)}}>
                  <Star size={96 * u} fill={rating - k} id={`st${k}`} />
                </div>
              );
            })}
            <div
              style={{
                marginLeft: 10 * u,
                fontSize: 58 * u,
                color: YELLOW,
                transform: `scale(${0.7 + 0.3 * s(18)})`,
                opacity: Math.min(1, s(18) * 2),
              }}
            >
              {rating}
            </div>
          </div>
        ) : null}
        {sub ? (
          <div
            style={{
              fontSize: 50 * u,
              maxWidth: width * 0.86,
              opacity: Math.min(1, line * 1.5),
              transform: `translateY(${(1 - line) * 60 * u}px)`,
            }}
          >
            {sub}
          </div>
        ) : null}
        {p.cta ? (
          <div
            style={{
              fontSize: 56 * u,
              color: 'rgb(20,20,20)',
              background: YELLOW,
              borderRadius: 999,
              padding: `${22 * u}px ${46 * u}px`,
              opacity: Math.min(1, cta * 2),
              transform: `scale(${interpolate(cta, [0, 1], [0, 1]) * pulse})`,
            }}
          >
            {p.cta}
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
