import type { PointerEvent as ReactPointerEvent } from 'react';

export function trackPointerDrag(
  event: ReactPointerEvent<HTMLDivElement>,
  onMove: (dx: number, dy: number) => void,
  onFinish: () => void,
  onCancel?: () => void,
) {
  const { currentTarget: node, pointerId, clientX, clientY } = event;
  const controller = new AbortController();
  const options = { signal: controller.signal };
  function end(commit: boolean) {
    controller.abort();
    if (node.hasPointerCapture(pointerId)) node.releasePointerCapture(pointerId);
    if (commit && node.isConnected) onFinish();
    else onCancel?.();
  }
  node.setPointerCapture(pointerId);
  window.addEventListener('pointermove', (e) => {
    if (e.pointerId === pointerId) onMove(e.clientX - clientX, e.clientY - clientY);
  }, options);
  window.addEventListener('pointerup', e => { if (e.pointerId === pointerId) end(true); }, options);
  for (const type of ['pointercancel', 'lostpointercapture'] as const) {
    window.addEventListener(type, e => { if (e.pointerId === pointerId) end(false); }, options);
  }
  window.addEventListener('blur', () => end(false), options);
}
