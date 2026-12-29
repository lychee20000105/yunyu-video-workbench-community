import { nextTransition } from './transitions';
import { trackPointerDrag } from './pointerDrag';
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import {
  CaretDown,
  CaretUp,
  FilmStrip,
  LockSimple,
  Sticker,
  Subtitles,
  Waveform,
} from '@phosphor-icons/react';
import '../styles/compiledTracks.css';
import { clipMediaUrl } from '../api';
import type {
  ClipItem, MotionWidget,
  TimelineSpec,
  TransitionKind,
  VisualCut,
} from '../types';

interface MiniFourTrackProps {
  timeline: TimelineSpec | null;
  hiddenPackaging?: boolean;
  currentTime: number;
  activeBeatId: string | null;
  selectedWidgetId: string | null;
  onSeek: (sec: number) => void;
  onSelectBeat: (beatId: string) => void;
  onSelectWidget: (beatId: string, widgetId: string) => void;
  onChangePauseAfter: (beatId: string, pauseAfter: number) => void;
  onChangeWidgetOffset: (beatId: string, widgetId: string, startOffset: number) => void;
  clipMap: Record<string, ClipItem>;
  onCancelDrag: () => void;
  onSlipCutSourceInLive?: (
    beatId: string,
    cutId: string,
    sourceIn: number,
    previewSeekSec: number,
  ) => void;
  onSlipCutSourceIn: (beatId: string, cutId: string, sourceIn: number) => void;
  onCycleTransition: (beatId: string, cutId: string, nextKind: TransitionKind) => void;
}

function compactWidgetPillText(widget: MotionWidget): string {
  if (widget.kind === 'sticker_image') {
    const count = 1 + widget.clip_ids.length;
    return widget.animation === 'fan_stack' ? `好评叠牌 ×${count}` : `贴纸弹窗 ×${count}`;
  }
  if (widget.kind === 'time_location_badge') {
    return widget.primary_text ? `时间 ${widget.primary_text}` : '时间胶囊';
  }
  if (widget.kind === 'key_stat_callout') {
    return widget.primary_text ? `数据 ${widget.primary_text}` : '数据卡';
  }
  return widget.primary_text ? `章节 ${widget.primary_text}` : '章节卡';
}

const PX_PER_SEC = 58;
const FPS = 30;

function framePosition(start: number, end: number) {
  return { left: start * PX_PER_SEC / FPS, width: (end - start) * PX_PER_SEC / FPS };
}

function LockMark() {
  return <LockSimple className="track-lock" weight="fill" size={14} aria-label="已锁定" />;
}

// These layers only change after an edit. Keep the moving playhead outside
// this component so playback never recreates thousands of word elements.
const CompiledLanes = memo(function CompiledLanes({
  timeline, clipMap, hiddenPackaging,
}: Pick<MiniFourTrackProps, 'clipMap' | 'hiddenPackaging'> & { timeline: TimelineSpec }) {
  const locked = new Set(timeline.user_locks.map(lock => `${lock.target_kind}:${lock.target_id}`));
  const tracks = (['broll', 'aroll'] as const).map(track => {
    const overlay = track === 'broll';
    const segments = timeline.render_segments.filter(segment => segment.track === track);
    return (
      <div key={track} className={`track-lane track-${track}`} data-hidden={overlay && hiddenPackaging}>
        {segments.length === 0 && !timeline.widget_windows?.length && overlay && <span className="track-empty">尚未插入同场镜头</span>}
        {overlay && timeline.widget_windows?.map(w=>{
          const card=timeline.widgets?.find(c=>c.widget_id===w.widget_id);
          return card && <div className="track-piece" key={w.widget_id} title={compactWidgetPillText(card)}
            style={{...framePosition(w.out_start_f,w.out_end_f),background:'var(--accent-amber-soft)',color:'var(--accent-amber-strong)'}}>
            {locked.has('widget:'+w.widget_id)&&<LockMark/>}{compactWidgetPillText(card)}
          </div>;
        })}
        {segments.map((segment, index) => {
          const id = overlay ? segment.cover_id : segment.span_id;
          const isLocked = locked.has(`${overlay ? 'cover' : 'keep_span'}:${id}`);
          const clip = clipMap[segment.clip_id];
          const label = overlay
            ? clip?.relative_path.split('/').pop() || `镜头 ${index + 1}`
            : (timeline.aroll_sources?.find(s=>s.source_id===segment.source_id)?.filename || '原片') + ` ${segment.src_in.toFixed(2)}s`;
          return (
            <div key={id} className="track-piece" data-testid={`track-${track}-${id}`}
              title={`${label} · ${segment.duration.toFixed(2)}s${isLocked ? ' · 已锁定' : ''}`}
              style={framePosition(segment.out_start_f, segment.out_end_f)}>
              {isLocked && <LockMark />}
              <span>{label}</span>
            </div>
          );
        })}
      </div>
    );
  });
  return (
    <>
      <div className="track-lane">
        <div className="track-dialogue" data-testid="track-dialogue" style={{ width: timeline.duration * PX_PER_SEC }}>
          {Array.from({ length: Math.ceil(timeline.duration / 2) }, (_, i) => (
            <span key={i} style={{ left: i * 2 * PX_PER_SEC }}>{i * 2}s</span>
          ))}
        </div>
        {timeline.cut_boundaries.map(cut => (
          <div className="track-cut" key={cut.cut_boundary_id} style={{ left: cut.out_f * PX_PER_SEC / FPS }}
            title={cut.left_source_id!==cut.right_source_id ? '跨片接缝' : `剪口 · 原片 ${cut.left_src_out.toFixed(2)}s 至 ${cut.right_src_in.toFixed(2)}s 已删`}>
            {locked.has(`cut_boundary:${cut.cut_boundary_id}`) && <LockMark />}
          </div>
        ))}
      </div>
      {tracks}
      <div className="track-lane track-words" data-hidden={hiddenPackaging}>
        {!timeline.mapped_words.length && <span className="track-empty">暂无转写字幕</span>}
        {timeline.mapped_words.map(word => (
          <div key={word.word_id} className="track-piece" data-testid={`track-word-${word.word_id}`}
            style={framePosition(word.out_start_f, word.out_end_f)} title={word.display_text}>
            {locked.has(`word:${word.word_id}`) && <LockMark />}
            <span>{word.display_text}</span>
          </div>
        ))}
      </div>
    </>
  );
});

export function MiniFourTrack({
  timeline,
  hiddenPackaging = false,
  currentTime,
  activeBeatId,
  selectedWidgetId,
  onSeek,
  onSelectBeat,
  onSelectWidget,
  onChangePauseAfter,
  onChangeWidgetOffset,
  clipMap, onCancelDrag, onSlipCutSourceInLive,
  onSlipCutSourceIn,
  onCycleTransition,
}: MiniFourTrackProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [dragHint, setDragHint] = useState<string | null>(null);
  const lanesRef = useRef<HTMLDivElement | null>(null);
  const compiled = timeline?.base_mode === 'talking_head_aroll' && !!(timeline.aroll_source || timeline.aroll_sources?.length);
  const voiceBeats = timeline?.base_mode !== 'talking_head_aroll';

  useEffect(() => {
    const scroller = lanesRef.current?.parentElement;
    if (!compiled || !scroller) return;
    const x = currentTime * PX_PER_SEC;
    if (x < scroller.scrollLeft || x > scroller.scrollLeft + scroller.clientWidth - 6) {
      scroller.scrollLeft = Math.max(0, x - scroller.clientWidth / 4);
    }
  }, [compiled, currentTime, collapsed]);

  const totalWidth = useMemo(() => {
    const dur = timeline?.duration || 10;
    return Math.max(760, Math.ceil(dur * PX_PER_SEC) + 80);
  }, [timeline?.duration]);

  const handleTrackSeek = (e: React.PointerEvent<HTMLDivElement>) => {
    const lanes = lanesRef.current;
    if (!lanes || !timeline || e.button !== 0) return;
    const seek = (clientX: number) => {
      const x = Math.max(0, clientX - lanes.getBoundingClientRect().left);
      onSeek(Math.min(timeline.duration, x / PX_PER_SEC));
    };
    seek(e.clientX);
    if (compiled) trackPointerDrag(e, dx => seek(e.clientX + dx), () => {});
  };

  const handleTrackKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!timeline || !compiled) return;
    const step = e.shiftKey ? 1 : 1 / FPS;
    const target = { ArrowLeft: currentTime - step, ArrowRight: currentTime + step,
      Home: 0, End: timeline.duration }[e.key];
    if (target === undefined) return;
    e.preventDefault();
    onSeek(Math.max(0, Math.min(timeline.duration, target)));
  };

  const startTimeDrag = (
    event: React.PointerEvent<HTMLDivElement>,
    initial: number,
    pixelsPerSecond: number,
    maximum: number,
    preview: (seconds: number) => void,
    commit: (seconds: number) => void,
  ) => {
    let latest = initial;
    trackPointerDrag(event, (dx) => {
      const seconds = Math.max(0, Math.min(maximum, initial + dx / pixelsPerSecond));
      latest = Number(seconds.toFixed(2));
      preview(latest);
    }, () => {
      setDragHint(null);
      if (latest !== initial) commit(latest);
      else onCancelDrag();
    }, () => { setDragHint(null); onCancelDrag(); });
  };

  const startPauseDrag = (
    event: React.PointerEvent<HTMLDivElement>,
    beatId: string,
    pause: number,
  ) => {
    event.stopPropagation();
    startTimeDrag(event, pause, PX_PER_SEC, 3.5,
      (value) => setDragHint(`句间气口：${value.toFixed(2)}s`),
      (value) => onChangePauseAfter(beatId, value),
    );
  };

  const startWidgetOffsetDrag = (
    event: React.PointerEvent<HTMLDivElement>,
    beatId: string,
    beatDur: number,
    widget: MotionWidget,
  ) => {
    event.stopPropagation();
    onSelectWidget(beatId, widget.widget_id);
    startTimeDrag(event, widget.start_offset, PX_PER_SEC, Math.max(0, beatDur - 0.25),
      (value) => setDragHint(`贴纸弹出延迟：+${value.toFixed(2)}s`),
      (value) => onChangeWidgetOffset(beatId, widget.widget_id, value),
    );
  };

  const startSlipDrag = (
    event: React.PointerEvent<HTMLDivElement>,
    beatId: string,
    cut: VisualCut,
    cutStartSec: number,
  ) => {
    event.stopPropagation();
    onSelectBeat(beatId);
    const clip = clipMap[cut.clip_id];
    if (clip?.media_type !== 'video') return;
    const last = Math.max(0, Math.floor((clip.duration - 1 / (clip.fps || 30)) * 100) / 100);
    startTimeDrag(event, cut.source_in, 28, last,
      (value) => {
        setDragHint(`原片入点 Slip：${value.toFixed(2)}s`);
        onSlipCutSourceInLive?.(beatId, cut.cut_id, value, cutStartSec + 0.05);
      },
      (value) => onSlipCutSourceIn(beatId, cut.cut_id, value),
    );
  };

  return (
    <section
      className="mini-four-track"
      style={{ height: collapsed ? 30 : 174 }}
      data-testid="mini-four-track"
    >
      <div className="track-header-bar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <strong style={{ color: 'var(--ink-primary)' }}>轻量四轨时间轴</strong>
          <span className="font-mono">
            {compiled ? `${timeline.keep_spans.length} 段原声 · ${timeline.cut_boundaries.length} 处剪口 · ${timeline.duration.toFixed(2)}s`
              : timeline ? `${timeline.beats.length} 句 · 总长 ${timeline.duration.toFixed(1)}s` : '等待生成工程'}
          </span>
          {dragHint && <span className="badge badge-amber font-mono">{dragHint}</span>}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
            {compiled ? '拖动定位 · 左右键逐帧查看' : `${voiceBeats ? '拖波形右缘调气口 · ' : ''}拖贴纸改延迟 · 拖镜头内滑块挪入点`}
          </span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ height: 22, padding: '0 6px', fontSize: 11 }}
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? <CaretUp size={13} /> : <CaretDown size={13} />}
            {collapsed ? '展开四轨' : '折叠'}
          </button>
        </div>
      </div>

      {!collapsed && (
        <div className="track-body">
          <div className={compiled ? 'track-labels compiled-labels' : 'track-labels'}>
            <div className="track-label-cell">
              <Waveform size={12} color="var(--accent-amber)" /> {compiled ? '连续原声' : '配音波形'}
            </div>
            <div className="track-label-cell">
              {compiled ? <><FilmStrip size={12} color="var(--accent-amber)" /> B-roll 覆盖</>
                : <><Sticker size={12} color="var(--accent-amber)" /> 贴纸字卡</>}
            </div>
            <div className="track-label-cell">
              <FilmStrip size={12} color={compiled ? 'var(--status-ok)' : 'var(--accent-amber)'} /> {compiled ? 'A-roll 真人' : '主画转场'}
            </div>
            <div className="track-label-cell">
              <Subtitles size={12} color="var(--accent-amber)" /> 同步字幕
            </div>
          </div>

          <div className="track-lanes-scroll">
            <div
              ref={lanesRef}
              className={compiled ? 'track-lanes-inner compiled-tracks' : 'track-lanes-inner'}
              style={{ width: totalWidth }}
              onPointerDown={handleTrackSeek}
              {...(compiled && {
                tabIndex: 0, role: 'slider', 'aria-label': '成片播放位置', 'aria-valuemin': 0,
                'aria-valuemax': timeline.duration, 'aria-valuenow': currentTime, onKeyDown: handleTrackKey,
              })}
            >
              {compiled ? <CompiledLanes timeline={timeline} clipMap={clipMap} hiddenPackaging={hiddenPackaging} /> : <>
              {/* Track 1: 64-point voice waveform + pause_after breath handle */}
              <div className="track-lane">
                {timeline?.beats.map((beat) => {
                  const left = beat.start_sec * PX_PER_SEC;
                  const totalW = Math.max(24, beat.duration * PX_PER_SEC);
                  const audioW = Math.max(18, beat.audio_duration * PX_PER_SEC);
                  const peaks =
                    beat.waveform_peaks.length > 0
                      ? beat.waveform_peaks
                      : Array.from({ length: 24 }, (_, i) => 0.25 + ((i * 7) % 10) * 0.06);
                  const active = activeBeatId === beat.beat_id;

                  return (
                    <motion.div
                      key={beat.beat_id}
                      layout
                      style={{
                        position: 'absolute',
                        top: 4,
                        bottom: 4,
                        left,
                        width: totalW - 2,
                        borderRadius: 6,
                        background: active ? 'var(--accent-amber-soft)' : 'var(--bg-card)',
                        border: active
                          ? '1px solid var(--accent-amber)'
                          : '1px solid var(--border-hairline)',
                        overflow: 'hidden',
                        display: 'flex',
                        alignItems: 'center',
                      }}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectBeat(beat.beat_id);
                        onSeek(beat.start_sec);
                      }}
                    >
                      <svg
                        width={audioW}
                        height={28}
                        viewBox={`0 0 ${peaks.length} 28`}
                        preserveAspectRatio="none"
                        style={{ display: 'block', flexShrink: 0 }}
                      >
                        {peaks.map((peak, i) => {
                          const h = Math.max(2, peak * 24);
                          return (
                            <rect
                              key={i}
                              x={i + 0.15}
                              y={(28 - h) / 2}
                              width={0.68}
                              height={h}
                              rx={0.3}
                              fill="var(--accent-amber)"
                              opacity={active ? 0.95 : 0.72}
                            />
                          );
                        })}
                      </svg>
                      {voiceBeats && <div
                        title={`拖动调节句间气口（当前 ${beat.pause_after.toFixed(2)}s）`}
                        onPointerDown={(e) => startPauseDrag(e, beat.beat_id, beat.pause_after)}
                        style={{
                          position: 'absolute',
                          right: 0,
                          top: 0,
                          bottom: 0,
                          width: 7,
                          cursor: 'ew-resize',
                          background: 'rgba(184, 131, 70, 0.26)',
                        }}
                      />}
                    </motion.div>
                  );
                })}
              </div>

              {/* Track 2: Motion widgets & stickers (horizontal side-by-side compact capsules when 2+ overlays exist in a beat) */}
              <div className="track-lane">
                {timeline?.beats.flatMap((beat) => {
                  const count = beat.widgets.length;
                  if (count === 0) return [];
                  const beatLeft = beat.start_sec * PX_PER_SEC;
                  const beatWidth = Math.max(count * 78, beat.duration * PX_PER_SEC);
                  const gap = 4;
                  const slotWidth =
                    count > 1 ? Math.max(66, (beatWidth - (count - 1) * gap - 4) / count) : 0;

                  return beat.widgets.map((widget, wIdx) => {
                    const dur = widget.duration || Math.max(0.5, beat.duration - widget.start_offset);
                    const left =
                      count > 1
                        ? beatLeft + wIdx * (slotWidth + gap)
                        : (beat.start_sec + widget.start_offset) * PX_PER_SEC;
                    const width = count > 1 ? slotWidth : Math.max(66, dur * PX_PER_SEC) - 2;
                    const selected = selectedWidgetId === widget.widget_id;
                    const label = compactWidgetPillText(widget);

                    return (
                      <motion.div
                        key={widget.widget_id}
                        layout
                        title={`${label}（延迟 +${widget.start_offset.toFixed(2)}s，左右拖动调延迟）`}
                        onPointerDown={(e) =>
                          startWidgetOffsetDrag(e, beat.beat_id, beat.duration, widget)
                        }
                        style={{
                          position: 'absolute',
                          top: 5,
                          height: 26,
                          left,
                          width,
                          borderRadius: 6,
                          padding: '0 7px',
                          display: 'flex',
                          alignItems: 'center',
                          fontSize: 10.5,
                          lineHeight: 1,
                          fontWeight: 500,
                          cursor: 'grab',
                          background: selected ? 'var(--accent-amber)' : 'var(--bg-card)',
                          color: selected ? '#fff' : 'var(--accent-amber-strong)',
                          border: selected
                            ? '1px solid var(--accent-amber)'
                            : '1px solid rgba(184,131,70,0.45)',
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          zIndex: selected ? 4 : 2,
                        }}
                      >
                        {label}
                      </motion.div>
                    );
                  });
                })}
              </div>

              {/* Track 3: Visual cuts + slip source_in + transition diamond */}
              <div className="track-lane">
                {timeline?.beats.flatMap((beat) => {
                  const cuts = beat.cuts.length ? beat.cuts : beat.aroll_clip ? [beat.aroll_clip] : [];
                  const net = cuts.reduce((s, c) => s + c.duration, 0) || 1;
                  let offset = 0;
                  return cuts.map((cut, cIdx) => {
                    const segDur = (beat.duration * cut.duration) / net;
                    const cutStartSec = beat.start_sec + offset;
                    const left = cutStartSec * PX_PER_SEC;
                    const width = Math.max(26, segDur * PX_PER_SEC);
                    offset += segDur;
                    const hasTrans = cut.transition_out.kind !== 'cut';

                    return (
                      <motion.div
                        key={cut.cut_id}
                        layout
                        onPointerDown={beat.cuts.length ? (e) => startSlipDrag(e, beat.beat_id, cut, cutStartSec) : undefined}
                        title={beat.cuts.length ? `拖动调节原片入点（当前 ${cut.source_in.toFixed(1)}s）` : '真人口播'}
                        style={{
                          position: 'absolute',
                          top: 4,
                          bottom: 4,
                          left,
                          width: width - 3,
                          borderRadius: 7,
                          overflow: 'hidden',
                          border: '1px solid var(--border-strong)',
                          background: 'var(--stage-bezel)',
                          cursor: beat.cuts.length ? 'ew-resize' : 'pointer',
                        }}
                      >
                        <img
                          src={clipMediaUrl(cut.clip_id, 'cover')}
                          alt=""
                          draggable={false}
                          style={{
                            width: '100%',
                            height: '100%',
                            objectFit: 'cover',
                            opacity: 0.85,
                            pointerEvents: 'none',
                          }}
                        />
                        <span
                          className="font-mono"
                          style={{
                            position: 'absolute',
                            bottom: 2,
                            left: 4,
                            fontSize: 9.5,
                            color: '#fff',
                            textShadow: '0 1px 4px rgba(0,0,0,0.9)',
                          }}
                        >
                          in {cut.source_in.toFixed(1)}s
                        </span>

                        {beat.cuts.length > 0 && cIdx === cuts.length - 1 && (
                          <button
                            type="button"
                            title={`转场：${cut.transition_out.kind}（点击切换）`}
                            onPointerDown={(e) => e.stopPropagation()}
                            onClick={(e) => {
                              e.stopPropagation();
                              onCycleTransition(beat.beat_id, cut.cut_id, nextTransition(cut.transition_out.kind));
                            }}
                            style={{
                              position: 'absolute',
                              right: -1,
                              top: '50%',
                              transform: 'translateY(-50%) rotate(45deg)',
                              width: 11,
                              height: 11,
                              borderRadius: 2,
                              border: '1px solid #fff',
                              background: hasTrans ? 'var(--accent-amber)' : 'rgba(28,25,23,0.75)',
                              padding: 0,
                              zIndex: 4,
                            }}
                          />
                        )}
                      </motion.div>
                    );
                  });
                })}
              </div>

              {/* Track 4: Subtitles synced with BeatCardList */}
              <div className="track-lane">
                {timeline?.beats.map((beat) => {
                  const left = beat.start_sec * PX_PER_SEC;
                  const width = Math.max(24, beat.duration * PX_PER_SEC);
                  const active = activeBeatId === beat.beat_id;
                  return (
                    <motion.div
                      key={beat.beat_id}
                      layout
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectBeat(beat.beat_id);
                        onSeek(beat.start_sec);
                      }}
                      style={{
                        position: 'absolute',
                        top: 4,
                        bottom: 4,
                        left,
                        width: width - 2,
                        borderRadius: 5,
                        padding: '0 6px',
                        display: 'flex',
                        alignItems: 'center',
                        fontSize: 10.5,
                        cursor: 'pointer',
                        background: active ? 'var(--accent-amber-soft)' : 'var(--bg-card)',
                        color: active ? 'var(--ink-primary)' : 'var(--ink-secondary)',
                        fontWeight: active ? 600 : 400,
                        border: active
                          ? '1px solid var(--accent-amber)'
                          : '1px solid var(--border-hairline)',
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {beat.text}
                    </motion.div>
                  );
                })}
              </div>

              </>}
              {/* Champagne-gold Playhead */}
              <div
                className="playhead-line"
                style={{ left: currentTime * PX_PER_SEC }}
              >
                <div className="playhead-knob" />
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
