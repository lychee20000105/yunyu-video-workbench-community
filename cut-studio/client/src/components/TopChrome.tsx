import { motion } from 'motion/react';
import {
  ArrowCounterClockwise,
  ArrowClockwise,
  ArrowLeft,
  Check,
  Export,
  FilmSlate,
  GearSix,
  Images,
  MicrophoneStage,
  MoonStars,
  PencilSimple,
  Stack,
  Scissors,
  Sun,
} from '@phosphor-icons/react';
import type { ThemeMode, WorkspaceTab } from '../types';

interface TopChromeProps {
  menu: React.ReactNode;
  canvasEnabled?: boolean;
  activeTab: WorkspaceTab;
  onTabChange: (tab: WorkspaceTab) => void;
  onBackHome: () => void;
  projectTitle: string;
  onProjectTitleChange?: (title: string) => void;
  onProjectTitleCommit: () => void;
  saveStatus?: 'idle' | 'saving' | 'saved';
  theme: ThemeMode;
  onToggleTheme: () => void;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  hasActiveProject: boolean;
  onOpenConcat: () => void;
  onRenderExport: () => void;
  rendering: boolean;
  onOpenSettings: () => void;
  reviewCount: number;
}

const TABS: Array<{
  id: WorkspaceTab;
  label: string;
  shortcut: string;
  Icon: typeof Images;
}> = [
  { id: 'library', label: '素材库', shortcut: '⌘1', Icon: Images },
  { id: 'copy', label: '文案工坊', shortcut: '⌘2', Icon: PencilSimple },
  { id: 'voice', label: '声音工坊', shortcut: '⌘3', Icon: MicrophoneStage },
  { id: 'cut', label: '混剪台', shortcut: '⌘4', Icon: FilmSlate },
  { id: 'canvas', label: '灵感画布', shortcut: '⌘5', Icon: Stack },
];

export function TopChrome({
  menu,
  canvasEnabled,
  activeTab,
  onTabChange,
  onBackHome,
  projectTitle,
  onProjectTitleChange,
  onProjectTitleCommit,
  saveStatus = 'idle',
  theme,
  onToggleTheme,
  canUndo,
  canRedo,
  onUndo,
  onRedo,
  hasActiveProject,
  onOpenConcat,
  onRenderExport,
  rendering,
  onOpenSettings,
  reviewCount,
}: TopChromeProps) {
  return (
    <header data-canvas={!!canvasEnabled} className="top-chrome app-drag">
      <div className="top-chrome-left app-no-drag">
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={onBackHome}
          title="返回创作首页"
          data-testid="btn-back-home"
        >
          <ArrowLeft size={15} weight="bold" />
          <span>首页</span>
        </button>

        {menu}
        {hasActiveProject ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <div className="top-title-wrap">
              <input
                type="text"
                className="top-project-title"
                value={projectTitle}
                onChange={(e) => onProjectTitleChange?.(e.target.value)}
                onBlur={onProjectTitleCommit}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229) {
                    e.currentTarget.blur();
                  }
                }}
                aria-label="当前工程标题"
                title="点击修改当前混剪工程名称"
                data-testid="input-project-title"
              />
              <PencilSimple size={13} className="top-title-pencil" />
            </div>
            {saveStatus !== 'idle' && (
              <span
                className="top-save-status"
                data-status={saveStatus}
                data-testid="top-save-status"
              >
                {saveStatus === 'saving' ? (
                  '保存中…'
                ) : (
                  <>
                    <Check size={11} weight="bold" /> 已自动保存
                  </>
                )}
              </span>
            )}
          </div>
        ) : (
          <span
            className="font-serif"
            style={{ fontSize: 15, fontWeight: 600, color: 'var(--ink-secondary)' }}
          >
            云屿剪辑台
          </span>
        )}
      </div>

      {/* Motion #7: Fluid workspace pill switcher */}
      <nav className="workspace-switcher app-no-drag" aria-label="主工作区切换">
        {TABS.filter(t => t.id !== 'canvas' || canvasEnabled).map(({ id, label, shortcut, Icon }) => {
          const active = activeTab === id;
          return (
            <button
              key={id}
              type="button"
              className="workspace-tab-btn"
              data-active={active}
              aria-pressed={active}
              data-testid={`tab-${id}`}
              onClick={() => onTabChange(id)}
            >
              {active && (
                <motion.span
                  layoutId="top-workspace-pill"
                  className="workspace-tab-pill"
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                />
              )}
              <Icon size={15} weight={active ? 'fill' : 'regular'} />
              <span>{label}</span>
              {id === 'library' && reviewCount > 0 && (
                <span
                  className="badge badge-amber font-mono"
                  style={{ padding: '0 6px', fontSize: 10.5, height: 17 }}
                >
                  {reviewCount}
                </span>
              )}
              <span className="kbd">{shortcut}</span>
            </button>
          );
        })}
      </nav>

      <div className="top-chrome-right app-no-drag">
        <button
          type="button"
          className="btn btn-ghost btn-icon"
          onClick={onToggleTheme}
          title={theme === 'gallery-light' ? '开启暗房审片模式' : '切换回画册浅色模式'}
          data-testid="btn-toggle-theme"
        >
          {theme === 'gallery-light' ? <MoonStars size={16} /> : <Sun size={16} weight="fill" />}
        </button>

        {activeTab === 'cut' && (
          <>
            <button
              type="button"
              className="btn btn-ghost btn-icon"
              disabled={!canUndo}
              onClick={onUndo}
              title="撤销 (⌘Z)"
            >
              <ArrowCounterClockwise size={15} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon"
              disabled={!canRedo}
              onClick={onRedo}
              title="重做 (⌘⇧Z)"
            >
              <ArrowClockwise size={15} />
            </button>
          </>
        )}

        <button
          type="button"
          className="btn btn-ghost btn-icon"
          onClick={onOpenSettings}
          title="系统与模型设置"
          data-testid="btn-open-settings"
        >
          <GearSix size={16} />
        </button>

        {hasActiveProject && (
          <>
            <button
              type="button"
              className="btn btn-sm"
              onClick={onOpenConcat}
              title="送入 Concat.app 精剪 (⌘⇧O)"
              data-testid="btn-open-concat"
            >
              <Scissors size={14} />
              <span>送入 Concat</span>
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={rendering}
              onClick={onRenderExport}
              title="硬件加速导出 1080×1920 高清 MP4 (⌘E)"
              data-testid="btn-export-mp4"
            >
              <Export size={14} weight="bold" />
              <span>{rendering ? '渲染中…' : '导出 MP4'}</span>
            </button>
          </>
        )}
      </div>
    </header>
  );
}
