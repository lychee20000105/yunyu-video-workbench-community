import { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { CustomerContext } from '../components/WorkspaceMenu';
import { motion } from 'motion/react';
import { ArrowRight, Copy, FloppyDisk, GearSix, LinkSimple, NotePencil, Sparkle, Stop, Trash, UploadSimple } from '@phosphor-icons/react';
import { scope } from '../store/scope';
import { api } from '../api';
import type { BootstrapResponse, CopyBeat, CopyHook, CopyDraft, CopyGenerateResult, CopyMode, CopyPlatform, CopyStyle, CopyTargetSec } from '../types';
import { CopyResultEditor } from './CopyResultEditor';
import type { SketchDraft } from './CutWorkspace';

interface Props {
  bootstrap: BootstrapResponse;
  incomingDraft: SketchDraft | null;
  onOpenLlmSettings: () => void;
  onSendToCut: (title: string, script: string) => void;
  onToast: (message: string) => void;
}

const MODES = [['polish', '粗稿润色'], ['expand', '一句话扩写'], ['clone', '对标爆款仿写']] as const;
const PLATFORMS = [['douyin', '抖音'], ['channels', '视频号'], ['xiaohongshu', '小红书']] as const;
const STYLES = [['story', '故事纪实'], ['tips', '干货避坑'], ['pain_contrast', '强反差痛点']] as const;
const TIMES = [[30, '30s'], [45, '45s'], [60, '60s'], [90, '90s']] as const;
const SOURCE_LABEL = { polish: '待润色的粗稿', expand: '一句话灵感', clone: '你的 1–3 句真实经历 / 卖点' };

function Choices<T extends string | number>({ label, options, value, disabled, onSelect }: {
  label: string; options: readonly (readonly [T, string])[]; value: T; disabled: boolean; onSelect: (value: T) => void;
}) {
  return <div className="copy-options" role="group" aria-label={label}>{options.map(([id, name]) =>
    <button key={id} type="button" className="copy-chip" aria-pressed={value === id} disabled={disabled} onClick={() => onSelect(id)}>{name}</button>
  )}</div>;
}

interface Form {
  mode: CopyMode;
  platform: CopyPlatform;
  style: CopyStyle;
  target: CopyTargetSec;
  library: boolean;
  source: string;
  refText: string;
  refUrl: string;
  extra: string;
  title: string;
  draftId?: string;
  result: CopyGenerateResult | null;
  ignoredHits: string[];
}

function newForm(mode: CopyMode): Form {
  return { mode, platform: 'douyin', style: 'story', target: 60, library: true, source: '', refText: '', refUrl: '', extra: '', title: '', result: null, ignoredHits: [] };
}

interface DraftExtras {
  extra_instruction: string;
  use_library_context: boolean;
  ignored_hits?: string[];
}
type StoredResult = Partial<CopyGenerateResult> & { editor?: DraftExtras };

// Drafts may also come from earlier clients which saved only sources or a partial result.
function restoreResult(draft: CopyDraft): CopyGenerateResult | null {
  const saved = draft.result;
  if (!saved || !Array.isArray(saved.beats) || !Array.isArray(saved.hooks)) return null;
  const ids = new Set<string>();
  const beats: CopyBeat[] = saved.beats.filter(beat => beat && typeof beat.text === 'string').map(beat => {
    const id = typeof beat.id === 'string' && beat.id && !ids.has(beat.id) ? beat.id : crypto.randomUUID();
    ids.add(id);
    return { id, text: beat.text, role: typeof beat.role === 'string' ? beat.role : '过程',
      visual_hint: typeof beat.visual_hint === 'string' ? beat.visual_hint : '' };
  });
  const styles = ['反差悬念', '结果前置', '痛点共鸣'];
  const hooks: CopyHook[] = saved.hooks.filter(hook => hook && styles.includes(hook.style) && typeof hook.text === 'string');
  const text = (value: unknown) => typeof value === 'string' ? value : '';
  return {
    title: text(saved.title) || draft.title, hooks, beats,
    selected_hook_index: hooks[draft.selected_hook_index] ? draft.selected_hook_index : 0,
    hashtags: Array.isArray(saved.hashtags) ? saved.hashtags.filter(tag => typeof tag === 'string') : [],
    viral_notes: text(saved.viral_notes), structure_breakdown: text(saved.structure_breakdown),
    needs_user_story: !beats.length && saved.needs_user_story === true,
    clean_script: '', model_used: text(saved.model_used), latency_ms: Number(saved.latency_ms) || 0,
    // The editor checks the restored text against the currently configured rules.
    diagnostics: { char_count: 0, estimated_sec: 0, target_sec: draft.target_sec,
      hook_char_count: 0, hook_too_long: false, duration_status: 'short', banned_hits: [] },
  };
}

function formFromDraft(draft: CopyDraft): Form {
  const editor = (draft.result as StoredResult | null)?.editor;
  return {
    mode: draft.mode, platform: draft.platform, style: draft.style, target: draft.target_sec,
    library: editor?.use_library_context !== false,
    source: draft.source_text, refText: draft.reference_text, refUrl: draft.reference_url,
    extra: typeof editor?.extra_instruction === 'string' ? editor.extra_instruction : '',
    ignoredHits: Array.isArray(editor?.ignored_hits) ? editor.ignored_hits.filter(key => typeof key === 'string') : [],
    title: draft.title, draftId: draft.id, result: restoreResult(draft),
  };
}

function errorText(err: unknown) {
  return err instanceof Error ? err.message : '操作失败，请再试一次。';
}

type Operation = 'generate' | 'hooks_only' | 'rewrite_beat' | 'url' | 'file' | 'save' | 'delete';

export function CopyWorkspace({ bootstrap, incomingDraft, onOpenLlmSettings, onSendToCut, onToast }: Props) {
  const linkDisabled = useContext(CustomerContext)?.allow_remote === false;
  const [form, setForm] = useState<Form>(() => newForm('polish'));
  const [chosenEndpoint, setChosenEndpoint] = useState('');
  const [operation, setOperation] = useState<Operation | null>(null);
  const [error, setError] = useState('');
  const [history, setHistory] = useState<CopyDraft[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [editorKey, setEditorKey] = useState(0);
  const historyRevision = useRef(0);
  const modeForms = useRef<Partial<Record<CopyMode, Form>>>({});
  const request = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const lastIncoming = useRef<number | null>(null);
  const endpoints = bootstrap.llm_endpoints || [];
  const defaultId = bootstrap.config.copy?.default_endpoint_id;
  const endpoint = endpoints.find(item => item.id === chosenEndpoint) || endpoints.find(item => item.id === defaultId) || endpoints[0];
  const busy = Boolean(operation);
  const generating = operation === 'generate' || operation === 'hooks_only' || operation === 'rewrite_beat';
  const extracting = operation === 'url' || operation === 'file';
  const { mode, source, refText, refUrl, result } = form;
  const [checked, setChecked] = useState<{ key: string; script: string }>();
  const clean = result && checked?.key === JSON.stringify(result.beats.map(b => b.text)) ? checked.script : '';
  const clone = mode === 'clone';

  useEffect(() => () => { request.current?.abort(); historyRevision.current++; }, []);

  useLayoutEffect(() => {
    if (!incomingDraft || incomingDraft.nonce === lastIncoming.current) return;
    lastIncoming.current = incomingDraft.nonce;
    request.current?.abort();
    request.current = null;
    setOperation(null);
    setError('');
    setForm({ ...newForm('polish'), title: incomingDraft.title, source: incomingDraft.script });
    setEditorKey(key => key + 1);
  }, [incomingDraft]);

  function patch(change: Partial<Form>) {
    setForm(previous => ({ ...previous, ...change }));
  }

  function switchMode(next: CopyMode) {
    if (next === mode || busy) return;
    modeForms.current[mode] = form;
    setForm(modeForms.current[next] || { ...newForm(next), platform: form.platform, style: form.style, target: form.target, library: form.library });
    delete modeForms.current[next];
    setError('');
    setEditorKey(key => key + 1);
  }

  function begin(op: Operation) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setOperation(op);
    setError('');
    return controller;
  }

  function end(controller: AbortController) {
    if (request.current !== controller) return;
    request.current = null;
    setOperation(null);
  }

  function cancel() {
    request.current?.abort();
    request.current = null;
    setOperation(null);
  }

  async function generate(action: 'generate' | 'hooks_only' | 'rewrite_beat', index?: number) {
    if (!endpoint || busy) return;
    const controller = begin(action);
    try {
      const generated = await api.generateCopy({
        endpoint_id: endpoint.id, action, mode, platform: form.platform, style: form.style,
        target_sec: form.target, use_library_context: form.library, source_text: source,
        reference_text: clone ? refText : '', extra_instruction: [form.title && `原稿标题：${form.title}`, form.extra].filter(Boolean).join('\n'),
        existing_result: action === 'generate' ? null : result, beat_index: index,
      }, controller.signal);
      if (!controller.signal.aborted) {
        // A targeted revision changes just its card. Other hand-edited lines may
        // differ from the server's normalized copy of the submitted context.
        let next = generated;
        let ignoredHits: string[] = [];
        if (action !== 'generate' && result) {
          const changed = action === 'hooks_only' ? 0 : index!;
          const newBeat = generated.beats[changed];
          if (!newBeat) throw new Error('模型未返回指定的口播句，请重试。');
          const beats = result.beats.map((beat, i) => i === changed ? { ...beat, text: newBeat.text, visual_hint: newBeat.visual_hint } : beat);
          const hooks = action === 'hooks_only' ? generated.hooks : result.hooks.map((hook, i) =>
            changed === 0 && i === result.selected_hook_index ? { ...hook, text: newBeat.text } : hook);
          next = { ...result, beats, hooks, clean_script: '', selected_hook_index: generated.selected_hook_index,
            latency_ms: generated.latency_ms, model_used: generated.model_used };
          const changedPrefix = JSON.stringify([beats[changed].id]).slice(0, -1) + ',';
          ignoredHits = form.ignoredHits.filter(key => !key.startsWith(changedPrefix));
        }
        patch({ result: next, ignoredHits });
        setEditorKey(key => key + 1);
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(errorText(err));
    } finally { end(controller); }
  }

  async function extract(file?: File) {
    if (busy) return;
    if (file && file.size > 256 * 1024 * 1024) {
      setError('文件超过 256 MiB，请选择较短的视频或音频。');
      return;
    }
    const controller = begin(file ? 'file' : 'url');
    try {
      const response = file ? await api.extractCopyReferenceFile(file, controller.signal) : await api.extractCopyReferenceUrl(refUrl, controller.signal);
      if (!controller.signal.aborted) patch({ refText: response.text, refUrl: file ? '' : refUrl });
    } catch (err) {
      if (!controller.signal.aborted) setError(errorText(err) + (file ? '' : '。也可以直接拖入对标视频转写。'));
    } finally { end(controller); }
  }

  async function readHistory() {
    const revision = ++historyRevision.current;
    setLoadingHistory(true);
    setHistoryError('');
    try {
      const drafts = await api.listCopyDrafts();
      if (historyRevision.current === revision) setHistory(drafts);
    } catch (err) {
      if (historyRevision.current === revision) setHistoryError(errorText(err));
    } finally { if (historyRevision.current === revision) setLoadingHistory(false); }
  }

  function loadDraft(draft: CopyDraft) {
    setForm(formFromDraft(draft));
    setChosenEndpoint(draft.endpoint_id || '');
    setError('');
    setEditorKey(key => key + 1);
  }

  // Flush the exact authored text, including edits still inside the check debounce.
  const savedForm = useRef<Form | null>(null);
  useLayoutEffect(()=>scope.beforeLeave(async()=>{
    if (busy) throw Error('请等待文案操作结束或取消后再切换');
    for (const value of [...Object.values(modeForms.current), form]) {
      if (!value || value === savedForm.current || (!value.source && !value.refText && !value.result && !value.extra && !value.refUrl)) continue;
      const result = value.result;
      const checked = result && await api.checkCopy({beats:result.beats,target_sec:value.target});
      const stored:StoredResult = {...result, clean_script:checked?.clean_script, editor:{extra_instruction:value.extra,
        use_library_context:value.library,ignored_hits:value.ignoredHits}};
      const draft = await api.saveCopyDraft({
        id:value.draftId, mode:value.mode, platform:value.platform, style:value.style, target_sec:value.target,
        title:result?.title || value.title || (value.source || value.refText).trim().slice(0,36) || '暂存文案',
        source_text:value.source, reference_text:value.refText, reference_url:value.refUrl,
        result:stored,
        selected_hook_index:result?.selected_hook_index ?? 0, endpoint_id:endpoint?.id ?? null,
      });
      value.draftId = draft.id;
    }
  }));
  async function saveDraft() {
    if (busy) return;
    const controller = begin('save');
    try {
      const stored: StoredResult = {
        ...result, editor: { extra_instruction: form.extra, use_library_context: form.library, ignored_hits: form.ignoredHits },
      };
      if (result) {
        const { clean_script, ...diagnostics } = await api.checkCopy({ beats: result.beats, target_sec: form.target }, controller.signal);
        stored.clean_script = clean_script;
        stored.diagnostics = diagnostics;
      }
      if (controller.signal.aborted) return;
      const draft = await api.saveCopyDraft({
        id: form.draftId, mode, platform: form.platform, style: form.style, target_sec: form.target,
        title: result?.title || form.title || (source || refText).trim().slice(0, 36),
        source_text: source, reference_text: refText, reference_url: refUrl, result: stored,
        selected_hook_index: result?.selected_hook_index ?? 0, endpoint_id: endpoint?.id ?? null,
      });
      if (!controller.signal.aborted) {
        savedForm.current = {...form,draftId:draft.id}; setForm(savedForm.current);
        historyRevision.current++;
        setLoadingHistory(false);
        setHistory(previous => [draft, ...previous.filter(item => item.id !== draft.id)].slice(0, 100));
        onToast('已保存文案草稿');
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(errorText(err));
    } finally { end(controller); }
  }

  async function removeDraft(draft: CopyDraft) {
    if (busy || !window.confirm(`删除草稿「${draft.title || '未命名'}」？`)) return;
    const controller = begin('delete');
    try {
      await api.deleteCopyDraft(draft.id);
      if (!controller.signal.aborted) {
        historyRevision.current++;
        setLoadingHistory(false);
        setHistory(previous => previous.filter(item => item.id !== draft.id));
        for (const cached of Object.values(modeForms.current)) {
          if (cached?.draftId === draft.id) delete cached.draftId;
        }
        if (draft.id === form.draftId) patch({ draftId: undefined });
        onToast('草稿已删除');
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(errorText(err));
    } finally { end(controller); }
  }

  async function copyText(text: string) {
    try { await navigator.clipboard.writeText(text); onToast('已复制到剪贴板'); }
    catch (err) { setError(errorText(err)); }
  }

  return <div className="copy-workspace" data-testid="copy-workspace">
    <div className="copy-toolbar">
      <Choices label="创作模式" options={MODES} value={mode} disabled={busy} onSelect={switchMode} />
      {endpoint ? <label className="copy-model">大模型 <select className="select" aria-label="当前大模型端点" disabled={busy} value={endpoint.id} onChange={event => setChosenEndpoint(event.target.value)}>
        {endpoints.map(item => <option key={item.id} value={item.id}>{item.name} · {item.model_name}</option>)}
      </select></label> : <button className="btn btn-soft-amber btn-sm" onClick={onOpenLlmSettings}><GearSix />去配置大模型 API</button>}
    </div>
    <div className="copy-columns">
      <section className="copy-input-pane" data-testid="copy-input-pane" aria-label="创作输入">
        <div className="copy-field"><span>发布平台</span><Choices label="发布平台" options={PLATFORMS} value={form.platform} onSelect={platform => patch({ platform })} disabled={busy} /></div>
        <div className="copy-field"><span>爆款套路</span><Choices label="爆款套路" options={STYLES} value={form.style} onSelect={style => patch({ style })} disabled={busy} /></div>
        <div className="copy-field"><span>目标时长</span><Choices label="目标时长" options={TIMES} value={form.target} onSelect={target => patch({ target })} disabled={busy} /></div>
        <label className="copy-switch"><input type="checkbox" role="switch" checked={form.library} disabled={busy} onChange={e => patch({ library: e.target.checked })} />结合本地素材库</label>
        {clone && <>
          <div className="copy-field"><label htmlFor="copy-ref">对标爆款参考</label>
            <div className="copy-row"><input className="input" aria-label="对标分享链接或口令" placeholder="粘贴分享链接或口令" value={refUrl} disabled={busy} onChange={e => patch({ refUrl: e.target.value })} />
              <button className="btn btn-sm" disabled={busy || !refUrl.trim() || linkDisabled} onClick={() => void extract()}><LinkSimple />贴链接提取</button></div>
            {linkDisabled && <small>当前客户未允许外发。可直接上传音视频在本机转写，或在客户空间核对并开启远程增强。</small>}
            <button className="copy-drop" title="短片转写约 5 秒，实际用时取决于文件时长和本机性能" disabled={busy} onClick={() => fileInput.current?.click()}
              onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); const file = e.dataTransfer.files[0]; if (file) void extract(file); }}>
              <UploadSimple />拖入或选择对标视频 / 音频 · Whisper 约 5 秒转写</button>
            <input ref={fileInput} hidden type="file" accept="video/*,audio/*,.mkv,.m4a,.mov,.mp4,.wav,.mp3" onChange={e => {
              const file = e.target.files?.[0]; e.target.value = ''; if (file) void extract(file);
            }} />
            {extracting && <div role="status" className="copy-row"><progress aria-label="对标文案提取中" />{operation === 'url' ? '正在解析链接并转写…' : '正在上传并使用 Whisper 转写…'}
              <button className="btn btn-sm" onClick={cancel}>取消提取</button></div>}
            <textarea className="textarea" id="copy-ref" rows={4} value={refText} disabled={busy} placeholder="也可以直接粘贴参考口播" onChange={e => patch({ refText: e.target.value })} />
          </div>
        </>}
        {form.title && <div className="copy-note">{form.title}</div>}
        <label className="copy-field">{SOURCE_LABEL[mode]}
          <textarea className="textarea" aria-label={SOURCE_LABEL[mode]} rows={clone ? 3 : 7} disabled={busy} value={source} onChange={e => patch({ source: e.target.value })}
            placeholder={mode === 'polish' ? '粘贴要润色的口播草稿…' : mode === 'expand' ? '用一句话写下你想讲的事…' : '讲一个你亲历的细节…'} />
        </label>
        {!clone && <label className="copy-field">额外要求<input className="input" placeholder="选填" value={form.extra} disabled={busy} onChange={e => patch({ extra: e.target.value })} /></label>}
        {clone && result?.needs_user_story && <p className="copy-warning" role="status">补充 1–3 句真实经历，再生成你的口播。</p>}
        {error && <p role="alert" className="copy-error">{error}</p>}
        {generating ? <button className="btn btn-primary" onClick={cancel}><Stop />取消生成</button>
          : <button className="btn btn-primary" disabled={!endpoint || busy || !(clone ? refText.trim() : source.trim())} onClick={() => void generate('generate')}><Sparkle />生成文案</button>}
        <details className="copy-fold" onToggle={e => { if (e.currentTarget.open) void readHistory(); }}>
          <summary>历史文案草稿</summary>
          {loadingHistory ? <p>正在读取草稿…</p> : historyError ? <p className="copy-error">{historyError} <button className="btn btn-sm" onClick={() => void readHistory()}>重试</button></p> : !history.length ? <p>还没有保存的草稿</p> : history.map(draft =>
            <div key={draft.id} className="copy-row copy-history-item"><button className="btn btn-ghost btn-sm" title={draft.title} disabled={busy} onClick={() => loadDraft(draft)}>{draft.title || '未命名草稿'}</button>
              <button className="btn btn-ghost btn-icon" aria-label={`删除草稿「${draft.title}」`} disabled={busy} onClick={() => void removeDraft(draft)}><Trash /></button></div>)}
        </details>
      </section>
      <section className="copy-result-pane" data-testid="copy-result-pane" aria-label="口播成稿">
        {result ? <CopyResultEditor onClean={setChecked} key={editorKey} result={result} target={form.target} customWords={bootstrap.config.copy?.custom_banned_words || ''}
          ignored={form.ignoredHits} onIgnore={ignoredHits => patch({ ignoredHits })}
          clone={clone} busy={busy} canGenerate={Boolean(endpoint) && (!clone || !!source.trim())} onChange={updated => patch({ result: updated })}
          onGenerate={(action, index) => void generate(action, index)} onCopy={text => void copyText(text)} />
          : <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="copy-empty"><NotePencil size={36} weight="light" /><h2>口播成稿</h2><p>生成后，在这里挑选开头、逐句精修。</p></motion.div>}
        <div className="copy-actions">
          <button className="btn btn-sm" disabled={busy || !(source.trim() || refText.trim() || result)} onClick={() => void saveDraft()}><FloppyDisk />{operation === 'save' ? '保存中…' : '保存草稿'}</button>
          <button className="btn btn-ghost btn-sm" disabled={!clean || busy} onClick={() => void copyText(clean)}><Copy />一键复制纯口播</button>
          <button className="btn btn-primary" disabled={!clean || busy} onClick={() => onSendToCut(result?.title || form.title, clean)}>送入混剪台 <ArrowRight /></button>
        </div>
      </section>
    </div>
  </div>;
}
