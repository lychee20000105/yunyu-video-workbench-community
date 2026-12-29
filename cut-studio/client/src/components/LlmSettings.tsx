import { useRef, useState } from 'react';
import { Check, FloppyDisk, LinkSimple, PencilSimple, PlugsConnected, Trash } from '@phosphor-icons/react';
import { api } from '../api';
import type { BootstrapResponse, LlmEndpoint, LlmProtocol, LlmRegion } from '../types';

const protocolNames: Record<LlmProtocol, string> = {
  openai_compatible: 'OpenAI 兼容',
  gemini_native: 'Gemini 原生',
  anthropic: 'Anthropic',
};
const regionNames: Record<LlmRegion, string> = { cn: '境内', overseas: '境外', local: '本地' };

interface EndpointForm {
  name: string;
  region: LlmRegion;
  protocol: LlmProtocol;
  base_url: string;
  api_key: string;
  model_name: string;
}

const blank: EndpointForm = { name: '', region: 'cn', protocol: 'openai_compatible', base_url: '', api_key: '', model_name: '' };
const presets: Array<[string, LlmProtocol, string, string, LlmRegion]> = [
  ['中转站 (OpenAI 兼容)', 'openai_compatible', '', '', 'cn'],
  ['Google Gemini 官方', 'gemini_native', 'https://generativelanguage.googleapis.com', 'gemini-2.5-flash', 'overseas'],
  ['DeepSeek', 'openai_compatible', 'https://api.deepseek.com', 'deepseek-chat', 'cn'],
  ['Anthropic Claude', 'anthropic', 'https://api.anthropic.com', '', 'overseas'],
];
const defaultPersona = '云屿摄影工作室主理人，真实真诚、克制不浮夸，常拍婚礼跟拍、周岁生日与活动纪实，擅长用拍摄细节与客户真实反馈建立信任。';

interface Props {
  bootstrap: BootstrapResponse;
  onRefresh: () => Promise<void>;
  onToast: (message: string) => void;
}

export function LlmSettings({ bootstrap, onRefresh, onToast }: Props) {
  const endpoints = bootstrap.llm_endpoints ?? [];
  const config = bootstrap.config.copy;
  const [form, setForm] = useState(blank);
  const [editId, setEditId] = useState('');
  const editing = endpoints.find((item) => item.id === editId);
  const [models, setModels] = useState<string[]>([]);
  const [busy, setBusy] = useState('');
  const [feedback, setFeedback] = useState<{ where: string; text: string; error?: boolean } | null>(null);
  const [deleting, setDeleting] = useState('');
  const [persona, setPersona] = useState(config?.persona ?? defaultPersona);
  const [words, setWords] = useState(config?.custom_banned_words ?? '');
  const [parserUrl, setParserUrl] = useState(config?.link_parser.base_url ?? '');
  const [parserKey, setParserKey] = useState('');
  const baseInput = useRef<HTMLInputElement>(null);

  function update<K extends keyof EndpointForm>(key: K, value: EndpointForm[K]) {
    setForm((current) => ({ ...current, [key]: value }));
    if (['protocol', 'base_url', 'api_key'].includes(key)) setModels([]);
    setFeedback(null);
  }

  function loadForm(values: EndpointForm, id = '') {
    setEditId(id);
    setForm(values);
    setModels([]);
    setFeedback(null);
    setDeleting('');
    baseInput.current?.focus();
  }

  // A probe uses either a saved key by ID or a complete temporary connection.
  function probeTarget(testModel: boolean) {
    const endpoint = {
      protocol: form.protocol, base_url: form.base_url.trim(), region: form.region,
      api_key: form.api_key.trim(), model_name: form.model_name.trim(),
    };
    if (editing && !endpoint.api_key) {
      if (editing.protocol === endpoint.protocol && editing.base_url === endpoint.base_url &&
          (!testModel || editing.model_name === endpoint.model_name)) {
        return { endpoint_id: editing.id };
      }
      if (editing.has_api_key) throw new Error('要使用已保存的密钥，请先保存本次更改，或填写 API Key 后再测试。');
    }
    return { endpoint };
  }

  async function run(action: string, where: string, task: () => Promise<void>) {
    setBusy(action);
    setFeedback(null);
    try {
      await task();
    } catch (error) {
      setFeedback({ where, text: error instanceof Error ? error.message : String(error), error: true });
    } finally {
      setBusy('');
    }
  }

  async function fetchModels() {
    const result = await api.fetchLlmModels(probeTarget(false));
    setModels(result.models);
    setFeedback({ where: 'form', text: result.note || (result.models.length ? '选择下方模型，或直接输入模型名。' : '可直接输入模型名。') });
  }

  async function test(endpoint?: LlmEndpoint) {
    const result = await api.testLlmEndpoint(endpoint ? { endpoint_id: endpoint.id } : probeTarget(true));
    setFeedback({ where: endpoint?.id || 'form', text: `${result.latency_ms} ms · ${result.model} · ${result.reply_preview}` });
  }

  async function saveEndpoint() {
    const payload = { ...form, name: form.name.trim(), base_url: form.base_url.trim(), api_key: form.api_key.trim(), model_name: form.model_name.trim() };
    const saved = editId ? await api.updateLlmEndpoint(editId, payload) : await api.createLlmEndpoint(payload);
    setEditId(saved.id);
    setForm({ name: saved.name, region: saved.region ?? 'cn', protocol: saved.protocol, base_url: saved.base_url, model_name: saved.model_name, api_key: '' });
    await onRefresh();
    onToast('大模型配置已保存');
  }

  async function saveOptions() {
    await api.updateConfig({ copy: {
      persona: persona.trim() || defaultPersona,
      custom_banned_words: words,
      link_parser: { base_url: parserUrl.trim(), api_key: parserKey.trim() },
    } });
    setPersona(persona.trim() || defaultPersona);
    setParserKey('');
    await onRefresh();
    onToast('文案偏好已保存');
  }

  function status(where: string) {
    if (feedback?.where !== where) return null;
    return <p className="llm-feedback" role={feedback.error ? 'alert' : 'status'}>{feedback.text}</p>;
  }

  return (
    <fieldset className="llm-settings" disabled={!!busy} data-testid="llm-settings">
      <div className="llm-card">
        <div className="llm-card-heading">
          <h3>{editId ? '编辑模型端点' : '添加模型端点'}</h3>
          {editId && <button className="btn btn-ghost btn-sm" onClick={() => loadForm(blank)}>新建配置</button>}
        </div>
        <div className="llm-presets" aria-label="快速填模板">
          {presets.map(([name, protocol, base_url, model_name, region]) => (
            <button className="btn btn-sm" key={name} onClick={() => loadForm({ name, protocol, base_url, model_name, region, api_key: '' })}>{name}</button>
          ))}
        </div>
        <form className="llm-grid" autoComplete="off" onSubmit={(e) => { e.preventDefault(); void run('save', 'form', saveEndpoint); }}>
          <label className="llm-base llm-wide">
            <span><LinkSimple size={15} /> Base URL</span>
            <input ref={baseInput} type="url" required className="input font-mono" value={form.base_url} onChange={(e) => update('base_url', e.target.value)} placeholder="https://your-endpoint.example/v1" />
          </label>
          <label>配置名称<input className="input" required maxLength={200} value={form.name} onChange={(e) => update('name', e.target.value)} placeholder="如 工作室中转站" /></label>
          <label>协议<select aria-label="协议" className="select" value={form.protocol} onChange={(e) => update('protocol', e.target.value as LlmProtocol)}>
            {Object.entries(protocolNames).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select></label>
          <label>端点区域 · 按实际部署地选择
            <select aria-label="端点区域" className="select" value={form.region}
              onChange={(e) => update('region', e.target.value as LlmRegion)}>
              {Object.entries(regionNames).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </label>
          <label>API Key<input type="password" autoComplete="new-password" className="input" value={form.api_key} onChange={(e) => update('api_key', e.target.value)} placeholder={editing?.has_api_key ? '已设置 · 留空保留原密钥' : '按服务商要求填写'} /></label>
          {form.region === 'overseas' && <p className="llm-feedback llm-wide" role="status"
            style={{ color: 'var(--accent-amber-strong)', background: 'var(--accent-amber-soft)' }}>
            口播规划自动启用本地 PII 占位脱敏，不传原图与隐私原文。
          </p>}
          <div className="llm-model llm-wide">
            <label htmlFor="llm-model-input">模型名</label>
            <div><input className="input" id="llm-model-input" maxLength={300} required value={form.model_name} onChange={(e) => update('model_name', e.target.value)} placeholder="输入模型 ID" />
              <button type="button" className="btn" disabled={!form.base_url.trim()} onClick={() => void run('models', 'form', fetchModels)}>{busy === 'models' ? '拉取中…' : '拉取模型'}</button>
            </div>
          </div>
          {models.length > 0 && <label className="llm-wide">可用模型<select aria-label="可用模型" className="select" value={models.includes(form.model_name) ? form.model_name : ''} onChange={(e) => update('model_name', e.target.value)}>
            <option value="" disabled>从 {models.length} 个模型中选择</option>
            {models.map((model) => <option key={model} value={model}>{model}</option>)}
          </select></label>}
          <div className="llm-actions llm-wide">
            <button type="button" className="btn" disabled={!form.base_url.trim() || !form.model_name.trim()} onClick={() => void run('test-form', 'form', () => test())}>
              <PlugsConnected size={15} />{busy === 'test-form' ? '测试中…' : '一键测试'}
            </button>
            <button className="btn btn-primary" type="submit"><FloppyDisk size={15} />{busy === 'save' ? '保存中…' : '保存配置'}</button>
          </div>
        </form>
        {status('form')}
      </div>
      <section className="llm-saved">
        <h3>已保存端点</h3>
        {endpoints.length === 0 && <p className="llm-empty">暂无已保存端点</p>}
        {endpoints.map((item) => (
          <div key={item.id} className="llm-row">
            <div className="llm-row-info">
              <strong>{item.name}</strong>
              <span className="llm-meta">{regionNames[item.region ?? 'cn']} · {protocolNames[item.protocol]} · {item.model_name || '未指定模型'} · {item.has_api_key ? '已设置 Key' : '未设置 Key'}</span>
              <span className="font-mono llm-meta">{item.base_url}</span>
            </div>
            <div className="llm-actions">
              {config?.default_endpoint_id === item.id ? <span className="llm-default"><Check size={13} />默认</span> :
                <button className="btn btn-ghost btn-sm" onClick={() => void run('default', item.id, async () => {
                  await api.updateConfig({ copy: { default_endpoint_id: item.id } }); await onRefresh();
                })}>设为默认</button>}
              <button className="btn btn-ghost btn-sm" onClick={() => loadForm({ name: item.name, region: item.region ?? 'cn', protocol: item.protocol, base_url: item.base_url, model_name: item.model_name, api_key: '' }, item.id)}><PencilSimple size={13} />编辑</button>
              <button className="btn btn-ghost btn-sm" onClick={() => void run('test-' + item.id, item.id, () => test(item))}>{busy === 'test-' + item.id ? '测试中…' : '测试'}</button>
              {deleting === item.id ? <>
                <button className="btn btn-danger btn-sm" onClick={() => void run('delete', item.id, async () => {
                  await api.deleteLlmEndpoint(item.id);
                  setDeleting('');
                  if (editId === item.id) loadForm(blank);
                  await onRefresh();
                })}>确认删除</button>
                <button className="btn btn-ghost btn-sm" onClick={() => setDeleting('')}>取消</button>
              </> : <button className="btn btn-ghost btn-sm" aria-label={'删除 ' + item.name} title="删除端点" onClick={() => setDeleting(item.id)}><Trash size={14} /></button>}
            </div>
            {status(item.id)}
          </div>
        ))}
      </section>
      <details className="llm-options">
        <summary>工作室人设、屏蔽词与链接解析</summary>
        <form className="llm-grid" autoComplete="off" onSubmit={(e) => { e.preventDefault(); void run('options', 'options', saveOptions); }}>
          <label className="llm-wide">工作室默认人设
            <textarea className="textarea" rows={2} value={persona} onChange={(e) => setPersona(e.target.value)} placeholder={defaultPersona} />
            <small>默认以摄影工作室主理人的口吻，结合拍摄细节与客户反馈讲述。</small>
          </label>
          <label className="llm-wide">自定义违禁 / 屏蔽词
            <textarea className="textarea" rows={3} value={words} onChange={(e) => setWords(e.target.value)} placeholder={'每行一个词，或填写 敏感词=替换词'} />
          </label>
          <label>链接解析 Base URL（可选）<input className="input" type="url" value={parserUrl} onChange={(e) => setParserUrl(e.target.value)} placeholder="https://" /></label>
          <label>解析接口 API Key<input className="input" type="password" autoComplete="new-password" value={parserKey} onChange={(e) => setParserKey(e.target.value)} placeholder={config?.link_parser.has_api_key ? '已设置 · 留空保留原密钥' : '按服务商要求填写'} /></label>
          <div className="llm-actions llm-wide"><button className="btn btn-sm" type="submit">{busy === 'options' ? '保存中…' : '保存文案偏好'}</button></div>
        </form>
        {status('options')}
      </details>
    </fieldset>
  );
}
