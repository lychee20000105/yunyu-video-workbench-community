import { nextTransition, TRANSITION_LABELS } from './transitions';
import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, Reorder, motion } from 'motion/react';
import {
  ArrowDown,
  ArrowUp,
  ArrowsLeftRight,
  Clock,
  DotsSixVertical,
  FilmStrip,
  Play,
  Plus,
  Scissors,
  Sparkle,
  SpeakerHigh,
  Sticker,
  Trash,
  Waveform,
} from '@phosphor-icons/react';
import { beatAudioUrl, clipMediaUrl } from '../api';
import type {
  ClipItem,
  MotionWidget,
  TimelineBeat,
  TransitionKind,
  VisualCut,
} from '../types';

interface BeatCardListProps {
  projectId: string;
  beats: TimelineBeat[];
  clipMap: Record<string, ClipItem>;
  activeBeatId: string | null;
  selectedWidgetId: string | null;
  cascadeKey: number;
  respeakingBeatId: string | null;
  insertingAfterBeatId: string | null;
  onSelectBeat: (beatId: string) => void;
  onReorderBeats: (nextBeats: TimelineBeat[]) => void;
  onUpdateBeatTextOnly: (beatId: string, text: string) => void;
  onRespeakBeat: (beatId: string, text: string) => void;
  onInsertBeatAfter: (afterBeatId: string, text: string) => Promise<void> | void;
  onDeleteBeat: (beatId: string) => void;
  onChangeSubtitleStyle: (beatId: string, style: '01' | '02' | '03') => void;
  onSplitBeat: (beatId: string) => void;
  onSwapCutClip: (beatId: string, cutId: string, newClipId: string, sourceIn?: number) => void;
  onChangeTransition: (beatId: string, cutId: string, kind: TransitionKind) => void;
  onSelectWidget: (beatId: string, widgetId: string) => void;
  onDeleteWidget: (beatId: string, widgetId: string) => void;
  onOpenClipPicker: (beatId: string, cutId: string) => void;
  onOpenStickerPicker: (beatId: string) => void;
  onAddCodeWidget: (beatId: string) => void;
}

function MiniCutThumb({
  cut,
  clip,
  onSwapClick,
}: {
  cut: VisualCut;
  clip?: ClipItem;
  onSwapClick?: () => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [hover, setHover] = useState(false);
  const [ratio, setRatio] = useState(0);
  const isVideo = clip?.media_type === 'video';

  return (
    <div
      style={{
        position: 'relative',
        borderRadius: 9,
        overflow: 'hidden',
        aspectRatio: '16 / 10',
        background: 'var(--stage-bezel)',
        border: '1px solid var(--border-hairline)',
      }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onMouseMove={(e) => {
        if (!isVideo) return;
        const rect = e.currentTarget.getBoundingClientRect();
        const r = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
        setRatio(r);
        const v = videoRef.current;
        if (v && Number.isFinite(v.duration) && v.duration > 0) {
          v.currentTime = r * v.duration;
        }
      }}
    >
      {hover && isVideo ? (
        <video
          ref={videoRef}
          src={clipMediaUrl(cut.clip_id, 'proxy')}
          muted
          playsInline
          preload="metadata"
          style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
        />
      ) : (
        <img
          src={clipMediaUrl(cut.clip_id, 'cover')}
          alt={clip?.caption || cut.clip_id}
          style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
        />
      )}
      {hover && isVideo && (
        <div className="scrub-bar-track">
          <div className="scrub-bar-fill" style={{ width: `${ratio * 100}%` }} />
        </div>
      )}
      {onSwapClick && (
        <button
          type="button"
          title="从全库替换此镜头"
          onClick={(e) => {
            e.stopPropagation();
            onSwapClick();
          }}
          style={{
            position: 'absolute',
            top: 4,
            right: 4,
            fontSize: 10,
            padding: '1px 6px',
            borderRadius: 5,
            border: '1px solid rgba(255,255,255,0.28)',
            background: 'rgba(18,18,20,0.72)',
            color: '#faf8f5',
            backdropFilter: 'blur(4px)',
          }}
        >
          换镜头
        </button>
      )}
      <span
        className="font-mono"
        style={{
          position: 'absolute',
          bottom: 4,
          right: 4,
          fontSize: 9.5,
          padding: '1px 5px',
          borderRadius: 4,
          background: 'rgba(18,18,20,0.75)',
          color: '#faf8f5',
        }}
      >
        {cut.duration.toFixed(1)}s
      </span>
    </div>
  );
}

function widgetSummaryLabel(w: MotionWidget): string {
  if (w.kind === 'sticker_image') {
    const count = 1 + w.clip_ids.length;
    return `贴纸: ${w.animation === 'fan_stack' ? '好评叠牌' : '弹窗卡片'} ×${count}`;
  }
  if (w.kind === 'time_location_badge') {
    return `时间胶囊: ${w.primary_text || '04:30'}${w.secondary_text ? ` · ${w.secondary_text}` : ''}`;
  }
  if (w.kind === 'key_stat_callout') {
    return `数据卡: ${w.primary_text || '数据高亮'}`;
  }
  return `章节卡: ${w.primary_text || '标题'}`;
}

export function BeatCardList({
  projectId,
  beats,
  clipMap,
  activeBeatId,
  selectedWidgetId,
  cascadeKey,
  respeakingBeatId,
  insertingAfterBeatId,
  onSelectBeat,
  onReorderBeats,
  onUpdateBeatTextOnly,
  onRespeakBeat,
  onInsertBeatAfter,
  onDeleteBeat,
  onChangeSubtitleStyle,
  onSplitBeat,
  onSwapCutClip,
  onChangeTransition,
  onSelectWidget,
  onDeleteWidget,
  onOpenClipPicker,
  onOpenStickerPicker,
  onAddCodeWidget,
}: BeatCardListProps) {
  const [draftTexts, setDraftTexts] = useState<Record<string, string>>({});
  const prevServerTextsRef = useRef<Record<string, string>>({});
  const [expandedCandidateBeat, setExpandedCandidateBeat] = useState<string | null>(null);
  const [insertTargetBeatId, setInsertTargetBeatId] = useState<string | null>(null);
  const [insertDraftText, setInsertDraftText] = useState('');
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    setDraftTexts((prev) => {
      const next: Record<string, string> = {};
      for (const b of beats) {
        const prevServer = prevServerTextsRef.current[b.beat_id];
        if (prev[b.beat_id] === undefined || prevServer !== b.text) {
          next[b.beat_id] = b.text;
        } else {
          next[b.beat_id] = prev[b.beat_id];
        }
      }
      prevServerTextsRef.current = Object.fromEntries(beats.map((b) => [b.beat_id, b.text]));
      return next;
    });
  }, [beats]);

  const playSingleBeat = (beatId: string) => {
    if (audioRef.current) {
      audioRef.current.pause();
    }
    const audio = new Audio(beatAudioUrl(projectId, beatId, Date.now()));
    audioRef.current = audio;
    void audio.play().catch(() => undefined);
  };

  const moveBeat = (idx: number, delta: -1 | 1) => {
    const target = idx + delta;
    if (target < 0 || target >= beats.length) return;
    const next = [...beats];
    const [moved] = next.splice(idx, 1);
    next.splice(target, 0, moved);
    onReorderBeats(next);
  };

  return (
    <motion.div
      key={cascadeKey}
      initial="hidden"
      animate="visible"
      variants={{
        hidden: {},
        visible: { transition: { staggerChildren: 0.05 } },
      }}
      data-testid="beat-card-list"
    >
      {/* Motion #7: Reorder.Group with physical spring layout push-aside */}
      <Reorder.Group
        axis="y"
        values={beats}
        onReorder={onReorderBeats}
        style={{ listStyle: 'none', margin: 0, padding: 0 }}
      >
        {beats.map((beat, idx) => {
          const isActive = activeBeatId === beat.beat_id;
          const draft = draftTexts[beat.beat_id] ?? beat.text;
          const isDirty = draft.trim() !== beat.text.trim();
          const isRespeaking = respeakingBeatId === beat.beat_id;
          const showCandidates = expandedCandidateBeat === beat.beat_id;

          return (
            <Reorder.Item
              key={beat.beat_id}
              value={beat}
              layout
              variants={{
                hidden: { opacity: 0, y: 18, scale: 0.96 },
                visible: {
                  opacity: 1,
                  y: 0,
                  scale: 1,
                  transition: { type: 'spring', stiffness: 320, damping: 28 },
                },
              }}
              className="beat-card"
              data-active={isActive}
              data-testid={`beat-card-${beat.beat_id}`}
              onClick={() => onSelectBeat(beat.beat_id)}
              style={{ listStyle: 'none' }}
            >
              {/* Left Column: Serif index, duration, editable text + respeak + play */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                    <span
                      style={{ cursor: 'grab', color: 'var(--ink-muted)', display: 'inline-flex' }}
                      title="拖拽调整分镜顺序"
                    >
                      <DotsSixVertical size={14} />
                    </span>
                    <span className="beat-number">{String(idx + 1).padStart(2, '0')}</span>
                    {beats.length > 1 && (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 1 }}>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{
                            height: 20,
                            width: 20,
                            padding: 0,
                            opacity: idx === 0 ? 0.3 : 0.78,
                          }}
                          disabled={idx === 0}
                          title="上移此句分镜"
                          data-testid={`btn-beat-move-up-${beat.beat_id}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            moveBeat(idx, -1);
                          }}
                        >
                          <ArrowUp size={11} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{
                            height: 20,
                            width: 20,
                            padding: 0,
                            opacity: idx === beats.length - 1 ? 0.3 : 0.78,
                          }}
                          disabled={idx === beats.length - 1}
                          title="下移此句分镜"
                          data-testid={`btn-beat-move-down-${beat.beat_id}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            moveBeat(idx, 1);
                          }}
                        >
                          <ArrowDown size={11} />
                        </button>
                      </span>
                    )}
                    <span className="badge font-mono" style={{ fontSize: 10.5, padding: '1px 6px' }}>
                      {beat.duration.toFixed(2)}s
                    </span>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 22, padding: '0 6px', fontSize: 11 }}
                      title="试听本句配音"
                      onClick={(e) => {
                        e.stopPropagation();
                        playSingleBeat(beat.beat_id);
                      }}
                    >
                      <SpeakerHigh size={13} />
                    </button>
                  </div>

                  <button
                    type="button"
                    className="badge font-mono"
                    style={{ fontSize: 10, cursor: 'pointer' }}
                    title="切换花字强调层级（01 常规 / 02 暖金高亮 / 03 强调冲击）"
                    onClick={(e) => {
                      e.stopPropagation();
                      const next =
                        beat.subtitle_style === '01'
                          ? '02'
                          : beat.subtitle_style === '02'
                            ? '03'
                            : '01';
                      onChangeSubtitleStyle(beat.beat_id, next);
                    }}
                  >
                    花字 {beat.subtitle_style}
                  </button>
                </div>

                <textarea
                  className="beat-text-input"
                  rows={2}
                  value={draft}
                  data-testid={`beat-textarea-${beat.beat_id}`}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) =>
                    setDraftTexts((prev) => ({ ...prev, [beat.beat_id]: e.target.value }))
                  }
                />

                <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', alignItems: 'center' }}>
                  {isDirty ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                        data-testid={`btn-beat-text-only-${beat.beat_id}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (draft.trim()) onUpdateBeatTextOnly(beat.beat_id, draft.trim());
                        }}
                      >
                        仅改字幕
                      </button>
                      <button
                        type="button"
                        className="btn btn-amber btn-sm"
                        style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                        disabled={isRespeaking || !draft.trim()}
                        data-testid={`btn-beat-respeak-${beat.beat_id}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (draft.trim()) onRespeakBeat(beat.beat_id, draft.trim());
                        }}
                      >
                        <Play size={11} weight="fill" />
                        {isRespeaking ? '重配音中…' : '改字并重配'}
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 23, padding: '0 7px', fontSize: 11, color: 'var(--ink-secondary)' }}
                      disabled={isRespeaking}
                      data-testid={`btn-beat-respeak-${beat.beat_id}`}
                      title="重新用当前音色合成此句配音"
                      onClick={(e) => {
                        e.stopPropagation();
                        onRespeakBeat(beat.beat_id, beat.text);
                      }}
                    >
                      <Waveform size={12} />
                      {isRespeaking ? '重配中…' : '重新配音'}
                    </button>
                  )}

                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ height: 23, padding: '0 7px', fontSize: 11, color: 'var(--ink-secondary)' }}
                    data-testid={`btn-insert-beat-after-${beat.beat_id}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      setInsertTargetBeatId((prev) => (prev === beat.beat_id ? null : beat.beat_id));
                      setInsertDraftText('');
                    }}
                  >
                    <Plus size={11} /> 在下方插入新句
                  </button>

                  {beats.length > 1 && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 23, padding: '0 6px', fontSize: 11, color: 'var(--ink-muted)' }}
                      title="删除此句分镜"
                      data-testid={`btn-delete-beat-${beat.beat_id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteBeat(beat.beat_id);
                      }}
                    >
                      <Trash size={11} /> 删除此句
                    </button>
                  )}
                </div>

                {insertTargetBeatId === beat.beat_id && (
                  <div
                    onClick={(e) => e.stopPropagation()}
                    style={{
                      display: 'flex',
                      gap: 6,
                      alignItems: 'center',
                      padding: 6,
                      borderRadius: 9,
                      background: 'var(--bg-subtle)',
                      border: '1px solid var(--accent-amber)',
                    }}
                  >
                    <input
                      autoFocus
                      className="input"
                      style={{ padding: '4px 8px', fontSize: 12 }}
                      placeholder="输入新口播句，回车立即配音并配镜头…"
                      value={insertDraftText}
                      disabled={insertingAfterBeatId === beat.beat_id}
                      onChange={(e) => setInsertDraftText(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && insertDraftText.trim()) {
                          e.preventDefault();
                          void Promise.resolve(
                            onInsertBeatAfter(beat.beat_id, insertDraftText.trim()),
                          ).then(() => {
                            setInsertTargetBeatId(null);
                            setInsertDraftText('');
                          });
                        } else if (e.key === 'Escape') {
                          setInsertTargetBeatId(null);
                        }
                      }}
                    />
                    <button
                      type="button"
                      className="btn btn-amber btn-sm"
                      style={{ height: 26, fontSize: 11, flexShrink: 0 }}
                      disabled={insertingAfterBeatId === beat.beat_id || !insertDraftText.trim()}
                      onClick={() => {
                        if (!insertDraftText.trim()) return;
                        void Promise.resolve(
                          onInsertBeatAfter(beat.beat_id, insertDraftText.trim()),
                        ).then(() => {
                          setInsertTargetBeatId(null);
                          setInsertDraftText('');
                        });
                      }}
                    >
                      {insertingAfterBeatId === beat.beat_id ? '合成中…' : '插入'}
                    </button>
                  </div>
                )}
              </div>

              {/* Middle Column: Main visual cuts, split ⌘B, Top-5 candidates drawer, transition */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                <motion.div
                  layout
                  style={{
                    display: 'grid',
                    gridTemplateColumns: beat.cuts.length > 1 ? '1fr 1fr' : '1fr',
                    gap: 6,
                  }}
                >
                  {beat.cuts.length > 0 ? (
                    beat.cuts.map((cut) => (
                      <motion.div
                        key={cut.cut_id}
                        layout
                        initial={{ scale: 0.88, rotate: -2.2, opacity: 0 }}
                        animate={{ scale: 1, rotate: 0, opacity: 1 }}
                        transition={{ type: 'spring', stiffness: 360, damping: 26 }}
                      >
                        <MiniCutThumb
                          cut={cut}
                          clip={clipMap[cut.clip_id]}
                          onSwapClick={() => onOpenClipPicker(beat.beat_id, cut.cut_id)}
                        />
                      </motion.div>
                    ))
                  ) : (
                    <div
                      style={{
                        aspectRatio: '16 / 10',
                        borderRadius: 9,
                        background: 'var(--bg-subtle)',
                        border: '1px dashed var(--border-strong)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontSize: 11.5,
                        color: 'var(--ink-muted)',
                      }}
                    >
                      未绑定镜头
                    </div>
                  )}
                </motion.div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn btn-soft-amber btn-sm"
                    style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                    title="打开全库手动换镜头"
                    data-testid={`btn-swap-clip-${beat.beat_id}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenClipPicker(beat.beat_id, beat.cuts[0]?.cut_id || `${beat.beat_id}-main`);
                    }}
                  >
                    <FilmStrip size={12} /> 换镜头
                  </button>

                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                    onClick={(e) => {
                      e.stopPropagation();
                      setExpandedCandidateBeat((prev) =>
                        prev === beat.beat_id ? null : beat.beat_id,
                      );
                    }}
                  >
                    <ArrowsLeftRight size={12} />
                    备选 ({Math.min(5, beat.candidates.length)})
                  </button>

                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                    title="拆为双镜头卡点 (⌘B)"
                    onClick={(e) => {
                      e.stopPropagation();
                      onSplitBeat(beat.beat_id);
                    }}
                  >
                    <Scissors size={12} /> 拆双镜
                  </button>

                  {beat.cuts.length > 0 && (
                    <button
                      type="button"
                      className="btn btn-soft-amber btn-sm"
                      style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                      title="点击切换本句句尾转场"
                      onClick={(e) => {
                        e.stopPropagation();
                        const lastCut = beat.cuts[beat.cuts.length - 1];
                        onChangeTransition(beat.beat_id, lastCut.cut_id, nextTransition(lastCut.transition_out.kind));
                      }}
                    >
                      {TRANSITION_LABELS[beat.cuts[beat.cuts.length - 1].transition_out.kind]}
                    </button>
                  )}
                </div>

                {/* Top-5 smart candidates quick swap drawer */}
                <AnimatePresence>
                  {showCandidates && (
                    <motion.div
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: 'auto' }}
                      exit={{ opacity: 0, height: 0 }}
                      style={{ overflow: 'hidden' }}
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div
                        style={{
                          padding: 8,
                          borderRadius: 10,
                          background: 'var(--bg-subtle)',
                          border: '1px solid var(--border-hairline)',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11 }}>
                          <span style={{ color: 'var(--ink-secondary)' }}>Top-5 智能备选镜头</span>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            style={{ height: 20, padding: '0 6px', fontSize: 10.5 }}
                            onClick={() =>
                              onOpenClipPicker(beat.beat_id, beat.cuts[0]?.cut_id || `${beat.beat_id}-main`)
                            }
                          >
                            <FilmStrip size={11} /> 全库手选
                          </button>
                        </div>
                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 4 }}>
                          {beat.candidates.slice(0, 5).map((cand) => {
                            const isCurrent = beat.cuts.some((c) => c.clip_id === cand.clip_id);
                            return (
                              <button
                                key={cand.clip_id}
                                type="button"
                                title={cand.caption || cand.clip_id}
                                onClick={() =>
                                  onSwapCutClip(
                                    beat.beat_id,
                                    beat.cuts[0]?.cut_id || `${beat.beat_id}-main`,
                                    cand.clip_id,
                                    cand.source_in,
                                  )
                                }
                                style={{
                                  padding: 0,
                                  borderRadius: 6,
                                  overflow: 'hidden',
                                  aspectRatio: '16 / 10',
                                  border: isCurrent
                                    ? '2px solid var(--accent-amber)'
                                    : '1px solid var(--border-hairline)',
                                  background: 'var(--stage-bezel)',
                                }}
                              >
                                <img
                                  src={clipMediaUrl(cand.clip_id, 'cover')}
                                  alt={cand.caption}
                                  style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                                />
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>

              {/* Right Column: Motion widgets & sticker pills */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ fontSize: 11, color: 'var(--ink-muted)', fontWeight: 600 }}>
                  动效贴纸 & 代码图卡
                </div>

                {beat.widgets.map((widget) => {
                  const selected = selectedWidgetId === widget.widget_id;
                  return (
                    <motion.div
                      key={widget.widget_id}
                      layout
                      initial={{ scale: 0.88, rotate: -3, opacity: 0 }}
                      animate={{ scale: 1, rotate: 0, opacity: 1 }}
                      transition={{ type: 'spring', stiffness: 360, damping: 24 }}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectWidget(beat.beat_id, widget.widget_id);
                      }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 6,
                        padding: '5px 8px',
                        borderRadius: 9,
                        fontSize: 11.5,
                        cursor: 'pointer',
                        background: selected ? 'var(--accent-amber-soft)' : 'var(--bg-subtle)',
                        border: selected
                          ? '1px solid var(--accent-amber)'
                          : '1px solid var(--border-hairline)',
                        color: selected ? 'var(--accent-amber-strong)' : 'var(--ink-primary)',
                      }}
                    >
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 5,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {widget.kind === 'sticker_image' ? (
                          <Sticker size={13} weight="fill" />
                        ) : widget.kind === 'time_location_badge' ? (
                          <Clock size={13} weight="fill" />
                        ) : (
                          <Sparkle size={13} weight="fill" />
                        )}
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                          {widgetSummaryLabel(widget)}
                        </span>
                      </span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ height: 18, width: 18, padding: 0 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteWidget(beat.beat_id, widget.widget_id);
                        }}
                      >
                        <Trash size={11} />
                      </button>
                    </motion.div>
                  );
                })}

                <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginTop: 2 }}>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ height: 23, padding: '0 7px', fontSize: 11 }}
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenStickerPicker(beat.beat_id);
                    }}
                  >
                    <Plus size={11} /> 贴纸
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ height: 23, padding: '0 7px', fontSize: 11 }}
                    onClick={(e) => {
                      e.stopPropagation();
                      onAddCodeWidget(beat.beat_id);
                    }}
                  >
                    <Plus size={11} /> 时间/金句卡
                  </button>
                </div>
              </div>
            </Reorder.Item>
          );
        })}
      </Reorder.Group>
    </motion.div>
  );
}
