import {checkedTimeline} from './store/multi';
import { scope } from './store/scope';
import type {
  BgmUploadResponse,
  BootstrapResponse,
  ClipItem,
  ClipConsent,
  PlanRequest,
  PlanResult,
  TalkingHeadCreate,
  MultiCreate,
  WidgetPreview,
  CopyCheckRequest,
  CopyDiagnostics,
  CopyDraft,
  CopyGenerateRequest,
  CopyGenerateResult,
  HealthResponse,
  ImportedFilesResponse,
  JobSnapshot,
  LlmEndpoint,
  LlmEndpointForm,
  LlmEndpointProbe,
  MediaRole,
  MediaRoot,
  ProjectPatch,
  ProjectSummary,
  PublicConfig,
  RevealFolder,
  ReviewCandidate,
  StorageClearResult,
  StorageStatus,
  StorageTarget,
  TaxonomyDomain,
  TimelineSpec,
  TriageCommitPayload,
  TriageCommitResult,
  TriageDeleteMode,
  TriageEntries,
  TriageRevealResult,
  TriageSample,
  TriageSession,
  TriageTrashResult,
  VoiceEndpoint,
  VoicePreviewResult,
  VoiceProfile,
  VoiceEndpointForm,
  VoiceProvider,
} from './types';

export const API_BASE =
  window.yunyuDesktop?.backendUrl ||
  (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE ||
  window.location?.origin || 'http://127.0.0.1:8877';

export function apiUrl(path: string): string {
  const clean = path.startsWith('/') ? path : `/${path}`;
  const url = new URL(/^https?:/.test(path) ? path : clean, API_BASE);
  if (url.origin !== new URL(API_BASE).origin || !url.pathname.startsWith('/api/')) return url.href;
  return scope.scopedUrl(url);
}

export function clipMediaUrl(
  clipId: string,
  kind: 'cover' | 'grid' | 'proxy' | 'raw' = 'cover',
  windowIndex?: number,
): string {
  const suffix = windowIndex == null ? '' : `&window=${windowIndex}`;
  return apiUrl(`/api/clips/${encodeURIComponent(clipId)}/media?kind=${kind}${suffix}`);
}

export function sourceTrackUrl(clipId: string, index: number) {
  return apiUrl('/api/clips/'+encodeURIComponent(clipId)+'/audio.wav?audio_stream_index='+index);
}

export function projectDialogueAudioUrl(projectId: string, revision: number): string {
  return apiUrl(`/api/projects/${encodeURIComponent(projectId)}/dialogue.wav?revision=${revision}`);
}

export function widgetPngUrl(projectId: string, widgetId: string, rev?: string | number): string {
  const base = apiUrl(
    `/api/projects/${encodeURIComponent(projectId)}/widgets/${encodeURIComponent(widgetId)}.png`,
  );
  const url = new URL(base);
  if (rev !== undefined) url.searchParams.set('revision', String(rev));
  return url.href;
}

export function beatAudioUrl(projectId: string, beatId: string, rev?: string | number): string {
  const base = apiUrl(
    `/api/projects/${encodeURIComponent(projectId)}/beats/${encodeURIComponent(beatId)}.wav`,
  );
  const url = new URL(base);
  url.searchParams.set('dialogue', 'true');
  url.searchParams.set('v', String(rev ?? 0));
  return url.href;
}

export function projectOutputUrl(projectId: string, download = false, revision?: number): string {
  const suffix = `?download=${download}${revision == null ? '' : '&revision=' + revision}`;
  return apiUrl(`/api/projects/${encodeURIComponent(projectId)}/output.mp4${suffix}`);
}

export function projectFcpxmlUrl(projectId: string): string {
  return apiUrl(`/api/projects/${encodeURIComponent(projectId)}/export.fcpxml`);
}

export function bgmAudioUrl(name: string): string {
  return apiUrl(`/api/bgm/${encodeURIComponent(name)}`);
}

export function voiceReferenceUrl(voiceId: string): string {
  return apiUrl(`/api/voices/${encodeURIComponent(voiceId)}/reference.wav`);
}

export function triageThumbUrl(sid: string, relPath: string): string {
  return apiUrl(
    `/api/triage/sessions/${encodeURIComponent(sid)}/thumb?rel_path=${encodeURIComponent(relPath)}`,
  );
}

export function triageStreamUrl(sid: string, relPath: string): string {
  return apiUrl(
    `/api/triage/sessions/${encodeURIComponent(sid)}/stream?rel_path=${encodeURIComponent(relPath)}`,
  );
}

export const OFFLINE_MEDIA_EVENT = 'yunyu:offline-media';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code?: string,
    readonly offline_clip_ids: string[] = [],
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

async function parseError(res: Response): Promise<ApiError> {
  const fallback = `HTTP ${res.status} ${res.statusText}`;
  try {
    const data = await res.json();
    const detail = data?.detail;
    const code = data?.code ?? detail?.code;
    const ids: unknown = data?.offline_clip_ids ?? detail?.offline_clip_ids;
    const message = Array.isArray(detail)
      ? detail.map(item => `${item.loc?.join('.') || ''} ${item.msg || item.type || '参数错误'}`.trim()).join('；')
      : typeof detail === 'string' ? detail : detail?.message ?? fallback;
    return new ApiError(res.status, message, typeof code === 'string' ? code : undefined,
      Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string') : []);
  } catch {
    return new ApiError(res.status, fallback);
  }
}

type HttpMethod = 'POST' | 'PUT' | 'PATCH' | 'DELETE';

interface RequestOptions {
  method?: HttpMethod;
  payload?: unknown;
  signal?: AbortSignal;
  probe?: boolean;
  token?: string;
}

export async function request(path: string, { method, payload, signal, probe, token }: RequestOptions = {}) {
  const body = payload instanceof FormData ? payload : JSON.stringify(payload);
  const headers = new Headers();
  if (typeof body === 'string') headers.set('Content-Type', 'application/json');
  scope.signal.throwIfAborted();
  const dest = new URL(path, API_BASE);
  const url = dest.href;
  if (dest.origin === new URL(API_BASE).origin && dest.pathname.startsWith('/api/')) {
    if (dest.searchParams.has('workspace_epoch') && dest.searchParams.get('workspace_epoch') !== scope.epoch)
      throw new DOMException('媒体属于旧窗口', 'AbortError');
    if (scope.id) headers.set('X-Workspace-Id', scope.id);
    headers.set('X-Studio-Contract', '2.1');
  }
  signal = signal ? AbortSignal.any([signal, scope.signal]) : scope.signal;
  if (probe) headers.set('Range', 'bytes=0-0');
  // Electron authenticates in the main process, including media and SSE.
  if (token && !window.yunyuDesktop?.isElectron && new URL(url).origin === new URL(API_BASE).origin) {
    headers.set('X-Yunyu-Token', token);
  }
  const start = performance.now();
  const res = await fetch(url, { method, body, headers, signal, redirect: 'error' });
  signal.throwIfAborted();
  performance.measure('yunyu.network', { start, end: performance.now() });
  if (!res.ok) {
    const error = await parseError(res);
    signal.throwIfAborted();
    if (error.code === 'MEDIA_OFFLINE_TRANSIENT') {
      const clipId = new URL(url, window.location.href).pathname.match(/^\/api\/clips\/([^/]+)\/media$/)?.[1];
      const ids = error.offline_clip_ids.length ? error.offline_clip_ids : clipId ? [clipId] : [];
      window.dispatchEvent(new CustomEvent(OFFLINE_MEDIA_EVENT, { detail: ids }));
    }
    throw error;
  }
  return res;
}

// HTMLMediaElement does not expose the response body. Only probe failed local media.
export async function diagnoseMediaError(url: string): Promise<string> {
  if (!url || !url.startsWith(API_BASE + '/api/')) return '媒体无法播放';
  try {
    const res = await request(url, { probe: true });
    await res.body?.cancel();
    return '媒体解码失败，请检查文件格式';
  } catch (error) {
    return error instanceof ApiError ? error.message : '本地媒体服务暂不可用';
  }
}

async function readJson<T>(
  path: string,
  method?: HttpMethod,
  payload?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res = await request(path, { method, payload, signal });
  if (res.status === 204) return undefined as T;
  const data = await res.json();
  scope.signal.throwIfAborted();
  return data;
}

export function requestJson<T>(path: string, method?: HttpMethod, payload?: unknown, signal?: AbortSignal): Promise<T> {
  const pending = readJson<T>(path, method, payload, signal);
  return method && !signal ? scope.track(pending) : pending;
}

async function requestAudio(path: string, payload: unknown): Promise<VoicePreviewResult> {
  const res = await request(path, { method: 'POST', payload });
  const blob = await res.blob();
  scope.signal.throwIfAborted();
  const duration = Number(res.headers.get('X-Audio-Duration') || '0') || 0;
  const sampleRate = Number(res.headers.get('X-Audio-Sample-Rate') || '24000') || 24000;
  let peaks: number[] = [];
  const rawPeaks = res.headers.get('X-Waveform-Peaks');
  if (rawPeaks) {
    try {
      const parsed = JSON.parse(rawPeaks);
      if (Array.isArray(parsed)) peaks = parsed.map((v) => Number(v) || 0);
    } catch {
      peaks = [];
    }
  }
  return {
    blobUrl: URL.createObjectURL(blob),
    duration,
    sampleRate,
    peaks,
  };
}

export const api = {
  health: () => requestJson<HealthResponse>('/api/health'),
  bootstrap: () => requestJson<BootstrapResponse>('/api/bootstrap'),
  updateConfig: (patch: Record<string, unknown>) =>
    requestJson<PublicConfig>('/api/config', 'PUT', patch),
  installConcat: () =>
    requestJson<{ job_id: string }>('/api/system/install-concat', 'POST'),
  pickFolder: () =>
    requestJson<{ path: string | null }>('/api/system/pick-folder', 'POST'),
  reveal: (payload: { clip_id?: string; project_id?: string; folder?: RevealFolder }) =>
    requestJson<{ revealed: boolean }>('/api/system/reveal', 'POST', payload),
  getStorage: () => requestJson<StorageStatus>('/api/system/storage'),
  clearStorage: (targets: StorageTarget[]) =>
    requestJson<StorageClearResult>('/api/system/storage/clear', 'POST', { targets }),

  uploadBgm: (file: File) => {
    const form = new FormData();
    form.append('file', file, file.name);
    return requestJson<BgmUploadResponse>('/api/bgm', 'POST', form);
  },
  deleteBgm: (name: string) =>
    requestJson<{ bgm: string[] }>(`/api/bgm/${encodeURIComponent(name)}`, 'DELETE'),

  listRoots: () => requestJson<MediaRoot[]>('/api/roots'),
  addRoot: (payload: { path: string; label?: string; enabled?: boolean; allow_api?: boolean }) =>
    requestJson<MediaRoot>('/api/roots', 'POST', payload),
  patchRoot: (id: string, payload: { label?: string; enabled?: boolean; allow_api?: boolean }) =>
    requestJson<MediaRoot>(`/api/roots/${encodeURIComponent(id)}`, 'PATCH', payload),
  deleteRoot: (id: string) =>
    requestJson<void>(`/api/roots/${encodeURIComponent(id)}`, 'DELETE'),

  createDomain: (payload: { label: string; keywords?: string[] }) =>
    requestJson<TaxonomyDomain>('/api/domains', 'POST', payload),
  deleteDomain: (id: string) =>
    requestJson<void>(`/api/domains/${encodeURIComponent(id)}`, 'DELETE'),

  createTriageSession: (payload: { path?: string | null; root_id?: string | null }) =>
    requestJson<TriageSession>('/api/triage/sessions', 'POST', payload),
  listTriageEntries: (sid: string, relPath = '') =>
    requestJson<TriageEntries>(
      `/api/triage/sessions/${encodeURIComponent(sid)}/entries?rel_path=${encodeURIComponent(relPath)}`,
    ),
  sampleTriage: (sid: string, relPath = '', count = 4) =>
    requestJson<TriageSample[]>(
      `/api/triage/sessions/${encodeURIComponent(sid)}/sample?rel_path=${encodeURIComponent(relPath)}&count=${count}`,
    ),
  commitTriage: (sid: string, payload: TriageCommitPayload) =>
    requestJson<TriageCommitResult>(`/api/triage/sessions/${encodeURIComponent(sid)}/commit`, 'POST', payload),
  trashTriage: (sid: string, relPaths: string[], mode: TriageDeleteMode) =>
    requestJson<TriageTrashResult>(
      `/api/triage/sessions/${encodeURIComponent(sid)}/trash`,
      'POST',
      { rel_paths: relPaths, mode },
    ),
  revealTriageQuarantine: (sid: string) =>
    requestJson<TriageRevealResult>(`/api/triage/sessions/${encodeURIComponent(sid)}/reveal-quarantine`, 'POST'),

  scanLibrary: (rootId?: string | null) =>
    requestJson<{ job_id: string }>('/api/library/scan', 'POST', rootId ? { root_id: rootId } : {}),
  importFiles: (files: File[]) => {
    const form = new FormData();
    for (const file of files) {
      form.append('files', file, file.name || `import_${Date.now()}.png`);
    }
    return requestJson<ImportedFilesResponse>('/api/library/import-files', 'POST', form);
  },

  clipsById: (ids: string[]) =>
    requestJson<ClipItem[]>('/api/library/clips/batch', 'POST', ids),
  listClips: (params?: {
    include_hidden?: boolean;
    view?: 'files';
    rel_dir?: string;
    recursive?: boolean;
    q?: string;
    domain_group?: string;
    tag?: string;
    media_role?: MediaRole;
    event?: string;
    root_id?: string;
    usable?: boolean;
    limit?: number;
    offset?: number;
  }) => {
    const query = new URLSearchParams();
    if (params?.include_hidden) query.set('include_hidden','true');
    if (params?.view) query.set('view', params.view);
    if (params?.rel_dir !== undefined) query.set('rel_dir', params.rel_dir);
    if (params?.recursive !== undefined) query.set('recursive', String(params.recursive));
    if (params?.q) query.set('q', params.q);
    if (params?.domain_group) query.set('domain_group', params.domain_group);
    if (params?.tag) query.set('tag', params.tag);
    if (params?.media_role) query.set('media_role', params.media_role);
    if (params?.event) query.set('event', params.event);
    if (params?.root_id) query.set('root_id', params.root_id);
    if (params?.usable !== undefined) query.set('usable', String(params.usable));
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.offset) query.set('offset', String(params.offset));
    const qs = query.toString();
    return requestJson<ClipItem[]>(`/api/library/clips${qs ? `?${qs}` : ''}`);
  },

  updateClipTags: (
    clipId: string,
    payload: Partial<ClipConsent> & { tags?: Record<string, 'confirmed' | 'rejected'>; media_role?: MediaRole },
  ) =>
    requestJson<ClipItem>(`/api/clips/${encodeURIComponent(clipId)}/tags`, 'POST', payload),

  getReviewCounts: () => requestJson<{ counts: Record<string, number> }>('/api/review'),
  getReviewCandidates: (tag: string, limit = 40) =>
    requestJson<{ tag: string; candidates: ReviewCandidate[] }>(
      `/api/review?tag=${encodeURIComponent(tag)}&limit=${limit}`,
    ),
  submitReview: (
    decisions: Array<{ clip_id: string; tag: string; state: 'confirmed' | 'rejected' }>,
  ) =>
    requestJson<{ saved: number }>('/api/review', 'POST', { decisions }),

  listLlmEndpoints: () => requestJson<LlmEndpoint[]>('/api/llm-endpoints'),
  createLlmEndpoint: (payload: LlmEndpointForm & { name: string }) =>
    requestJson<LlmEndpoint>('/api/llm-endpoints', 'POST', payload),
  updateLlmEndpoint: (id: string, patch: Partial<LlmEndpointForm & { name: string }>) =>
    requestJson<LlmEndpoint>(`/api/llm-endpoints/${encodeURIComponent(id)}`, 'PATCH', patch),
  deleteLlmEndpoint: (id: string) =>
    requestJson<void>(`/api/llm-endpoints/${encodeURIComponent(id)}`, 'DELETE'),
  fetchLlmModels: (payload: LlmEndpointProbe) =>
    requestJson<{ models: string[]; note?: string }>('/api/llm-endpoints/models', 'POST', payload),
  testLlmEndpoint: (payload: LlmEndpointProbe) =>
    requestJson<{ ok: true; latency_ms: number; model: string; reply_preview: string }>(
      '/api/llm-endpoints/test',
      'POST',
      payload,
    ),

  generateCopy: (payload: CopyGenerateRequest, signal?: AbortSignal) =>
    requestJson<CopyGenerateResult>('/api/copy/generate', 'POST', payload, signal),
  checkCopy: (payload: CopyCheckRequest, signal?: AbortSignal) =>
    requestJson<CopyDiagnostics & { clean_script: string; replaced_lines: string[] | null }>('/api/copy/check', 'POST', payload, signal),
  extractCopyReferenceUrl: (urlOrText: string, signal?: AbortSignal) =>
    requestJson<{ text: string }>('/api/copy/extract-reference', 'POST', { url_or_text: urlOrText }, signal),
  extractCopyReferenceFile: (file: File, signal?: AbortSignal) => {
    const form = new FormData();
    form.append('file', file, file.name);
    return requestJson<{ text: string }>('/api/copy/extract-reference', 'POST', form, signal);
  },
  listCopyDrafts: () => requestJson<CopyDraft[]>('/api/copy/drafts'),
  saveCopyDraft: (payload: Partial<Omit<CopyDraft, 'updated_at'>>) =>
    requestJson<CopyDraft>('/api/copy/drafts', 'POST', payload),
  deleteCopyDraft: (id: string) =>
    requestJson<void>(`/api/copy/drafts/${encodeURIComponent(id)}`, 'DELETE'),

  listVoiceEndpoints: () => requestJson<VoiceEndpoint[]>('/api/voice-endpoints'),
  createVoiceEndpoint: (payload: VoiceEndpointForm) =>
    requestJson<VoiceEndpoint>('/api/voice-endpoints', 'POST', payload),
  deleteVoiceEndpoint: (id: string) =>
    requestJson<void>(`/api/voice-endpoints/${encodeURIComponent(id)}`, 'DELETE'),
  testVoiceEndpoint: (payload: {
    text: string;
    endpoint_id?: string;
    endpoint?: VoiceEndpointForm;
    ref_text?: string;
    external_voice_id?: string;
    referenceFile?: File | Blob | null;
  }) => {
    if (payload.referenceFile) {
      const form = new FormData();
      form.append('text', payload.text);
      if (payload.endpoint_id) form.append('endpoint_id', payload.endpoint_id);
      if (payload.endpoint) form.append('endpoint', JSON.stringify(payload.endpoint));
      if (payload.ref_text) form.append('ref_text', payload.ref_text);
      if (payload.external_voice_id) form.append('external_voice_id', payload.external_voice_id);
      const filename =
        payload.referenceFile instanceof File ? payload.referenceFile.name : 'reference.wav';
      form.append('reference', payload.referenceFile, filename);
      return requestAudio('/api/voice-endpoints/test', form);
    }
    const { referenceFile: _unused, ...jsonBody } = payload;
    return requestAudio('/api/voice-endpoints/test', jsonBody);
  },

  listVoices: () => requestJson<VoiceProfile[]>('/api/voices'),
  createVoice: (payload: {
    name: string;
    provider: VoiceProvider;
    ref_text?: string;
    model_name?: string;
    endpoint_id?: string | null;
    external_voice_id?: string | null;
    referenceFile?: File | Blob | null;
    referenceName?: string;
  }) => {
    const fields: Record<string, string> = { name: payload.name, provider: payload.provider };
    for (const key of ['ref_text', 'model_name', 'endpoint_id', 'external_voice_id'] as const) {
      const value = payload[key];
      if (value) fields[key] = value;
    }
    const reference = payload.referenceFile;
    if (!reference) return requestJson<VoiceProfile>('/api/voices', 'POST', fields);
    const form = new FormData();
    for (const [key, value] of Object.entries(fields)) form.append(key, value);
    const filename = payload.referenceName || (reference instanceof File ? reference.name : 'recording.webm');
    form.append('reference', reference, filename);
    return requestJson<VoiceProfile>('/api/voices', 'POST', form);
  },
  deleteVoice: (id: string) =>
    requestJson<void>(`/api/voices/${encodeURIComponent(id)}`, 'DELETE'),
  previewVoice: (id: string, text: string) =>
    requestAudio(`/api/voices/${encodeURIComponent(id)}/preview`, { text }),

  listProjects: (archived = false) => requestJson<ProjectSummary[]>(`/api/projects?archived=${archived}`),
  createProject: (payload: {
    title: string;
    text: string;
    voice_profile_id: string;
    bgm_file?: string | null;
  }) =>
    requestJson<{ job_id: string }>('/api/projects', 'POST', payload),
  createMulti: (payload:MultiCreate)=>requestJson<{job_id:string}>('/api/projects/talking-head','POST',payload),
  changeSource:(id:string, base_revision:number, source_id:string,clip_id:string,audio_stream_index:number)=>
    requestJson<TimelineSpec>('/api/projects/'+encodeURIComponent(id)+'/change-source','POST',{base_revision,source_id,clip_id,audio_stream_index}).then(checkedTimeline),
  createTalkingHeadProject: (payload: TalkingHeadCreate) =>
    requestJson<TimelineSpec>('/api/projects/talking-head', 'POST', payload),
  planTalkingHead: (id: string, payload: PlanRequest, signal?: AbortSignal) =>
    requestJson<PlanResult>(`/api/projects/${encodeURIComponent(id)}/plan-talking-head`, 'POST', payload,
      signal ? AbortSignal.any([signal, AbortSignal.timeout(30_000)]) : AbortSignal.timeout(30_000)),
  widgetMetadata: (id: string, widgetId: string, signal?: AbortSignal) =>
    requestJson<WidgetPreview>(`/api/projects/${encodeURIComponent(id)}/widgets/${encodeURIComponent(widgetId)}/metadata`,
      undefined, undefined, signal),
  getProject: (id: string) => requestJson<TimelineSpec>('/api/projects/'+encodeURIComponent(id)).then(spec=>spec.timeline_version===2||spec.aroll_sources?.length ? checkedTimeline(spec):spec),
  patchProject: (id: string, patch: ProjectPatch, revision: number) =>
    requestJson<TimelineSpec>(`/api/projects/${encodeURIComponent(id)}?revision=${revision}`, 'PATCH', { base_revision: revision, ...patch }).then(checkedTimeline),
  inventory: (id: string) =>
    requestJson<{ revision: number; folder: string; artifacts: string[] }>(`/api/projects/${id}/inventory`),
  deleteProject: (id: string, revision: number) =>
    requestJson<void>(`/api/projects/${id}?revision=${revision}`, 'DELETE'),
  restoreProject: (id: string, revision: number) =>
    requestJson<void>(`/api/projects/${id}/restore?revision=${revision}`, 'POST'),
  deleteBeat: (id: string, beat: string, revision: number) =>
    requestJson<TimelineSpec>(`/api/projects/${id}/beats/${beat}?revision=${revision}`, 'DELETE'),
  createBeat: (id: string, payload: { text: string; after_beat_id?: string | null }, revision: number) =>
    requestJson<TimelineSpec>(`/api/projects/${id}/beats?revision=${revision}`, 'POST', payload),
  duplicateProject: (projectId: string) =>
    requestJson<TimelineSpec>(`/api/projects/${encodeURIComponent(projectId)}/duplicate`, 'POST'),
  respeakBeat: (projectId: string, beatId: string, text: string, revision: number) =>
    requestJson<TimelineSpec>(
      `/api/projects/${encodeURIComponent(projectId)}/beats/${encodeURIComponent(beatId)}/respeak?revision=${revision}`,
      'POST',
      { text },
    ),
  renderProject: (id: string, revision: number) =>
    requestJson<{ job_id: string }>(`/api/projects/${encodeURIComponent(id)}/render?revision=${revision}`, 'POST'),
  openInConcat: (id: string, revision: number) =>
    requestJson<Record<string, unknown>>(`/api/projects/${encodeURIComponent(id)}/open-concat?revision=${revision}`, 'POST'),

  getJob: <T = Record<string, unknown>>(id: string) =>
    requestJson<JobSnapshot<T>>(`/api/jobs/${encodeURIComponent(id)}`),
  pauseJob: (id: string) =>
    requestJson<JobSnapshot>(`/api/jobs/${encodeURIComponent(id)}/pause`, 'POST'),
  resumeJob: (id: string) =>
    requestJson<JobSnapshot>(`/api/jobs/${encodeURIComponent(id)}/resume`, 'POST'),
  cancelJob: (id: string) =>
    requestJson<JobSnapshot>(`/api/jobs/${encodeURIComponent(id)}/cancel`, 'POST'),
};

export function extractJobProgressPercent(job: JobSnapshot | null): number | null {
  if (job?.status === 'succeeded') return 100;
  function percent(p: unknown): number | null {
    const bound = (value: number) => Math.max(0, Math.min(100, value));
    if (typeof p === 'number') return bound(p <= 1 ? p * 100 : p);
    if (!p || typeof p !== 'object') return null;
    const row = p as Record<string, unknown>;
    if (typeof row.percent === 'number') return bound(row.percent);
    const current = row.completed ?? row.current;
    if (typeof current === 'number' && typeof row.total === 'number' && row.total > 0) {
      return bound(current * 100 / row.total);
    }
    return percent(row.progress);
  }
  return percent(job?.progress);
}

export function extractJobMessage(job: JobSnapshot | null): string {
  if (!job) return '';
  if (job.error) return job.error;
  if (job.status === 'cancelled') return '任务已取消';
  if (job.status === 'paused') return '已暂停';
  const p = job.progress;
  if (p && typeof p === 'object') {
    if (typeof p.scanned === 'number') return `已扫描 ${p.scanned} 个文件，${p.clips || 0} 个镜头 · ${p.path || ''}`;
    const msg = p.message || p.detail || p.stage || p.phase;
    if (typeof msg === 'string' && msg.trim()) return msg;
  }
  const map: Record<JobSnapshot['status'], string> = {
    queued: '任务排队中…',
    running: '正在处理…',
    paused: '已暂停',
    succeeded: '已完成',
    failed: '任务失败',
    cancelled: '已取消',
  };
  return map[job.status];
}

export class JobCancelled extends Error {
  constructor() { super('任务已取消'); }
}

export function subscribeJob<T = Record<string, unknown>>(
  jobId: string,
  onUpdate: (snapshot: JobSnapshot<T>) => void,
): Promise<JobSnapshot<T>> {
  return new Promise((resolve, reject) => {
    let settled = false;
    let lastEventId = 0;
    let source: EventSource | null = null;
    let pollTimer: number | null = null;

    const abort = () => {
      settled = true;
      cleanup();
      reject(new JobCancelled());
    };
    scope.signal.addEventListener('abort', abort, { once: true });
    const cleanup = () => {
      scope.signal.removeEventListener('abort', abort);
      if (source) {
        source.close();
        source = null;
      }
      if (pollTimer !== null) {
        window.clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const handleSnapshot = (snap: JobSnapshot<T>) => {
      if (settled || snap.id !== jobId || (snap.event_id !== undefined && snap.event_id <= lastEventId)) return;
      if (typeof snap.event_id === 'number') {
        lastEventId = snap.event_id;
      }
      onUpdate(snap);
      if (['succeeded', 'failed', 'cancelled'].includes(snap.status) && !settled) {
        settled = true;
        cleanup();
        if (snap.status === 'succeeded') {
          resolve(snap);
        } else {
          reject(snap.status === 'cancelled' ? new JobCancelled() : new Error(snap.error || '任务失败'));
        }
      }
    };

    const pollOnce = async () => {
      try {
        const snap = await api.getJob<T>(jobId);
        handleSnapshot(snap);
      } catch (err) {
        if (!settled) {
          settled = true;
          cleanup();
          reject(err);
        }
      }
    };

    const openSse = () => {
      if (settled) return;
      const url = apiUrl(
        `/api/jobs/${encodeURIComponent(jobId)}/events${lastEventId > 0 ? `?since=${lastEventId}` : ''}`,
      );
      source = new EventSource(url);

      const onMsg = (ev: MessageEvent) => {
        try {
          const parsed = JSON.parse(ev.data) as JobSnapshot<T>;
          handleSnapshot(parsed);
        } catch {
          // ignore malformed heartbeat
        }
      };

      source.addEventListener('status', onMsg);
      source.addEventListener('progress', onMsg);
      source.addEventListener('gap', () => {
        void pollOnce();
      });
      source.onerror = () => {
        if (source) {
          source.close();
          source = null;
        }
        if (!settled && pollTimer === null) {
          void pollOnce();
          pollTimer = window.setInterval(() => {
            void pollOnce();
          }, 900);
        }
      };
    };

    if (!scope.active) return abort();
    openSse();
    void pollOnce();
  });
}

export function getDroppedFilePath(file: File): string {
  if (window.yunyuDesktop?.getPathForFile) {
    try {
      const p = window.yunyuDesktop.getPathForFile(file);
      if (p) return p;
    } catch {
      // fall through
    }
  }
  return '';
}
