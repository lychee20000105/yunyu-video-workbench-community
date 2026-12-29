import { useEffect, useMemo, useState } from "react";
import {
  Check, Copy, FilmSlate, FilmStrip, MagicWand, MagnifyingGlass, Microphone, PencilSimple, Play,
  Plus, SlidersHorizontal, TextT, Trash, UploadSimple, WarningCircle, Waveform,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { get, post } from "../api";
import { ConfirmDelete, EmptyState, Skeleton, useToast } from "../components/ui";
import { Modal } from "../components/Modal";
import type { TemplateItem } from "../types";

const TYPES = [
  { id: "all", label: "全部", icon: SlidersHorizontal },
  { id: "copy", label: "文案", icon: MagicWand },
  { id: "voice", label: "声音", icon: Microphone },
  { id: "editing", label: "剪辑", icon: PencilSimple },
  { id: "video", label: "视频", icon: FilmStrip },
  { id: "subtitle", label: "字幕", icon: TextT },
  { id: "compose", label: "成片", icon: FilmSlate },
] as const;

const EMPTY_PAYLOADS: Record<string, Record<string, unknown>> = {
  copy: { prompt: "", example: "" },
  voice: { engine: "windows", profile: "", speaker_id: "", sample_text: "这是模板声音试听。", speech_rate: 0, loudness_rate: 0 },
  editing: { hook_duration: 4, hook_clip_duration: .5, body_clip_min_duration: 1.8, body_clip_max_duration: 3.2, outro_padding: .35, subtitle_font_size: 68, subtitle_margin_v: 260, storyboard: [] },
  video: { hook_duration: 4, hook_clip_duration: .5, body_clip_min_duration: 1.8, body_clip_max_duration: 3.2, outro_padding: .35, subtitle_font_size: 68, subtitle_margin_v: 260, storyboard: [], aspect_ratio: "9:16" },
  subtitle: { theme: "classic", min_chars: 5, max_chars: 15, font_size: 68, emphasis_ratio: 30 },
  compose: { theme: "classic", font_size: 68, voice_engine: "windows", voice_profile: "", auto_match: true, add_sound_effects: false, title_lines: [] },
};

type Editor = { id?: string; type: "copy" | "voice" | "editing" | "video" | "subtitle" | "compose"; name: string; description: string; tags: string; payload: Record<string, any>; previewFile?: File | null };

export function TemplatesPage({ isAdmin, onApply }: { isAdmin: boolean; onApply?: (item: TemplateItem) => void }) {
  const { notify } = useToast();
  const [items, setItems] = useState<TemplateItem[]>([]);
  const [type, setType] = useState<(typeof TYPES)[number]["id"]>("all");
  const [scope, setScope] = useState<"all" | "mine">("all");
  const [query, setQuery] = useState("");
  const [showPending, setShowPending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [editor, setEditor] = useState<Editor | null>(null);
  const [preview, setPreview] = useState<TemplateItem | null>(null);
  const [deleteItem, setDeleteItem] = useState<TemplateItem | null>(null);
  const [bundleBusy, setBundleBusy] = useState(false);

  const load = async () => {
    setLoading(true);
    try { setItems(await get<TemplateItem[]>(`/api/templates${showPending ? "?include_pending=true" : ""}`)); }
    finally { setLoading(false); }
  };
  useEffect(() => { load().catch((error) => notify(error.message, "error")); }, [showPending]);

  const visible = useMemo(() => items.filter((item) => {
    if (type !== "all" && item.type !== type) return false;
    if (scope === "mine" && !item.is_mine) return false;
    if (!showPending && item.available === false) return false;
    if (showPending && item.available !== false) return false;
    const haystack = `${item.name} ${item.description || ""} ${(item.tags || []).join(" ")}`.toLowerCase();
    return !query.trim() || haystack.includes(query.trim().toLowerCase());
  }), [items, type, scope, query, showPending]);

  const counts = useMemo(() => Object.fromEntries(TYPES.map((row) => [row.id, items.filter((item) => row.id === "all" || item.type === row.id).filter((item) => !showPending || item.available === false).length])), [items, showPending]);

  const openCreate = (templateType: Editor["type"] = type === "all" ? "copy" : type) => setEditor({ type: templateType, name: "", description: "", tags: "", payload: { ...EMPTY_PAYLOADS[templateType] }, previewFile: null });
  const openEdit = (item: TemplateItem) => setEditor({ id: item.id, type: item.type, name: item.name, description: item.description || "", tags: (item.tags || []).join("，"), payload: { ...EMPTY_PAYLOADS[item.type], ...(item.payload || {}) }, previewFile: null });

  const exportBundle = async (item: TemplateItem) => {
    setBundleBusy(true);
    try {
      const bundle = await get<any>(`/api/templates/${encodeURIComponent(item.id)}/bundle`);
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `云屿模板-${item.name.replace(/[\\/:*?"<>|]/g, "_")}.yunyu-template.json`;
      link.click();
      URL.revokeObjectURL(url);
      notify("模板包已导出");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBundleBusy(false); }
  };

  const importBundle = async (file: File) => {
    if (file.size > 64 * 1024 * 1024) { notify("模板包不能超过 64MB", "error"); return; }
    setBundleBusy(true);
    try {
      const bundle = JSON.parse(await file.text());
      const result = await post<any>("/api/templates/bundle/import", bundle);
      await load();
      notify(`已导入 ${result.imported || 0} 个模板`);
    } catch (error: any) { notify(error.message || "模板包导入失败", "error"); }
    finally { setBundleBusy(false); }
  };

  const save = async () => {
    if (!editor?.name.trim()) return;
    setBusy("save");
    try {
      const payload = { type: editor.type, name: editor.name.trim(), description: editor.description.trim(), tags: editor.tags, payload: editor.payload };
      const item = editor.id
        ? await post<TemplateItem>(`/api/templates/${encodeURIComponent(editor.id)}/update`, payload)
        : await post<TemplateItem>("/api/templates", payload);
      if (editor.previewFile && ["voice", "editing", "video"].includes(editor.type)) {
        const form = new FormData();
        form.set("file", editor.previewFile);
        await post(`/api/templates/${encodeURIComponent(item.id)}/media`, form);
      }
      setEditor(null);
      await load();
      notify(editor.id ? "模板已更新" : "模板已创建");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const clone = async (item: TemplateItem, editAfter = false) => {
    setBusy(item.id);
    try {
      const copy = await post<TemplateItem>(`/api/templates/${encodeURIComponent(item.id)}/clone`, {});
      await load();
      notify("已复制为我的模板");
      if (editAfter) openEdit(copy);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const remove = async () => {
    if (!deleteItem) return;
    setBusy("delete");
    try {
      await post(`/api/templates/${encodeURIComponent(deleteItem.id)}/delete`, { confirm_text: "永久删除" });
      setDeleteItem(null);
      await load();
      notify("模板已删除");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const apply = (item: TemplateItem) => {
    onApply?.(item);
    notify(`${item.name} 已应用`);
  };

  return <div className="template-page template-v130 scroll-page">
    <header className="library-header"><div><h2>模板中心</h2><p>把常用结构保存下来，下次直接套用到对应步骤。</p></div><div className="template-header-actions"><label className="button subtle"><UploadSimple />{bundleBusy ? "处理中" : "导入模板包"}<input type="file" accept=".json,application/json" hidden disabled={bundleBusy} onChange={(event) => { const file = event.target.files?.[0]; if (file) importBundle(file); event.target.value = ""; }} /></label><button className="button primary" onClick={() => openCreate()}><Plus />新建模板</button></div></header>
    <section className="template-controls panel"><label className="template-search"><MagnifyingGlass /><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索名称、用途或标签" /></label><div className="scope-segmented"><button className={scope === "all" ? "active" : ""} onClick={() => setScope("all")}>全部模板</button><button className={scope === "mine" ? "active" : ""} onClick={() => setScope("mine")}>我的模板</button></div>{isAdmin && <button className={`button ${showPending ? "warning" : "subtle"}`} onClick={() => { setShowPending((value) => !value); setType("voice"); }}><WarningCircle />{showPending ? "返回可用模板" : "待修复声音"}</button>}</section>
    <nav className="template-type-tabs" aria-label="模板分类">{TYPES.map((item) => <button key={item.id} className={type === item.id ? "active" : ""} onClick={() => setType(item.id)}><item.icon /><span>{item.label}</span><b>{counts[item.id] || 0}</b></button>)}</nav>

    {loading ? <div className="template-grid-v130">{Array.from({ length: 6 }, (_, index) => <div className="template-card-v130 panel" key={index}><Skeleton lines={5} /></div>)}</div> : visible.length ? <motion.div layout className="template-grid-v130"><AnimatePresence initial={false}>{visible.map((item) => <motion.article layout initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, scale: .98 }} transition={{ duration: .18 }} className={`template-card-v130 panel ${item.available === false ? "pending" : ""}`} key={item.id}>
      <TemplateVisual item={item} onPreview={() => setPreview(item)} />
      <div className="template-card-content"><div className="template-card-title"><span>{typeLabel(item.type)}</span>{item.is_mine ? <i>我的模板</i> : item.builtin ? <i>内置</i> : null}</div><h3>{item.name}</h3><p>{item.description || item.availability_reason || "可复用模板"}</p>{Boolean(item.tags?.length) && <div className="template-tags">{item.tags!.slice(0, 4).map((tag) => <span key={tag}>{tag}</span>)}</div>}<div className="template-card-meta"><span>{item.has_preview ? <><Check />可预览</> : item.type === "copy" ? <><Check />可查看示例</> : "暂无预览"}</span><span>{item.type === "video" ? "9:16" : item.type === "voice" ? String(item.payload?.engine || "声音") : "可直接应用"}</span></div></div>
      <footer className="template-card-actions"><button className="button" onClick={() => setPreview(item)}>{item.type === "voice" ? <Waveform /> : <Play />}预览</button><button className="button primary" disabled={item.available === false} onClick={() => apply(item)}><Check />使用</button>{item.can_edit ? <button className="icon-button" onClick={() => openEdit(item)} aria-label="编辑模板"><PencilSimple /></button> : <button className="icon-button" disabled={busy === item.id} onClick={() => clone(item, true)} aria-label="复制并编辑"><Copy /></button>}<button className="icon-button" disabled={bundleBusy} onClick={() => exportBundle(item)} aria-label="导出模板包" title="导出模板包"><Copy /></button>{item.can_delete && <button className="icon-button danger-ghost" onClick={() => setDeleteItem(item)} aria-label="删除模板"><Trash /></button>}</footer>
    </motion.article>)}</AnimatePresence></motion.div> : <EmptyState icon={showPending ? <WarningCircle /> : <Plus />} title={showPending ? "没有待修复声音" : "没有匹配模板"} description={showPending ? "当前可见声音都具备真实样音和有效引擎。" : "调整筛选条件，或创建一个自己的模板。"} action={!showPending && <button className="button primary" onClick={() => openCreate()}>新建模板</button>} />}

    {preview && <Modal title={preview.name} onClose={() => setPreview(null)} footer={<><button className="button" onClick={() => setPreview(null)}>关闭</button><button className="button primary" disabled={preview.available === false} onClick={() => { apply(preview); setPreview(null); }}>使用模板</button></>}><TemplatePreview item={preview} /></Modal>}
    {editor && <Modal title={`${editor.id ? "编辑" : "新建"}${typeLabel(editor.type)}模板`} onClose={() => setEditor(null)} footer={<><button className="button" onClick={() => setEditor(null)}>取消</button><AsyncSave busy={busy === "save"} disabled={!editor.name.trim()} onClick={save} /></>}><TemplateEditor editor={editor} setEditor={setEditor} /></Modal>}
    <ConfirmDelete open={Boolean(deleteItem)} itemName={deleteItem?.name || ""} subject="模板" onClose={() => setDeleteItem(null)} onConfirm={remove} busy={busy === "delete"} />
  </div>;
}

function AsyncSave({ busy, disabled, onClick }: { busy: boolean; disabled: boolean; onClick: () => void }) {
  return <button className="button primary" disabled={busy || disabled} onClick={onClick}>{busy ? "正在保存" : "保存模板"}</button>;
}

function TemplateVisual({ item, onPreview }: { item: TemplateItem; onPreview: () => void }) {
  const Icon = item.type === "copy" ? MagicWand : item.type === "voice" ? Microphone : item.type === "editing" ? PencilSimple : FilmStrip;
  return <button className={`template-visual ${item.type}`} onClick={onPreview} aria-label={`预览${item.name}`}>{item.has_preview && item.preview_kind === "video" ? <video muted preload="metadata" src={item.preview_url} /> : <><Icon weight="duotone" /><span>{typeLabel(item.type)}</span></>}<i><Play weight="fill" /></i></button>;
}

function TemplatePreview({ item }: { item: TemplateItem }) {
  if (item.preview_kind === "audio" && item.has_preview) return <div className="template-preview-modal"><span><Microphone /></span><p>{item.description}</p><audio controls autoPlay src={item.preview_url} /></div>;
  if (item.preview_kind === "video" && item.has_preview) return <div className="template-preview-modal video"><video controls autoPlay src={item.preview_url} /><p>{item.description}</p></div>;
  if (item.type === "copy") return <div className="copy-template-preview"><section><span>写作要求</span><p>{String(item.payload?.prompt || "未填写提示词")}</p></section><section><span>示例</span><p>{String(item.payload?.example || "未填写示例")}</p></section></div>;
  return <div className="copy-template-preview"><section><span>模板用途</span><p>{item.description || item.availability_reason || "暂无说明"}</p></section><section><span>分镜顺序</span><p>{Array.isArray(item.payload?.storyboard) ? item.payload!.storyboard.join("、") : "未设置"}</p></section></div>;
}

function TemplateEditor({ editor, setEditor }: { editor: Editor; setEditor: (value: Editor) => void }) {
  const setPayload = (key: string, value: unknown) => setEditor({ ...editor, payload: { ...editor.payload, [key]: value } });
  return <div className="template-editor"><div className="two-fields"><label className="field"><span>模板名称</span><input autoFocus value={editor.name} onChange={(event) => setEditor({ ...editor, name: event.target.value })} /></label><label className="field"><span>模板类型</span><select disabled={Boolean(editor.id)} value={editor.type} onChange={(event) => { const type = event.target.value as Editor["type"]; setEditor({ ...editor, type, payload: { ...EMPTY_PAYLOADS[type] } }); }}><option value="copy">文案</option><option value="voice">声音</option><option value="editing">剪辑</option><option value="video">视频</option></select></label></div><label className="field"><span>用途说明</span><textarea value={editor.description} onChange={(event) => setEditor({ ...editor, description: event.target.value })} /></label><label className="field"><span>标签，用逗号分隔</span><input value={editor.tags} onChange={(event) => setEditor({ ...editor, tags: event.target.value })} /></label>
    {editor.type === "copy" && <><label className="field"><span>写作提示词</span><textarea className="large" value={editor.payload.prompt || ""} onChange={(event) => setPayload("prompt", event.target.value)} placeholder="说明结构、语气、事实边界和适用场景" /></label><label className="field"><span>参考示例</span><textarea value={editor.payload.example || ""} onChange={(event) => setPayload("example", event.target.value)} /></label></>}
    {editor.type === "voice" && <><div className="two-fields"><label className="field"><span>声音引擎</span><select value={editor.payload.engine || "windows"} onChange={(event) => setPayload("engine", event.target.value)}><option value="windows">Windows 系统语音</option><option value="voxcpm">VoxCPM2 本地克隆</option><option value="doubao">豆包云端复刻</option></select></label><label className="field"><span>声音配置名称</span><input value={editor.payload.profile || ""} onChange={(event) => setPayload("profile", event.target.value)} /></label></div>{editor.payload.engine === "doubao" && <label className="field"><span>豆包音色 ID</span><input value={editor.payload.speaker_id || ""} onChange={(event) => setPayload("speaker_id", event.target.value)} /></label>}<label className="field"><span>试听文本</span><textarea value={editor.payload.sample_text || ""} onChange={(event) => setPayload("sample_text", event.target.value)} /></label><div className="two-fields"><label className="field"><span>语速调整</span><input type="number" min="-50" max="100" value={editor.payload.speech_rate ?? 0} onChange={(event) => setPayload("speech_rate", Number(event.target.value))} /></label><label className="field"><span>音量调整</span><input type="number" min="-50" max="100" value={editor.payload.loudness_rate ?? 0} onChange={(event) => setPayload("loudness_rate", Number(event.target.value))} /></label></div><label className="field file-field"><span>真实样音</span><input type="file" accept="audio/*" onChange={(event) => setEditor({ ...editor, previewFile: event.target.files?.[0] || null })} /><small>没有真实样音时只在管理员待修复区显示。</small></label></>}
    {editor.type === "subtitle" && <div className="template-number-grid"><NumberField label="最少字数" value={editor.payload.min_chars} onChange={(value) => setPayload("min_chars", value)} /><NumberField label="最多字数" value={editor.payload.max_chars} onChange={(value) => setPayload("max_chars", value)} /><NumberField label="字幕字号" value={editor.payload.font_size} onChange={(value) => setPayload("font_size", value)} /><NumberField label="强调比例" value={editor.payload.emphasis_ratio} onChange={(value) => setPayload("emphasis_ratio", value)} /></div>}
    {editor.type === "compose" && <div className="template-number-grid"><NumberField label="字幕字号" value={editor.payload.font_size} onChange={(value) => setPayload("font_size", value)} /><label className="field"><span>配音引擎</span><select value={editor.payload.voice_engine || "windows"} onChange={(event) => setPayload("voice_engine", event.target.value)}><option value="windows">Windows</option><option value="voxcpm">VoxCPM2</option><option value="doubao">豆包</option></select></label></div>}
    {(editor.type === "editing" || editor.type === "video") && <><div className="template-number-grid"><NumberField label="开头时长" value={editor.payload.hook_duration} onChange={(value) => setPayload("hook_duration", value)} /><NumberField label="开头单镜头" value={editor.payload.hook_clip_duration} step={.05} onChange={(value) => setPayload("hook_clip_duration", value)} /><NumberField label="正文最短镜头" value={editor.payload.body_clip_min_duration} step={.1} onChange={(value) => setPayload("body_clip_min_duration", value)} /><NumberField label="正文最长镜头" value={editor.payload.body_clip_max_duration} step={.1} onChange={(value) => setPayload("body_clip_max_duration", value)} /><NumberField label="字幕字号" value={editor.payload.subtitle_font_size} onChange={(value) => setPayload("subtitle_font_size", value)} /><NumberField label="字幕底距" value={editor.payload.subtitle_margin_v} onChange={(value) => setPayload("subtitle_margin_v", value)} /></div><label className="field"><span>分镜顺序，每行一个</span><textarea value={Array.isArray(editor.payload.storyboard) ? editor.payload.storyboard.join("\n") : ""} onChange={(event) => setPayload("storyboard", event.target.value.split("\n").map((item) => item.trim()).filter(Boolean))} /></label><label className="field file-field"><span>模板预览视频</span><input type="file" accept="video/mp4,video/webm,video/quicktime" onChange={(event) => setEditor({ ...editor, previewFile: event.target.files?.[0] || null })} /><small>上传后点击预览会直接播放该视频。</small></label></>}
  </div>;
}

function NumberField({ label, value, step = 1, onChange }: { label: string; value: any; step?: number; onChange: (value: number) => void }) {
  return <label className="field"><span>{label}</span><input type="number" step={step} value={value ?? 0} onChange={(event) => onChange(Number(event.target.value))} /></label>;
}

function typeLabel(value: string) {
  return ({ copy: "文案", voice: "声音", editing: "剪辑", video: "视频", subtitle: "字幕样式", compose: "成片方案" } as Record<string, string>)[value] || "模板";
}
