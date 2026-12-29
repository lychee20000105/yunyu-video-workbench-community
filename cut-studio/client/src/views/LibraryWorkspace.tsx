import { listenForMediaPaste } from './clipboardMedia';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowsClockwise,
  CaretDown,
  CaretRight,
  Cloud,
  FilmStrip,
  FolderOpen,
  FolderPlus,
  FunnelSimple,
  HardDrives,
  Image as ImageIcon,
  MagnifyingGlass,
  Pause,
  Play,
  Plus,
  ShieldCheck,
  Sparkle,
  Sticker,
  Tag,
  Trash,
  X,
} from '@phosphor-icons/react';
import {
  api,
  clipMediaUrl,
  extractJobMessage,
  JobCancelled,
  extractJobProgressPercent,
  getDroppedFilePath,
  subscribeJob,
} from '../api';
import { MountTriageModal, type MountTriageCommitDone } from '../components/MountTriageModal';
import { QuickLookModal } from '../components/QuickLookModal';
import {BatchAdmission,type BatchTarget} from '../components/BatchAdmission';
import {scope} from '../store/scope';
import { TagReviewSheet } from '../components/TagReviewSheet';
import { ClipConsentDialog } from '../components/ClipConsentDialog';
import { consentIssue, editError } from '../store/consent';
import type { BootstrapResponse, ClipItem, MediaRole, MediaRoot } from '../types';

interface LibraryWorkspaceProps {
  bootstrap: BootstrapResponse;
  onRefreshBootstrap: () => Promise<void>;
  onToast: (msg: string) => void;
}

const ROLE_FILTERS: Array<{ id: MediaRole | 'all'; label: string }> = [
  { id: 'all', label: '全部素材' },
  { id: 'aroll_video', label: '实拍口播' },
  { id: 'broll_video', label: '动态视频' },
  { id: 'kenburns_photo', label: '运镜照片' },
  { id: 'overlay_sticker', label: '好评与收款贴纸图' },
];

function HoverScrubCard({
  clip,
  selected,
  onSelect,
  onQuickLook,
  onConsent,
  onToggleRole,
  onAddTag,
  onRemoveTag,
}: {
  clip: ClipItem;
  selected: boolean;
  onSelect: () => void;
  onQuickLook: (rect: DOMRect) => void;
  onConsent: () => void;
  onToggleRole: (nextRole: MediaRole) => void;
  onAddTag: (tag: string) => void;
  onRemoveTag: (tag: string) => void;
}) {
  const cardRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [hovering, setHovering] = useState(false);
  const [scrubRatio, setScrubRatio] = useState(0);
  const [addingTag, setAddingTag] = useState(false);
  const [tagDraft, setTagDraft] = useState('');

  // Motion #5: Hover scrub across 540p proxy video
  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (clip.media_type !== 'video') return;
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    setScrubRatio(ratio);
    const vid = videoRef.current;
    if (vid && Number.isFinite(vid.duration) && vid.duration > 0) {
      vid.currentTime = ratio * vid.duration;
    }
  };

  const roleLabel =
    clip.media_role === 'overlay_sticker'
      ? '贴纸图'
      : clip.media_role === 'kenburns_photo'
        ? '运镜照'
        : clip.media_role === 'aroll_video' ? '实拍口播' : '动态视频';
  const issue = consentIssue(clip, clip.event_id);
  const consentLabel = clip.publish_consent === 'denied' ? '拒绝发布'
    : issue ? '待补齐' : clip.publish_consent === 'approved' ? '已获许可' : '未确认';

  return (
    <motion.article
      ref={cardRef}
      layout
      className="clip-card"
      data-selected={selected}
      data-testid={`clip-card-${clip.id}`}
      onClick={onSelect}
      onDoubleClick={() => {
        if (cardRef.current) onQuickLook(cardRef.current.getBoundingClientRect());
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        void api.reveal({ clip_id: clip.id });
      }}
    >
      <div
        className="clip-thumb-box"
        onMouseEnter={() => setHovering(true)}
        onMouseLeave={() => setHovering(false)}
        onMouseMove={handleMouseMove}
      >
        {hovering && clip.media_type === 'video' ? (
          <video
            ref={videoRef}
            src={clipMediaUrl(clip.id, 'proxy')}
            muted
            playsInline
            preload="metadata"
          />
        ) : (
          <img
            src={clipMediaUrl(clip.id, 'cover')}
            alt={clip.caption || clip.relative_path}
            loading="lazy"
          />
        )}

        <span className="clip-role-pill">{roleLabel}</span>

        {hovering && clip.media_type === 'video' && (
          <>
            <div className="scrub-bar-track">
              <div className="scrub-bar-fill" style={{ width: `${scrubRatio * 100}%` }} />
            </div>
            <span className="scrub-time-pill">
              {(scrubRatio * (clip.duration || 0)).toFixed(1)}s / {(clip.duration || 0).toFixed(1)}s
            </span>
          </>
        )}

        {!hovering && clip.media_type === 'video' && (
          <span className="scrub-time-pill">{(clip.duration || 0).toFixed(1)}s</span>
        )}
      </div>

      <div className="clip-card-body">
        <div className="clip-caption" title={clip.caption || clip.ocr_text || clip.relative_path}>
          {clip.caption || clip.ocr_text || clip.relative_path}
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center' }}>
          {clip.tags.slice(0, 4).map((tag) => (
            <span key={tag} className="tag-chip" style={{ fontSize: 10.5, padding: '1px 6px' }}>
              #{tag}
              <button
                type="button"
                aria-label={`移除标签 ${tag}`}
                style={{
                  border: 'none',
                  background: 'transparent',
                  padding: 0,
                  marginLeft: 2,
                  display: 'inline-flex',
                  color: 'var(--ink-muted)',
                }}
                onClick={(e) => {
                  e.stopPropagation();
                  onRemoveTag(tag);
                }}
              >
                <X size={10} />
              </button>
            </span>
          ))}

          {addingTag ? (
            <input
              autoFocus
              className="input"
              style={{ width: 92, padding: '2px 6px', fontSize: 11 }}
              placeholder="输入新标签"
              value={tagDraft}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => setTagDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && tagDraft.trim()) {
                  onAddTag(tagDraft.trim().replace(/^#/, ''));
                  setTagDraft('');
                  setAddingTag(false);
                } else if (e.key === 'Escape') {
                  setAddingTag(false);
                }
              }}
              onBlur={() => setAddingTag(false)}
            />
          ) : (
            <button
              type="button"
              className="tag-chip"
              style={{ fontSize: 10.5, padding: '1px 6px' }}
              onClick={(e) => {
                e.stopPropagation();
                setAddingTag(true);
              }}
            >
              <Plus size={10} /> 标签
            </button>
          )}
        </div>

        <button type="button" className="btn btn-sm clip-consent-trigger" data-restricted={Boolean(issue)}
          data-testid={`clip-consent-${clip.id}`} title={issue || '编辑拍摄事件、用途与授权'}
          onClick={e => { e.stopPropagation(); onConsent(); }} onDoubleClick={e => e.stopPropagation()}>
          <ShieldCheck size={13} />
          <span>合规标记 · {consentLabel}{clip.contains_minor && ' · 未成年人'}{clip.event_id && ' · ' + clip.event_id}</span>
        </button>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            paddingTop: 4,
            borderTop: '1px solid var(--border-hairline)',
          }}
        >
          {clip.media_type === 'image' ? (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ height: 22, padding: '0 6px', fontSize: 11 }}
              onClick={(e) => {
                e.stopPropagation();
                onToggleRole(
                  clip.media_role === 'overlay_sticker' ? 'kenburns_photo' : 'overlay_sticker',
                );
              }}
            >
              {clip.media_role === 'overlay_sticker' ? (
                <>
                  <ImageIcon size={12} /> 改为运镜照片
                </>
              ) : (
                <>
                  <Sticker size={12} /> 设为动效贴纸
                </>
              )}
            </button>
          ) : (
            <span className="font-mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)' }}>
              Space 速览
            </span>
          )}

          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ height: 22, padding: '0 6px', fontSize: 11 }}
            title="在访达中显示原文件"
            onClick={(e) => {
              e.stopPropagation();
              void api.reveal({ clip_id: clip.id });
            }}
          >
            <FolderOpen size={12} />
          </button>
        </div>
      </div>
    </motion.article>
  );
}

export function LibraryWorkspace({
  bootstrap,
  onRefreshBootstrap,
  onToast,
}: LibraryWorkspaceProps) {
  const [clips, setClips] = useState<ClipItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [activeDomain, setActiveDomain] = useState<string | null>(null);
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const [activeRole, setActiveRole] = useState<MediaRole | 'all'>('all');
  const [activeRootId, setActiveRootId] = useState<string | null>(null);
  const [expandedDomains, setExpandedDomains] = useState<Set<string>>(
    () => new Set(['wedding_story', 'social_proof']),
  );

  const [selectedClipId, setSelectedClipId] = useState<string | null>(null);
  const [consentClip, setConsentClip] = useState<ClipItem | null>(null);
  const [quickLook, setQuickLook] = useState<{ clip: ClipItem; rect: DOMRect | null } | null>(null);
  const [batch,setBatch]=useState<BatchTarget>();
  const [reviewOpen, setReviewOpen] = useState(false);
  const [draggingOver, setDraggingOver] = useState(false);
  const [scanProgress, setScanProgress] = useState<{ pct: number | null; msg: string } | null>(null);
  const [importingFiles, setImportingFiles] = useState(false);
  const [triageTarget, setTriageTarget] = useState<{ path?: string | null; rootId?: string | null } | null>(null);
  const [quarantineBanner, setQuarantineBanner] = useState<{ sid: string; count: number } | null>(null);
  const [addingDomain, setAddingDomain] = useState(false);
  const [newDomainLabel, setNewDomainLabel] = useState('');
  const [creatingDomain, setCreatingDomain] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const pageRequest = useRef(0);
  const [more, setMore] = useState(false);
  const [issues, setIssues] = useState<{ path: string; stage?: string; error: string }[]>([]);
  const [scanning, setScanning] = useState('');
  const fetchClips = useCallback(async (offset = 0) => {
    const request = ++pageRequest.current;
    setLoading(true);
    try {
      const res = await api.listClips({
        q: searchQuery.trim() || undefined,
        domain_group: activeDomain || undefined,
        tag: activeTag || undefined,
        media_role: activeRole === 'all' ? undefined : activeRole,
        root_id: activeRootId || undefined,
        limit: 120, offset,
      });
      if (request !== pageRequest.current) return;
      setMore(res.length === 120);
      setClips(prev => offset ? Array.from(new Map([...prev, ...res].map(c => [c.id, c])).values()) : res);
    } catch (err) {
      onToast(`读取素材失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      if (request === pageRequest.current) setLoading(false);
    }
  }, [searchQuery, activeDomain, activeTag, activeRole, activeRootId, onToast]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void fetchClips();
    }, 150);
    return () => { ++pageRequest.current; window.clearTimeout(timer); };
  }, [fetchClips]);

  // Motion #5: Spacebar QuickLook for selected card
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tagName = (e.target as HTMLElement | null)?.tagName;
      if (consentClip || tagName === 'INPUT' || tagName === 'TEXTAREA' || tagName === 'SELECT' || tagName === 'BUTTON') return;
      if (e.code === 'Space' && selectedClipId && !quickLook && !reviewOpen && !triageTarget) {
        e.preventDefault();
        const clip = clips.find((c) => c.id === selectedClipId);
        if (!clip) return;
        const el = document.querySelector(`[data-testid="clip-card-${clip.id}"]`);
        setQuickLook({ clip, rect: el ? el.getBoundingClientRect() : null });
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectedClipId, clips, quickLook, reviewOpen, triageTarget, consentClip]);

  const trackScanJob = useCallback(
    async (jobId: string, doneMsg = '素材库增量扫描已完成') => {
      setScanProgress({ pct: null, msg: '正在启动增量扫描…' });
      try {
        setScanning(jobId);
        const done = await subscribeJob<{ errors: typeof issues }>(jobId, (snap) => {
          setScanProgress({
            pct: extractJobProgressPercent(snap),
            msg: extractJobMessage(snap),
          });
        });
        await Promise.all([onRefreshBootstrap(), fetchClips()]);
        const errors = done.result?.errors ?? [];
        setIssues(errors);
        onToast(errors.length ? (errors.some(e => !e.stage) ? '部分文件扫描失败' : '识别模型降级') + `，共 ${errors.length} 项，详见清单` : doneMsg);
      } catch (err) {
        onToast(err instanceof JobCancelled ? '扫描已取消' : `扫描失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setScanning('');
        setScanProgress(null);
      }
    },
    [onRefreshBootstrap, fetchClips, onToast],
  );

  const triggerScan = async (rootId?: string | null) => {
    setScanProgress({ pct: null, msg: '正在启动增量扫描…' });
    try {
      const { job_id } = await api.scanLibrary(rootId);
      await trackScanJob(job_id);
    } catch (err) {
      setScanProgress(null);
      onToast(err instanceof JobCancelled ? '扫描已取消' : `扫描失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleMountFolder = async (folderPath?: string | null) => {
    try {
      let targetPath = folderPath;
      if (!targetPath) {
        const picked = await api.pickFolder();
        targetPath = picked.path;
      }
      if (!targetPath) return;
      setTriageTarget({ path: targetPath });
    } catch (err) {
      onToast(`选择目录失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleTriageCommitted = async (result: MountTriageCommitDone) => {
    setTriageTarget(null);
    await Promise.all([onRefreshBootstrap(), fetchClips()]);
    if (result.trashMovedCount > 0 && !result.volume.trash_supported) {
      setQuarantineBanner({ sid: result.sessionId, count: result.trashMovedCount });
      onToast(`已将 ${result.trashMovedCount} 项移入网络盘安全隔离区，开始增量索引…`);
    } else if (result.trashMovedCount > 0) {
      onToast(`已移入 macOS 废纸篓 ${result.trashMovedCount} 项并保存分拣规则`);
    } else {
      onToast('分拣规则已保存，开始增量索引…');
    }
    if (result.jobId) {
      void trackScanJob(result.jobId, '目录挂载与增量扫描已完成');
    }
  };

  const handleCreateCustomDomain = async () => {
    const label = newDomainLabel.trim();
    if (!label || creatingDomain) return;
    setCreatingDomain(true);
    try {
      const created = await api.createDomain({ label });
      setNewDomainLabel('');
      setAddingDomain(false);
      await onRefreshBootstrap();
      setActiveDomain(created.id);
      setActiveTag(null);
      onToast(`已新建自定义场景类别「${created.label}」`);
    } catch (err) {
      onToast(`新建类别失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setCreatingDomain(false);
    }
  };

  const handleDeleteCustomDomain = async (domainId: string, label: string) => {
    try {
      await api.deleteDomain(domainId);
      if (activeDomain === domainId) {
        setActiveDomain(null);
        setActiveTag(null);
      }
      await Promise.all([onRefreshBootstrap(), fetchClips()]);
      onToast(`已删除自定义类别「${label}」（原有素材已保留）`);
    } catch (err) {
      onToast(`删除类别失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleImportFiles = useCallback(
    async (files: File[], customSuccessMsg?: string) => {
      if (files.length === 0) return;
      setImportingFiles(true);
      try {
        const res = await api.importFiles(files);
        await Promise.all([onRefreshBootstrap(), fetchClips()]);
        onToast(
          customSuccessMsg ||
            `已秒级导入并完成打标/OCR，共新增 ${res.clips.length} 条素材`,
        );
      } catch (err) {
        onToast(`导入素材失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setImportingFiles(false);
      }
    },
    [onRefreshBootstrap, fetchClips, onToast],
  );

  // Global ⌘V clipboard screenshot paste directly into LibraryWorkspace
  useEffect(() => {
    if (consentClip) return;
    return listenForMediaPaste((files) => void handleImportFiles(files, '已粘贴剪贴板截图并完成 OCR 打标入库 ✓'));
  }, [handleImportFiles, consentClip]);

  const replaceClip = (updated: ClipItem) => {
    setClips(prev => activeRole !== 'all' && activeRole !== updated.media_role
      ? prev.filter(c => c.id !== updated.id)
      : prev.map(c => c.id === updated.id ? updated : c));
  };

  const editClip = async (id: string, patch: Parameters<typeof api.updateClipTags>[1]) => {
    try {
      replaceClip(await api.updateClipTags(id, patch));
      if (patch.media_role) onToast(`已切换为${patch.media_role === 'overlay_sticker' ? '动效贴纸图' : '全屏运镜照片'}`);
    } catch (err) { onToast(editError(err)); }
  };

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    setDraggingOver(false);
    const dtItems = Array.from(e.dataTransfer.items || []);
    const files = Array.from(e.dataTransfer.files || []);
    if (files.length === 0) return;

    const hasDirectory = dtItems.some((item) => {
      const entry =
        typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null;
      return Boolean(entry?.isDirectory);
    });

    if (hasDirectory) {
      // Red line #1: Electron 32+ safe POSIX path resolution via webUtils.getPathForFile
      const posixPath = getDroppedFilePath(files[0]);
      if (!posixPath) {
        onToast('请点击左侧「挂载」选择本地目录（浏览器模式无法直接读取系统路径）');
        return;
      }
      await handleMountFolder(posixPath);
      return;
    }

    const mediaFiles = files.filter(
      (f) =>
        f.type.startsWith('image/') ||
        f.type.startsWith('video/') ||
        /\.(png|jpe?g|webp|heic|gif|mp4|mov|m4v|mkv)$/i.test(f.name),
    );
    if (mediaFiles.length > 0) {
      await handleImportFiles(mediaFiles);
      return;
    }

    // Fallback: folder dropped without webkitGetAsEntry support
    const posixPath = getDroppedFilePath(files[0]);
    if (!posixPath) {
      onToast('未识别为可导入的图片/视频或本地文件夹');
      return;
    }
    await handleMountFolder(posixPath);
  };

  const toggleRootApi = async (root: MediaRoot) => {
    await api.patchRoot(root.id, { allow_api: !root.allow_api });
    await onRefreshBootstrap();
    onToast(`目录「${root.label}」云端视觉 API 已${!root.allow_api ? '开启' : '关闭'}`);
  };

  const pendingReviewEntries = Object.entries(bootstrap.review_counts || {}).filter(
    ([, count]) => count > 0,
  );
  const totalReview = pendingReviewEntries.reduce((sum, [, n]) => sum + n, 0);

  return (
    <div
      className="workspace-body"
      data-testid="library-workspace"
      onDragOver={(e) => {
        e.preventDefault();
        setDraggingOver(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDraggingOver(false);
      }}
      onDrop={(e) => void handleDrop(e)}
    >
      {/* Left 268px sidebar */}
      <aside className="library-sidebar">
        <div>
          <div className="sidebar-section-title">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <HardDrives size={13} /> 存储位置 ({bootstrap.roots.length})
            </span>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ height: 22, padding: '0 6px', fontSize: 11 }}
              onClick={() => void handleMountFolder()}
              data-testid="btn-mount-folder"
            >
              <FolderPlus size={13} /> 挂载
            </button>
          </div>

          {bootstrap.roots.length === 0 ? (
            <div
              className="root-card"
              style={{ textAlign: 'center', fontSize: 12, color: 'var(--ink-muted)' }}
            >
              直接拖入访达文件夹或点击「挂载」
            </div>
          ) : (
            bootstrap.roots.map((root) => (
              <div
                key={root.id}
                className="root-card"
                data-selected={activeRootId === root.id}
                onClick={() => setActiveRootId((prev) => (prev === root.id ? null : root.id))}
                style={{ cursor: 'pointer' }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                    <span className={`status-dot ${root.online ? 'online' : 'offline'}`} />
                    <span
                      style={{
                        fontWeight: 600,
                        fontSize: 12.5,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {root.label}{!root.enabled && '（已暂停）'}
                    </span>
                  </div>
                  <div style={{ display: 'flex', gap: 3, alignItems: 'center' }}>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm root-triage-btn"
                      style={{ height: 22, padding: '0 5px', position: 'relative' }}
                      title={
                        (root.pending_count ?? 0) > 0
                          ? `分拣子夹（${root.pending_count} 个待判断）`
                          : '分拣子夹'
                      }
                      data-testid={`btn-root-triage-${root.id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setTriageTarget({ rootId: root.id });
                      }}
                    >
                      <FunnelSimple size={12} />
                      {(root.pending_count ?? 0) > 0 && (
                        <span
                          className="root-pending-badge font-mono"
                          data-testid={`root-pending-badge-${root.id}`}
                        >
                          {root.pending_count}
                        </span>
                      )}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 22, padding: '0 5px' }}
                      title={root.enabled ? '暂停扫描并隐藏素材，保留工程引用' : '恢复扫描与素材显示'}
                      onClick={async (e) => {
                        e.stopPropagation();
                        try {
                          await api.patchRoot(root.id, { enabled: !root.enabled });
                          await Promise.all([onRefreshBootstrap(), fetchClips()]);
                          onToast(root.enabled ? '已暂停该目录，原有工程仍可读取' : '已恢复该目录');
                        } catch (err) {
                          onToast(err instanceof Error ? err.message : '未能更改扫描状态');
                        }
                      }}
                    >
                      {root.enabled ? <Pause size={12} /> : <Play size={12} />}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 22, padding: '0 5px' }}
                      disabled={!root.enabled || !!scanProgress}
                      title="增量扫描此目录"
                      onClick={(e) => {
                        e.stopPropagation();
                        void triggerScan(root.id);
                      }}
                    >
                      <ArrowsClockwise size={12} />
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 22, padding: '0 5px' }}
                      title="解除挂载，保留标注与工程引用，可重新挂载"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await api.deleteRoot(root.id);
                        if (activeRootId === root.id) setActiveRootId(null);
                        await Promise.all([onRefreshBootstrap(), fetchClips()]);
                        onToast(`已卸载「${root.label}」，重新挂载可恢复原标注`);
                      }}
                    >
                      <Trash size={12} />
                    </button>
                  </div>
                </div>
                <div
                  className="font-mono"
                  style={{
                    fontSize: 10.5,
                    color: 'var(--ink-muted)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={root.path}
                >
                  {root.path}
                </div>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    fontSize: 11,
                    color: 'var(--ink-secondary)',
                    cursor: 'pointer',
                  }}
                  onClick={(e) => e.stopPropagation()}
                >
                  <input
                    type="checkbox"
                    checked={root.allow_api}
                    onChange={() => void toggleRootApi(root)}
                  />
                  <Cloud size={11} /> 允许云端视觉 API 打标
                </label>
              </div>
            ))
          )}
        </div>

        {/* Built-in + Custom taxonomy navigation tree */}
        <div data-testid="taxonomy-tree">
          <div className="sidebar-section-title">
            <span>场景分类域 ({bootstrap.taxonomy.length})</span>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              {(activeDomain || activeTag) && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ height: 20, padding: '0 5px', fontSize: 11 }}
                  onClick={() => {
                    setActiveDomain(null);
                    setActiveTag(null);
                  }}
                >
                  清除
                </button>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ height: 20, padding: '0 5px', fontSize: 11 }}
                onClick={() => setAddingDomain((prev) => !prev)}
                data-testid="btn-add-custom-domain"
              >
                <Plus size={11} /> 新建类别
              </button>
            </div>
          </div>

          {addingDomain && (
            <div className="sidebar-new-domain-row" data-testid="sidebar-new-domain-form">
              <input
                autoFocus
                className="input"
                style={{ height: 26, fontSize: 12, padding: '2px 8px' }}
                placeholder="输入大类名称，如 生日跟拍"
                value={newDomainLabel}
                onChange={(e) => setNewDomainLabel(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    void handleCreateCustomDomain();
                  } else if (e.key === 'Escape') {
                    setAddingDomain(false);
                    setNewDomainLabel('');
                  }
                }}
              />
              <button
                type="button"
                className="btn btn-soft-amber btn-sm"
                style={{ height: 26, padding: '0 8px', flexShrink: 0 }}
                disabled={creatingDomain || !newDomainLabel.trim()}
                onClick={() => void handleCreateCustomDomain()}
              >
                确定
              </button>
            </div>
          )}

          {bootstrap.taxonomy.map((domain) => {
            const expanded = expandedDomains.has(domain.id);
            const active = activeDomain === domain.id;
            const isCustom = domain.builtin === false;
            return (
              <div key={domain.id} className="domain-tree-item" style={{ marginBottom: 2 }}>
                <div className="domain-group-row">
                  <button
                    type="button"
                    className="domain-group-btn"
                    data-active={active}
                    data-testid={`domain-node-${domain.id}`}
                    onClick={() => {
                      setActiveDomain((prev) => (prev === domain.id ? null : domain.id));
                      setActiveTag(null);
                      setExpandedDomains((prev) => {
                        const next = new Set(prev);
                        if (next.has(domain.id)) next.delete(domain.id);
                        else next.add(domain.id);
                        return next;
                      });
                    }}
                  >
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                      {expanded ? <CaretDown size={12} /> : <CaretRight size={12} />}
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {domain.label}
                      </span>
                    </span>
                    <span className="font-mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)' }}>
                      {domain.tags.length}
                    </span>
                  </button>
                  {isCustom && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm domain-delete-btn"
                      title={`删除自定义类别「${domain.label}」`}
                      data-testid={`btn-delete-domain-${domain.id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDeleteCustomDomain(domain.id, domain.label);
                      }}
                    >
                      <Trash size={11} />
                    </button>
                  )}
                </div>

                {expanded && (
                  <div className="tag-pill-list">
                    {domain.tags.slice(0, 10).map((t) => (
                      <button
                        key={t.name}
                        type="button"
                        className="tag-chip"
                        data-active={activeTag === t.name}
                        onClick={() => {
                          setActiveTag((prev) => (prev === t.name ? null : t.name));
                          setActiveDomain(domain.id);
                        }}
                      >
                        #{t.name}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </aside>

      {/* Main Gallery Area */}
      <section className="library-main">
        <div className="library-toolbar">
          {/* Apple Photos style review banner */}
          <div className="review-banner">
            {scope.id && <button className="btn btn-primary btn-sm" data-testid="batch-open" onClick={()=>setBatch({rootId:activeRootId})}>批量准入</button>}
            <div style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13 }}>
              <Sparkle size={17} weight="fill" color="var(--accent-amber)" />
              {totalReview > 0 ? (
                <span>
                  发现 <strong className="font-mono">{totalReview}</strong> 项待你确认的疑似标签素材（
                  {pendingReviewEntries
                    .slice(0, 3)
                    .map(([tag]) => `#${tag}`)
                    .join(' · ')}
                  ）
                </span>
              ) : (
                <span>苹果相册式标签学习已就绪：可随时抽检确认样本，越用越懂你的拍摄风格</span>
              )}
            </div>
            <button
              type="button"
              className="btn btn-soft-amber btn-sm"
              onClick={() => setReviewOpen(true)}
              data-testid="btn-open-tag-review"
            >
              <Tag size={13} />
              立即确认学习
            </button>
          </div>

          {quarantineBanner && (
            <div className="quarantine-result-banner" data-testid="quarantine-result-banner">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                <ShieldCheck size={16} weight="fill" color="var(--accent-amber)" />
                <span>
                  已将 <strong className="font-mono">{quarantineBanner.count}</strong> 项安全移入网络共享盘「_待清理回收站/」隔离目录
                </span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <button
                  type="button"
                  className="btn btn-soft-amber btn-sm"
                  onClick={async () => {
                    try {
                      await api.revealTriageQuarantine(quarantineBanner.sid);
                    } catch (err) {
                      onToast(`打开回收区失败：${err instanceof Error ? err.message : String(err)}`);
                    }
                  }}
                >
                  <FolderOpen size={13} /> 在访达打开回收区
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-icon"
                  style={{ width: 24, height: 24 }}
                  onClick={() => setQuarantineBanner(null)}
                >
                  <X size={13} />
                </button>
              </div>
            </div>
          )}

          {issues.length > 0 && <details style={{ maxHeight: 130, overflow: 'auto' }}>
            <summary>扫描异常 {issues.length} 项</summary>
            <button disabled={!!scanProgress} onClick={() => void triggerScan()}>重新增量扫描</button>
            {issues.map((item, i) => <div key={i}>{item.path} · {item.stage ? `模型降级（${item.stage}）` : '失败'} · {item.error}</div>)}
          </details>}
          {scanning && <button className="btn btn-sm" onClick={() => void api.cancelJob(scanning).catch(err => onToast(String(err)))}>取消扫描</button>}
          {scanProgress && (
            <div>
              <div className="shimmer-bar-track" style={{ borderRadius: 99 }}>
                <div className="shimmer-bar-fill" style={{ width: `${scanProgress.pct ?? 0}%` }} />
              </div>
              <div className="font-mono" style={{ fontSize: 11, color: 'var(--ink-secondary)', marginTop: 4 }}>
                扫描中 {scanProgress.pct == null ? '' : Math.round(scanProgress.pct) + '%'} · {scanProgress.msg}
              </div>
            </div>
          )}

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {ROLE_FILTERS.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  className={`btn btn-sm ${activeRole === f.id ? 'btn-primary' : ''}`}
                  onClick={() => setActiveRole(f.id)}
                >
                  {f.label}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: '1 1 360px', justifyContent: 'flex-end' }}>
              <div style={{ position: 'relative', flex: '0 1 280px', width: '100%' }}>
                <MagnifyingGlass
                  size={15}
                  style={{
                    position: 'absolute',
                    left: 10,
                    top: '50%',
                    transform: 'translateY(-50%)',
                    color: 'var(--ink-muted)',
                  }}
                />
                <input
                  className="input"
                  style={{ paddingLeft: 32, height: 32 }}
                  placeholder="搜场景/标签（支持 ⌘V 粘贴截图）"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                />
              </div>
              <button
                type="button"
                className="btn btn-soft-amber btn-sm"
                onClick={() => fileInputRef.current?.click()}
                disabled={importingFiles}
                title="秒级导入单张好评截图、照片或短视频（也支持直接 ⌘V 粘贴截图）"
                data-testid="btn-import-single-files"
              >
                <Plus size={13} weight="bold" />
                {importingFiles ? '导入打标中…' : '导入单张截图/素材'}
              </button>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept="image/*,video/*"
                style={{ display: 'none' }}
                data-testid="input-import-single-files"
                onChange={(e) => {
                  const selected = Array.from(e.target.files || []);
                  e.currentTarget.value = '';
                  if (selected.length > 0) void handleImportFiles(selected);
                }}
              />
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void triggerScan(activeRootId)}
                disabled={Boolean(scanProgress)}
              >
                <ArrowsClockwise size={13} /> 增量扫描
              </button>
            </div>
          </div>
        </div>

        <div className="library-grid-scroll">
          {loading && !clips.length ? (
            <div style={{ padding: 48, textAlign: 'center', color: 'var(--ink-muted)' }}>
              正在加载智能素材库…
            </div>
          ) : clips.length === 0 ? (
            <div
              className="editorial-card"
              style={{
                maxWidth: 460,
                margin: '48px auto',
                textAlign: 'center',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 10,
              }}
            >
              <FilmStrip size={34} weight="duotone" color="var(--accent-amber)" />
              <div className="font-serif" style={{ fontSize: 18, fontWeight: 600 }}>
                当前筛选下暂无素材
              </div>
              <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                将本地素材文件夹直接拖入窗口，或点击左侧「挂载」开始自动打标与 OCR 提取。
              </div>
            </div>
          ) : (
            <div className="clips-grid">
              {clips.map((clip) => (
                <HoverScrubCard
                  key={clip.id}
                  clip={clip}
                  selected={selectedClipId === clip.id}
                  onSelect={() => setSelectedClipId(clip.id)}
                  onQuickLook={(rect) => setQuickLook({ clip, rect })}
                  onConsent={() => setConsentClip(clip)}
                  onToggleRole={role => void editClip(clip.id, { media_role: role })}
                  onAddTag={tag => void editClip(clip.id, { tags: { [tag]: 'confirmed' } })}
                  onRemoveTag={tag => void editClip(clip.id, { tags: { [tag]: 'rejected' } })}
                />
              ))}
              {more && <button className="btn" disabled={loading} onClick={() => void fetchClips(clips.length)}>
                {loading ? '加载中…' : '加载更多素材'}
              </button>}
            </div>
          )}
        </div>
      </section>

      <AnimatePresence>
        {draggingOver && (
          <motion.div
            className="drop-overlay"
            initial={{ opacity: 0, scale: 0.98 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0 }}
          >
            <FolderPlus size={44} weight="duotone" color="var(--accent-amber)" />
            <div className="font-serif" style={{ fontSize: 22, fontWeight: 600 }}>
              松手秒级导入单张截图/视频，或挂载整个文件夹
            </div>
            <div style={{ fontSize: 13, color: 'var(--ink-secondary)' }}>
              单文件将自动打标并提取 OCR 聊天文字；文件夹保持原盘只读不拷贝（也支持全局 ⌘V 粘贴微信截图）
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {batch && <BatchAdmission roots={bootstrap.roots} target={batch} onClose={()=>setBatch(undefined)}
        onRefresh={async()=>{await Promise.all([fetchClips(),onRefreshBootstrap()]);}}/>}
      <MountTriageModal onBatch={scope.id ? (rootId,dir)=>setBatch({rootId,dir}) : undefined}
        open={Boolean(triageTarget)}
        targetPath={triageTarget?.path ?? null}
        targetRootId={triageTarget?.rootId ?? null}
        taxonomy={bootstrap.taxonomy}
        onRefreshBootstrap={onRefreshBootstrap}
        onCommitted={(res) => void handleTriageCommitted(res)}
        onToast={onToast}
        onClose={() => setTriageTarget(null)}
      />

      {consentClip && <ClipConsentDialog clip={consentClip} onBatch={scope.id ? ()=>{setBatch({clip:consentClip});setConsentClip(null);} : undefined} onClose={() => setConsentClip(null)}
        onSaved={(updated, message) => {
          replaceClip(updated);
          setConsentClip(null);
          onToast(message);
        }} />}

      <QuickLookModal
        clip={quickLook?.clip ?? null}
        originRect={quickLook?.rect ?? null}
        onClose={() => setQuickLook(null)}
      />

      <TagReviewSheet onBatch={scope.id ? ()=>setBatch({rootId:activeRootId}) : undefined}
        open={reviewOpen}
        reviewCounts={bootstrap.review_counts}
        clips={clips}
        disableEscape={Boolean(quickLook)}
        onInspectClip={(clip, rect) => setQuickLook({ clip, rect })}
        onClose={() => setReviewOpen(false)}
        onSubmitted={() => {
          void onRefreshBootstrap();
          void fetchClips();
        }}
      />
    </div>
  );
}
