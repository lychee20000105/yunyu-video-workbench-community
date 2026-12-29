import { lazy, Suspense } from 'react'
import { CanvasBoundary } from './canvas/CanvasBoundary'
import './canvas/chrome.css'
import {Delivery} from './components/Delivery';
import { CustomerContext, WorkspaceMenu, useDirectory } from './components/WorkspaceMenu';
import { scope } from './store/scope';
import { preferences } from './store/preferences';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, LayoutGroup, motion } from 'motion/react';
import {
  CheckCircle,
  DownloadSimple,
  FilmSlate,
  FolderOpen,
  Play,
  X,
} from '@phosphor-icons/react';
import {
  api,
  API_BASE,
  extractJobMessage,
  JobCancelled,
  extractJobProgressPercent,
  projectOutputUrl,
  subscribeJob,
} from './api';
import { OfflineNotice } from './components/OfflineNotice';
import { checkNewFootage, editError } from './store/consent';
import { SettingsModal } from './components/SettingsModal';
import { TopChrome } from './components/TopChrome';
import { useProjectHistory } from './store/useProjectHistory';
import type {
  BootstrapResponse,
  HealthResponse,
  ProjectSummary,
  RenderResult,
  ThemeMode,
  WorkspaceTab,
} from './types';
import { CopyWorkspace } from './views/CopyWorkspace';
import { CutWorkspace, type SketchDraft } from './views/CutWorkspace';
import { LauncherHub } from './views/LauncherHub';
import { LibraryWorkspace } from './views/LibraryWorkspace';
import { VoiceWorkspace } from './views/VoiceWorkspace';

interface ToastMessage {
  id: number;
  text: string;
}

const CanvasHost = lazy(() => import('./canvas/CanvasHost'))
export function App() {
  const {current, setCurrent, error} = useDirectory();
  if (current === undefined) return <div className="splash-screen app-drag" data-testid="backend-splash">
    <h1 className="splash-title">云屿剪辑台</h1><p>{error || '正在读取客户空间…'}</p>
    {error && <button className="btn app-no-drag" onClick={()=>void window.yunyuDesktop?.reconnect()}>重新连接</button>}
  </div>;
  if (current?.pending) return <CustomerContext.Provider value={current}>
    <main className="splash-screen app-drag" data-testid="legacy-assignment">
      <h1 className="splash-title">历史资料待归类</h1>
      <p>先核对旧目录与工程依赖。可新建客户并按子目录分配，也可确认整库归属。</p>
      <p>归类前只读，原片保留在原位置。</p>
      <div className="app-no-drag"><WorkspaceMenu onUpdate={setCurrent}/></div>
    </main>
  </CustomerContext.Provider>;
  return <CustomerContext.Provider value={current}>
    <Studio menu={<WorkspaceMenu onUpdate={setCurrent}/>}/>
  </CustomerContext.Provider>;
}

function Studio({menu}: {menu:React.ReactNode}) {
  const [theme, setTheme] = useState<ThemeMode>(() => {
    const saved = preferences.getItem('yunyu-theme');
    return saved === 'darkroom' ? 'darkroom' : 'gallery-light';
  });
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [bootstrap, setBootstrap] = useState<BootstrapResponse | null>(null);
  const [switchStarted] = useState(() => Number(sessionStorage.getItem('yunyu-switched')));
  useEffect(()=>{
    if (!switchStarted || !bootstrap || !sessionStorage.getItem('yunyu-switched')) return;
    let id: number;
    const ready=()=>{
      const button=document.querySelector<HTMLButtonElement>('[data-testid="launcher-library-card"]');
      if (!button || button.disabled || !button.offsetWidth || Number(getComputedStyle(button).opacity)<0.99) {
        id=requestAnimationFrame(ready);
        return;
      }
      sessionStorage.removeItem('yunyu-switched');
      performance.measure('yunyu.switch', {start:0, end:performance.now(), detail:{elapsedMs: Date.now()-switchStarted}});
    };
    id=requestAnimationFrame(()=>{id=requestAnimationFrame(ready);});
    return ()=>cancelAnimationFrame(id);
  }, [bootstrap, switchStarted]);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [bootError, setBootError] = useState<string | null>(null);

  const [inWorkspace, setInWorkspace] = useState(false);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('cut');
  const canvasGuard = useRef<(() => Promise<void>) | null>(null)
  const canvasEnabled = health?.canvas_schema === 1
  const transferNonce = useRef(0);
  const [incomingDraft, setIncomingDraft] = useState<SketchDraft | null>(null);
  const [pendingCopyDraft, setPendingCopyDraft] = useState<SketchDraft | null>(null);
  const [copyVisited, setCopyVisited] = useState(false);
  const sketchCache = useRef<{title: string; script: string} | null>(null);

  useEffect(() => {
    if (inWorkspace && activeTab === 'copy') setCopyVisited(true);
    if (!inWorkspace) {
      setCopyVisited(false);
      setIncomingDraft(null);
    }
  }, [activeTab, inWorkspace]);

  const [stageLayoutId, setStageLayoutId] = useState<string>('stage-hero-new');
  const [defaultVoiceId, setDefaultVoiceId] = useState<string>(
    () => preferences.getItem('yunyu-default-voice') || '',
  );

  const [archives, setArchives] = useState<ProjectSummary[]>([]);
  const openSequence = useRef(0);
  const refreshSequence = useRef(0);
  const history = useProjectHistory((spec) => {
    setProjects(prev => prev.map(p => p.id === spec.project_id ?
      { ...p, revision: spec.revision, rendered: false, title: spec.title } : p));
    setOutputPreviewProjectId(null);
  });
  const { session, saveStatus } = history;
  useEffect(()=> scope.beforeLeave(async()=>{
    await session.readyToLeave();
    if (sketchCache.current) sessionStorage.setItem('sketch:' + scope.id, JSON.stringify(sketchCache.current));
  }), [session]);
  const writeProject = useCallback<React.ComponentProps<typeof CutWorkspace>['onWrite']>(
    (id, run, preview, structure) => session.write(id, run, preview, structure ? 'structure' : 'edit'),
    [session],
  );
  const [delivery,setDelivery]=useState<'mp4'|'concat'>();
  const [renderId,setRenderId]=useState('');
  const [rendering, setRendering] = useState(false);
  const [renderBanner, setRenderBanner] = useState<{ pct: number | null; msg: string } | null>(null);
  const [outputPreviewProjectId, setOutputPreviewProjectId] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<'system' | 'llm' | 'vlm' | 'voice'>('system');
  const [storageError, setStorageError] = useState('');
  useEffect(() => {
    const report = (event: Event) => setStorageError((event as CustomEvent).detail);
    window.addEventListener('studio-storage-error', report);
    return () => window.removeEventListener('studio-storage-error', report);
  }, []);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const pushToast = useCallback((text: string) => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev.slice(-3), { id, text }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 3600);
  }, []);

  const conflict = session.conflict;
  const conflictMessage = useRef<HTMLDivElement>(null);
  const reportBlocked = useCallback((error:unknown)=>{
    if (session.conflict && conflictMessage.current) conflictMessage.current.focus();
    else pushToast(editError(error));
  },[session,pushToast]);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    preferences.setItem('yunyu-theme', theme);
  }, [theme]);

  useEffect(() => {
    preferences.setItem('yunyu-default-voice', defaultVoiceId);
  }, [defaultVoiceId]);

  const leaveCanvas = useCallback(async () => { await canvasGuard.current?.() }, [])
  const activateTab = useCallback((tab: WorkspaceTab) => {
    if ((tab === 'canvas' && !canvasEnabled) || (inWorkspace && tab === activeTab)) return
    const enter = () => {
      if (!scope.active) return
      ++openSequence.current
      setActiveTab(tab)
      setInWorkspace(true)
    }
    if (canvasGuard.current) void leaveCanvas().then(enter).catch(reportBlocked)
    else enter()
  }, [activeTab, canvasEnabled, inWorkspace, leaveCanvas, reportBlocked])
  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === 'gallery-light' ? 'darkroom' : 'gallery-light'));
  }, []);

  const refreshAll = useCallback(async () => {
    const token = ++refreshSequence.current;
    const [h, b, p, a] = await Promise.all([api.health(), api.bootstrap(), api.listProjects(), api.listProjects(true)]);
    if (token !== refreshSequence.current) return;
    setArchives(a);
    setHealth(h);
    setBootstrap(b);
    setProjects(prev => p.map(item => {
      const local = prev.find(old => old.id === item.id);
      return local && local.revision > item.revision ? local : item;
    }));
    setDefaultVoiceId((prev) => {
      if (prev && b.voices.some((v) => v.id === prev)) return prev;
      return b.voices[0]?.id || '';
    });
  }, []);

  // Wait for Electron IPC ready signal (zero ERR_CONNECTION_REFUSED console noise), or poll in browser mode
  useEffect(() => {
    let cancelled = false;
    let retryTimer: number | null = null;

    const connect = async () => {
      try {
        await refreshAll();
        if (!cancelled) setBootError(null);
      } catch (err) {
        if (!cancelled) {
          setBootError(err instanceof Error ? err.message : '连接本地引擎中…');
          retryTimer = window.setTimeout(() => void connect(), 750);
        }
      }
    };

    const desktop = window.yunyuDesktop;
    if (desktop?.isElectron && desktop.getBackendStatus) {
      const unsub = desktop.onBackendStatus?.((status) => {
        if (cancelled) return;
        if (status.ready) void connect();
        else if (status.error) setBootError(status.error);
      });
      void desktop.getBackendStatus().then((status) => {
        if (cancelled) return;
        if (status.ready) void connect();
        else if (status.error) setBootError(status.error);
      });
      return () => {
        cancelled = true;
        if (retryTimer !== null) window.clearTimeout(retryTimer);
        unsub?.();
      };
    }

    void connect();
    return () => {
      cancelled = true;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
    };
  }, [refreshAll]);

  const handleSelectDefaultVoice = useCallback((voiceId: string) => {
    setDefaultVoiceId(voiceId);
    preferences.setItem('yunyu-default-voice', voiceId);
  }, []);

  const handleOpenProject = useCallback(
    async (projectId: string, layoutKey: string) => {
      try {
        const token = ++openSequence.current;
        await session.readyToLeave();
        const spec = await api.getProject(projectId);
        if (token !== openSequence.current) return;
        sketchCache.current = null;
        setPendingCopyDraft(null);
        setStageLayoutId(layoutKey);
        setTitleDraft(null);
        history.reset(spec);
        setActiveTab('cut');
        setInWorkspace(true);
      } catch (err) {
        pushToast(`打开工程失败：${editError(err)}`);
      }
    },
    [history, pushToast],
  );

  const handleNewProject = useCallback(() => {
    ++openSequence.current;
    sketchCache.current = null;
    setPendingCopyDraft(null);
    setStageLayoutId('stage-hero-new');
    setTitleDraft(null);
    history.reset(null);
    setActiveTab('cut');
    setInWorkspace(true);
  }, [history]);

  const handleDuplicateProject = useCallback(
    async (projectId: string) => {
      try {
        const dup = await api.duplicateProject(projectId);
        await refreshAll();
        pushToast(`已创建工程副本「${dup.title}」`);
      } catch (err) {
        pushToast(`复制副本失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [pushToast, refreshAll],
  );

  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const commitProjectTitle = () => {
    const title = titleDraft?.trim();
    setTitleDraft(null);
    const current = history.timeline;
    if (!current || !title || title === current.title) return;
    const id = current.project_id;
    void session.write(id, rev => api.patchProject(id, { title }, rev), { ...current, title })
      .catch(err => { if (!session.conflict && !session.failure) pushToast(editError(err)); });
  };

  const handleDeleteProject = useCallback(
    async (projectId: string) => {
      try {
        const info = await api.inventory(projectId);
        if (!window.confirm(`移入归档？可从首页恢复。配音、成片和精剪工程均原地保留。\n${info.folder}\n${info.artifacts.join('\n')}`)) return;
        await api.deleteProject(projectId, info.revision);
        if (history.timeline?.project_id === projectId) {
          history.reset(null);
        }
        await refreshAll();
        pushToast('已归档混剪工程，可从首页恢复');
      } catch (err) {
        pushToast(`删除失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [history, pushToast, refreshAll],
  );

  const handleUndo = useCallback(() => {
    void session.move('undo')?.then(() => pushToast('已撤销上一步修改')).catch(error => { if (!session.conflict) pushToast(editError(error)); });
  }, [session, pushToast]);
  const handleRedo = useCallback(() => {
    void session.move('redo')?.then(() => pushToast('已重做修改')).catch(error => { if (!session.conflict) pushToast(editError(error)); });
  }, [session, pushToast]);

  const handleOpenConcat = useCallback(async () => {
    if (!history.timeline) return;
    try {
      const spec = await session.readyToLeave();
      if (!spec || spec.project_id !== history.timeline.project_id) return;
      await checkNewFootage(spec, {}, true);
      await api.openInConcat(spec.project_id, spec.revision);
      pushToast('已生成精剪工程并唤起 Concat.app');
    } catch (err) {
      pushToast(`送入 Concat 失败：${editError(err)}`);
    }
  }, [history.timeline, pushToast]);

  const handleRenderExport = useCallback(async () => {
    if (!history.timeline || rendering) return;
    setRendering(true);
    setRenderBanner({ pct: null, msg: '正在准备 VideoToolbox 硬件渲染…' });
    try {
      const spec = await session.readyToLeave();
      if (!spec || spec.project_id !== history.timeline.project_id) return;
      setProjects(prev => prev.map(p => p.id === spec.project_id ? { ...p, rendered: false } : p));
      setOutputPreviewProjectId(null);
      await checkNewFootage(spec, {}, true);
      const renderStarted=performance.now();
      const { job_id } = await api.renderProject(spec.project_id, spec.revision);
      setRenderId(job_id);
      const { result } = await subscribeJob<RenderResult>(job_id, (snap) => {
        setRenderBanner({
          pct: extractJobProgressPercent(snap),
          msg: extractJobMessage(snap),
        });
      });
      await refreshAll();
      if (session.current !== spec || session.pending.length) return;
      performance.measure('yunyu.export',{start:renderStarted,end:performance.now()});
      pushToast('1080×1920 高清 MP4 导出完成！可直接在上方定位或预览成片');
      const report = result?.downgrade_report;
      if (report?.length) {
        const clips = new Set(report.map(entry => entry.clip_id));
        const operations = new Set(report.map(entry => entry.operation));
        const changes = [
          operations.has('HDR_TO_SDR_BT709') && 'HDR → SDR（BT.709）',
          operations.has('VFR_TO_CFR_30') && 'VFR → 30 fps CFR',
        ].filter(Boolean);
        pushToast(`导出时已转换 ${clips.size} 个片段 · ${changes.join('、')}`);
      }
    } catch (err) {
      pushToast(err instanceof JobCancelled ? '渲染已取消' : `渲染失败：${editError(err)}`);
    } finally {
      setRenderId('');
      setRendering(false);
      setRenderBanner(null);
    }
  }, [history.timeline, rendering, pushToast, refreshAll]);

  const reviewDelivery=useCallback(async(mode:'mp4'|'concat')=>{
    if (!scope.id) return mode==='mp4'?handleRenderExport():handleOpenConcat();
    try {await session.readyToLeave(); setDelivery(mode);}
    catch (err) {reportBlocked(err);}
  },[session,handleRenderExport,handleOpenConcat,reportBlocked]);

  // Global macOS shortcuts: ⌘1–⌘4 / ⌘Z / ⌘⇧Z / ⌘E / ⌘⇧O
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.metaKey && !e.ctrlKey) return;
      const key = e.key.toLowerCase();
      if (settingsOpen || document.querySelector('dialog[open]')) return;
      const tabs: WorkspaceTab[] = ['library', 'copy', 'voice', 'cut'];
      if (canvasEnabled) tabs.push('canvas')
      if (activeTab === 'canvas' && inWorkspace && (key === 'e' || (key === 'o' && e.shiftKey))) {
        e.preventDefault()
        return
      }
      if (/^[1-5]$/.test(key) && Number(key) <= tabs.length) {
        e.preventDefault();
        activateTab(tabs[Number(key) - 1])
      } else if (key === 'z' && activeTab === 'cut' && inWorkspace) {
        const target = e.target as HTMLElement | null;
        if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
        e.preventDefault();
        if (e.shiftKey) handleRedo();
        else handleUndo();
      } else if (key === 'e' && history.timeline && inWorkspace) {
        e.preventDefault();
        void reviewDelivery('mp4');
      } else if (key === 'o' && e.shiftKey && history.timeline && inWorkspace) {
        e.preventDefault();
        void reviewDelivery('concat');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activateTab, canvasEnabled, activeTab, inWorkspace, settingsOpen, history.timeline, handleUndo, handleRedo, reviewDelivery]);

  const totalReview = bootstrap
    ? Object.values(bootstrap.review_counts || {}).reduce((acc, n) => acc + (Number(n) || 0), 0)
    : 0;

  const openToken = openSequence.current;
  const activeProjectSummary = history.timeline
    ? projects.find((p) => p.id === history.timeline?.project_id)
    : null;
  const isCurrentProjectRendered = !!(history.timeline && activeProjectSummary?.rendered &&
    activeProjectSummary.revision === history.timeline.revision && !session.pending.length && !rendering);

  useEffect(() => {
    if (!isCurrentProjectRendered || history.timeline?.project_id !== outputPreviewProjectId) {
      setOutputPreviewProjectId(null);
    }
  }, [isCurrentProjectRendered, history.timeline?.project_id, outputPreviewProjectId]);

  useEffect(() => {
    if (!projects.some(p => p.rendered)) return;
    let disposed = false;
    const check = async () => {
      try {
        const rows = await api.listProjects();
        if (disposed) return;
        const byId = new Map(rows.map(row => [row.id, row]));
        setProjects(prev => {
          const next = prev.map(p => {
            const remote = byId.get(p.id);
            if (!remote) return p.rendered ? { ...p, rendered: false } : p;
            return remote.revision > p.revision || (remote.revision === p.revision && remote.rendered !== p.rendered)
              ? remote : p;
          });
          return next.some((row, i) => row !== prev[i]) ? next : prev;
        });
      } catch { /* retry on focus */ }
    };
    window.addEventListener('focus', check);
    const interval = window.setInterval(check, 10000);
    return () => { disposed = true; window.removeEventListener('focus', check); clearInterval(interval); };
  }, [projects]);

  return (
    <LayoutGroup>
      <div className="app-shell">
        {delivery && history.timeline && <Delivery mode={delivery} spec={history.timeline}
          onClose={()=>setDelivery(undefined)} deliver={()=>{
            setDelivery(undefined);
            void (delivery==='mp4'?handleRenderExport():handleOpenConcat());
          }}/>}
        <OfflineNotice timeline={history.timeline} />
        {storageError && <div role="alert">{storageError}<button onClick={() => setStorageError('')}>关闭</button></div>}
        {bootError && window.yunyuDesktop && <div role="alert">{bootError}
          <button onClick={() => void window.yunyuDesktop?.reconnect()}>重新连接引擎</button>
        </div>}
        <AnimatePresence mode="wait">
          {!health || !bootstrap ? (
            <motion.div
              key="splash"
              className="splash-screen app-drag"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0, scale: 0.98 }}
              transition={{ duration: switchStarted ? 0 : 0.28 }}
              data-testid="backend-splash"
            >
              <div className="splash-emblem">
                <motion.span
                  className="splash-ring"
                  animate={{ scale: [1, 1.12, 1], opacity: [0.55, 0.16, 0.55] }}
                  transition={{ duration: 2.2, repeat: Infinity, ease: 'easeInOut' }}
                />
                <FilmSlate size={34} weight="duotone" color="var(--accent-amber)" />
              </div>
              <h1 className="splash-title">云屿剪辑台</h1>
              <p className="splash-subtitle">
                正在唤醒本地 AI 影像引擎…
                {bootError ? `（等待服务 ${API_BASE}）` : ''}
              </p>
            </motion.div>
          ) : !inWorkspace ? (
            <motion.div
              key="launcher"
              style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: switchStarted ? 0 : 0.2 }}
            >
              <LauncherHub switched={!!switchStarted} menu={menu}
                health={health}
                bootstrap={bootstrap}
                projects={projects}
                archives={archives}
                onRestore={(item) => {
                  void api.restoreProject(item.id, item.revision).then(refreshAll).catch((err) => pushToast(String(err)));
                }}
                theme={theme}
                onToggleTheme={toggleTheme}
                onOpenSettings={() => {
                  setSettingsSection('system');
                  setSettingsOpen(true);
                }}
                onNewProject={handleNewProject}
                onTalkingHeadCreated={spec => {
                  ++openSequence.current;
                  setTitleDraft(null);
                  setPendingCopyDraft(null);
                  sketchCache.current = null;
                  setStageLayoutId('stage-hero-new');
                  history.reset(spec);
                  setActiveTab('cut');
                  setInWorkspace(true);
                  void refreshAll().catch(err => pushToast(String(err)));
                }}
                onOpenProject={(id, layoutKey) => void handleOpenProject(id, layoutKey)}
                onDuplicateProject={(id) => void handleDuplicateProject(id)}
                onDeleteProject={(id) => void handleDeleteProject(id)}
                onEnterLibrary={() => {
                  setActiveTab('library');
                  setInWorkspace(true);
                }}
                onEnterCopy={() => {
                  setActiveTab('copy');
                  setInWorkspace(true);
                }}
                onEnterCanvas={canvasEnabled ? () => activateTab('canvas') : undefined}
                onEnterVoice={() => {
                  setActiveTab('voice');
                  setInWorkspace(true);
                }}
                onInstallConcat={() => {
                  setSettingsSection('system');
                  setSettingsOpen(true);
                }}
              />
            </motion.div>
          ) : (
            <motion.div
              key="workspace"
              style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18 }}
            >
              <TopChrome menu={menu}
                activeTab={activeTab}
                canvasEnabled={canvasEnabled}
                onTabChange={activateTab}
                onBackHome={() => {
                  void leaveCanvas().then(() => session.readyToLeave()).then(() => {
                    ++openSequence.current;
                    setInWorkspace(false);
                    return refreshAll();
                  }).catch(reportBlocked);
                }}
                projectTitle={titleDraft ?? history.timeline?.title ?? '新建混剪故事'}
                onProjectTitleChange={setTitleDraft}
                onProjectTitleCommit={commitProjectTitle}
                saveStatus={saveStatus}
                theme={theme}
                onToggleTheme={toggleTheme}
                canUndo={history.canUndo}
                canRedo={history.canRedo}
                onUndo={handleUndo}
                onRedo={handleRedo}
                hasActiveProject={activeTab !== 'canvas' && Boolean(history.timeline)}
                onOpenConcat={() => void reviewDelivery('concat')}
                onRenderExport={() => void reviewDelivery('mp4')}
                rendering={rendering}
                onOpenSettings={() => {
                  setSettingsSection('system');
                  setSettingsOpen(true);
                }}
                reviewCount={totalReview}
              />

              {conflict && <div role="alert" tabIndex={-1} ref={conflictMessage} data-testid="project-conflict" style={{ padding: '6px 20px', background: 'var(--accent-amber-soft)', overflowWrap:'anywhere' }}>
                {conflict.message} 本地保留 {conflict.rejected.length} 项操作。
                {conflict.rejected.map(({preview},i)=>preview?.title&&preview.title!==session.current?.title&&
                  <span key={i}>待保存标题「{preview.title}」</span>)}
                <button type="button" className="btn btn-sm" disabled={!!session.pending.length}
                  onClick={()=>void session.retryConflict()?.catch(reportBlocked)}>重试原操作</button>
                <button type="button" className="btn btn-sm" data-testid="discard-conflict" disabled={!!session.pending.length}
                  onClick={async () => {
                    const current = session.current;
                    if (!current || !window.confirm('放弃本次冲突的未保存操作并刷新最新工程？')) return;
                    try {
                      const latest = await api.getProject(current.project_id);
                      if (session.current !== current || session.conflict !== conflict || session.pending.length) return;
                      history.reset(latest, true);
                      setTitleDraft(null);
                      await refreshAll();
                    } catch (err) { pushToast(String(err)); }
                  }}>放弃冲突并刷新最新工程</button>
              </div>}
              {session.failure && <div role="alert" style={{ padding: 10, color: 'var(--status-danger)' }}>
                {session.failure} · 已恢复上次保存的画面，待写编辑仍保留。
                <button className="btn btn-sm" onClick={() => session.retry()}>重试保存</button>
                <button className="btn btn-sm" onClick={async () => {
                  if (!session.current || !window.confirm('放弃本机未保存操作并重读工程？')) return;
                  try { history.reset(await api.getProject(session.current.project_id), true); }
                  catch (err) { pushToast(String(err)); }
                }}>放弃未保存操作并重读</button>
              </div>}
              {renderBanner ? (
                <div
                  style={{
                    padding: '6px 20px',
                    background: 'var(--accent-amber-soft)',
                    borderBottom: '1px solid var(--border-hairline)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 12,
                    fontSize: 12,
                  }}
                >
                  {renderId&&<button className="btn btn-sm" onClick={()=>void api.cancelJob(renderId).catch(e=>pushToast(editError(e)))}>取消导出</button>}
                  <div className="shimmer-bar-track"  style={{ width: 160, borderRadius: 99 }}>
                    <div className="shimmer-bar-fill" style={{ width: `${renderBanner.pct ?? 0}%` }} />
                  </div>
                  <span className="font-mono">
                    导出进度 {renderBanner.pct == null ? '' : Math.round(renderBanner.pct) + '%'} · {renderBanner.msg}
                  </span>
                </div>
              ) : (
                activeTab === 'cut' &&
                history.timeline &&
                isCurrentProjectRendered && (
                  <div
                    className="export-ready-bar"
                    data-testid="export-ready-bar"
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                      <CheckCircle size={14} weight="fill" color="var(--status-ok)" />
                      <span>1080×1920 高清 MP4 成片已就绪</span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 24, fontSize: 11.5 }}
                        onClick={() =>
                          void api.reveal({ project_id: history.timeline!.project_id })
                        }
                        data-testid="btn-reveal-output"
                      >
                        <FolderOpen size={13} />
                        访达定位成片
                      </button>
                      <button
                        type="button"
                        className="btn btn-soft-amber btn-sm"
                        style={{ height: 24, fontSize: 11.5 }}
                        onClick={() => setOutputPreviewProjectId(history.timeline!.project_id)}
                        data-testid="btn-preview-output"
                      >
                        <Play size={12} weight="fill" />
                        下载 / 预览成片
                      </button>
                    </div>
                  </div>
                )
              )}

              {activeTab === 'canvas' && canvasEnabled && (
                <CanvasBoundary>
                  <Suspense fallback={<p role="status">正在打开画布…</p>}>
                    <CanvasHost
                      leaveRef={canvasGuard}
                      sketchCache={sketchCache}
                      checkTarget={async () => {
                        if (await session.readyToLeave() || session.current || session.conflict) {
                          throw Error('请先回首页打开空白混剪速写板，当前工程保持不变')
                        }
                      }}
                      receive={(value) => {
                        if (!scope.active || session.current || session.conflict) throw Error('目标已变化，请重新预览')
                        sessionStorage.setItem('sketch:' + scope.id, JSON.stringify(value))
                        sketchCache.current = value
                        setPendingCopyDraft({ nonce: ++transferNonce.current, ...value })
                        setActiveTab('cut')
                      }}
                    />
                  </Suspense>
                </CanvasBoundary>
              )}
              {activeTab === 'library' && (
                <LibraryWorkspace
                  bootstrap={bootstrap}
                  onRefreshBootstrap={refreshAll}
                  onToast={pushToast}
                />
              )}

              {(activeTab === 'copy' || copyVisited) && (
                <div className="copy-tab-pane" hidden={activeTab !== 'copy'}>
                  <CopyWorkspace
                    bootstrap={bootstrap}
                    incomingDraft={incomingDraft}
                    onOpenLlmSettings={() => {
                      setSettingsSection('llm');
                      setSettingsOpen(true);
                    }}
                    onSendToCut={(title, script) => {
                      void session.readyToLeave().then(spec => {
                        if (spec?.aroll_source || spec?.aroll_sources?.length) {
                          history.reset(null);
                          setTitleDraft(null);
                          pushToast('原片工程已保存，文案已送到新混剪速写板');
                        }
                        setPendingCopyDraft({ nonce: ++transferNonce.current, title, script });
                        setActiveTab('cut');
                      }).catch(reportBlocked);
                    }}
                    onToast={pushToast}
                  />
                </div>
              )}

              {activeTab === 'voice' && (
                <VoiceWorkspace
                  bootstrap={bootstrap}
                  defaultVoiceId={defaultVoiceId}
                  onSelectDefaultVoice={handleSelectDefaultVoice}
                  onRefreshBootstrap={refreshAll}
                  onOpenVoiceSettings={() => {
                    setSettingsSection('voice');
                    setSettingsOpen(true);
                  }}
                  onToast={pushToast}
                />
              )}

              {activeTab === 'cut' && (
                <CutWorkspace
                  saving={saveStatus === 'saving'}
                  bootstrap={bootstrap}
                  pendingCopyDraft={pendingCopyDraft}
                  onDraftReceived={() => setPendingCopyDraft(null)}
                  sketchCache={sketchCache}
                  onRefineCopy={(title, script) => {
                    setIncomingDraft({ nonce: ++transferNonce.current, title, script });
                    setActiveTab('copy');
                  }}
                  timeline={history.timeline}
                  theme={theme}
                  stageLayoutId={stageLayoutId}
                  defaultVoiceId={defaultVoiceId}
                  onTimelineCreated={(spec) => {
                    if (openToken === openSequence.current && !session.pending.length && inWorkspace &&
                        session.current?.project_id === history.timeline?.project_id) history.reset(spec);
                    void refreshAll();
                  }}
                  onWrite={writeProject}
                  onRefreshBootstrap={refreshAll}
                  onGoVoiceStudio={() => setActiveTab('voice')}
                  onToast={pushToast}
                />
              )}
            </motion.div>
          )}
        </AnimatePresence>

        {health && bootstrap && (
          <SettingsModal
            open={settingsOpen}
            health={health}
            bootstrap={bootstrap}
            initialSection={settingsSection}
            onClose={() => setSettingsOpen(false)}
            onRefresh={refreshAll}
            onToast={pushToast}
          />
        )}

        <AnimatePresence>
          {outputPreviewProjectId && (
            <motion.div
              className="modal-backdrop"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setOutputPreviewProjectId(null)}
              data-testid="output-preview-modal"
            >
              <motion.div
                className="modal-panel"
                style={{ width: 'min(520px, 92vw)', maxHeight: 'calc(100vh - 76px)' }}
                initial={{ opacity: 0, scale: 0.95, y: 16 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.96 }}
                onClick={(e) => e.stopPropagation()}
              >
                <div className="modal-header">
                  <div className="font-serif" style={{ fontSize: 16, fontWeight: 600 }}>
                    成片预览 · 1080×1920 MP4
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void api.reveal({ project_id: outputPreviewProjectId })}
                    >
                      <FolderOpen size={13} /> 访达定位
                    </button>
                    <a
                      className="btn btn-primary btn-sm"
                      href={projectOutputUrl(outputPreviewProjectId, true, activeProjectSummary?.revision)}
                      download
                      aria-disabled={downloading}
                      onClick={async e=>{
                        const desktop=window.yunyuDesktop;
                        if (!desktop) return;
                        e.preventDefault();
                        if (downloading || !activeProjectSummary || !isCurrentProjectRendered) return;
                        setDownloading(true);
                        try {
                          await session.readyToLeave();
                          const result=await scope.track(desktop.downloadOutput(outputPreviewProjectId,activeProjectSummary.revision,scope.epoch));
                          if (scope.active) pushToast(result==='completed'?'成片已保存':result==='cancelled'?
                            '已取消下载':'下载未完成，请核对授权与工程版本后重试。');
                        } catch(error) {reportBlocked(error);}
                        finally {setDownloading(false);}
                      }}
                      style={{ textDecoration: 'none' }}
                    >
                      <DownloadSimple size={13} weight="bold" /> {downloading?'下载中…':'下载 MP4'}
                    </a>
                    <button
                      type="button"
                      className="btn btn-ghost btn-icon"
                      onClick={() => setOutputPreviewProjectId(null)}
                    >
                      <X size={16} />
                    </button>
                  </div>
                </div>
                <div
                  className="modal-body"
                  style={{
                    background: 'var(--stage-bezel)',
                    display: 'flex',
                    justifyContent: 'center',
                    alignItems: 'center',
                    padding: 18,
                  }}
                >
                  <video
                    src={projectOutputUrl(outputPreviewProjectId, false, activeProjectSummary?.revision)}
                    controls
                    autoPlay
                    playsInline
                    style={{ maxHeight: '62vh', maxWidth: '100%', borderRadius: 12 }}
                  />
                </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>

        <div className="toast-stack" aria-live="polite">
          <AnimatePresence>
            {toasts.map((t) => (
              <motion.div
                key={t.id}
                className="toast-item"
                initial={{ opacity: 0, y: -12, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -8, scale: 0.96 }}
              >
                <CheckCircle size={15} weight="fill" color="var(--accent-amber)" />
                <span>{t.text}</span>
              </motion.div>
            ))}
          </AnimatePresence>
        </div>
      </div>
    </LayoutGroup>
  );
}
