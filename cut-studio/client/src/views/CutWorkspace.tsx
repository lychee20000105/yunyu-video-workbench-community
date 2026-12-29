import {scope} from '../store/scope';
import { checkCoverPlacement } from '../store/coverGuard';
import { checkNewFootage, consentIssue, editError } from '../store/consent';
import { useTimelinePlayback } from '../store/useTimelinePlayback';
import { listenForMediaPaste } from './clipboardMedia';
import { type RefObject, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowCounterClockwise,
  CaretDown,
  CaretUp,
  MagicWand,
  MicrophoneStage,
  Plus,
  Sparkle,
  UploadSimple,
  X,
} from '@phosphor-icons/react';
import {
  api,
  ApiError,
  clipMediaUrl,
  extractJobMessage,
  JobCancelled,
  extractJobProgressPercent,
  subscribeJob,
} from '../api';
import { TalkingHeadScriptEditor, TranscriptBoundary } from '../components/TalkingHeadScriptEditor';
import { atFrame } from '../components/stagePreview';
import { BeatCardList } from '../components/BeatCardList';
import { MiniFourTrack } from '../components/MiniFourTrack';
import { Stage9x16, type StageSettings } from '../components/Stage9x16';
import type {
  BeatPatch,
  BootstrapResponse,
  ClipItem,
  FramingMode,
  MotionWidget,
  ProjectPatch,
  SubtitleThemeId,
  ThemeMode,
  TimelineBeat,
  TimelineSpec,
  TransitionKind,
} from '../types';

export interface SketchDraft {
  nonce: number;
  title: string;
  script: string;
}

export interface CutWorkspaceProps {
  pendingCopyDraft: SketchDraft | null;
  onDraftReceived: () => void;
  sketchCache: RefObject<Omit<SketchDraft, 'nonce'> | null>;
  onRefineCopy: (title: string, script: string) => void;
  bootstrap: BootstrapResponse;
  timeline: TimelineSpec | null;
  saving: boolean;
  theme: ThemeMode;
  stageLayoutId: string;
  defaultVoiceId: string;
  onTimelineCreated: (spec: TimelineSpec) => void;
  onWrite: (id: string, run: (revision: number) => Promise<TimelineSpec>,
    preview?: TimelineSpec, structure?: boolean) => Promise<TimelineSpec>;
  onRefreshBootstrap: () => Promise<void>;
  onGoVoiceStudio: () => void;
  onToast: (msg: string) => void;
}

const SAMPLE_SCRIPT =
  '凌晨四点半出发，拉着器材箱去拍今天这场草坪婚礼。\n' +
  '很多人问婚礼跟拍累不累，其实最治愈的瞬间，是刚把成片发给新人，客户夸成片特别好看。\n' +
  '这周连收三单定金，感谢每一份沉甸甸的信任。';

export function CutWorkspace({
  pendingCopyDraft,
  onDraftReceived,
  sketchCache,
  onRefineCopy,
  bootstrap,
  timeline,
  saving,
  theme,
  stageLayoutId,
  defaultVoiceId,
  onTimelineCreated,
  onWrite,
  onRefreshBootstrap,
  onGoVoiceStudio,
  onToast,
}: CutWorkspaceProps) {
  const [restored] = useState(() => {
    const raw = sessionStorage.getItem('sketch:' + scope.id);
    if (raw) {
      const item = JSON.parse(raw);
      if (typeof item?.title==='string' && typeof item?.script==='string') return { title:String(item.title),script:String(item.script) };
    }
    return null;
  });
  // Sketchpad state
  const [sketchExpanded, setSketchExpanded] = useState(!timeline);
  const [draftTitle, setDraftTitle] = useState(sketchCache.current?.title ?? restored?.title ?? (scope.id && scope.id!=='default' ? '' : '凌晨四点半 · 婚礼跟拍手记'));
  const [draftScript, setDraftScript] = useState(sketchCache.current?.script ?? restored?.script ?? (scope.id && scope.id!=='default' ? '' : SAMPLE_SCRIPT));
  const [polishing, setPolishing] = useState(false);
  const [originalScript, setOriginalScript] = useState<string | null>(null);
  const polishController = useRef<AbortController | null>(null);
  useEffect(() => () => polishController.current?.abort(), []);

  useEffect(() => {
    sketchCache.current = { title: draftTitle, script: draftScript };
  }, [sketchCache, draftTitle, draftScript]);

  const quickPolish = async () => {
    if (polishController.current || !draftScript.trim()) return;
    const controller = new AbortController();
    polishController.current = controller;
    setPolishing(true);
    try {
      const output = await api.generateCopy({ mode: 'polish', source_text: draftScript }, controller.signal);
      if (controller.signal.aborted) return;
      const spoken = output.beats.map((beat) => beat.text.trim()).filter(Boolean).join('\n');
      if (!spoken) throw new Error('模型未返回口播正文');
      setOriginalScript(draftScript);
      setDraftScript(spoken);
    } catch (error) {
      if (!controller.signal.aborted) onToast(error instanceof Error ? error.message : '润色失败，请检查文案大模型设置');
    } finally {
      if (polishController.current === controller) {
        polishController.current = null;
        if (!controller.signal.aborted) setPolishing(false);
      }
    }
  };
  const [selectedVoiceId, setSelectedVoiceId] = useState(
    defaultVoiceId || bootstrap.voices[0]?.id || '',
  );
  const [draftTheme, setDraftTheme] = useState<SubtitleThemeId>('blackgold');
  const [draftBgm, setDraftBgm] = useState<string>(bootstrap.bgm[0] || '');
  const [generating, setGenerating] = useState<{ pct: number | null; msg: string } | null>(null);
  const [cascadeKey, setCascadeKey] = useState(1);

  // Playback & selection state
  const {
    talkingHead, dialogue, playing, setPlaying, buffering, togglePlay, seek, seekVersion, currentTime,
    bgmPreview, setBgmPreview, hiddenPackaging, setHiddenPackaging, activeBeatId, setActiveBeatId,
  } = useTimelinePlayback(timeline, onToast);
  const [selectedWidgetId, setSelectedWidgetId] = useState<string | null>(null);
  const [widgetRev, setWidgetRev] = useState(1);
  const [respeakingBeatId, setRespeakingBeatId] = useState<string | null>(null);
  const [insertingAfterBeatId, setInsertingAfterBeatId] = useState<string | null>(null);
  const [uploadingBgm, setUploadingBgm] = useState(false);
  const [importingPickerFiles, setImportingPickerFiles] = useState(false);

  // Clip lookup cache + full library picker modal
  const [allClips, setAllClips] = useState<ClipItem[]>([]);
  const [picker, setPicker] = useState<
    | { mode: 'cut'; beatId: string; cutId: string }
    | { mode: 'sticker'; beatId: string }
    | null
  >(null);

  const [preview, setPreview] = useState<TimelineSpec | null>(null);
  const pickerFileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!selectedVoiceId && (defaultVoiceId || bootstrap.voices[0]?.id)) {
      setSelectedVoiceId(defaultVoiceId || bootstrap.voices[0]?.id || '');
    }
  }, [defaultVoiceId, bootstrap.voices, selectedVoiceId]);

  const [referenced, setReferenced] = useState<ClipItem[]>([]);
  const [more, setMore] = useState(false);
  const [query, setQuery] = useState('');
  const [eventDraft, setEventDraft] = useState('');
  useEffect(() => { setEventDraft(timeline?.event_id ?? ''); }, [picker, timeline?.event_id]);
  const [looking, setLooking] = useState(false);
  const [resolving, setResolving] = useState(true);
  const requestId = useRef(0);
  const loadPage = useCallback(async (offset = 0) => {
    const ticket = ++requestId.current;
    setLooking(true);
    try {
      const next = await api.listClips({ limit: 80, offset, q: query.trim() || undefined });
      if (ticket !== requestId.current) return;
      setMore(next.length === 80);
      setAllClips(prev => offset ? Array.from(new Map([...prev, ...next].map(c => [c.id, c])).values()) : next);
    } catch (e) { onToast(String(e)); }
    finally { if (ticket === requestId.current) setLooking(false); }
  }, [query, onToast]);

  useEffect(() => {
    if (!picker) return;
    const timer = window.setTimeout(() => void loadPage(), 140);
    return () => { ++requestId.current; window.clearTimeout(timer); };
  }, [loadPage, picker]);

  const refKey = useMemo(() => JSON.stringify([...new Set([
    ...(timeline?.render_segments ?? []).map(segment => segment.clip_id),
    ...(timeline?.beats ?? []).flatMap(b => [
    ...b.cuts.map(c => c.clip_id), b.aroll_clip?.clip_id, ...b.candidates.map(c => c.clip_id),
    ...[...b.widgets, ...(b.widget_candidates ?? [])].flatMap(w => [w.clip_id, ...w.clip_ids]),
    ]),
  ].filter(Boolean))].sort()), [timeline]);
  useEffect(() => {
    let cancelled = false;
    const ids: string[] = JSON.parse(refKey);
    setResolving(true);
    void (async () => {
      const rows: ClipItem[] = [];
      for (let i = 0; i < ids.length && !cancelled; i += 500) rows.push(...await api.clipsById(ids.slice(i, i + 500)));
      if (!cancelled) setReferenced(rows);
    })().catch(err => onToast(String(err))).finally(() => { if (!cancelled) setResolving(false); });
    return () => { cancelled = true; };
  }, [refKey, onToast]);

  useEffect(() => {
    setPreview(null);
    if (timeline) {
      setSketchExpanded(false);
      setActiveBeatId((prev) =>
        prev && timeline.beats.some((b) => b.beat_id === prev)
          ? prev
          : timeline.beats[0]?.beat_id ?? null,
      );
      if (timeline.beats[0]?.widgets[0] && !selectedWidgetId) {
        setSelectedWidgetId(timeline.beats[0].widgets[0].widget_id);
      }
    } else {
      setSketchExpanded(true);
      setActiveBeatId(null);
      setSelectedWidgetId(null);
    }
  }, [timeline?.project_id]);

  useEffect(() => {
    if (!pendingCopyDraft) return;
    polishController.current?.abort();
    polishController.current = null;
    setPolishing(false);
    setOriginalScript(null);
    setDraftTitle(pendingCopyDraft.title);
    setDraftScript(pendingCopyDraft.script);
    setSketchExpanded(true);
    onDraftReceived();
  }, [pendingCopyDraft, onDraftReceived]);

  const clipMap = useMemo(() => {
    const map: Record<string, ClipItem> = {};
    for (const c of [...referenced, ...allClips]) map[c.id] = c;
    return map;
  }, [allClips, referenced]);

  const patchAndCommit = useCallback(
    async (optimistic: TimelineSpec, patch: ProjectPatch, bumpWidgetPng = false) => {
      setPreview(null);
      const id = optimistic.project_id;
      try {
        await onWrite(id, rev => api.patchProject(id, patch, rev), optimistic);
        if (bumpWidgetPng) setWidgetRev(r => r + 1);
        return true;
      } catch (err) {
        onToast(editError(err));
        return false;
      }
    }, [onWrite, onToast],
  );

  const commitTalkingHead = useCallback(async (patch: ProjectPatch) => {
    if (!timeline || (!timeline.aroll_source && !timeline.aroll_sources?.length) || saving) throw new Error('请等待上次编辑保存');
    checkCoverPlacement(timeline, patch);
    await checkNewFootage(timeline, patch);
    const id = timeline.project_id;
    // Whole collections must never be silently rebased over a different revision.
    return onWrite(id, revision => {
      if (revision !== timeline.revision) throw new ApiError(409, '工程已更新，请重新选择范围');
      return api.patchProject(id, patch, revision).catch(error => {
        if (error instanceof ApiError && error.code === 'CONSENT_VIOLATION') {
          throw new ApiError(error.status, editError(error), error.code);
        }
        throw error;
      });
    });
  }, [timeline, saving, onWrite]);

  const commitBeatPatch = useCallback(
    (beatId: string, changes: Omit<BeatPatch, 'beat_id'>, refreshWidget = false, savedMessage?: string) => {
      if (!timeline) return;
      const optimistic = {
        ...timeline,
        beats: timeline.beats.map((beat) => beat.beat_id === beatId ? { ...beat, ...changes } : beat),
      };
      void patchAndCommit(optimistic, { beats: [{ beat_id: beatId, ...changes }] }, refreshWidget)
        .then(saved => { if (saved && savedMessage) onToast(savedMessage); });
    },
    [timeline, patchAndCommit, onToast],
  );

  // One-click Smart Cut generation (Motion #2 Storyboard Cascade)
  const handleGenerateProject = async () => {
    if (!draftScript.trim()) {
      onToast('请先粘贴一段口播文案');
      return;
    }
    if (!selectedVoiceId) {
      onToast('请先在「声音工坊」创建一个克隆音色');
      onGoVoiceStudio();
      return;
    }
    setSketchExpanded(false);
    setGenerating({ pct: null, msg: '正在切分文案并唤醒声音引擎…' });
    try {
      const { job_id } = await api.createProject({
        title: draftTitle.trim() || '未命名混剪故事',
        text: draftScript.trim(),
        voice_profile_id: selectedVoiceId,
        bgm_file: draftBgm || null,
      });
      const done = await subscribeJob<{ project_id: string; timeline: TimelineSpec }>(
        job_id,
        (snap) => {
          setGenerating({
            pct: extractJobProgressPercent(snap),
            msg: extractJobMessage(snap),
          });
        },
      );
      let spec = done.result?.timeline;
      if (!spec && done.result?.project_id) {
        spec = await api.getProject(done.result.project_id);
      }
      if (spec) {
        if (draftTheme !== spec.subtitle_theme) {
          spec = await api.patchProject(spec.project_id, { subtitle_theme: draftTheme }, spec.revision);
        }
        setCascadeKey((k) => k + 1);
        setWidgetRev((r) => r + 1);
        seek(0);
        onTimelineCreated(spec);
        onToast(`智能排片完成：共 ${spec.beats.length} 句分镜，总长 ${spec.duration.toFixed(1)}s`);
      }
    } catch (err) {
      setSketchExpanded(true);
      onToast(err instanceof JobCancelled ? '智能排片已取消' : `智能排片失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setGenerating(null);
    }
  };

  // Beat operations
  const handleSplitBeat = useCallback(
    (beatId: string) => {
      if (!timeline) return;
      const beat = timeline.beats.find((b) => b.beat_id === beatId);
      if (!beat || beat.cuts.length === 0) return;
      const first = beat.cuts[0];
      const half = Number(Math.max(0.4, first.duration / 2).toFixed(2));
      const altCand = beat.candidates.find(c => c.clip_id !== first.clip_id && clipMap[c.clip_id] &&
        !consentIssue(clipMap[c.clip_id], timeline.event_id));
      const secondCut = {
        ...first,
        cut_id: `${beat.beat_id}-b${beat.cuts.length + 1}`,
        clip_id: altCand?.clip_id || first.clip_id,
        source_in: altCand ? altCand.source_in : Number((first.source_in + half * 0.5).toFixed(2)),
        duration: half,
      };
      const nextCuts = [
        { ...first, duration: half, transition_out: { kind: 'cut' as const, duration: 0, sfx: 'none' as const } },
        secondCut,
        ...beat.cuts.slice(1),
      ];
      commitBeatPatch(beatId, { cuts: nextCuts }, false, '已拆分为双镜头卡点');
    },
    [timeline, clipMap, commitBeatPatch, onToast],
  );

  // Keyboard shortcuts inside CutWorkspace: Space (play/pause), ⌘B (split active beat)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const inInput = target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT');
      if (e.code === 'Space' && !inInput && timeline) {
        e.preventDefault();
        togglePlay();
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b' && !talkingHead && activeBeatId) {
        e.preventDefault();
        handleSplitBeat(activeBeatId);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [timeline, talkingHead, activeBeatId, handleSplitBeat, togglePlay]);

  const handleSwapCutClip = (beatId: string, cutId: string, newClipId: string, sourceIn = 0) => {
    if (!timeline) return;
    const beat = timeline.beats.find((b) => b.beat_id === beatId);
    if (!beat) return;
    const clip = clipMap[newClipId];
    if (!clip) return onToast('素材信息尚未读入，请稍后再试');
    const issue = consentIssue(clip, timeline.event_id);
    if (issue) return onToast(`${issue}，请在素材库完成合规标记`);
    const nextCuts =
      beat.cuts.length > 0
        ? beat.cuts.map((c) =>
            c.cut_id === cutId ? { ...c, clip_id: newClipId, source_in: sourceIn } : c,
          )
        : [
            {
              cut_id: cutId,
              clip_id: newClipId,
              source_in: sourceIn,
              duration: Math.max(0.5, beat.duration),
              framing: 'smart_crop' as const,
              camera_motion: 'gentle_push' as const,
              transition_out: { kind: 'cut' as const, duration: 0, sfx: 'none' as const },
            },
          ];
    commitBeatPatch(beatId, { cuts: nextCuts });
  };

  const handleChangeTransition = (beatId: string, cutId: string, kind: TransitionKind) => {
    if (!timeline) return;
    const beat = timeline.beats.find((b) => b.beat_id === beatId);
    if (!beat) return;
    const nextCuts = beat.cuts.map((c) =>
      c.cut_id === cutId
        ? {
            ...c,
            transition_out: {
              kind,
              duration: kind === 'cut' ? 0 : 0.28,
              sfx: kind === 'cut' ? ('none' as const) : ('whoosh' as const),
            },
          }
        : c,
    );
    commitBeatPatch(beatId, { cuts: nextCuts });
  };

  const handleUpdateWidgetLive = (
    beatId: string,
    widgetId: string,
    patch: Partial<MotionWidget>,
  ) => {
    if (!timeline) return;
    if (timeline.aroll_sources?.length) {
      setPreview({...timeline,widgets:timeline.widgets?.map(w=>w.widget_id===widgetId?{...w,...patch}:w)});
      return;
    }
    const next: TimelineSpec = {
      ...timeline,
      beats: timeline.beats.map((b) =>
        b.beat_id === beatId
          ? {
              ...b,
              widgets: b.widgets.map((w) => (w.widget_id === widgetId ? { ...w, ...patch } : w)),
            }
          : b,
      ),
    };
    setPreview(next);
  };

  const handleCommitWidget = (
    beatId: string,
    widgetId: string,
    patch: Partial<MotionWidget>,
    bumpWidgetPng = false,
  ) => {
    if (!timeline) return;
    if (timeline.aroll_sources?.length) {
      setPreview(null);
      void commitTalkingHead({widgets:timeline.widgets?.map(w=>w.widget_id===widgetId?{...w,...patch}:w)})
        .catch(err=>onToast(editError(err)));
      return;
    }
    const beat = timeline.beats.find((b) => b.beat_id === beatId);
    if (!beat) return;
    const nextWidgets = beat.widgets.map((w) =>
      w.widget_id === widgetId ? { ...w, ...patch } : w,
    );
    commitBeatPatch(beatId, { widgets: nextWidgets }, bumpWidgetPng);
  };

  const handleDeleteWidget = (beatId: string, widgetId: string) => {
    if (!timeline) return;
    const beat = timeline.beats.find((b) => b.beat_id === beatId);
    if (!beat) return;
    const nextWidgets = beat.widgets.filter((w) => w.widget_id !== widgetId);
    if (selectedWidgetId === widgetId) setSelectedWidgetId(null);
    commitBeatPatch(beatId, { widgets: nextWidgets });
  };

  const handleAddStickerWidget = (beatId: string, clip: ClipItem, candidate?: MotionWidget) => {
    if (!timeline) return;
    const beat = timeline.beats.find((b) => b.beat_id === beatId);
    if (!beat) return;
    for (const c of [clip, ...(candidate?.clip_ids ?? []).map(id => clipMap[id])]) {
      const issue = c ? consentIssue(c, timeline.event_id, true) : '无法核验贴纸';
      if (issue) return onToast(`${issue}，请先在素材库完成合规标记`);
    }
    const newWidget: MotionWidget = candidate ?? {
      widget_id: `${beatId}-stk-${Date.now().toString(36).slice(-4)}`,
      kind: 'sticker_image',
      clip_id: clip.id,
      clip_ids: [],
      primary_text: '',
      secondary_text: '',
      animation: 'pop_card',
      start_offset: 0.2,
      duration: null,
      scale: 0.62,
      x_percent: 50,
      y_percent: 44,
      tilt_deg: -2,
      sfx: 'pop',
    };
    const nextWidgets = [...beat.widgets, newWidget];
    setActiveBeatId(beatId);
    setSelectedWidgetId(newWidget.widget_id);
    seek(beat.start_sec + newWidget.start_offset + 0.1);
    commitBeatPatch(beatId, { widgets: nextWidgets }, true);
    setPicker(null);
  };
  const addStickerWidgetRef = useRef(handleAddStickerWidget);
  addStickerWidgetRef.current = handleAddStickerWidget;

  const handleAddCodeWidget = (beatId: string) => {
    if (!timeline) return;
    const beat = timeline.beats.find((b) => b.beat_id === beatId);
    if (!beat) return;
    const newWidget: MotionWidget = {
      widget_id: `${beatId}-badge-${Date.now().toString(36).slice(-4)}`,
      kind: 'time_location_badge',
      clip_id: null,
      clip_ids: [],
      primary_text: '04:30 AM',
      secondary_text: '凌晨出发 · 婚礼跟拍',
      animation: 'type_pill',
      start_offset: 0.15,
      duration: 2.2,
      scale: 0.68,
      x_percent: 50,
      y_percent: 26,
      tilt_deg: 0,
      sfx: 'ding',
    };
    const nextWidgets = [...beat.widgets, newWidget];
    setActiveBeatId(beatId);
    setSelectedWidgetId(newWidget.widget_id);
    seek(beat.start_sec + 0.2);
    commitBeatPatch(beatId, { widgets: nextWidgets }, true, '已添加代码生成时间胶囊，可在右侧画布直接拖拽定位');
  };

  const handleRespeakBeat = async (beatId: string, text: string) => {
    if (!timeline || !text) return;
    setRespeakingBeatId(beatId);
    try {
      await onWrite(timeline.project_id, rev => api.respeakBeat(timeline.project_id, beatId, text, rev));
      onToast('单句重配完成，后续时间轴已自动顺延对齐');
    } catch (err) {
      onToast(`重配语音失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRespeakingBeatId(null);
    }
  };

  const handleInsertBeatAfter = async (afterBeatId: string, text: string) => {
    if (!timeline || !text.trim()) return;
    setInsertingAfterBeatId(afterBeatId);
    try {
      const updated = await onWrite(timeline.project_id, rev => api.createBeat(timeline.project_id, {
        text: text.trim(),
        after_beat_id: afterBeatId,
      }, rev), undefined, true);
      const afterIdx = updated.beats.findIndex((b) => b.beat_id === afterBeatId);
      const inserted = afterIdx >= 0 ? updated.beats[afterIdx + 1] : updated.beats[updated.beats.length - 1];
      if (inserted) {
        setActiveBeatId(inserted.beat_id);
        seek(inserted.start_sec + 0.15);
      }
      onToast('已在下方插入新分镜并自动配音匹配镜头 ✓');
    } catch (err) {
      onToast(`插入新句失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setInsertingAfterBeatId(null);
    }
  };

  const handleDeleteBeat = async (beatId: string) => {
    if (!timeline || timeline.beats.length <= 1) return;
    try {
      const saved = await onWrite(timeline.project_id, rev => api.deleteBeat(timeline.project_id, beatId, rev), undefined, true);
      if (activeBeatId === beatId) {
        setActiveBeatId(saved.beats[0]?.beat_id ?? null);
        seek(0);
      }
      onToast('已删除该句分镜并同步更新顺序');
    } catch (err) {
      onToast(`删除分镜失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleReorderBeats = (nextBeats: TimelineBeat[]) => {
    if (!timeline) return;
    let offset = 0;
    const recalculated = nextBeats.map((b) => {
      const updated = { ...b, start_sec: Number(offset.toFixed(6)) };
      offset += b.duration;
      return updated;
    });
    const optimistic: TimelineSpec = { ...timeline, beats: recalculated };
    void patchAndCommit(optimistic, { beat_order: recalculated.map(b => b.beat_id) });
  };

  const updateTimelineProps = async (patch: StageSettings) => {
    if (!timeline) return false;
    if (!talkingHead) return patchAndCommit({ ...timeline, ...patch }, patch);
    try {
      await commitTalkingHead(patch);
      return true;
    } catch (err) {
      onToast(editError(err));
      return false;
    }
  };

  const handleUploadBgm = async (file: File) => {
    setUploadingBgm(true);
    try {
      const res = await api.uploadBgm(file);
      await onRefreshBootstrap();
      setDraftBgm(res.name);
      if (timeline && !await updateTimelineProps({ bgm_file: res.name })) return;
      onToast(`已导入配乐「${res.name}」并设为当前 BGM`);
    } catch (err) {
      onToast(`导入配乐失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setUploadingBgm(false);
    }
  };

  const handleImportPickerFiles = useCallback(
    async (files: File[], autoAttachSingleSticker = false) => {
      if (files.length === 0) return;
      setImportingPickerFiles(true);
      try {
        const res = await api.importFiles(files);
        const refreshed = await api.listClips({ limit: 80 });
        setMore(refreshed.length === 80);
        // Place newly imported clips first for instant visibility
        const newIds = new Set(res.clips.map((c) => c.id));
        setAllClips([...res.clips, ...refreshed.filter((c) => !newIds.has(c.id))]);
        void onRefreshBootstrap();
        if (
          autoAttachSingleSticker &&
          picker?.mode === 'sticker' &&
          res.clips.length === 1 &&
          res.clips[0].media_type === 'image'
        ) {
          addStickerWidgetRef.current(picker.beatId, res.clips[0]);
        } else {
          onToast(`已秒级导入并打标 OCR 共 ${res.clips.length} 个素材`);
        }
      } catch (err) {
        onToast(`导入素材失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setImportingPickerFiles(false);
      }
    },
    [onRefreshBootstrap, onToast, picker],
  );

  // Global ⌘V clipboard screenshot paste inside the Sticker Picker modal
  useEffect(() => {
    if (!picker || picker.mode !== 'sticker') return;
    return listenForMediaPaste((files) => void handleImportPickerFiles(files, true));
  }, [picker, handleImportPickerFiles]);

  const handleSlipCutSourceInLive = (
    beatId: string,
    cutId: string,
    sourceIn: number,
    previewSeekSec: number,
  ) => {
    if (!timeline) return;
    const next: TimelineSpec = {
      ...timeline,
      beats: timeline.beats.map((b) =>
        b.beat_id === beatId
          ? {
              ...b,
              cuts: b.cuts.map((c) => (c.cut_id === cutId ? { ...c, source_in: sourceIn } : c)),
            }
          : b,
      ),
    };
    setPreview(next);
    setActiveBeatId(beatId);
    seek(previewSeekSec);
  };

  return (
    <div className="cut-workspace" data-testid="cut-workspace">
      {dialogue}
      <div className="cut-upper">
        {/* Left-center 62%: Collapsible Sketchpad + BeatCardList (60ms staggered entrance) */}
        <motion.div
          className="cut-left-col"
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ type: 'spring', stiffness: 320, damping: 30, delay: 0.06 }}
        >
          {talkingHead && timeline ? (
            <TranscriptBoundary key={timeline.project_id}>
            <TalkingHeadScriptEditor onPause={setPlaying}
              timeline={timeline}
              activeWord={atFrame(timeline.mapped_words, Math.floor(currentTime * 30))?.word_id}
              saving={saving}
              hiddenPackaging={hiddenPackaging}
              onHide={setHiddenPackaging}
              onSeek={seek}
              write={run=>onWrite(timeline.project_id,rev=>{
                if(rev!==timeline.revision)throw new ApiError(409,'工程版本已变化，请重新核对');
                return run(rev);
              })}
              onCommit={commitTalkingHead}
              onToast={onToast}
            />
            </TranscriptBoundary>
          ) : <>
          {/* Collapsible Script Sketchpad */}
          <div className="sketchpad-box">
            <div
              className="sketchpad-header"
              onClick={() => setSketchExpanded((v) => !v)}
              data-testid="sketchpad-toggle"
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <MagicWand size={15} weight="duotone" color="var(--accent-amber)" />
                <strong style={{ fontSize: 13 }}>整段文案速写板</strong>
                <span style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                  {timeline ? '点击展开以新建另一条混剪' : '贴入文案一键拆句、克隆配音、配镜头与弹好评贴纸'}
                </span>
              </div>
              {sketchExpanded ? <CaretUp size={15} /> : <CaretDown size={15} />}
            </div>

            {generating && (
              <div>
                <div className="shimmer-bar-track">
                  <div className="shimmer-bar-fill" style={{ width: `${generating.pct ?? 0}%` }} />
                </div>
                <div
                  className="font-mono"
                  style={{
                    padding: '6px 14px',
                    fontSize: 11.5,
                    color: 'var(--accent-amber-strong)',
                    background: 'var(--accent-amber-soft)',
                  }}
                >
                  智能排片 {generating.pct == null ? '' : Math.round(generating.pct) + '%'} · {generating.msg}
                </div>
              </div>
            )}

            <AnimatePresence initial={false}>
              {sketchExpanded && (
                <motion.div
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: 'auto', opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.22 }}
                  style={{ overflow: 'hidden' }}
                >
                  <div style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 1fr 0.9fr', gap: 8 }}>
                      <input
                        className="input"
                        placeholder="混剪标题"
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                      />
                      <select
                        className="select"
                        value={selectedVoiceId}
                        onChange={(e) => setSelectedVoiceId(e.target.value)}
                      >
                        {bootstrap.voices.length === 0 ? (
                          <option value="">请先在声音工坊建档</option>
                        ) : (
                          bootstrap.voices.map((v) => (
                            <option key={v.id} value={v.id}>
                              音色：{v.name}
                            </option>
                          ))
                        )}
                      </select>
                      <select
                        className="select"
                        value={draftTheme}
                        onChange={(e) => setDraftTheme(e.target.value as SubtitleThemeId)}
                      >
                        {Object.entries(bootstrap.subtitle_themes).map(([id, theme]) => (
                          <option key={id} value={id}>
                            花字：{theme.label}
                          </option>
                        ))}
                      </select>
                    </div>

                    <textarea
                      className="textarea"
                      rows={4}
                      value={draftScript}
                      readOnly={polishing}
                      onChange={(e) => {
                        setDraftScript(e.target.value);
                        setOriginalScript(null);
                      }}
                      placeholder="粘贴整段口播文案，按句号或换行自动拆成逐句分镜卡…"
                      data-testid="sketchpad-textarea"
                    />

                    <div className="sketch-copy-actions">
                      <button type="button" className="btn btn-soft-amber btn-sm"
                        disabled={!draftScript.trim() || polishing || Boolean(generating)}
                        onClick={() => onRefineCopy(draftTitle, draftScript)}>
                        <Sparkle size={14} /> AI 润色
                      </button>
                      {polishing ? (
                        <button type="button" className="btn btn-ghost btn-sm" onClick={() => {
                          polishController.current?.abort();
                          polishController.current = null;
                          setPolishing(false);
                        }}>取消润色</button>
                      ) : (
                        <button type="button" className="btn btn-ghost btn-sm"
                          disabled={!draftScript.trim() || Boolean(generating)}
                          onClick={() => void quickPolish()}>原地快润</button>
                      )}
                      {originalScript !== null && !polishing && (
                        <button type="button" className="btn btn-ghost btn-sm" onClick={() => {
                          setDraftScript(originalScript);
                          setOriginalScript(null);
                        }}><ArrowCounterClockwise size={13} /> 撤销润色</button>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <select
                          className="select"
                          style={{ width: 170, padding: '5px 8px', fontSize: 12 }}
                          value={draftBgm}
                          onChange={(e) => setDraftBgm(e.target.value)}
                        >
                          <option value="">无背景音乐</option>
                          {bootstrap.bgm.map((b) => (
                            <option key={b} value={b}>
                              BGM：{b}
                            </option>
                          ))}
                        </select>
                        {bootstrap.voices.length === 0 && (
                          <button
                            type="button"
                            className="btn btn-soft-amber btn-sm"
                            onClick={onGoVoiceStudio}
                          >
                            <MicrophoneStage size={13} /> 去声音工坊建档
                          </button>
                        )}
                      </div>

                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={Boolean(generating) || polishing}
                        onClick={() => void handleGenerateProject()}
                        data-testid="btn-smart-arrange"
                      >
                        <Sparkle size={15} weight="fill" />
                        <span>{generating ? '智能排片中…' : '一键智能排片'}</span>
                      </button>
                    </div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          {timeline && (
            <label style={{ fontSize: 12, padding: '4px 14px' }}>
              插句与重配音色
              <select value={timeline.voice_profile_id} onChange={(event) => {
                const voice_profile_id = event.target.value;
                void patchAndCommit({ ...timeline, voice_profile_id }, { voice_profile_id });
              }}>
                {!bootstrap.voices.some((v) => v.id === timeline.voice_profile_id) && (
                  <option value={timeline.voice_profile_id}>沿用原音色（已归档或离线）</option>
                )}
                {bootstrap.voices.map((v) => <option value={v.id} key={v.id}>{v.name}</option>)}
              </select>
            </label>
          )}
          {/* Storyboard Beat Card Stream */}
          <div className="beats-scroll">
            {timeline ? (
              <BeatCardList
                projectId={timeline.project_id}
                beats={timeline.beats}
                clipMap={clipMap}
                activeBeatId={activeBeatId}
                selectedWidgetId={selectedWidgetId}
                cascadeKey={cascadeKey}
                respeakingBeatId={respeakingBeatId}
                insertingAfterBeatId={insertingAfterBeatId}
                onSelectBeat={(beatId) => {
                  setActiveBeatId(beatId);
                  const beat = timeline.beats.find((b) => b.beat_id === beatId);
                  if (beat) {
                    seek(beat.start_sec + Math.min(0.25, beat.duration * 0.3));
                    if (beat.widgets[0]) setSelectedWidgetId(beat.widgets[0].widget_id);
                  }
                }}
                onReorderBeats={handleReorderBeats}
                onUpdateBeatTextOnly={(beatId, text) => {
                  commitBeatPatch(beatId, { text }, false, '已保存字幕文字修改（原配音保持不变）');
                }}
                onRespeakBeat={(beatId, text) => void handleRespeakBeat(beatId, text)}
                onInsertBeatAfter={handleInsertBeatAfter}
                onDeleteBeat={handleDeleteBeat}
                onChangeSubtitleStyle={(beatId, style) => {
                  commitBeatPatch(beatId, { subtitle_style: style });
                }}
                onSplitBeat={handleSplitBeat}
                onSwapCutClip={handleSwapCutClip}
                onChangeTransition={handleChangeTransition}
                onSelectWidget={(beatId, widgetId) => {
                  setActiveBeatId(beatId);
                  setSelectedWidgetId(widgetId);
                  const beat = timeline.beats.find((b) => b.beat_id === beatId);
                  const selected = beat?.widgets.find(w => w.widget_id === widgetId);
                  if (beat && selected) seek(beat.start_sec + selected.start_offset +
                    Math.min(0.35, (selected.duration ?? beat.duration) * 0.5, (beat.duration - selected.start_offset) * 0.5));
                }}
                onDeleteWidget={handleDeleteWidget}
                onOpenClipPicker={(beatId, cutId) => setPicker({ mode: 'cut', beatId, cutId })}
                onOpenStickerPicker={(beatId) => setPicker({ mode: 'sticker', beatId })}
                onAddCodeWidget={handleAddCodeWidget}
              />
            ) : (
              <div
                className="editorial-card"
                style={{
                  textAlign: 'center',
                  padding: '44px 24px',
                  marginTop: 12,
                  color: 'var(--ink-secondary)',
                }}
              >
                <div className="font-serif" style={{ fontSize: 19, color: 'var(--ink-primary)', marginBottom: 6 }}>
                  在上方速写板贴入文案，开始你的下一条故事
                </div>
                <div style={{ fontSize: 12.5 }}>
                  系统将自动分句配音、智能选镜头、跨场景加转场，并在提及「凌晨几点 / 好评 / 定金」处自动弹出动效胶囊与微信截图贴纸
                </div>
              </div>
            )}
          </div>
          </>}
        </motion.div>

        {/* Right 38%: Deep Charcoal Bezel 9:16 Stage */}
        <Stage9x16
          resolving={resolving}
          timeline={preview ?? timeline}
          onCancelDrag={() => setPreview(null)}
          clipMap={clipMap}
          subtitleThemes={bootstrap.subtitle_themes}
          bgmOptions={bootstrap.bgm}
          bgmPreview={bgmPreview}
          setBgmPreview={setBgmPreview}
          theme={theme}
          stageLayoutId={stageLayoutId}
          currentTime={currentTime}
          playing={playing}
          buffering={buffering}
          saving={saving}
          hiddenPackaging={hiddenPackaging}
          seekVersion={seekVersion}
          selectedWidgetId={selectedWidgetId}
          widgetRev={widgetRev}
          uploadingBgm={uploadingBgm}
          onTogglePlay={togglePlay}
          onSeek={seek}
          onSelectWidget={(beatId, widgetId) => {
            setActiveBeatId(beatId);
            setSelectedWidgetId(widgetId);
          }}
          onUpdateWidgetLive={handleUpdateWidgetLive}
          onCommitWidget={handleCommitWidget}
          onUpdateCutFraming={(beatId, cutId, framing: FramingMode) => {
            if (!timeline) return;
            const beat = timeline.beats.find((b) => b.beat_id === beatId);
            if (!beat) return;
            const nextCuts = beat.cuts.map((c) => (c.cut_id === cutId ? { ...c, framing } : c));
            commitBeatPatch(beatId, { cuts: nextCuts });
          }}
          onUpdateTimelineProps={updateTimelineProps}
          onUploadBgm={handleUploadBgm}
        />
      </div>

      {/* Bottom Mini Four-Track Timeline (60ms staggered entrance) */}
      <motion.div
        initial={{ opacity: 0, y: 18 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ type: 'spring', stiffness: 320, damping: 30, delay: 0.08 }}
      >
        <MiniFourTrack
          hiddenPackaging={hiddenPackaging}
          clipMap={clipMap}
          timeline={preview ?? timeline}
          onCancelDrag={() => setPreview(null)}
          currentTime={currentTime}
          activeBeatId={activeBeatId}
          selectedWidgetId={selectedWidgetId}
          onSeek={seek}
          onSelectBeat={(beatId) => setActiveBeatId(beatId)}
          onSelectWidget={(beatId, widgetId) => {
            setActiveBeatId(beatId);
            setSelectedWidgetId(widgetId);
          }}
          onChangePauseAfter={(beatId, pauseAfter) => {
            commitBeatPatch(beatId, { pause_after: pauseAfter });
          }}
          onChangeWidgetOffset={(beatId, widgetId, startOffset) =>
            handleCommitWidget(beatId, widgetId, { start_offset: startOffset })
          }
          onSlipCutSourceInLive={handleSlipCutSourceInLive}
          onSlipCutSourceIn={(beatId, cutId, sourceIn) => {
            if (!timeline) return;
            const beat = timeline.beats.find((b) => b.beat_id === beatId);
            if (!beat) return;
            const nextCuts = beat.cuts.map((c) =>
              c.cut_id === cutId ? { ...c, source_in: sourceIn } : c,
            );
            commitBeatPatch(beatId, { cuts: nextCuts });
          }}
          onCycleTransition={handleChangeTransition}
        />
      </motion.div>

      {/* Full Library Clip / Sticker Picker Modal */}
      <AnimatePresence>
        {picker && (
          <motion.div
            className="modal-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setPicker(null)}
          >
            <motion.div
              className="modal-panel"
              style={{ width: 'min(780px, 92vw)', height: 'min(72vh, 580px)' }}
              initial={{ opacity: 0, scale: 0.95, y: 16 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.96 }}
              onClick={(e) => e.stopPropagation()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const dropped = Array.from(e.dataTransfer.files || []).filter(
                  (f) => f.type.startsWith('image/') || f.type.startsWith('video/'),
                );
                if (dropped.length > 0) {
                  void handleImportPickerFiles(dropped, picker.mode === 'sticker');
                }
              }}
            >
              <div className="modal-header">
                <div>
                  <div className="font-serif" style={{ fontSize: 17, fontWeight: 600 }}>
                    {picker.mode === 'sticker' ? '选择好评 / 收款截图作为动效贴纸' : '从智能素材库手动换镜头'}
                  </div>
                  {picker.mode === 'sticker' && (
                    <div style={{ fontSize: 11.5, color: 'var(--ink-secondary)', marginTop: 2 }}>
                      支持拖入单张微信截图，或直接按 <span className="kbd">⌘V</span> 粘贴截图入库。请先在素材库登记公开许可和脱敏哈希。
                    </div>
                  )}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-soft-amber btn-sm"
                    disabled={importingPickerFiles}
                    onClick={() => pickerFileInputRef.current?.click()}
                    data-testid="btn-picker-import-file"
                  >
                    {importingPickerFiles ? (
                      <UploadSimple size={13} />
                    ) : (
                      <Plus size={13} weight="bold" />
                    )}
                    {importingPickerFiles ? '导入打标中…' : '导入单张截图/素材'}
                  </button>
                  <input
                    ref={pickerFileInputRef}
                    type="file"
                    multiple
                    accept={picker.mode === 'sticker' ? 'image/*' : 'image/*,video/*'}
                    style={{ display: 'none' }}
                    onChange={(e) => {
                      const files = Array.from(e.target.files || []);
                      e.currentTarget.value = '';
                      if (files.length > 0) {
                        void handleImportPickerFiles(files, picker.mode === 'sticker');
                      }
                    }}
                  />
                  <button type="button" className="btn btn-ghost btn-icon" onClick={() => setPicker(null)}>
                    <X size={16} />
                  </button>
                </div>
              </div>
              <div className="modal-body">
                {timeline && <div className="th-line" style={{ marginBottom: 12 }}>
                  <label>工程事件 <input className="input" maxLength={128} value={eventDraft}
                    placeholder="与敏感素材的事件 ID 一致" onChange={e => setEventDraft(e.target.value)} /></label>
                  <button className="btn btn-sm" disabled={saving || !eventDraft.trim() || eventDraft.trim() === timeline.event_id}
                    onClick={() => {
                      const event_id = eventDraft.trim();
                      void patchAndCommit({ ...timeline, event_id }, { event_id });
                    }}>绑定事件</button>
                  {picker.mode === 'sticker' && timeline.beats.find(b => b.beat_id === picker.beatId)?.widget_candidates
                    ?.filter(w => w.clip_id && clipMap[w.clip_id] && !timeline.beats.some(b => b.widgets.some(x => x.widget_id === w.widget_id)))
                    .map(w => <button className="btn btn-sm" key={w.widget_id} disabled={saving}
                      title={w.clip_id ? clipMap[w.clip_id]?.relative_path : ''}
                      onClick={() => w.clip_id && handleAddStickerWidget(picker.beatId, clipMap[w.clip_id], w)}>
                      采用{w.animation === 'fan_stack' ? '好评' : '收款'}候选 · {w.clip_ids.length + 1} 张
                    </button>)}
                </div>}
                <input type="search" placeholder="搜索全库素材" value={query} onChange={e => setQuery(e.target.value)} />
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))', gap: 10 }}>
                  {allClips
                    .filter((c) =>
                      picker.mode === 'sticker'
                        ? c.media_type === 'image'
                        : c.media_role !== 'overlay_sticker',
                    )
                    .map((c) => (
                      <button
                        key={c.id}
                        data-testid={`picker-${c.id}`}
                        disabled={saving}
                        title={c.relative_path + ' · 事件 ' + (c.event_id || '未登记')}
                        type="button"
                        onClick={() => {
                          const issue = consentIssue(c, timeline?.event_id ?? null, picker.mode === 'sticker');
                          if (issue) return onToast(`${issue}，请先绑定相同事件或在素材库完成合规标记`);
                          if (picker.mode === 'sticker') {
                            handleAddStickerWidget(picker.beatId, c);
                          } else {
                            handleSwapCutClip(picker.beatId, picker.cutId, c.id, c.in_sec || 0);
                            setPicker(null);
                          }
                        }}
                        style={{
                          padding: 0,
                          borderRadius: 10,
                          overflow: 'hidden',
                          border: '1px solid var(--border-hairline)',
                          background: 'var(--bg-subtle)',
                          textAlign: 'left',
                        }}
                      >
                        <div style={{ aspectRatio: '4 / 3', background: 'var(--stage-bezel)' }}>
                          <img
                            src={clipMediaUrl(c.id, 'cover')}
                            alt={c.caption}
                            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                          />
                        </div>
                        <div
                          style={{
                            padding: '6px 8px',
                            fontSize: 11,
                            whiteSpace: 'nowrap',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                          }}
                        >
                          {c.caption || c.relative_path}
                        </div>
                        <div style={{ color: 'var(--status-warn)', fontSize: 11, padding: '0 8px 6px' }}>
                          {consentIssue(c, timeline?.event_id ?? null, picker.mode === 'sticker')}
                        </div>
                      </button>
                    ))}
                </div>
                {more && <button className="btn" disabled={looking} onClick={() => void loadPage(allClips.length)}>加载更多素材</button>}
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
