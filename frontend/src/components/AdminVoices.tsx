import { useEffect, useState } from "react";
import { ArrowClockwise, Cloud, Microphone, PencilSimple, Plus, Trash, UploadSimple, Waveform } from "@phosphor-icons/react";
import { get, post } from "../api";
import { ConfirmDelete, EmptyState, Skeleton, useToast } from "./ui";
import { Modal } from "./Modal";

type VoiceForm = { originalName?: string; name: string; transcript: string; file: File | null };

export function AdminVoices() {
  const { notify } = useToast();
  const [voices, setVoices] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [editor, setEditor] = useState<VoiceForm | null>(null);
  const [deleteVoice, setDeleteVoice] = useState<any>(null);

  const load = async () => {
    setLoading(true);
    try { setVoices(await get<any[]>("/api/voices?include_pending=true")); }
    finally { setLoading(false); }
  };
  useEffect(() => { load().catch((error) => notify(error.message, "error")); }, []);

  const transcribe = async () => {
    if (!editor?.file) return;
    const form = new FormData();
    form.set("file", editor.file);
    setBusy("transcribe");
    try {
      const result = await post<any>("/api/voices/transcribe", form);
      setEditor({ ...editor, transcript: result.transcript || "" });
      notify("样音文字已识别");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const save = async () => {
    if (!editor?.name.trim() || !editor.file && !editor.originalName) return;
    const form = new FormData();
    form.set("name", editor.originalName || editor.name.trim());
    form.set("new_name", editor.name.trim());
    form.set("transcript", editor.transcript.trim());
    if (editor.file) form.set("file", editor.file);
    setBusy("save");
    try {
      if (editor.originalName) await post("/api/voices/update", form);
      else {
        const createForm = new FormData();
        createForm.set("name", editor.name.trim());
        createForm.set("transcript", editor.transcript.trim());
        createForm.set("file", editor.file!);
        await post("/api/voices", createForm);
      }
      setEditor(null);
      await load();
      notify(editor.originalName ? "声音已更新" : "声音样本已保存");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const remove = async () => {
    if (!deleteVoice) return;
    setBusy("delete");
    try { await post("/api/voices/delete", { name: deleteVoice.name, confirm_text: "永久删除" }); setDeleteVoice(null); await load(); notify("声音记录已删除"); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const doubao = async (voice: any, action: "train" | "refresh") => {
    setBusy(`${action}-${voice.name}`);
    try { const result = await post<any>(`/api/doubao/voice-clone/${action}`, { profile: voice.name }); notify(result.message || (action === "train" ? "已提交豆包训练" : "豆包状态已刷新")); await load(); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  return <section className="admin-voices"><div className="section-head"><div><h2>声音样本</h2><p>只有具备真实样音和可用引擎的声音会展示给用户。</p></div><button className="button primary" onClick={() => setEditor({ name: "", transcript: "", file: null })}><Plus />添加声音</button></div>{loading ? <Skeleton lines={5} /> : voices.length ? <div className="admin-voice-list">{voices.map((voice) => <article key={voice.name}><span className="voice-admin-icon"><Waveform /></span><div><strong>{voice.display_name || voice.name}</strong><small>{voice.engine === "doubao" ? "豆包云端复刻" : voice.available ? "本地声音可用" : voice.availability_reason || "待修复"}</small></div>{voice.preview_url ? <audio controls preload="none" src={voice.preview_url} /> : <i className="state-tag draft">缺少样音</i>}<i className={`state-tag ${voice.available ? "published" : "draft"}`}>{voice.available ? "可用" : "待修复"}</i><footer><button className="button tiny" onClick={() => setEditor({ originalName: voice.name, name: voice.display_name || voice.name, transcript: voice.transcript || "", file: null })}><PencilSimple />编辑</button><button className="button tiny" disabled={busy === `train-${voice.name}`} onClick={() => doubao(voice, "train")}><Cloud />提交豆包</button><button className="button tiny" disabled={busy === `refresh-${voice.name}`} onClick={() => doubao(voice, "refresh")}><ArrowClockwise />刷新</button><button className="icon-button danger-ghost" onClick={() => setDeleteVoice(voice)} aria-label="删除声音"><Trash /></button></footer></article>)}</div> : <EmptyState icon={<Microphone />} title="还没有声音样本" description="上传 10-30 秒清晰人声，并填写对应文字。" />}
    {editor && <Modal title={editor.originalName ? "编辑声音" : "添加声音"} onClose={() => setEditor(null)} footer={<><button className="button" onClick={() => setEditor(null)}>取消</button><button className="button primary" onClick={save} disabled={busy === "save" || !editor.name.trim() || !editor.file && !editor.originalName}>保存声音</button></>}><label className="field"><span>声音名称</span><input autoFocus value={editor.name} onChange={(event) => setEditor({ ...editor, name: event.target.value })} /></label><label className="field file-field"><span>参考音频</span><input type="file" accept="audio/*" onChange={(event) => setEditor({ ...editor, file: event.target.files?.[0] || null })} /><small>{editor.originalName ? "留空则继续使用原样音" : "建议 10-30 秒，单人清晰说话"}</small></label>{editor.file && <button className="button" disabled={busy === "transcribe"} onClick={transcribe}><UploadSimple />{busy === "transcribe" ? "正在转写" : "自动识别样音文字"}</button>}<label className="field"><span>样音文字</span><textarea value={editor.transcript} onChange={(event) => setEditor({ ...editor, transcript: event.target.value })} placeholder="必须和参考音频逐字一致" /></label></Modal>}
    <ConfirmDelete open={Boolean(deleteVoice)} itemName={deleteVoice?.display_name || deleteVoice?.name || ""} subject="声音" onClose={() => setDeleteVoice(null)} onConfirm={remove} busy={busy === "delete"} />
  </section>;
}
