import { useEffect, useState } from 'react';
import { motion } from 'motion/react';
import {
  ArrowRight,
  CheckCircle,
  Copy,
  FilmSlate,
  FolderOpen,
  GearSix,
  Images,
  MicrophoneStage,
  PencilLine,
  MoonStars,
  Plus,
  Stack,
  Scissors,
  Sun,
  Trash,
  VideoCamera,
  WarningCircle,
} from '@phosphor-icons/react';
import { api, clipMediaUrl } from '../api';
import { TalkingHeadWizard } from '../components/TalkingHeadWizard';
import type {
  BootstrapResponse,
  HealthResponse,
  ProjectSummary,
  ThemeMode,
  TimelineSpec,
} from '../types';

interface LauncherHubProps {
  switched?: boolean;
  menu: React.ReactNode;
  health: HealthResponse;
  bootstrap: BootstrapResponse;
  projects: ProjectSummary[];
  theme: ThemeMode;
  onToggleTheme: () => void;
  onOpenSettings: () => void;
  onNewProject: () => void;
  onTalkingHeadCreated: (spec: TimelineSpec) => void;
  onOpenProject: (projectId: string, layoutKey: string) => void;
  onDuplicateProject: (projectId: string) => void;
  archives: ProjectSummary[];
  onRestore: (project: ProjectSummary) => void;
  onDeleteProject: (projectId: string) => void;
  onEnterLibrary: () => void;
  onEnterCopy: () => void;
  onEnterCanvas?: () => void;
  onEnterVoice: () => void;
  onInstallConcat: () => void;
}

interface ProjectMeta {
  coverClipId: string | null;
  duration: number;
  summary: string;
}

function formatDuration(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '00:00';
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function formatUpdated(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
    return `${d.getMonth() + 1}月${d.getDate()}日 ${String(d.getHours()).padStart(2, '0')}:${String(
      d.getMinutes(),
    ).padStart(2, '0')}`;
  } catch {
    return '';
  }
}

export function LauncherHub({
  switched,
  menu,
  health,
  bootstrap,
  projects,
  theme,
  onToggleTheme,
  onOpenSettings,
  onNewProject,
  onTalkingHeadCreated,
  onOpenProject,
  onDuplicateProject,
  archives, onRestore, onDeleteProject,
  onEnterLibrary,
  onEnterCopy,
  onEnterCanvas,
  onEnterVoice,
  onInstallConcat,
}: LauncherHubProps) {
  const [metas, setMetas] = useState<Record<string, ProjectMeta>>({});
  const [showTalkingHead, setShowTalkingHead] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const loadMetas = async () => {
      const entries = await Promise.all(
        projects.slice(0, 16).map(async (proj) => {
          try {
            const spec: TimelineSpec = await api.getProject(proj.id);
            const source = spec.base_mode === 'talking_head_aroll' && (spec.aroll_source ?? spec.render_segments.find(s=>s.track==='aroll'));
            const firstBeat = spec.beats.find(b => b.cuts.length || b.aroll_clip);
            return [
              proj.id,
              {
                coverClipId: source ? source.clip_id : firstBeat?.cuts[0]?.clip_id ?? firstBeat?.aroll_clip?.clip_id ?? null,
                duration: spec.duration,
                summary: source ? `实拍口播 · ${spec.keep_spans.length} 段` : `${spec.beats.length} 句分镜`,
              },
            ] as const;
          } catch {
            return [proj.id, { coverClipId: null, duration: 0, summary: '暂时无法读取' }] as const;
          }
        }),
      );
      if (!cancelled) {
        setMetas(Object.fromEntries(entries));
      }
    };
    void loadMetas();
    return () => {
      cancelled = true;
    };
  }, [projects]);

  const totalPendingReview = Object.values(bootstrap.review_counts || {}).reduce(
    (sum, n) => sum + (Number(n) || 0),
    0,
  );
  const onlineRoots = bootstrap.roots.filter((r) => r.online).length;

  return (
    <div className="launcher-page" data-testid="launcher-hub">
      <header className="launcher-header app-drag">
        <div className="launcher-header-inner">
          <div className="launcher-brand app-no-drag">
            <div className="brand-mark">屿</div>{menu}
            <div>
              <div className="font-serif" style={{ fontSize: 16, fontWeight: 600, lineHeight: 1.15 }}>
                云屿剪辑台
              </div>
              <div className="font-mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)' }}>
                Editorial Studio v{health.version} · {health.arch}
              </div>
            </div>
          </div>

          <div className="top-chrome-right app-no-drag" style={{ gap: 10 }}>
            <span className={`badge ${health.videotoolbox ? 'badge-ok' : 'badge-warn'}`}>
              {health.videotoolbox ? <CheckCircle size={13} weight="fill" /> : <WarningCircle size={13} />}
              VideoToolbox 硬编 {health.videotoolbox ? '✓' : '未就绪'}
            </span>

            {health.concat?.installed ? (
              <span className="badge badge-ok" title={health.concat.app_path || ''}>
                <Scissors size={13} weight="fill" />
                Concat 精剪引擎已就绪
              </span>
            ) : (
              <button type="button" className="btn btn-soft-amber btn-sm" onClick={onInstallConcat}>
                <Scissors size={13} />
                一键部署 Concat.app
              </button>
            )}

            <button
              type="button"
              className="btn btn-ghost btn-icon"
              onClick={onToggleTheme}
              title={theme === 'gallery-light' ? '暗房审片模式' : '画册浅色模式'}
              data-testid="launcher-theme-toggle"
            >
              {theme === 'gallery-light' ? <MoonStars size={16} /> : <Sun size={16} weight="fill" />}
            </button>

            <button
              type="button"
              className="btn btn-ghost btn-icon"
              onClick={onOpenSettings}
              title="系统与模型设置"
              data-testid="launcher-settings-btn"
            >
              <GearSix size={16} />
            </button>
          </div>
        </div>
      </header>

      <main className="launcher-content">
        <section className="launcher-hero">
          {/* Motion #1: Shared layoutId on primary create card */}
          <motion.div
            layoutId="stage-hero-new"
            className="hero-main-card"
            initial={switched ? false : { opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ type: 'spring', stiffness: 320, damping: 30 }}
          >
            <div>
              <div className="hero-eyebrow">WARM EDITORIAL WORKBENCH · 9:16 VERTICAL STORY</div>
              <h1 className="hero-title">今日拍点什么故事？</h1>
              <p className="hero-desc">
                从文案开始，自动配音、搭配本地镜头。已有实拍口播，就按文字稿剪原声，挑选同场画面穿插其中。
              </p>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-primary"
                style={{ height: 42, padding: '0 20px', fontSize: 14, borderRadius: 12 }}
                onClick={onNewProject}
                data-testid="btn-start-new-cut"
              >
                <Plus size={17} weight="bold" />
                <span>开始新混剪</span>
                <ArrowRight size={15} />
              </button>
              <button type="button" className="btn btn-soft-amber aroll-entry"
                onClick={() => setShowTalkingHead(true)} data-testid="btn-start-talking-head">
                <VideoCamera size={18} weight="duotone" />
                实拍口播包装（模式 B）
              </button>
              {onEnterCanvas && <button type="button" className="btn btn-soft-amber aroll-entry"
                onClick={onEnterCanvas} data-testid="launcher-canvas">
                <Stack size={18} weight="duotone" />灵感画布
              </button>}
            </div>
          </motion.div>

          <div className="hero-side-stack">
            <motion.button
              type="button"
              className="hero-shortcut-card"
              onClick={onEnterLibrary}
              initial={switched ? false : { opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ type: 'spring', stiffness: 320, damping: 30, delay: 0.05 }}
              data-testid="launcher-library-card"
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                <div
                  style={{
                    width: 46,
                    height: 46,
                    borderRadius: 13,
                    background: 'var(--accent-amber-soft)',
                    color: 'var(--accent-amber-strong)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                  }}
                >
                  <Images size={23} weight="duotone" />
                </div>
                <div>
                  <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 2 }}>智能素材库</div>
                  <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                    已挂载 <strong className="font-mono">{bootstrap.roots.length}</strong> 个目录（
                    {onlineRoots} 在线）·{' '}
                    <span style={{ color: totalPendingReview > 0 ? 'var(--accent-amber-strong)' : undefined }}>
                      <strong className="font-mono">{totalPendingReview}</strong> 项待确认学习
                    </span>
                  </div>
                </div>
              </div>
              <ArrowRight size={18} color="var(--ink-muted)" />
            </motion.button>

            <motion.button
              type="button"
              className="hero-shortcut-card"
              onClick={onEnterCopy}
              initial={switched ? false : { opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              data-testid="launcher-copy-card"
            >
              <span className="launcher-copy-link">
                <span className="launcher-copy-icon"><PencilLine size={23} weight="duotone" /></span>
                <span><strong>文案工坊</strong><small>从一句灵感，写到逐句口播</small></span>
              </span>
              <ArrowRight size={18} color="var(--ink-muted)" />
            </motion.button>

            <motion.button
              type="button"
              className="hero-shortcut-card"
              onClick={onEnterVoice}
              initial={switched ? false : { opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ type: 'spring', stiffness: 320, damping: 30, delay: 0.1 }}
              data-testid="launcher-voice-card"
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                <div
                  style={{
                    width: 46,
                    height: 46,
                    borderRadius: 13,
                    background: 'var(--bg-subtle)',
                    color: 'var(--ink-primary)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                  }}
                >
                  <MicrophoneStage size={23} weight="duotone" />
                </div>
                <div>
                  <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 2 }}>声音克隆工坊</div>
                  <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                    已有 <strong className="font-mono">{bootstrap.voices.length}</strong> 个可用音色 · 支持 10 秒麦克风直录与多引擎盲听 PK
                  </div>
                </div>
              </div>
              <ArrowRight size={18} color="var(--ink-muted)" />
            </motion.button>
          </div>
        </section>

        <section>
          <div className="section-heading">
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 10 }}>
              <h2>历史混剪画册</h2>
              <span className="font-mono" style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
                {projects.length} 部草稿
              </span>
            </div>
            <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
              点击封面直接飞入 9:16 混剪取景器
            </span>
          </div>

          {archives.length > 0 && (
            <details>
              <summary>已归档草稿（{archives.length}）</summary>
              {archives.map((item) => <button key={item.id} className="btn btn-sm" onClick={() => onRestore(item)}>
                恢复「{item.title}」
              </button>)}
            </details>
          )}
          {projects.length === 0 ? (
            <div
              className="editorial-card"
              style={{
                textAlign: 'center',
                padding: '48px 24px',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 12,
              }}
            >
              <FilmSlate size={34} weight="duotone" color="var(--accent-amber)" />
              <div className="font-serif" style={{ fontSize: 18, fontWeight: 600 }}>
                还没有混剪工程
              </div>
              <div style={{ fontSize: 13, color: 'var(--ink-secondary)', maxWidth: 400 }}>
                点击上方「开始新混剪」粘贴文案，或选择「实拍口播包装」导入已有视频。
              </div>
            </div>
          ) : (
            <div className="projects-grid">
              {projects.map((project, idx) => {
                const meta = metas[project.id];
                const layoutKey = `stage-project-${project.id}`;
                return (
                  <motion.article
                    key={project.id}
                    className="project-card"
                    initial={switched ? false : { opacity: 0, y: 16 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ type: 'spring', stiffness: 300, damping: 28, delay: idx * 0.04 }}
                    data-testid={`project-card-${project.id}`}
                  >
                    {/* Motion #1: Shared element container to Stage9x16 */}
                    <motion.div
                      layoutId={layoutKey}
                      className="project-cover-frame"
                      onClick={() => onOpenProject(project.id, layoutKey)}
                    >
                      {meta?.coverClipId ? (
                        <img
                          className="project-cover-img"
                          src={clipMediaUrl(meta.coverClipId, 'cover')}
                          alt={project.title}
                          loading="lazy"
                        />
                      ) : (
                        <div className="project-cover-placeholder">
                          <FilmSlate size={30} weight="duotone" />
                          <span className="font-serif" style={{ fontSize: 13 }}>
                            9:16 竖版草稿
                          </span>
                        </div>
                      )}
                      <span className="project-cover-index">
                        {String(idx + 1).padStart(2, '0')}
                      </span>
                      {Boolean(project.rendered) && (
                        <span
                          className="badge badge-ok"
                          style={{
                            position: 'absolute',
                            top: 10,
                            right: 10,
                            background: 'rgba(20, 45, 32, 0.86)',
                            color: '#8ce9b5',
                            backdropFilter: 'blur(8px)',
                            fontSize: 10.5,
                            padding: '2px 7px',
                          }}
                        >
                          <CheckCircle size={11} weight="fill" /> 已导出成片
                        </span>
                      )}
                      {meta && meta.duration > 0 && (
                        <span className="project-cover-duration">
                          {formatDuration(meta.duration)}
                        </span>
                      )}
                    </motion.div>

                    <div className="project-card-body">
                      <h3 className="project-card-title" title={project.title}>
                        {project.title}
                      </h3>
                      <div className="project-card-meta">
                        <span className="font-mono">
                          {meta?.summary ?? (idx < 16 ? '读取中…' : '工程草稿')}
                        </span>
                        <span>{formatUpdated(project.updated_at)}</span>
                      </div>
                      <div className="project-card-actions">
                        {confirmDeleteId === project.id ? (
                          <>
                            <span style={{ fontSize: 11.5, color: 'var(--status-danger)', flex: 1 }}>
                              归档并保留成果？
                            </span>
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              onClick={() => {
                                setConfirmDeleteId(null);
                                onDeleteProject(project.id);
                              }}
                              data-testid={`btn-confirm-delete-${project.id}`}
                            >
                              查看并归档
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-ghost"
                              onClick={() => setConfirmDeleteId(null)}
                            >
                              取消
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              style={{ flex: 1 }}
                              onClick={() => onOpenProject(project.id, layoutKey)}
                            >
                              打开剪辑
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-icon"
                              title="复制副本"
                              onClick={() => onDuplicateProject(project.id)}
                              data-testid={`btn-duplicate-project-${project.id}`}
                            >
                              <Copy size={14} />
                            </button>
                            {Boolean(project.rendered) && (
                              <button
                                type="button"
                                className="btn btn-sm btn-icon"
                                title="在访达中查看已导出 MP4"
                                onClick={() => void api.reveal({ project_id: project.id })}
                              >
                                <FolderOpen size={14} />
                              </button>
                            )}
                            <button
                              type="button"
                              className="btn btn-sm btn-icon btn-ghost"
                              title="删除此工程"
                              onClick={() => setConfirmDeleteId(project.id)}
                              data-testid={`btn-delete-project-${project.id}`}
                            >
                              <Trash size={14} />
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </motion.article>
                );
              })}

              {/* Dashed New Story placeholder card at grid end */}
              <motion.button
                type="button"
                className="project-card-new"
                onClick={onNewProject}
                initial={switched ? false : { opacity: 0, y: 14 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ type: 'spring', stiffness: 300, damping: 28, delay: projects.length * 0.04 }}
                data-testid="project-card-new"
              >
                <span className="project-card-new-icon">
                  <Plus size={22} weight="bold" />
                </span>
                <span className="font-serif" style={{ fontSize: 15, fontWeight: 600 }}>
                  新建混剪故事
                </span>
                <span style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                  贴入新口播文案一键生成 9:16 竖屏
                </span>
              </motion.button>
            </div>
          )}
        </section>
      </main>
      {showTalkingHead && (
        <TalkingHeadWizard onClose={() => setShowTalkingHead(false)}
          onEnterLibrary={onEnterLibrary} onCreated={onTalkingHeadCreated} />
      )}
    </div>
  );
}
