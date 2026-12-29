import { useCallback, useEffect, useState } from 'react';
import { LlmSettings } from './LlmSettings';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowsClockwise,
  Broom,
  CheckCircle,
  Cloud,
  Cpu,
  FolderOpen,
  HardDrives,
  LockSimple,
  Play,
  Plus,
  Scissors,
  Trash,
  WarningCircle,
  X,
} from '@phosphor-icons/react';
import {
  ApiError,
  api,
  extractJobMessage,
  extractJobProgressPercent,
  subscribeJob,
} from '../api';
import type {
  BootstrapResponse,
  HealthResponse,
  StorageStatus,
  VoiceEndpoint,
  VoiceProtocol,
} from '../types';

// The health endpoint can return the full first line of each tool's version banner.
function toolVersion(banner?: string | null) {
  return banner?.replace(/^ff(?:mpeg|probe) version\s+/i, '').split(/\s+Copyright/i)[0] || '未检测到';
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatFreedMb(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  if (mb >= 10) return `${mb.toFixed(1)} MB`;
  if (mb >= 0.01) return `${mb.toFixed(2)} MB`;
  return `${(bytes / 1024).toFixed(1)} KB（0.00 MB）`;
}

interface SettingsModalProps {
  open: boolean;
  health: HealthResponse;
  bootstrap: BootstrapResponse;
  initialSection?: 'system' | 'llm' | 'vlm' | 'voice';
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onToast: (msg: string) => void;
}

export function SettingsModal({
  open,
  health,
  bootstrap,
  initialSection = 'system',
  onClose,
  onRefresh,
  onToast,
}: SettingsModalProps) {
  const [section, setSection] = useState<'system' | 'llm' | 'vlm' | 'voice'>(initialSection);
  const [saving, setSaving] = useState(false);

  // VLM state
  const [vlmProvider, setVlmProvider] = useState<'local' | 'openai_compatible'>(
    bootstrap.config.vlm.provider,
  );
  const [vlmBaseUrl, setVlmBaseUrl] = useState(bootstrap.config.vlm.base_url);
  const [vlmModel, setVlmModel] = useState(bootstrap.config.vlm.model);
  const [vlmApiKey, setVlmApiKey] = useState('');

  // Built-in cloud voice keys
  const [bailianKey, setBailianKey] = useState('');
  const [minimaxKey, setMinimaxKey] = useState('');
  const [fishKey, setFishKey] = useState('');
  const [doubaoKey, setDoubaoKey] = useState('');

  // Concat install progress
  const [concatJobPct, setConcatJobPct] = useState<number | null>(null);
  const [concatJobMsg, setConcatJobMsg] = useState('');

  // Storage & cache management state
  const [storage, setStorage] = useState<StorageStatus | null>(null);
  const [electronCacheBytes, setElectronCacheBytes] = useState<number>(0);
  const [storageLoading, setStorageLoading] = useState(false);
  const [clearingSafe, setClearingSafe] = useState(false);
  const [confirmClearModels, setConfirmClearModels] = useState(false);
  const [clearingModels, setClearingModels] = useState(false);

  const loadStorageStats = useCallback(async () => {
    setStorageLoading(true);
    try {
      const [backendStorage, chromiumBytes] = await Promise.all([
        api.getStorage(),
        window.yunyuDesktop?.getElectronCacheSize
          ? window.yunyuDesktop.getElectronCacheSize().catch(() => 0)
          : Promise.resolve(0),
      ]);
      setStorage(backendStorage);
      setElectronCacheBytes(Number(chromiumBytes) || 0);
    } catch (err) {
      onToast(`读取存储信息失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setStorageLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    if (open) {
      setSection(initialSection);
      setConfirmClearModels(false);
    }
  }, [open, initialSection]);

  useEffect(() => {
    if (open && section === 'system') {
      void loadStorageStats();
    }
  }, [open, section, loadStorageStats]);

  const handleClearSafeCache = async () => {
    if (clearingSafe) return;
    setClearingSafe(true);
    try {
      const [backendRes, electronRes] = await Promise.all([
        api.clearStorage(['proxies', 'media_cache', 'temp_and_orphans']),
        window.yunyuDesktop?.clearElectronCache
          ? window.yunyuDesktop.clearElectronCache().catch(() => ({
              beforeBytes: 0,
              afterBytes: 0,
              freedBytes: 0,
            }))
          : Promise.resolve({ beforeBytes: 0, afterBytes: 0, freedBytes: 0 }),
      ]);
      setStorage(backendRes.storage);
      setElectronCacheBytes(electronRes.afterBytes || 0);
      const totalFreed = (backendRes.freed_bytes || 0) + (electronRes.freedBytes || 0);
      onToast(`安全缓存已清理完成，释放 ${formatFreedMb(totalFreed)} 空间`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        onToast('当前有后台扫描或渲染任务运行中，请等待任务结束后再清理缓存');
      } else {
        onToast(`清理缓存失败：${err instanceof Error ? err.message : String(err)}`);
      }
    } finally {
      setClearingSafe(false);
    }
  };

  const handleClearModelsCache = async () => {
    if (clearingModels) return;
    setClearingModels(true);
    try {
      const res = await api.clearStorage(['models']);
      setStorage(res.storage);
      setConfirmClearModels(false);
      onToast(`已释放本地 AI 模型权重缓存，腾出 ${formatFreedMb(res.freed_bytes || 0)} 空间`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        onToast('当前有后台任务正在使用模型，请等待任务结束后再释放');
      } else {
        onToast(`释放模型缓存失败：${err instanceof Error ? err.message : String(err)}`);
      }
    } finally {
      setClearingModels(false);
    }
  };

  const handleRevealFolder = async (folder: 'data' | 'models') => {
    try {
      await api.reveal({ folder });
    } catch (err) {
      onToast(`打开目录失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  // Custom voice endpoint draft
  const [epName, setEpName] = useState('');
  const [epProtocol, setEpProtocol] = useState<VoiceProtocol>('custom_openai');
  const [epBaseUrl, setEpBaseUrl] = useState('');
  const [epModel, setEpModel] = useState('');
  const [epApiKey, setEpApiKey] = useState('');
  const [epTestText, setEpTestText] = useState('凌晨四点半出发，记录每一场温柔的婚礼。');
  const [epTesting, setEpTesting] = useState(false);
  const [epPreviewUrl, setEpPreviewUrl] = useState<string | null>(null);

  const handleSaveConfig = async () => {
    setSaving(true);
    try {
      await api.updateConfig({
        vlm: {
          provider: vlmProvider,
          base_url: vlmBaseUrl,
          model: vlmModel,
          api_key: vlmApiKey,
        },
        providers: {
          aliyun_bailian: {
            base_url: bootstrap.config.providers.aliyun_bailian.base_url,
            api_key: bailianKey,
          },
          minimax: { base_url: bootstrap.config.providers.minimax.base_url, api_key: minimaxKey },
          fish_audio: {
            base_url: bootstrap.config.providers.fish_audio.base_url,
            api_key: fishKey,
          },
          doubao: { base_url: bootstrap.config.providers.doubao.base_url, api_key: doubaoKey },
        },
      });
      setVlmApiKey('');
      setBailianKey('');
      setMinimaxKey('');
      setFishKey('');
      setDoubaoKey('');
      await onRefresh();
      onToast('系统与模型配置已安全保存至本机');
    } catch (err) {
      onToast(`保存失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleInstallConcat = async () => {
    setConcatJobPct(5);
    setConcatJobMsg('正在准备部署 Concat.app…');
    try {
      const { job_id } = await api.installConcat();
      await subscribeJob(job_id, (snap) => {
        setConcatJobPct(extractJobProgressPercent(snap));
        setConcatJobMsg(extractJobMessage(snap));
      });
      await onRefresh();
      onToast('Concat.app 精剪引擎已就绪');
    } catch (err) {
      setConcatJobMsg(`安装失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleCreateEndpoint = async () => {
    if (!epName.trim() || !epBaseUrl.trim()) {
      onToast('请填写自定义端点名称与 API 地址');
      return;
    }
    try {
      await api.createVoiceEndpoint({
        name: epName.trim(),
        protocol: epProtocol,
        base_url: epBaseUrl.trim(),
        api_key: epApiKey.trim(),
        model_name: epModel.trim(),
      });
      setEpName('');
      setEpBaseUrl('');
      setEpModel('');
      setEpApiKey('');
      await onRefresh();
      onToast('已添加自定义声音克隆端点');
    } catch (err) {
      onToast(`添加失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const handleTestEndpoint = async (existing?: VoiceEndpoint) => {
    setEpTesting(true);
    try {
      const res = await api.testVoiceEndpoint(
        existing
          ? { endpoint_id: existing.id, text: epTestText }
          : {
              text: epTestText,
              endpoint: {
                name: epName.trim() || '测试草稿',
                protocol: epProtocol,
                base_url: epBaseUrl.trim(),
                api_key: epApiKey.trim(),
                model_name: epModel.trim(),
              },
            },
      );
      if (epPreviewUrl) URL.revokeObjectURL(epPreviewUrl);
      setEpPreviewUrl(res.blobUrl);
      onToast(`端点测试成功（${res.duration.toFixed(1)}s WAV）`);
    } catch (err) {
      onToast(`端点测试失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setEpTesting(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="modal-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onClick={onClose}
          data-testid="settings-modal"
        >
          <motion.div
            className="modal-panel"
            style={{ width: 'min(880px, 94vw)', height: 'min(86vh, 748px)' }}
            initial={{ opacity: 0, y: 20, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 18, scale: 0.96 }}
            transition={{ type: 'spring', stiffness: 360, damping: 30 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-header">
              <div>
                <div className="font-serif" style={{ fontSize: 18, fontWeight: 600 }}>
                  工作台设置与引擎中心
                </div>
                <div style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                  密钥保存在本机，调用服务时用于对应端点的身份验证。
                </div>
              </div>
              <button type="button" className="btn btn-ghost btn-icon" aria-label="关闭设置" onClick={onClose}>
                <X size={16} />
              </button>
            </div>

            <div
              style={{
                display: 'flex',
                gap: 6,
                padding: '10px 22px',
                flexWrap: 'wrap',
                borderBottom: '1px solid var(--border-hairline)',
                background: 'var(--bg-subtle)',
              }}
            >
              {[
                { id: 'system', label: '硬件与系统' },
                { id: 'llm', label: '文案大模型 (LLM)' },
                { id: 'vlm', label: '视觉理解模型 (VLM)' },
                { id: 'voice', label: '官方与自定义声音 API' },
              ].map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  className={`btn btn-sm ${section === tab.id ? 'btn-primary' : 'btn-ghost'}`}
                  onClick={() => setSection(tab.id as 'system' | 'llm' | 'vlm' | 'voice')}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '16px 20px' }}>
              {section === 'llm' && <LlmSettings bootstrap={bootstrap} onRefresh={onRefresh} onToast={onToast} />}
              {section === 'system' && (
                <>
                  <div className="editorial-card" style={{ display: 'flex', flexWrap: 'wrap', gap: 8, justifyContent: 'space-between', alignItems: 'center', padding: '14px 16px' }}>
                    <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                      <Cpu size={24} weight="duotone" color="var(--accent-amber)" />
                      <div>
                        <div style={{ fontWeight: 600 }}>Apple Silicon VideoToolbox 硬件编码</div>
                        <div className="font-mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                          架构：{health.arch} · 后端版本 v{health.version}
                        </div>
                        <div className="font-mono" style={{ fontSize: 12, color: 'var(--ink-secondary)', overflowWrap: 'anywhere' }}>
                          FFmpeg {toolVersion(health.ffmpeg_version)} · FFprobe {toolVersion(health.ffprobe_version)}
                        </div>
                      </div>
                    </div>
                    <span className={`badge ${health.videotoolbox ? 'badge-ok' : 'badge-warn'}`}>
                      {health.videotoolbox ? <CheckCircle size={13} weight="fill" /> : <WarningCircle size={13} />}
                      {health.videotoolbox ? '已启用 H.264 硬件加速' : '当前使用软件编码'}
                    </span>
                    {health.nonfree_warning === true && (
                      <span className="badge badge-warn">
                        <WarningCircle size={13} />
                        当前本机 FFmpeg 含 nonfree 组件，仅限内部自用，对外分发前需切换纯 LGPL 构建
                      </span>
                    )}
                  </div>

                  <div className="editorial-card" style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '14px 16px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                        <Scissors size={24} weight="duotone" color="var(--accent-amber)" />
                        <div>
                          <div style={{ fontWeight: 600 }}>Concat.app 深度精剪桥接</div>
                          <div style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                            {health.concat?.installed
                              ? `已就绪：${health.concat.app_path || '/Applications/Concat.app'}`
                              : '未检测到 Concat.app，支持一键自动部署'}
                          </div>
                        </div>
                      </div>
                      <button
                        type="button"
                        className="btn btn-soft-amber btn-sm"
                        onClick={() => void handleInstallConcat()}
                      >
                        {health.concat?.installed ? '检查 / 修复部署' : '一键部署 Concat.app'}
                      </button>
                    </div>
                    {concatJobPct !== null && (
                      <div>
                        <div className="shimmer-bar-track" style={{ borderRadius: 99 }}>
                          <div className="shimmer-bar-fill" style={{ width: `${concatJobPct}%` }} />
                        </div>
                        <div className="font-mono" style={{ fontSize: 11.5, marginTop: 6, color: 'var(--ink-secondary)' }}>
                          {Math.round(concatJobPct)}% · {concatJobMsg}
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Storage & Cache Management Card */}
                  <div
                    className="editorial-card"
                    style={{ display: 'flex', flexDirection: 'column', gap: 11, padding: '14px 16px' }}
                    data-testid="storage-cache-card"
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12 }}>
                      <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                        <HardDrives size={24} weight="duotone" color="var(--accent-amber)" />
                        <div>
                          <div style={{ fontWeight: 600 }}>存储与缓存管理</div>
                          <div className="font-mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                            {storage
                              ? `本机磁盘剩余 ${formatBytes(storage.disk_free_bytes)} / 总容量 ${formatBytes(storage.disk_total_bytes)}`
                              : storageLoading
                                ? '正在统计本机磁盘与缓存占用…'
                                : '点击右侧刷新读取最新磁盘占用'}
                          </div>
                        </div>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          disabled={storageLoading}
                          onClick={() => void loadStorageStats()}
                          title="刷新缓存统计"
                        >
                          <ArrowsClockwise size={13} />
                          刷新
                        </button>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={clearingSafe || storageLoading}
                          onClick={() => void handleClearSafeCache()}
                          data-testid="btn-clear-safe-cache"
                        >
                          <Broom size={14} weight="bold" />
                          {clearingSafe ? '清理中…' : '一键清理安全缓存'}
                        </button>
                      </div>
                    </div>

                    {storage && storage.disk_total_bytes > 0 && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <div
                          style={{
                            height: 6,
                            borderRadius: 999,
                            background: 'var(--bg-subtle)',
                            overflow: 'hidden',
                          }}
                        >
                          <div
                            style={{
                              height: '100%',
                              width: `${Math.min(
                                100,
                                Math.max(
                                  2,
                                  ((storage.disk_total_bytes - storage.disk_free_bytes) /
                                    storage.disk_total_bytes) *
                                    100,
                                ),
                              )}%`,
                              background: 'var(--accent-amber)',
                              borderRadius: 999,
                            }}
                          />
                        </div>
                        <div
                          className="font-mono"
                          style={{
                            fontSize: 11,
                            color: 'var(--ink-muted)',
                            display: 'flex',
                            justifyContent: 'space-between',
                          }}
                        >
                          <span>
                            可安全清理合计：
                            {formatBytes(
                              storage.categories.proxies.bytes +
                                storage.categories.media_cache.bytes +
                                storage.categories.temp_and_orphans.bytes +
                                electronCacheBytes,
                            )}
                          </span>
                          <span>工程草稿与 AI 模型权重默认受保护</span>
                        </div>
                      </div>
                    )}

                    {storage && (
                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
                          gap: 8,
                        }}
                      >
                        {[
                          {
                            key: 'proxies',
                            title: '540p 预览代理',
                            bytes: storage.categories.proxies.bytes,
                            sub: `${storage.categories.proxies.file_count} 个文件 · 可安全清理`,
                            protected: false,
                          },
                          {
                            key: 'media_cache',
                            title: '封面与宫格缩略图',
                            bytes: storage.categories.media_cache.bytes,
                            sub: `${storage.categories.media_cache.file_count} 个文件 · 可安全清理`,
                            protected: false,
                          },
                          {
                            key: 'temp_and_orphans',
                            title: '临时语音与图卡/孤儿缓存',
                            bytes: storage.categories.temp_and_orphans.bytes,
                            sub: `${storage.categories.temp_and_orphans.file_count} 个文件 · 可安全清理`,
                            protected: false,
                          },
                          {
                            key: 'electron_cache',
                            title: '界面渲染缓存 (Electron)',
                            bytes: electronCacheBytes,
                            sub: 'Chromium 渲染与着色器缓存 · 可安全清理',
                            protected: false,
                          },
                          {
                            key: 'projects',
                            title: '工程成片占用',
                            bytes: storage.categories.projects.bytes,
                            sub: `${storage.categories.projects.file_count} 个文件 · 只读保护`,
                            protected: true,
                          },
                          {
                            key: 'models',
                            title: '本地 AI 模型权重',
                            bytes: storage.categories.models.bytes,
                            sub: `${storage.categories.models.file_count} 个文件 · 默认保护`,
                            protected: true,
                          },
                        ].map((item) => (
                          <div
                            key={item.key}
                            data-testid={`storage-row-${item.key}`}
                            style={{
                              padding: '9px 11px',
                              borderRadius: 10,
                              background: 'var(--bg-subtle)',
                              border: '1px solid var(--border-hairline)',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 8,
                            }}
                          >
                            <div style={{ minWidth: 0 }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 12.5, fontWeight: 600 }}>
                                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                  {item.title}
                                </span>
                                {item.protected && (
                                  <span
                                    className="badge"
                                    style={{ padding: '0 5px', fontSize: 10, height: 17 }}
                                  >
                                    <LockSimple size={10} /> 只读保护
                                  </span>
                                )}
                              </div>
                              <div style={{ fontSize: 11, color: 'var(--ink-muted)', marginTop: 2 }}>
                                {item.sub}
                              </div>
                            </div>
                            <span
                              className="font-mono"
                              style={{ fontSize: 12.5, fontWeight: 600, flexShrink: 0, color: 'var(--ink-primary)' }}
                            >
                              {formatBytes(item.bytes)}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}

                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                        gap: 8,
                        paddingTop: 10,
                        borderTop: '1px solid var(--border-hairline)',
                      }}
                    >
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleRevealFolder('data')}
                          data-testid="btn-reveal-data-dir"
                        >
                          <FolderOpen size={13} />
                          打开数据目录
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleRevealFolder('models')}
                          data-testid="btn-reveal-models-dir"
                        >
                          <FolderOpen size={13} />
                          打开模型目录
                        </button>
                      </div>

                      {!confirmClearModels ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          style={{ color: 'var(--status-danger)' }}
                          onClick={() => setConfirmClearModels(true)}
                          data-testid="btn-clear-models-trigger"
                        >
                          <Trash size={13} />
                          释放本地 AI 模型缓存
                        </button>
                      ) : (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <span style={{ fontSize: 11.5, color: 'var(--status-danger)' }}>
                            下次使用本地模型需重新下载，确认释放？
                          </span>
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            disabled={clearingModels}
                            onClick={() => void handleClearModelsCache()}
                            data-testid="btn-clear-models-confirm"
                          >
                            {clearingModels ? '释放中…' : '确认释放'}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => setConfirmClearModels(false)}
                          >
                            取消
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </>
              )}

              {section === 'vlm' && (
                <div className="editorial-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
                    <Cloud size={18} color="var(--accent-amber)" />
                    <span>素材视觉打标引擎</span>
                  </div>

                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                    <button
                      type="button"
                      className={`btn ${vlmProvider === 'local' ? 'btn-primary' : ''}`}
                      onClick={() => setVlmProvider('local')}
                    >
                      本地免费 Qwen2.5-VL (MLX)
                    </button>
                    <button
                      type="button"
                      className={`btn ${vlmProvider === 'openai_compatible' ? 'btn-primary' : ''}`}
                      onClick={() => setVlmProvider('openai_compatible')}
                    >
                      云端 OpenAI 兼容视觉 API
                    </button>
                  </div>

                  {vlmProvider === 'openai_compatible' && (
                    <div style={{ display: 'grid', gap: 10 }}>
                      <label style={{ fontSize: 12 }}>
                        API 基准地址 (Base URL)
                        <input
                          className="input"
                          style={{ marginTop: 4 }}
                          placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1"
                          value={vlmBaseUrl}
                          onChange={(e) => setVlmBaseUrl(e.target.value)}
                        />
                      </label>
                      <label style={{ fontSize: 12 }}>
                        视觉模型名称
                        <input
                          className="input"
                          style={{ marginTop: 4 }}
                          placeholder="qwen-vl-max"
                          value={vlmModel}
                          onChange={(e) => setVlmModel(e.target.value)}
                        />
                      </label>
                      <label style={{ fontSize: 12 }}>
                        API Key（留空保持已有密钥：{bootstrap.config.vlm.has_api_key ? '已配置' : '未配置'}）
                        <input
                          type="password"
                          className="input"
                          style={{ marginTop: 4 }}
                          placeholder="sk-..."
                          value={vlmApiKey}
                          onChange={(e) => setVlmApiKey(e.target.value)}
                        />
                      </label>
                    </div>
                  )}

                  <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={saving}
                      onClick={() => void handleSaveConfig()}
                    >
                      {saving ? '保存中…' : '保存视觉模型配置'}
                    </button>
                  </div>
                </div>
              )}

              {section === 'voice' && (
                <>
                  <div className="editorial-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <div style={{ fontWeight: 600 }}>官方云端克隆 API 密钥（留空保留现有密钥）</div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                      {([
                        ['aliyun_bailian', '阿里云百炼 (Qwen-TTS / CosyVoice)', 'DashScope API Key', bailianKey, setBailianKey],
                        ['minimax', 'MiniMax', 'MiniMax API Key', minimaxKey, setMinimaxKey],
                        ['fish_audio', 'Fish Audio', 'Fish Audio Key', fishKey, setFishKey],
                        ['doubao', '豆包语音 2.0', 'Doubao Token', doubaoKey, setDoubaoKey],
                      ] as const).map(([provider, label, placeholder, value, setValue]) => (
                        <label key={provider} style={{ fontSize: 12 }}>
                          {label}{' '}
                          <span className="badge">{bootstrap.config.providers[provider].has_api_key ? '已配置' : '未配置'}</span>
                          <input
                            type="password"
                            className="input"
                            style={{ marginTop: 4 }}
                            placeholder={placeholder}
                            value={value}
                            onChange={(e) => setValue(e.target.value)}
                          />
                        </label>
                      ))}
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={saving}
                        onClick={() => void handleSaveConfig()}
                      >
                        保存云端密钥
                      </button>
                    </div>
                  </div>

                  <div className="editorial-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <div style={{ fontWeight: 600 }}>自定义第三方克隆 API 端点与测试器</div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                      <input
                        className="input"
                        placeholder="端点名称（如：自建 GPT-SoVITS）"
                        value={epName}
                        onChange={(e) => setEpName(e.target.value)}
                      />
                      <select
                        className="select"
                        value={epProtocol}
                        onChange={(e) => setEpProtocol(e.target.value as VoiceProtocol)}
                      >
                        <option value="custom_openai">OpenAI 兼容 (/audio/speech)</option>
                        <option value="custom_sovits">GPT-SoVITS / Fish 本地协议</option>
                        <option value="custom_http">通用 HTTP 模板协议</option>
                      </select>
                      <input
                        className="input"
                        placeholder="API 地址（如 http://127.0.0.1:9880）"
                        value={epBaseUrl}
                        onChange={(e) => setEpBaseUrl(e.target.value)}
                      />
                      <input
                        className="input"
                        placeholder="模型名称（选填）"
                        value={epModel}
                        onChange={(e) => setEpModel(e.target.value)}
                      />
                      <input
                        type="password"
                        className="input"
                        placeholder="API Key（选填）"
                        value={epApiKey}
                        onChange={(e) => setEpApiKey(e.target.value)}
                      />
                      <input
                        className="input"
                        placeholder="测试试听台词"
                        value={epTestText}
                        onChange={(e) => setEpTestText(e.target.value)}
                      />
                    </div>
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                      <button
                        type="button"
                        className="btn btn-soft-amber btn-sm"
                        disabled={epTesting || !epBaseUrl.trim()}
                        onClick={() => void handleTestEndpoint()}
                      >
                        <Play size={13} weight="fill" />
                        {epTesting ? '测试合成中…' : '测试连接并试听'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => void handleCreateEndpoint()}
                      >
                        <Plus size={13} weight="bold" />
                        保存为自定义端点
                      </button>
                      {epPreviewUrl && <audio src={epPreviewUrl} controls style={{ height: 28 }} />}
                    </div>

                    {bootstrap.voice_endpoints.length > 0 && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
                        {bootstrap.voice_endpoints.map((ep) => (
                          <div
                            key={ep.id}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              padding: '8px 10px',
                              borderRadius: 10,
                              background: 'var(--bg-subtle)',
                              fontSize: 12.5,
                            }}
                          >
                            <div>
                              <strong>{ep.name}</strong>{' '}
                              <span className="badge font-mono">{ep.protocol}</span>
                              <div className="font-mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                                {ep.base_url}
                              </div>
                            </div>
                            <div style={{ display: 'flex', gap: 6 }}>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => void handleTestEndpoint(ep)}
                              >
                                <Play size={12} /> 试听
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm btn-ghost"
                                onClick={async () => {
                                  await api.deleteVoiceEndpoint(ep.id);
                                  await onRefresh();
                                  onToast('已删除自定义端点');
                                }}
                              >
                                <Trash size={13} />
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
