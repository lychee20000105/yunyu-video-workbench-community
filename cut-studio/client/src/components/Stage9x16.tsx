import { trackPointerDrag } from './pointerDrag';
import { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  MusicNote,
  Pause,
  Play,
  Plus,
  SkipBack,
  SpeakerSimpleHigh,
  SpeakerSimpleSlash,
} from '@phosphor-icons/react';
import { api, apiUrl, bgmAudioUrl, clipMediaUrl, diagnoseMediaError } from '../api';
import { ProxyPair } from './ProxyPair';
import { atFrame, captionPages, previewAt, previewShots, shotStyle, widgetPose } from './stagePreview';
import type {
  ClipItem,
  FramingMode,
  MotionWidget,
  ProjectPatch,
  SubtitleTheme,
  SubtitleThemeId,
  ThemeMode,
  TimelineBeat,
  TimelineSpec,
  WidgetPreview,
  WidgetAnimation,
  WidgetSfx,
} from '../types';

export type StageSettings = Pick<ProjectPatch, 'bgm_file' | 'bgm_volume' | 'bgm_ducking' | 'subtitle_theme'>;

interface Stage9x16Props {
  timeline: TimelineSpec | null;
  clipMap: Record<string, ClipItem>;
  subtitleThemes: Record<SubtitleThemeId, SubtitleTheme>;
  bgmOptions: string[];
  bgmPreview: number | null;
  setBgmPreview: (volume: number | null) => void;
  theme: ThemeMode;
  stageLayoutId: string;
  currentTime: number;
  playing: boolean;
  buffering?: boolean;
  saving: boolean;
  hiddenPackaging: boolean;
  seekVersion: number;
  selectedWidgetId: string | null;
  widgetRev: number;
  uploadingBgm?: boolean;
  onTogglePlay: () => void;
  onSeek: (sec: number) => void;
  onSelectWidget: (beatId: string, widgetId: string | null) => void;
  resolving: boolean;
  onCancelDrag: () => void;
  onUpdateWidgetLive: (beatId: string, widgetId: string, patch: Partial<MotionWidget>) => void;
  onCommitWidget: (
    beatId: string,
    widgetId: string,
    patch: Partial<MotionWidget>,
    bumpWidgetPng?: boolean,
  ) => void;
  onUpdateCutFraming: (beatId: string, cutId: string, framing: FramingMode) => void;
  onUpdateTimelineProps: (patch: StageSettings) => Promise<boolean>;
  onUploadBgm?: (file: File) => Promise<void> | void;
}

const SNAP_THRESHOLD = 2.5; // < 2.5% magnetic snap distance

function formatClock(sec: number): string {
  const safe = Math.max(0, sec);
  const m = Math.floor(safe / 60);
  const s = Math.floor(safe % 60);
  const cs = Math.floor((safe % 1) * 10);
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${cs}`;
}

interface WidgetCache {
  version: string;
  previews: Map<string, WidgetPreview & { originalScale: number }>;
}

function useWidgetPreviews(
  timeline: TimelineSpec | null, beat: TimelineBeat | undefined, saving: boolean, widgetRev: number,
) {
  const projectId = timeline?.project_id;
  const revision = timeline?.revision;
  const version = `${projectId}:${revision}:${widgetRev}`;
  const [cache, setCache] = useState<WidgetCache>();
  const previews = cache?.version === version ? cache.previews : undefined;
  const [failed, setFailed] = useState(false);
  const index = timeline && beat ? timeline.beats.indexOf(beat) : -1;
  const next = timeline && index >= 0 ? timeline.beats[index + 1] : undefined;
  const widgets = timeline?.aroll_sources?.length ? timeline.widgets??[] : [...(beat?.widgets ?? []), ...(next?.widgets ?? [])];
  const ids = widgets.map(w => w.widget_id).join(',');
  useEffect(() => {
    // Never query an optimistic addition or the historical revision of an undo.
    if (!projectId || saving || !ids) return;
    const ctrl = new AbortController();
    setFailed(false);
    const load = async (widget: MotionWidget) => {
      try {
        const result = await api.widgetMetadata(projectId, widget.widget_id, ctrl.signal);
        if (ctrl.signal.aborted || new URL(apiUrl(result.png_url)).searchParams.get('revision') !== String(revision)) return;
        setCache(prev => ({
          version,
          previews: new Map(prev?.version === version ? prev.previews : undefined)
            .set(widget.widget_id, { ...result, originalScale: widget.scale }),
        }));
      } catch {
        if (!ctrl.signal.aborted) setFailed(true);
      }
    };
    for (const w of widgets) if (!previews?.has(w.widget_id)) void load(w);
    return () => ctrl.abort();
    // Don't reload the PNG on each pointer move. Acknowledgement changes the revision.
  }, [projectId, revision, ids, saving, widgetRev]);
  return { previews, failed: failed && !!ids };
}

export function Stage9x16({
  timeline,
  clipMap,
  subtitleThemes,
  bgmOptions,
  bgmPreview,
  setBgmPreview,
  theme,
  stageLayoutId,
  currentTime,
  playing,
  buffering = false,
  saving,
  hiddenPackaging,
  seekVersion,
  selectedWidgetId,
  widgetRev,
  uploadingBgm = false,
  onTogglePlay,
  onSeek,
  onSelectWidget,
  resolving, onCancelDrag, onUpdateWidgetLive,
  onCommitWidget,
  onUpdateCutFraming,
  onUpdateTimelineProps,
  onUploadBgm,
}: Stage9x16Props) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const bgmFileInputRef = useRef<HTMLInputElement | null>(null);
  const bgmPreviewAudioRef = useRef<HTMLAudioElement | null>(null);
  const [auditioningBgm, setAuditioningBgm] = useState(false);
  const volumeDirty = useRef(false);
  const volume = Math.min(1, bgmPreview ?? timeline?.bgm_volume ?? 0);
  const settingsLocked = !!(timeline?.aroll_source || timeline?.aroll_sources?.length) && saving;

  useEffect(() => {
    if (bgmPreviewAudioRef.current) bgmPreviewAudioRef.current.volume = volume;
  }, [volume]);

  const commitVolume = async () => {
    if (!volumeDirty.current || bgmPreview === null) return;
    volumeDirty.current = false;
    if (bgmPreview !== timeline?.bgm_volume) await onUpdateTimelineProps({ bgm_volume: bgmPreview });
    if (!volumeDirty.current) setBgmPreview(null);
  };

  const [guideV, setGuideV] = useState<number | null>(null);
  const [guideH, setGuideH] = useState<number | null>(null);
  const [failedPhoto, setFailedPhoto] = useState<string | null>(null);
  const shots = useMemo(() => timeline ? previewShots(timeline, hiddenPackaging) : [], [timeline, hiddenPackaging]);
  const pages = useMemo(() => timeline ? captionPages(timeline) : [], [timeline]);
  const frame = Math.floor(currentTime * 30);
  // The compiled endpoint is authoritative, including half-frame ties.
  const endFrame = (timeline?.aroll_source || timeline?.aroll_sources?.length) ? shots.at(-1)?.out_end_f : timeline && Math.round(timeline.duration * 30);
  const videoFrame = endFrame ? Math.min(frame, endFrame - 1) : frame;
  const { shot, current, next } = previewAt(shots, videoFrame, clipMap);
  const cut = shot?.cut;
  const activeClip = shot && clipMap[shot.clip_id];
  useEffect(() => setFailedPhoto(null), [shot?.clip_id]);
  const mediaStyle = shot ? shotStyle(shot, videoFrame, activeClip) : {};
  const beat = timeline?.beats.find(b => Math.round(b.start_sec * 30) <= videoFrame &&
    videoFrame < Math.round((b.start_sec + b.duration) * 30));
  const caption = hiddenPackaging ? undefined : atFrame(pages, frame);
  const highlight = caption?.phrases.find(p => frame >= p.start && frame < p.end);

  // Stop independent BGM audition if canvas playback starts or BGM file changes
  useEffect(() => {
    if ((playing || hiddenPackaging) && bgmPreviewAudioRef.current) {
      bgmPreviewAudioRef.current.pause();
      setAuditioningBgm(false);
    }
  }, [playing, hiddenPackaging]);

  useEffect(() => {
    if (bgmPreviewAudioRef.current) {
      bgmPreviewAudioRef.current.pause();
      bgmPreviewAudioRef.current = null;
      setAuditioningBgm(false);
    }
  }, [timeline?.bgm_file]);

  useEffect(() => {
    return () => {
      if (bgmPreviewAudioRef.current) {
        bgmPreviewAudioRef.current.pause();
        bgmPreviewAudioRef.current = null;
      }
    };
  }, []);

  const toggleBgmAudition = () => {
    if (!timeline?.bgm_file) return;
    if (auditioningBgm && bgmPreviewAudioRef.current) {
      bgmPreviewAudioRef.current.pause();
      setAuditioningBgm(false);
      return;
    }
    if (bgmPreviewAudioRef.current) {
      bgmPreviewAudioRef.current.pause();
    }
    const audio = new Audio(bgmAudioUrl(timeline.bgm_file));
    audio.volume = volume;
    audio.onended = () => setAuditioningBgm(false);
    audio.onerror = () => setAuditioningBgm(false);
    bgmPreviewAudioRef.current = audio;
    setAuditioningBgm(true);
    void audio.play().catch(() => setAuditioningBgm(false));
  };

  const { previews, failed } = useWidgetPreviews(timeline, beat, saving, widgetRev);

  const selectedWidget = useMemo(() => {
    if (!beat || !selectedWidgetId) return null;
    return beat.widgets.find((w) => w.widget_id === selectedWidgetId) || null;
  }, [beat, selectedWidgetId]);

  const isCodeCardWidget =
    selectedWidget !== null &&
    (selectedWidget.kind === 'time_location_badge' ||
      selectedWidget.kind === 'key_stat_callout' ||
      selectedWidget.kind === 'chapter_headline');

  const [widgetPrimaryDraft, setWidgetPrimaryDraft] = useState('');
  const [widgetSecondaryDraft, setWidgetSecondaryDraft] = useState('');

  useEffect(() => {
    if (selectedWidget) {
      setWidgetPrimaryDraft(selectedWidget.primary_text || '');
      setWidgetSecondaryDraft(selectedWidget.secondary_text || '');
    }
  }, [selectedWidget?.widget_id, selectedWidget?.primary_text, selectedWidget?.secondary_text]);

  const commitCodeWidgetText = () => {
    if (!beat || !selectedWidget || !isCodeCardWidget) return;
    const nextPrimary = widgetPrimaryDraft.trim();
    const nextSecondary = widgetSecondaryDraft.trim();
    if (
      nextPrimary === (selectedWidget.primary_text || '') &&
      nextSecondary === (selectedWidget.secondary_text || '')
    ) {
      return;
    }
    onCommitWidget(
      beat.beat_id,
      selectedWidget.widget_id,
      {
        primary_text: nextPrimary,
        secondary_text: nextSecondary,
      },
      true,
    );
  };

  // Direct pointer drag on stage with <2.5% magnetic snapping (Motion #3)
  const startDragWidget = (
    e: React.PointerEvent<HTMLDivElement>,
    beatId: string,
    widget: MotionWidget,
  ) => {
    e.stopPropagation();
    const vp = viewportRef.current;
    if (!vp) return;
    onSelectWidget(beatId, widget.widget_id);
    const rect = vp.getBoundingClientRect();
    const origX = widget.x_percent;
    const origY = widget.y_percent;
    let latestX = origX;
    let latestY = origY;

    trackPointerDrag(e, (dx, dy) => {
      const dxPct = (dx / rect.width) * 100;
      const dyPct = (dy / rect.height) * 100;
      let nx = Math.max(6, Math.min(94, origX + dxPct));
      let ny = Math.max(8, Math.min(92, origY + dyPct));

      // Magnetic snap to 50% center or 12%/88% safe guides
      let snappedV: number | null = null;
      let snappedH: number | null = null;
      for (const anchor of [12, 50, 88]) {
        if (Math.abs(nx - anchor) < SNAP_THRESHOLD) {
          nx = anchor;
          snappedV = anchor;
          break;
        }
      }
      for (const anchor of [15, 50, 85]) {
        if (Math.abs(ny - anchor) < SNAP_THRESHOLD) {
          ny = anchor;
          snappedH = anchor;
          break;
        }
      }

      setGuideV(snappedV);
      setGuideH(snappedH);
      latestX = Number(nx.toFixed(1));
      latestY = Number(ny.toFixed(1));
      onUpdateWidgetLive(beatId, widget.widget_id, { x_percent: latestX, y_percent: latestY });
    }, () => {
      setGuideV(null);
      setGuideH(null);
      if (latestX === widget.x_percent && latestY === widget.y_percent) return onCancelDrag();
      onCommitWidget(beatId, widget.widget_id, { x_percent: latestX, y_percent: latestY });
    }, () => { setGuideV(null); setGuideH(null); onCancelDrag(); });
  };

  // Direct corner-handle resize (Motion #3)
  const startResizeWidget = (
    e: React.PointerEvent<HTMLDivElement>,
    beatId: string,
    widget: MotionWidget,
    direction: number,
  ) => {
    e.stopPropagation();
    const vp = viewportRef.current;
    if (!vp) return;
    const rect = vp.getBoundingClientRect();
    const origScale = widget.scale;
    let latestScale = origScale;

    trackPointerDrag(e, (dx) => {
      const delta = direction * dx / (rect.width * 0.55);
      latestScale = Number(Math.max(0.22, Math.min(1.35, origScale + delta)).toFixed(2));
      onUpdateWidgetLive(beatId, widget.widget_id, { scale: latestScale });
    }, () => {
      if (latestScale === origScale) return onCancelDrag();
      onCommitWidget(beatId, widget.widget_id, { scale: latestScale });
    }, onCancelDrag);
  };

  const activeTheme =
    timeline && subtitleThemes[timeline.subtitle_theme]
      ? subtitleThemes[timeline.subtitle_theme]
      : { label: '经典白黄', '01': '#FFFFFF', '02': '#FFE14D', '03': '#4DD4FF' };

  const framing: FramingMode = cut?.framing || 'smart_crop';

  return (
    <aside className="cut-right-col" data-testid="stage-9x16">
      {/* Motion #1: Shared element container from LauncherHub card -> Leica charcoal bezel */}
      <motion.div
        layoutId={stageLayoutId}
        className="stage-bezel"
        transition={{ type: 'spring', stiffness: 320, damping: 30 }}
      >
        <div
          ref={viewportRef}
          className="stage-viewport"
          style={{ containerType: 'inline-size' }}
          onClick={() => {
            if (beat) onSelectWidget(beat.beat_id, null);
          }}
        >
          {/* Visual Cut Media Layer (Double-buffered 540p proxy video or Ken Burns photo) */}
          <div className="stage-media-layer">
            <ProxyPair key={timeline?.project_id} current={current} next={next}
              seekVersion={seekVersion} playing={playing && !buffering} style={mediaStyle} />
            {shot ? (
              current ? null : !activeClip ? (
                <div role="status">{resolving ? '正在读取镜头…' : '镜头未登记，请检查挂载'}</div>
              ) : failedPhoto === shot.clip_id ? (
                <div role="status">预览读取失败，请核对原片和挂载状态</div>
              ) : (
                <div key={shot.clip_id} style={{ position: 'absolute', inset: 0 }}>
                  {framing === 'blur_pad' && (
                    <img className="stage-blur-bg" src={clipMediaUrl(shot.clip_id)} alt="" />
                  )}
                  <img
                    className={framing === 'blur_pad' ? 'stage-contain-fg' : 'stage-image'}
                    style={mediaStyle}
                    src={clipMediaUrl(shot.clip_id)}
                    onError={e => {
                      setFailedPhoto(shot.clip_id);
                      void diagnoseMediaError(e.currentTarget.src);
                    }}
                    alt={activeClip.caption || shot.clip_id}
                  />
                </div>
              )
            ) : (
              <div
                style={{
                  width: '100%',
                  height: '100%',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 8,
                  color: 'rgba(250,248,245,0.55)',
                  padding: 20,
                  textAlign: 'center',
                }}
              >
                <span className="font-serif" style={{ fontSize: 18 }}>
                  9:16 徕卡取景器
                </span>
                <span style={{ fontSize: 11.5 }}>
                  在左侧粘贴文案点击「一键智能排片」，即可在此实时预览与拖拽贴纸
                </span>
              </div>
            )}
          </div>

          {/* Motion #3: Magnetic Alignment Guide Lines (1px champagne gold dashed) */}
          <AnimatePresence>
            {guideV !== null && (
              <motion.div
                key="guide-v"
                className="stage-guide-v"
                style={{ left: `${guideV}%` }}
                initial={{ opacity: 0 }}
                animate={{ opacity: 0.95 }}
                exit={{ opacity: 0 }}
              />
            )}
            {guideH !== null && (
              <motion.div
                key="guide-h"
                className="stage-guide-h"
                style={{ top: `${guideH}%` }}
                initial={{ opacity: 0 }}
                animate={{ opacity: 0.95 }}
                exit={{ opacity: 0 }}
              />
            )}
          </AnimatePresence>

          {timeline && !hiddenPackaging && (timeline.aroll_sources?.length ? timeline.widgets : beat?.widgets)?.map(widget => {
            const png = previews?.get(widget.widget_id);
            const win = timeline.widget_windows?.find(w=>w.widget_id===widget.widget_id);
            const meta = timeline.aroll_sources?.length ? (win && png && {...png,start_f:win.out_start_f,end_f:win.out_end_f}) : png;
            if (!meta || meta.start_f == null || meta.end_f == null ||
                frame < meta.start_f || frame >= meta.end_f) return null;
            const selected = !playing && selectedWidgetId === widget.widget_id;
            // The PNG already includes scale, tilt, shadow and transparent padding.
            // Only apply the incremental resize during a live drag.
            const ratio = widget.scale / meta.originalScale;
            const pose = widgetPose(widget.animation, frame - meta.start_f, meta.end_f - meta.start_f);
            return (
              <div key={widget.widget_id}
                className="stage-widget-box"
                data-selected={selected}
                data-testid={`stage-widget-${widget.widget_id}`}
                style={{
                  left: `${widget.x_percent}%`,
                  top: `${widget.y_percent}%`,
                  width: `${(meta.canvas_width * ratio / 1080) * 100}%`,
                  height: `${(meta.canvas_height * ratio / 1920) * 100}%`,
                  transform: 'translate(-50%, -50%)',
                  pointerEvents: playing ? 'none' : 'auto',
                  outlineStyle: selected ? 'dashed' : 'none',
                }}
                onClick={e => e.stopPropagation()}
                onPointerDown={e => startDragWidget(e, beat?.beat_id??'', widget)}
              >
                <img src={apiUrl(meta.png_url)} alt={widget.primary_text || widget.kind} draggable={false}
                  style={{
                    width: '100%', height: '100%', display: 'block', pointerEvents: 'none',
                    opacity: pose.opacity,
                    transform: `translateY(${pose.rise * 100 / meta.canvas_height}%) scale(${pose.zoom})`,
                  }}
                />
                {selected && (['nw', 'ne', 'sw', 'se'] as const).map(corner => (
                  <div key={corner} className="widget-resize-handle"
                    style={{
                      [corner[0] === 'n' ? 'top' : 'bottom']: -5,
                      [corner[1] === 'w' ? 'left' : 'right']: -5,
                      cursor: corner === 'nw' || corner === 'se' ? 'nwse-resize' : 'nesw-resize',
                    }}
                    onPointerDown={e => startResizeWidget(e, beat?.beat_id??'', widget, corner[1] === 'w' ? -1 : 1)}
                  />
                ))}
              </div>
            );
          })}

          {timeline && caption && (
            <div className="stage-subtitle"
              style={{
                top: `${timeline.subtitle_y_percent}%`,
                color: activeTheme[caption.tier],
                fontSize: `${timeline.subtitle_font_size * { '01': 1, '02': 1.08, '03': 1.12 }[caption.tier] / 10.8}cqw`,
                fontFamily: '"Hiragino Sans GB", sans-serif',
                fontWeight: caption.tier === '01' ? 400 : 700,
                zIndex: 22, padding: 0, background: 'none', backdropFilter: 'none',
              }}>
              {caption.phrases.map((phrase, i) => (
                <span key={i} style={(phrase.emphasized ?? (phrase===highlight)) ? {
                  color: activeTheme[caption.tier === '02' ? '03' : '02'], fontSize: phrase.scale===1 ? '100%' : '106%',
                } : undefined}>{phrase.text}</span>
              ))}
            </div>
          )}
        </div>

        {/* Transport Bar inside Bezel footer */}
        <div
          style={{
            width: '100%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '8px 4px 2px',
            color: '#faf8f5',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button
              type="button"
              className="btn btn-icon"
              style={{
                width: 28,
                height: 28,
                background: 'rgba(255,255,255,0.1)',
                borderColor: 'transparent',
                color: '#faf8f5',
              }}
              onClick={() => onSeek(0)}
              title="回到开头"
            >
              <SkipBack size={13} weight="fill" />
            </button>
            <button
              type="button"
              className="btn btn-icon"
              style={{
                width: 30,
                height: 30,
                background: 'var(--accent-amber)',
                borderColor: 'transparent',
                color: '#fff',
              }}
              disabled={!timeline}
              onClick={onTogglePlay}
              title="播放 / 暂停 (Space)"
              data-testid="btn-stage-play"
            >
              {playing ? <Pause size={14} weight="fill" /> : <Play size={14} weight="fill" />}
            </button>
          </div>

          <span className="font-mono" style={{ fontSize: 11.5, color: 'rgba(250,248,245,0.85)' }}>
            {playing && buffering ? <span role="status">原声缓冲中…</span> :
              `${formatClock(currentTime)} / ${formatClock(timeline?.duration || 0)}`}
          </span>
        </div>
      </motion.div>

      {/* Quick Inspector Controls below Bezel */}
      {timeline && (
        <div className="stage-controls-row">
          {failed && <div role="status">图卡预览读取失败，请检查素材或刷新工程</div>}
          {/* Cut framing + subtitle theme */}
          <div className="inspector-strip">
            {beat && cut && (
              <>
                <span style={{ color: 'var(--ink-muted)' }}>构图</span>
                <button
                  type="button"
                  className={`btn btn-sm ${
                    framing === 'smart_crop'
                      ? theme === 'darkroom'
                        ? 'btn-soft-amber'
                        : 'btn-primary'
                      : ''
                  }`}
                  style={{ height: 24, fontSize: 11 }}
                  onClick={() => onUpdateCutFraming(beat.beat_id, cut.cut_id, 'smart_crop')}
                  data-testid="btn-framing-smart-crop"
                >
                  智能主体裁切
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${
                    framing === 'blur_pad'
                      ? theme === 'darkroom'
                        ? 'btn-soft-amber'
                        : 'btn-primary'
                      : ''
                  }`}
                  style={{ height: 24, fontSize: 11 }}
                  onClick={() => onUpdateCutFraming(beat.beat_id, cut.cut_id, 'blur_pad')}
                  data-testid="btn-framing-blur-pad"
                >
                  模糊背景填充
                </button>
              </>
            )}

            <select
              className="select"
              style={{ width: 'auto', padding: '3px 8px', fontSize: 11.5, marginLeft: 'auto' }}
              value={timeline.subtitle_theme}
              disabled={settingsLocked}
              onChange={(e) =>
                onUpdateTimelineProps({ subtitle_theme: e.target.value as SubtitleThemeId })
              }
              title="花字字幕主题"
            >
              {Object.entries(subtitleThemes).map(([id, themeObj]) => (
                <option key={id} value={id}>
                  花字：{themeObj.label}
                </option>
              ))}
            </select>
          </div>

          {/* Active Widget Style & SFX Inspector */}
          {beat && selectedWidget && (
            <div className="inspector-strip" style={{ borderColor: 'var(--accent-amber)' }}>
              <span style={{ color: 'var(--accent-amber-strong)', fontWeight: 600 }}>贴纸动效</span>
              <select
                className="select"
                style={{ width: 'auto', padding: '3px 7px', fontSize: 11.5 }}
                value={selectedWidget.animation}
                onChange={(e) =>
                  onCommitWidget(beat.beat_id, selectedWidget.widget_id, {
                    animation: e.target.value as WidgetAnimation,
                  })
                }
              >
                <option value="pop_card">Q弹卡片</option>
                <option value="fan_stack">多图叠牌</option>
                <option value="slide_up">上滑浮现</option>
                <option value="type_pill">打字胶囊</option>
              </select>

              <select
                className="select"
                style={{ width: 'auto', padding: '3px 7px', fontSize: 11.5 }}
                value={selectedWidget.sfx}
                onChange={(e) =>
                  onCommitWidget(beat.beat_id, selectedWidget.widget_id, {
                    sfx: e.target.value as WidgetSfx,
                  })
                }
              >
                <option value="pop">气泡音</option>
                <option value="ding">清脆叮</option>
                <option value="whoosh">转场风</option>
                <option value="shutter">快门声</option>
                <option value="none">静音</option>
              </select>

              <span className="font-mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', marginLeft: 'auto' }}>
                X {selectedWidget.x_percent.toFixed(0)}% · Y {selectedWidget.y_percent.toFixed(0)}%
              </span>

              {isCodeCardWidget && (
                <div
                  style={{
                    width: '100%',
                    display: 'grid',
                    gridTemplateColumns: '1fr 1fr',
                    gap: 6,
                    paddingTop: 6,
                    borderTop: '1px solid var(--border-hairline)',
                  }}
                >
                  {([
                    ['primary', '主文字', '如：04:30 AM', widgetPrimaryDraft, setWidgetPrimaryDraft],
                    ['secondary', '副文字', '如：凌晨出发 · 婚礼跟拍', widgetSecondaryDraft, setWidgetSecondaryDraft],
                  ] as const).map(([field, label, placeholder, value, setValue]) => (
                    <label key={field} style={{ fontSize: 10.5, color: 'var(--ink-secondary)' }}>
                      {label}
                      <input
                        className="input"
                        style={{ marginTop: 3, padding: '4px 7px', fontSize: 11.5 }}
                        value={value}
                        placeholder={placeholder}
                        data-testid={`input-widget-${field}-text`}
                        onChange={(e) => setValue(e.target.value)}
                        onBlur={commitCodeWidgetText}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault();
                            e.currentTarget.blur();
                          }
                        }}
                      />
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* BGM + Upload + Audition + Auto-ducking + Percentage */}
          <div className="inspector-strip">
            <MusicNote size={14} color="var(--accent-amber)" />
            <select
              className="select"
              style={{ flex: 1, minWidth: 96, padding: '3px 7px', fontSize: 11.5 }}
              value={timeline.bgm_file || ''}
              disabled={settingsLocked}
              onChange={(e) =>
                onUpdateTimelineProps({ bgm_file: e.target.value ? e.target.value : null })
              }
              data-testid="select-bgm-file"
            >
              <option value="">无背景音乐</option>
              {bgmOptions.map((file) => (
                <option key={file} value={file}>
                  {file}
                </option>
              ))}
            </select>

            <button
              type="button"
              className={`btn btn-sm ${auditioningBgm ? 'btn-amber' : ''}`}
              style={{ height: 24, width: 26, padding: 0 }}
              disabled={!timeline.bgm_file || hiddenPackaging || playing}
              onClick={toggleBgmAudition}
              title={auditioningBgm ? '停止试听背景音乐' : '试听当前背景音乐'}
              data-testid="btn-audition-bgm"
            >
              {auditioningBgm ? <Pause size={12} weight="fill" /> : <Play size={12} weight="fill" />}
            </button>

            <button
              type="button"
              className="btn btn-sm"
              style={{ height: 24, padding: '0 7px', fontSize: 11 }}
              disabled={uploadingBgm || settingsLocked}
              onClick={() => bgmFileInputRef.current?.click()}
              title="导入本地音乐（MP3 / WAV / M4A / FLAC）"
              data-testid="btn-upload-bgm"
            >
              <Plus size={11} /> {uploadingBgm ? '导入中' : '导入音乐'}
            </button>
            <input
              ref={bgmFileInputRef}
              type="file"
              accept=".mp3,.wav,.m4a,.aac,.flac,.ogg,audio/*"
              style={{ display: 'none' }}
              data-testid="input-upload-bgm"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.currentTarget.value = '';
                if (file && onUploadBgm) void onUploadBgm(file);
              }}
            />

            <button
              type="button"
              className={`btn btn-sm ${timeline.bgm_ducking ? 'btn-soft-amber' : ''}`}
              disabled={settingsLocked}
              style={{ height: 24, padding: '0 7px', fontSize: 11 }}
              onClick={() => onUpdateTimelineProps({ bgm_ducking: !timeline.bgm_ducking })}
              title="人声说话时自动压低背景音乐至 35%"
            >
              {timeline.bgm_ducking ? <SpeakerSimpleHigh size={12} /> : <SpeakerSimpleSlash size={12} />}
              压低
            </button>

            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5, marginLeft: 'auto' }}>
              <input
                type="range"
                min={0}
                max={1}
                step={0.02}
                aria-label="BGM 音量"
                disabled={settingsLocked}
                value={volume}
                onChange={e => {
                  volumeDirty.current = true;
                  setBgmPreview(e.currentTarget.valueAsNumber);
                }}
                onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
                onPointerUp={commitVolume}
                onPointerCancel={() => { volumeDirty.current = false; setBgmPreview(null); }}
                onKeyUp={commitVolume}
                onBlur={commitVolume}
                style={{ width: 58, accentColor: 'var(--accent-amber)' }}
                title={`BGM 音量 ${Math.round(volume * 100)}%`}
              />
              <span
                className="font-mono"
                style={{ fontSize: 11, color: 'var(--ink-secondary)', minWidth: 30, textAlign: 'right' }}
              >
                {Math.round(volume * 100)}%
              </span>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
