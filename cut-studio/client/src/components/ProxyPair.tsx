import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { clipMediaUrl, diagnoseMediaError } from '../api';
import type { VideoPoint } from './stagePreview';

interface Props {
  current: VideoPoint | null;
  next: VideoPoint | null;
  playing: boolean;
  seekVersion: number;
  style: CSSProperties;
}

function prepare(video: HTMLVideoElement, point: VideoPoint, exact: boolean) {
  if (video.dataset.key !== point.key) {
    video.pause();
    video.dataset.key = point.key;
    const url = clipMediaUrl(point.clipId, 'proxy', point.windowIndex);
    if (video.src !== url || video.error) {
      video.src = url;
      return false;
    }
  }
  if (video.readyState < 1 || video.error) return false;
  const limit = Number.isFinite(video.duration) ? Math.max(0, video.duration - 0.001) : 6;
  const target = Math.min(point.offset, limit);
  if ((exact || !video.seeking) && Math.abs(video.currentTime - target) > (exact ? 0.0005 : 0.08)) {
    video.currentTime = target;
    return false;
  }
  return video.readyState >= 2 && !video.seeking;
}

// Keep both decoders mounted. The player is driven by the caller's time, including
// on canplay/seeked callbacks, with no independent time accumulator in either slot.
export function ProxyPair({ current, next, playing, seekVersion, style }: Props) {
  const a = useRef<HTMLVideoElement>(null);
  const b = useRef<HTMLVideoElement>(null);
  const active = useRef<HTMLVideoElement | null>(null);
  const lastSeek = useRef(-1);
  const parked = useRef<VideoPoint | null>(null);
  const failed = useRef('');
  const [reason, setReason] = useState('');

  const sync = () => {
    if (!a.current || !b.current) return;
    const previous = active.current;
    const spare = previous === a.current ? b.current : a.current;
    if (!current) {
      previous?.pause();
      if (next) prepare(spare, next, true);
      return;
    }

    const video = previous?.dataset.key === current.key ? previous : spare;
    if (video !== previous) previous?.pause();
    // A buffered audio element can still spend several refreshes at its initial
    // timestamp. Hold the parked frame until the master actually advances.
    const seeking = seekVersion !== lastSeek.current;
    if (!playing || seeking) parked.current = current;
    if (parked.current?.key !== current.key || parked.current.offset !== current.offset) parked.current = null;
    if (parked.current) video.pause();
    const ready = prepare(video, current, !playing || seeking);
    if (video.readyState >= 1 || video.seeking) lastSeek.current = seekVersion;
    if (video.error && failed.current !== current.key) {
      failed.current = current.key;
      void diagnoseMediaError(video.src).then(message => {
        if (failed.current === current.key) setReason(message);
      });
    } else if (!video.error && failed.current) {
      failed.current = '';
      setReason('');
    }
    if (!ready) return;

    if (previous !== video) {
      // Hold the last decoded frame until the destination frame is displayable.
      if (previous) previous.style.opacity = '0';
      video.style.opacity = '1';
      active.current = video;
    }
    Object.assign(video.style, style);
    if (playing && !parked.current && video.paused && !video.ended) void video.play().catch(() => undefined);

    if (next) {
      const standby = video === a.current ? b.current : a.current;
      prepare(standby, next, true);
    }
  };
  // Sync on both master-clock updates and decoder readiness. React event props
  // always reference the latest target, so a late seek cannot reveal a stale slot.
  useLayoutEffect(sync);
  const events = {
    onLoadedMetadata: sync, onLoadedData: sync, onCanPlay: sync, onSeeked: sync, onError: sync,
  };
  return (
    <div style={{ position: 'absolute', inset: 0, visibility: current ? 'visible' : 'hidden' }}>
      {([a, b] as const).map((ref, i) => (
        <video key={i} ref={ref} className="stage-video" data-slot={i ? 'B' : 'A'}
          muted playsInline preload="auto" {...events}
          style={{ position: 'absolute', inset: 0, opacity: 0 }} />
      ))}
      {reason && <div role="status" style={{ position: 'absolute', inset: 0, display: 'grid',
        placeItems: 'center', color: '#fff', background: '#111b', textAlign: 'center' }}>
        <div>{reason}
          <button type="button" className="btn btn-sm" onClick={e => {
            e.stopPropagation();
            for (const slot of [a.current, b.current]) {
              if (slot?.error && slot.dataset.key === failed.current) delete slot.dataset.key;
            }
            failed.current = '';
            setReason('');
            sync();
          }}>重新加载画面</button>
        </div>
      </div>}
    </div>
  );
}
