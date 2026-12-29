import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowCounterClockwise, ArrowRight, Check, CheckCircle, ClockCounterClockwise, DownloadSimple,
  FilmStrip, FolderOpen, ListChecks, Microphone, MusicNote, Pause, Play, Plus, Queue,
  SlidersHorizontal, SpeakerHigh, SpinnerGap, UploadSimple, VideoCamera, WarningCircle, Waveform,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { get, patch, post, productionEventStream } from "../api";
import { AsyncButton, EmptyState, Skeleton, useToast } from "../components/ui";
import type { TemplateItem, VoiceProfile } from "../types";

type StepId = "script" | "voice" | "materials" | "export";
type TemplateIntent = { type: string; id: string; nonce: number } | null;
type AudioVersion = { filename: string; download_url: string; engine?: string; voice_profile?: string; created_at: string };

type Draft = {
  mode: "single" | "batch";
  active_step: StepId;
  script: string;
  batch_scripts: string[];
  voice_engine: string;
  voice_profile: string;
  voice_volume: number;
  voice_template_id: string;
  editing_template_id: string;
  video_template_id: string;
  audio_versions: AudioVersion[];
  selected_audio: string;
  material_category: string;
  music_enabled: boolean;
  music_file: string;
  music_volume: number;
  auto_audio_mix: boolean;
  asr_engine: string;
  hook_duration: number;
  hook_clip_duration: number;
  body_clip_min_duration: number;
  body_clip_max_duration: number;
  outro_padding: number;
  watermark_text: string;
  watermark_position: string;
  subtitle_font_size: number;
  subtitle_margin_v: number;
  video_result?: any;
  latest_run_id?: string;
};

const DEFAULT_DRAFT: Draft = {
  mode: "single", active_step: "script", script: "", batch_scripts: [], voice_engine: "windows", voice_profile: "", voice_volume: 1,
  voice_template_id: "", editing_template_id: "", video_template_id: "", audio_versions: [], selected_audio: "", material_category: "",
  music_enabled: false, music_file: "", music_volume: .42, auto_audio_mix: true, asr_engine: "auto",
  hook_duration: 4, hook_clip_duration: .5, body_clip_min_duration: 1.8, body_clip_max_duration: 3.2, outro_padding: .35,
  watermark_text: "云屿摄影", watermark_position: "top_right", subtitle_font_size: 68, subtitle_margin_v: 260,
};

const STEPS: { id: StepId; title: string; description: string; icon: typeof ListChecks }[] = [
  { id: "script", title: "确认文案", description: "单条或批量内容", icon: ListChecks },
  { id: "voice", title: "配音试听", description: "选择声音和版本", icon: Microphone },
  { id: "materials", title: "素材与音乐", description: "画面、音乐和混音", icon: MusicNote },
  { id: "export", title: "混剪导出", description: "字幕、节奏和成片", icon: FilmStrip },
];

export function ProductionPage({
  script,
  setScript,
  target,
  accountId,
  templateIntent,
  isAdmin,
  onNavigatePublishing,
}: {
  script: string;
  setScript: (value: string) => void;
  target: "script" | "voice";
  accountId: string;
  templateIntent?: TemplateIntent;
  isAdmin?: boolean;
  onNavigatePublishing?: () => void;
}) {
  const { notify } = useToast();
  const [draft, setDraft] = useState<Draft>(DEFAULT_DRAFT);
  const [loaded, setLoaded] = useState(false);
  const [voices, setVoices] = useState<VoiceProfile[]>([]);
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [categories, setCategories] = useState<any[]>([]);
  const [music, setMusic] = useState<any[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  const [run, setRun] = useState<any>(null);
  const [phaseLabel, setPhaseLabel] = useState("");
  const [runError, setRunError] = useState("");
  const [mixPreview, setMixPreview] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [saveState, setSaveState] = useState<"saved" | "saving" | "error">("saved");
  const streamRef = useRef<EventSource | null>(null);
  const initializedRef = useRef(false);
  const loadSequence = useRef(0);
  const streamSequence = useRef(0);
  const accountQuery = accountId ? `?account_id=${encodeURIComponent(accountId)}` : "";

  const updateDraft = (updates: Partial<Draft>) => setDraft((current) => ({ ...current, ...updates }));
  const selectedAudio = useMemo(() => draft.audio_versions.find((item) => item.filename === draft.selected_audio) || draft.audio_versions[0], [draft.audio_versions, draft.selected_audio]);
  const selectedVoice = voices.find((item) => item.name === draft.voice_profile);
  const voiceTemplates = templates.filter((item) => item.type === "voice" && item.available !== false);
  const editingTemplates = templates.filter((item) => item.type === "editing");
  const videoTemplates = templates.filter((item) => item.type === "video");

  useEffect(() => {
    const sequence = ++loadSequence.current;
    streamSequence.current += 1;
    streamRef.current?.close();
    streamRef.current = null;
    setLoaded(false);
    initializedRef.current = false;
    setRun(null);
    setPhaseLabel("");
    setRunError("");
    setMixPreview(null);
    Promise.all([
      get<any>(`/api/workflow/draft${accountQuery}`),
      get<VoiceProfile[]>("/api/voices"),
      get<TemplateItem[]>("/api/templates"),
      get<any>(`/api/categories${accountQuery}`),
      get<any>(`/api/music${accountQuery}`),
      get<any>(`/api/history?limit=20${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ""}`),
    ]).then(([saved, voiceRows, templateRows, categoryData, musicData, historyData]) => {
      if (sequence !== loadSequence.current) return;
      const restored = { ...DEFAULT_DRAFT, ...(saved.draft || {}) } as Draft;
      restored.audio_versions = Array.isArray(restored.audio_versions) ? restored.audio_versions : [];
      restored.batch_scripts = Array.isArray(restored.batch_scripts) ? restored.batch_scripts : [];
      if (script.trim()) restored.script = script;
      if (target === "voice") restored.active_step = "voice";
      setDraft(restored);
      setScript(restored.script || "");
      setVoices((voiceRows || []).filter((item) => item.status !== "pending"));
      setTemplates(templateRows || []);
      setCategories(Object.entries(categoryData.categories || {}).map(([name, value]) => ({ name, ...(value as any) })));
      setMusic(musicData.files || []);
      setHistory(historyData.records || []);
      setLoaded(true);
      initializedRef.current = true;
      if (restored.latest_run_id) get<any>(`/api/production/runs/${encodeURIComponent(restored.latest_run_id)}${accountQuery}`).then((latest) => {
        if (sequence !== loadSequence.current) return;
        setRun(latest);
        if (["queued", "running"].includes(latest.status)) attachRun(latest);
      }).catch(() => undefined);
    }).catch((error) => {
      if (sequence !== loadSequence.current) return;
      setRunError(error.message);
      setLoaded(true);
    });
    return () => {
      streamSequence.current += 1;
      streamRef.current?.close();
      streamRef.current = null;
    };
  }, [accountId]);

  useEffect(() => {
    if (!loaded || !initializedRef.current) return;
    const timer = window.setTimeout(async () => {
      setSaveState("saving");
      try { await patch("/api/workflow/draft", { account_id: accountId, draft }); setSaveState("saved"); }
      catch { setSaveState("error"); }
    }, 520);
    return () => window.clearTimeout(timer);
  }, [accountId, draft, loaded]);

  useEffect(() => {
    if (!script.trim() || script === draft.script) return;
    updateDraft({ script });
  }, [script]);
  useEffect(() => {
    if (target === "voice" && loaded) updateDraft({ active_step: "voice" });
  }, [target, loaded]);
  useEffect(() => {
    if (!templateIntent?.id) return;
    const key = templateIntent.type === "voice" ? "voice_template_id" : templateIntent.type === "editing" ? "editing_template_id" : "video_template_id";
    const step: StepId = templateIntent.type === "voice" ? "voice" : templateIntent.type === "editing" || templateIntent.type === "video" ? "export" : "script";
    updateDraft({ [key]: templateIntent.id, active_step: step } as Partial<Draft>);
    notify("模板已带入生产工作台");
  }, [templateIntent?.nonce]);

  const attachRun = (nextRun: any) => {
    const sequence = ++streamSequence.current;
    streamRef.current?.close();
    setRun(nextRun);
    setRunError("");
    updateDraft({ latest_run_id: nextRun.id });
    const source = productionEventStream(nextRun.id, 0, accountId);
    streamRef.current = source;
    source.addEventListener("run.started", () => { if (sequence === streamSequence.current) setPhaseLabel("任务已开始"); });
    source.addEventListener("run.phase", (event) => {
      if (sequence !== streamSequence.current) return;
      let data: any = {};
      try { data = JSON.parse((event as MessageEvent).data); } catch { return; }
      setPhaseLabel(String(data.payload?.label || "正在处理"));
      setRun((current: any) => ({ ...current, phase: data.payload?.phase || current?.phase, status: "running" }));
    });
    source.addEventListener("run.completed", async (event) => {
      if (sequence !== streamSequence.current) return;
      source.close();
      let data: any = {};
      try { data = JSON.parse((event as MessageEvent).data); } catch { /* Use an empty result and keep the task status visible. */ }
      const result = data.payload?.result || {};
      setRun((current: any) => ({ ...current, status: "completed", phase: "completed", result }));
      setPhaseLabel("任务已完成");
      if (nextRun.kind === "audio" && result.filename) {
        const version: AudioVersion = { filename: result.filename, download_url: result.download_url, engine: result.engine, voice_profile: result.voice_profile, created_at: new Date().toISOString() };
        setDraft((current) => ({ ...current, audio_versions: [version, ...current.audio_versions.filter((item) => item.filename !== version.filename)].slice(0, 12), selected_audio: version.filename, active_step: "voice" }));
      } else if (nextRun.kind === "video") {
        updateDraft({ video_result: result, active_step: "export" });
        get<any>(`/api/history?limit=20${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ""}`).then((value) => { if (sequence === streamSequence.current) setHistory(value.records || []); }).catch(() => undefined);
      } else if (nextRun.kind === "batch") {
        updateDraft({ video_result: result, active_step: "export" });
      }
      notify("生产任务已完成");
    });
    source.addEventListener("run.failed", (event) => {
      if (sequence !== streamSequence.current) return;
      source.close();
      let data: any = {};
      try { data = JSON.parse((event as MessageEvent).data); } catch { /* Use the fallback message. */ }
      const message = String(data.payload?.message || "任务没有完成");
      setRun((current: any) => ({ ...current, status: "failed", phase: "failed" }));
      setRunError(message);
      setPhaseLabel("");
      notify(message, "error");
    });
    source.onerror = () => { if (sequence === streamSequence.current && source.readyState === EventSource.CONNECTING) setPhaseLabel("连接中断，正在恢复任务状态"); };
  };

  const startProduction = async (kind: "audio" | "video" | "batch") => {
    const scripts = draft.mode === "batch" ? draft.batch_scripts.filter((item) => item.trim()) : [];
    if (kind === "audio" && !draft.script.trim()) return notify("请先准备文案", "error");
    if (kind !== "audio" && draft.mode === "batch" && !scripts.length) return notify("请至少填写一条批量文案", "error");
    if (kind !== "audio" && draft.mode === "single" && !draft.script.trim()) return notify("请先准备文案", "error");
    setBusy(kind);
    try {
      const payload: any = {
        ...draft,
        kind,
        account_id: accountId,
        scripts,
        audio_filename: kind === "video" ? selectedAudio?.filename || "" : "",
      };
      const created = await post<any>("/api/production/runs", payload);
      attachRun(created);
    } catch (error: any) { setRunError(error.message); notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const retry = async () => {
    if (!run?.id) return;
    setBusy("retry");
    try { attachRun(await post(`/api/production/runs/${encodeURIComponent(run.id)}/retry?account_id=${encodeURIComponent(accountId)}`, {})); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const generateMixPreview = async () => {
    if (!selectedAudio) return notify("请先生成并选择配音", "error");
    const form = new FormData();
    form.set("audio_filename", selectedAudio.filename);
    form.set("account_id", accountId);
    form.set("music_enabled", String(draft.music_enabled));
    form.set("music_file", draft.music_file);
    form.set("voice_volume", String(draft.voice_volume));
    form.set("music_volume", String(draft.music_volume));
    form.set("auto_audio_mix", String(draft.auto_audio_mix));
    setBusy("mix");
    try { setMixPreview(await post("/api/audio/mix-preview", form)); notify("混音试听已生成"); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const uploadMaterials = async (files: FileList | null) => {
    if (!files?.length || !draft.material_category) return;
    const form = new FormData();
    form.set("category", draft.material_category);
    form.set("account_id", accountId);
    Array.from(files).forEach((file) => form.append("files", file));
    setBusy("materials");
    try {
      await post("/api/materials", form);
      const data = await get<any>(`/api/categories${accountQuery}`);
      setCategories(Object.entries(data.categories || {}).map(([name, value]) => ({ name, ...(value as any) })));
      notify("素材已上传");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const selectVoice = (voice: VoiceProfile | null) => {
    updateDraft({ voice_engine: voice?.engine || "windows", voice_profile: voice?.name || "", voice_template_id: "" });
  };
  const createPublishTask = () => {
    const result = run?.result || draft.video_result || {};
    window.sessionStorage.setItem("yunyu-publish-draft", JSON.stringify({ title: "云屿短视频", caption: draft.script, video_file: result.filename || result.output_file || "" }));
    onNavigatePublishing?.();
  };

  if (!loaded) return <div className="production-shell panel"><Skeleton lines={8} /></div>;

  const currentStep = draft.active_step;
  const runActive = ["queued", "running"].includes(run?.status);
  return <div className="production-page-v130">
    <header className="production-header"><div><h2>生产工作台</h2><p>每次只处理一步，草稿会自动保存。</p></div><div className={`draft-save-state ${saveState}`}><CheckCircle />{saveState === "saving" ? "正在保存" : saveState === "error" ? "保存失败" : "已保存"}</div></header>
    <div className="production-workbench panel">
      <nav className="production-step-rail" aria-label="生产步骤">{STEPS.map((step, index) => {
        const complete = step.id === "script" ? Boolean(draft.script.trim() || draft.batch_scripts.length) : step.id === "voice" ? Boolean(selectedAudio) : step.id === "materials" ? Boolean(draft.material_category || draft.music_file) : Boolean(draft.video_result || run?.status === "completed" && run?.kind !== "audio");
        return <button key={step.id} className={`${currentStep === step.id ? "active" : ""} ${complete ? "complete" : ""}`} onClick={() => updateDraft({ active_step: step.id })}><span>{complete ? <Check weight="bold" /> : String(index + 1).padStart(2, "0")}</span><step.icon /><div><strong>{step.title}</strong><small>{step.description}</small></div><ArrowRight /></button>;
      })}</nav>

      <main className="production-step-stage">
        <AnimatePresence mode="wait" initial={false}>
          <motion.section key={currentStep} className="production-step-panel" initial={{ opacity: 0, x: 8 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -6 }} transition={{ duration: .18 }}>
            {currentStep === "script" && <ScriptStep draft={draft} updateDraft={(next) => { updateDraft(next); if (typeof next.script === "string") setScript(next.script); }} />}
            {currentStep === "voice" && <VoiceStep draft={draft} voices={voices} templates={voiceTemplates} selectedAudio={selectedAudio} selectedVoice={selectedVoice} updateDraft={updateDraft} selectVoice={selectVoice} start={() => startProduction("audio")} busy={busy === "audio"} />}
            {currentStep === "materials" && <MaterialsStep draft={draft} categories={categories} music={music} selectedAudio={selectedAudio} mixPreview={mixPreview} updateDraft={updateDraft} generateMixPreview={generateMixPreview} uploadMaterials={uploadMaterials} busy={busy} isAdmin={Boolean(isAdmin)} accountId={accountId} />}
            {currentStep === "export" && <ExportStep draft={draft} templates={[...editingTemplates, ...videoTemplates]} run={run} runActive={runActive} phaseLabel={phaseLabel} runError={runError} history={history} updateDraft={updateDraft} start={() => startProduction(draft.mode === "batch" ? "batch" : "video")} retry={retry} busy={busy} createPublishTask={createPublishTask} />}
          </motion.section>
        </AnimatePresence>
        <footer className="production-step-footer"><span>{STEPS.find((step) => step.id === currentStep)?.description}</span><div>{currentStep !== "script" && <button className="button" onClick={() => updateDraft({ active_step: STEPS[Math.max(0, STEPS.findIndex((step) => step.id === currentStep) - 1)].id })}>上一步</button>}{currentStep !== "export" && <button className="button primary" onClick={() => updateDraft({ active_step: STEPS[Math.min(STEPS.length - 1, STEPS.findIndex((step) => step.id === currentStep) + 1)].id })}>下一步<ArrowRight /></button>}</div></footer>
      </main>
    </div>
  </div>;
}

function StepHeading({ title, description, badge }: { title: string; description: string; badge?: string }) {
  return <div className="step-heading"><div><h2>{title}</h2><p>{description}</p></div>{badge && <span className="result-badge">{badge}</span>}</div>;
}

function ScriptStep({ draft, updateDraft }: { draft: Draft; updateDraft: (value: Partial<Draft>) => void }) {
  const batchText = draft.batch_scripts.join("\n---\n");
  return <><StepHeading title="先把内容确认清楚" description="单条适合日常制作，批量会复用后续声音、素材和混剪设置。" badge={draft.mode === "single" ? `${draft.script.length} 字` : `${draft.batch_scripts.length} 条`} /><div className="mode-segmented"><button className={draft.mode === "single" ? "active" : ""} onClick={() => updateDraft({ mode: "single" })}>单条生产</button><button className={draft.mode === "batch" ? "active" : ""} onClick={() => updateDraft({ mode: "batch" })}>批量生产</button></div>{draft.mode === "single" ? <label className="field production-script-field"><span>当前文案</span><textarea value={draft.script} onChange={(event) => updateDraft({ script: event.target.value })} placeholder="从智能创作采用，或直接粘贴文案" /></label> : <label className="field production-script-field"><span>批量文案，每条用一行“---”分隔</span><textarea value={batchText} onChange={(event) => updateDraft({ batch_scripts: event.target.value.split(/\n---\n/g).map((item) => item.trim()).filter(Boolean) })} placeholder="第一条文案\n---\n第二条文案" /></label>}<div className="step-tip"><ListChecks /><div><strong>系统会保留当前输入</strong><p>切换页面或重启客户端后，可以从这一步继续。</p></div></div></>;
}

function VoiceStep({ draft, voices, templates, selectedAudio, selectedVoice, updateDraft, selectVoice, start, busy }: any) {
  return <><StepHeading title="选声音，再生成试听版本" description="真实克隆声音提供原声样音。每次生成都会保留一个可切换版本。" badge={draft.audio_versions.length ? `${draft.audio_versions.length} 个版本` : "未生成"} />
    <div className="voice-step-toolbar"><label className="field"><span>声音模板</span><select value={draft.voice_template_id} onChange={(event) => updateDraft({ voice_template_id: event.target.value, voice_profile: "" })}><option value="">不使用模板</option>{templates.map((item: TemplateItem) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><label className="field"><span>人声音量</span><input type="range" min="0.5" max="1.5" step="0.05" value={draft.voice_volume} onChange={(event) => updateDraft({ voice_volume: Number(event.target.value) })} /></label></div>
    <div className="voice-library"><button className={`voice-row ${!draft.voice_profile && !draft.voice_template_id ? "active" : ""}`} onClick={() => selectVoice(null)}><span><SpeakerHigh /></span><div><strong>系统可靠声音</strong><small>本机直接可用，生成后试听</small></div><i className="state-tag published">可用</i></button>{voices.map((voice: VoiceProfile) => <div className={`voice-row ${draft.voice_profile === voice.name ? "active" : ""}`} key={voice.name}><button className="voice-select" onClick={() => selectVoice(voice)}><span><Waveform /></span><div><strong>{voice.display_name || voice.name}</strong><small>{voice.engine === "doubao" ? "豆包云端复刻" : "本地克隆声音"}</small></div><i className="state-tag published">可用</i></button>{voice.preview_url && <audio controls preload="none" src={voice.preview_url} aria-label={`${voice.display_name || voice.name} 原声试听`} />}</div>)}</div>
    {selectedVoice?.preview_url && <div className="selected-voice-preview"><span>已选原声</span><audio controls src={selectedVoice.preview_url} /></div>}
    <AsyncButton className="button primary production-primary" busy={busy} busyLabel="任务正在排队" onClick={start} disabled={!draft.script.trim()}><Microphone weight="fill" />生成一个配音版本</AsyncButton>
    {draft.audio_versions.length ? <div className="audio-version-layout"><div className="audio-version-list">{draft.audio_versions.map((version: AudioVersion, index: number) => <button key={version.filename} className={draft.selected_audio === version.filename || !draft.selected_audio && index === 0 ? "active" : ""} onClick={() => updateDraft({ selected_audio: version.filename })}><span>版本 {draft.audio_versions.length - index}</span><small>{version.voice_profile || version.engine || "系统声音"}</small></button>)}</div>{selectedAudio && <div className="audio-version-player"><div><CheckCircle weight="fill" /><span><strong>当前选定版本</strong><small>{selectedAudio.filename}</small></span></div><audio controls src={selectedAudio.download_url} /><a className="button" href={selectedAudio.download_url} download><DownloadSimple />导出音频</a></div>}</div> : <EmptyState compact icon={<Waveform />} title="还没有试听版本" description="选择声音后生成，版本会自动保留。" />}
  </>;
}

function MaterialsStep({ draft, categories, music, selectedAudio, mixPreview, updateDraft, generateMixPreview, uploadMaterials, busy, isAdmin, accountId }: any) {
  const selectedCategory = categories.find((item: any) => item.name === draft.material_category);
  return <><StepHeading title="确认画面素材和背景音乐" description="系统按素材分类匹配画面，音乐只在启用后加入成片。" badge={`${categories.reduce((sum: number, item: any) => sum + Number(item.count || 0), 0)} 个素材`} />
    <div className="materials-grid"><section><div className="mini-section-head"><span><FolderOpen />素材分类</span><small>{selectedCategory?.count || 0} 个可用</small></div><div className="category-choice">{categories.map((item: any) => <button key={item.name} className={draft.material_category === item.name ? "active" : ""} onClick={() => updateDraft({ material_category: item.name })}><span>{item.name}</span><b>{item.count || 0}</b></button>)}</div>{!categories.length && <EmptyState compact icon={<FolderOpen />} title="素材库还是空的" description="管理员上传素材后，这里会自动按分类显示。" />}{isAdmin && <label className={`button material-upload ${!draft.material_category ? "disabled" : ""}`}><UploadSimple />上传到当前分类<input type="file" multiple accept="video/*" disabled={!draft.material_category || busy === "materials"} onChange={(event) => uploadMaterials(event.target.files)} /></label>}</section>
      <section><div className="mini-section-head"><span><MusicNote />背景音乐</span><label className="toggle-line"><input type="checkbox" checked={draft.music_enabled} onChange={(event) => updateDraft({ music_enabled: event.target.checked })} />启用</label></div><label className="field"><span>音乐文件</span><select value={draft.music_file} disabled={!draft.music_enabled} onChange={(event) => updateDraft({ music_file: event.target.value })}><option value="">不使用音乐</option>{music.map((item: any) => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label>{draft.music_file && <audio controls preload="metadata" src={`/api/music/file/${encodeURIComponent(draft.music_file)}?account_id=${encodeURIComponent(accountId || "")}`} />}<label className="field"><span>音乐音量 {Math.round(draft.music_volume * 100)}%</span><input type="range" min="0" max="1" step="0.05" value={draft.music_volume} onChange={(event) => updateDraft({ music_volume: Number(event.target.value) })} /></label><label className="toggle-setting"><span><strong>自动平衡人声</strong><small>说话时压低背景音乐</small></span><input type="checkbox" checked={draft.auto_audio_mix} onChange={(event) => updateDraft({ auto_audio_mix: event.target.checked })} /></label><AsyncButton className="button" busy={busy === "mix"} busyLabel="正在生成" disabled={!selectedAudio} onClick={generateMixPreview}><Play />生成混音试听</AsyncButton>{mixPreview && <audio controls autoPlay src={mixPreview.download_url} />}</section></div>
  </>;
}

function ExportStep({ draft, templates, run, runActive, phaseLabel, runError, history, updateDraft, start, retry, busy, createPublishTask }: any) {
  const result = run?.result || draft.video_result || {};
  return <><StepHeading title="检查混剪设置并导出" description="任务会按真实阶段更新，无法计算时只显示当前处理环节和耗时。" badge={runActive ? "处理中" : result.download_url || result.results ? "已完成" : "待生成"} />
    <div className="export-layout"><section className="render-settings"><div className="template-two-col"><label className="field"><span>剪辑模板</span><select value={draft.editing_template_id} onChange={(event) => updateDraft({ editing_template_id: event.target.value })}><option value="">默认节奏</option>{templates.filter((item: TemplateItem) => item.type === "editing").map((item: TemplateItem) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><label className="field"><span>视频模板</span><select value={draft.video_template_id} onChange={(event) => updateDraft({ video_template_id: event.target.value })}><option value="">默认结构</option>{templates.filter((item: TemplateItem) => item.type === "video").map((item: TemplateItem) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label></div><div className="settings-compact-grid"><label className="field"><span>开头快切时长</span><input type="number" min="0" max="12" step=".5" value={draft.hook_duration} onChange={(event) => updateDraft({ hook_duration: Number(event.target.value) })} /></label><label className="field"><span>开头单镜头</span><input type="number" min=".35" max="2" step=".05" value={draft.hook_clip_duration} onChange={(event) => updateDraft({ hook_clip_duration: Number(event.target.value) })} /></label><label className="field"><span>字幕字号</span><input type="number" min="48" max="86" value={draft.subtitle_font_size} onChange={(event) => updateDraft({ subtitle_font_size: Number(event.target.value) })} /></label><label className="field"><span>声音时间轴</span><select value={draft.asr_engine} onChange={(event) => updateDraft({ asr_engine: event.target.value })}><option value="auto">自动</option><option value="funasr">本地识别</option><option value="disabled">关闭</option></select></label></div><label className="field"><span>水印文字</span><input value={draft.watermark_text} onChange={(event) => updateDraft({ watermark_text: event.target.value })} /></label><AsyncButton className="button primary production-primary" busy={runActive || busy === "video" || busy === "batch"} busyLabel={phaseLabel || "任务正在处理"} onClick={start}><VideoCamera weight="fill" />{draft.mode === "batch" ? `开始批量生成 ${draft.batch_scripts.length} 条` : "生成短视频"}</AsyncButton></section>
      <section className="run-result-panel">{runActive ? <div className="real-phase"><span className="phase-icon"><SpinnerGap className="spin" /></span><div><strong>{phaseLabel || "任务已进入队列"}</strong><p>可以切换页面，任务会在后台继续。</p></div><div className="phase-history"><span className={phaseDone(run?.phase, "voice") ? "done" : ""}>配音</span><span className={phaseDone(run?.phase, "timeline") ? "done" : ""}>时间轴</span><span className={phaseDone(run?.phase, "materials") ? "done" : ""}>素材匹配</span><span className={phaseDone(run?.phase, "rendering") ? "done" : ""}>渲染</span></div></div> : run?.status === "failed" ? <div className="run-failed"><WarningCircle /><div><strong>任务没有完成</strong><p>{runError || run.error_text}</p></div><AsyncButton className="button" busy={busy === "retry"} onClick={retry}><ArrowCounterClockwise />重试</AsyncButton></div> : result.download_url ? <div className="video-result"><video controls src={result.download_url} /><div><a className="button primary" href={result.download_url} download><DownloadSimple />下载成片</a><button className="button" onClick={start}><ArrowCounterClockwise />重新生成</button><button className="button" onClick={createPublishTask}><PaperPlaneTiltIcon />创建发布任务</button></div></div> : result.results ? <div className="batch-results"><strong>批量任务完成 {result.completed || 0}/{result.total || 0}</strong>{result.results.map((item: any, index: number) => <article key={index}><span>{item.ok ? <CheckCircle /> : <WarningCircle />}</span><div><strong>第 {index + 1} 条</strong><small>{item.ok ? item.filename || "已生成" : item.error}</small></div>{item.download_url && <a href={item.download_url} download><DownloadSimple /></a>}</article>)}</div> : <EmptyState icon={<FilmStrip />} title="还没有成片" description="确认左侧设置后开始生成，结果会留在成片历史中。" />}</section></div>
    <details className="production-history"><summary><ClockCounterClockwise />成片历史 <span>{history.length} 条</span></summary><div>{history.slice(0, 8).map((item: any) => <article key={item.output_file}><div><strong>{item.summary || item.output_file}</strong><small>{item.created_at || "历史成片"}</small></div><a className="button tiny" href={item.download_url} download><DownloadSimple />下载</a></article>)}</div></details>
  </>;
}

function PaperPlaneTiltIcon() { return <Queue />; }

function phaseDone(current: string, target: string) {
  const order = ["starting", "queued", "voice", "timeline", "materials", "rendering", "completed"];
  return order.indexOf(current) >= order.indexOf(target);
}
