import {Composition} from 'remotion';
import {Outro, OutroProps} from './Outro';

// 엔진(reels/motion.py)이 --props 로 크기·길이·글자를 넘긴다. 아래 값은 Remotion Studio 미리보기용.
const defaults: OutroProps = {
  title: '치즈 돈까스',
  rating: 4.5,
  price: '12,900원',
  verdict: '재방문 의사 있음',
  cta: '저장하고 팔로우',
  width: 1080,
  height: 1920,
  fps: 30,
  durationInFrames: 66,
  font: '',
  bg: '',
};

export const RemotionRoot: React.FC = () => (
  <Composition
    id="Outro"
    component={Outro}
    width={defaults.width}
    height={defaults.height}
    fps={defaults.fps}
    durationInFrames={defaults.durationInFrames}
    defaultProps={defaults}
    calculateMetadata={({props}) => ({
      width: props.width,
      height: props.height,
      fps: props.fps,
      durationInFrames: props.durationInFrames,
    })}
  />
);
