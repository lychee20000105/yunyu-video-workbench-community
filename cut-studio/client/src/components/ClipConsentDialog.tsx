import { useContext, useLayoutEffect, useRef, useState } from 'react';
import { ShieldCheck, X } from '@phosphor-icons/react';
import {CustomerContext} from './WorkspaceMenu';
import { api, clipMediaUrl } from '../api';
import { consentIssue, editError } from '../store/consent';
import type { ClipConsent, ClipItem, MediaRole } from '../types';
import './ClipConsentDialog.css';

const roles: Record<MediaRole, string> = {
  aroll_video: '实拍口播（A-roll）', broll_video: '动态视频（B-roll）',
  kenburns_photo: '运镜照片', overlay_sticker: '好评与收款贴纸图',
};
const publication = { unknown: '未确认', approved: '已获公开许可', denied: '拒绝公开发布' };
type Fields = ClipConsent & { media_role: MediaRole };

export function ClipConsentDialog({ clip, onClose, onSaved, onBatch }: {
  onBatch?:()=>void;
  clip: ClipItem;
  onClose: () => void;
  onSaved: (updated: ClipItem, message: string) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState<Fields>(clip);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const customer=useContext(CustomerContext);
  const video = clip.media_type === 'video';
  const availableRoles: MediaRole[] = video ? ['aroll_video', 'broll_video'] : ['kenburns_photo', 'overlay_sticker'];
  const event = draft.event_id?.trim() || null;
  const current = { ...clip, ...draft, event_id: event, redacted_asset_hash: draft.redacted_asset_hash?.trim() || null };
  const issue = consentIssue(current, event, false, current.media_role === 'broll_video');

  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  // The server returns effective values inherited from the file. Only write
  // changed clip fields so editing a role never copies an inherited consent.
  const fields: (keyof Fields)[] = ['media_role', 'event_id', 'contains_minor',
    'minor_guardian_consent', 'publish_consent', 'redacted_asset_hash'];
  const changed = fields.filter(key => current[key] !== clip[key]);
  const save = async () => {
    if (saving || !changed.length) return;
    setError('');
    setSaving(true);
    try {
      const patch = Object.fromEntries(changed.map(key => [key, current[key]]));
      const updated = await api.updateClipTags(clip.id, patch);
      const inherited = changed.some(key => updated[key] !== current[key]);
      onSaved(updated, inherited ? '已保存，部分标记仍按原文件的登记生效，请复核。' : '已保存素材合规标记');
    } catch (err) {
      setError(editError(err));
      setSaving(false);
    }
  };

  return (
    <dialog className="clip-consent-dialog" aria-labelledby="clip-consent-title" ref={ref}
      data-testid="clip-consent-dialog" onCancel={e => { e.preventDefault(); if (!saving) onClose(); }}
      onDrop={e => { e.preventDefault(); e.stopPropagation(); }} onDragOver={e => { e.preventDefault(); e.stopPropagation(); }}>
      <form onSubmit={e => { e.preventDefault(); void save(); }}>
        <header>
          <h2 className="font-serif" id="clip-consent-title"><ShieldCheck size={20} /> 素材合规标记</h2>
          <button type="button" className="btn btn-icon btn-ghost" disabled={saving}
            aria-label="关闭合规标记" onClick={onClose}><X size={16} /></button>
        </header>
        <div className="consent-source">
          <img src={clipMediaUrl(clip.id)} alt="" />
          <div>
            <strong>{clip.relative_path}</strong>
            {customer&&<small>{customer.name} · 事件 {event||'未登记'}</small>}
            {video && <small>当前镜头 · {clip.in_sec.toFixed(2)} – {clip.out_sec.toFixed(2)} 秒。整片口播需核对全部使用范围。</small>}
          </div>
        </div>
        <fieldset disabled={saving}>
          <label>素材用途
            <select className="select" value={draft.media_role} aria-label="素材用途"
              onChange={e => setDraft({ ...draft, media_role: e.target.value as MediaRole })}>
              {availableRoles.map(role => <option value={role} key={role}>{roles[role]}</option>)}
            </select>
          </label>
          <label>拍摄事件 ID
            <input className="input" maxLength={128} value={draft.event_id ?? ''} placeholder="与工程事件 ID 一致"
              onChange={e => setDraft({ ...draft, event_id: e.target.value })} />
          </label>
          <label>公开发布许可
            <select className="select" value={draft.publish_consent} aria-label="公开发布许可"
              onChange={e => setDraft({ ...draft, publish_consent: e.target.value as ClipConsent['publish_consent'] })}>
              {Object.entries(publication).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
            </select>
          </label>
          <div className="consent-guardian">
            <label><input type="checkbox" checked={draft.contains_minor} onChange={e => setDraft({ ...draft,
              contains_minor: e.target.checked, minor_guardian_consent: e.target.checked
                ? (clip.minor_guardian_consent === 'approved' ? 'approved' : 'unknown') : 'na',
            })} /> 含未成年人</label>
            <select className="select" aria-label="监护人同意" value={draft.minor_guardian_consent}
              disabled={!draft.contains_minor}
              onChange={e => setDraft({ ...draft, minor_guardian_consent: e.target.value as ClipConsent['minor_guardian_consent'] })}>
              {draft.minor_guardian_consent === 'na' && <option value="na">{draft.contains_minor ? '待核对监护人同意' : '监护人同意不适用'}</option>}
              <option value="unknown">监护人同意未确认</option>
              <option value="approved">已获监护人同意</option>
            </select>
          </div>
          <label className="consent-hash">脱敏哈希
            <input className="input font-mono" maxLength={256} value={draft.redacted_asset_hash ?? ''}
              placeholder="填写已脱敏素材的校验值" onChange={e => setDraft({ ...draft, redacted_asset_hash: e.target.value })} />
          </label>
        </fieldset>
        <small>贴纸请先完成实际脱敏，再登记哈希。这里仅更新当前镜头，原文件的拒绝发布或未成年人标记仍生效。</small>
        {issue && <p role="status">{draft.media_role === 'broll_video' ? '用作同场 B-roll' : '使用限制'} · {issue}。可先保存当前标记。</p>}
        {error && <p role="alert">{error}</p>}
        <footer>
          {onBatch&&<button type="button" className="btn" disabled={!!changed.length||saving} onClick={onBatch}>批量准入</button>}
          <button type="button" className="btn" onClick={onClose} disabled={saving}>取消</button>
          <button type="submit" className="btn btn-primary" disabled={saving || !changed.length}>
            {saving ? '保存中…' : '保存合规标记'}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
