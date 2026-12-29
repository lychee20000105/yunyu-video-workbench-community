import type { TransitionKind } from '../types';

export const TRANSITION_LABELS: Record<TransitionKind, string> = {
  cut: '直切',
  dissolve: '柔和叠化',
  smoothleft: '动感横滑',
  smoothup: '上滑切换',
  fadeblack: '黑场过渡',
};

const cycle = Object.keys(TRANSITION_LABELS) as TransitionKind[];

export function nextTransition(current: TransitionKind): TransitionKind {
  return cycle[(cycle.indexOf(current) + 1) % cycle.length];
}
