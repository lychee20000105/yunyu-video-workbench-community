import { api, ApiError } from '../api';
import type { ClipItem, ProjectPatch, TimelineSpec } from '../types';

export function consentIssue(clip: ClipItem, event: string | null, sticker = false, sameEvent = false) {
  const needsHash = sticker || clip.media_role === 'overlay_sticker';
  if (clip.publish_consent === 'denied') return '素材已拒绝公开发布';
  if (!needsHash && !clip.contains_minor && !sameEvent) return '';
  if (!clip.event_id) return '请先在素材库登记拍摄事件';
  if (!event) return '请先绑定工程事件';
  if (clip.event_id !== event || (clip.file_event_id && clip.file_event_id !== event)) return '拍摄事件与工程不一致';
  if (clip.publish_consent !== 'approved') return '尚未取得公开发布许可';
  if (clip.contains_minor && clip.minor_guardian_consent !== 'approved') return '未成年人缺少监护人同意';
  if (needsHash && !clip.redacted_asset_hash?.trim()) return '请先脱敏并登记贴纸的脱敏哈希';
  return '';
}

export function editError(error: unknown) {
  if (error instanceof ApiError && error.code === 'CONSENT_VIOLATION') {
    return `合规拦截 · ${error.message}。请到素材库核对同场事件、公开许可、监护同意及贴纸脱敏哈希。`;
  }
  return error instanceof Error ? error.message : String(error);
}

// The candidate list may be stale by the time the user clicks Apply, redoes
// an insertion or exports a reopened project. Verify the effective permissions.
export async function checkNewFootage(spec: TimelineSpec, patch: ProjectPatch, delivery = false) {
  if (spec.aroll_sources?.length) {
    const ids = new Set(spec.aroll_sources.map(s=>s.clip_id));
    const covers = delivery ? spec.covers.filter(c=>!c.orphaned) : patch.covers ?? [];
    if (covers.some(c=>ids.has(c.clip_id))) throw new ApiError(422,'不能用口播原片作为插镜');
    // Effective ranges, duplicate hashes and cross-event policy are rechecked
    // on every PATCH, history traversal and delivery by the server.
    return;
  }
  if (!spec.aroll_source) return;
  const incoming = delivery ? spec.covers.filter(c => !c.orphaned) : patch.covers?.filter(c =>
    !spec.covers.some(prev => prev.cover_id === c.cover_id && prev.clip_id === c.clip_id &&
      prev.broll_src_in === c.broll_src_in && prev.duration === c.duration &&
      prev.src_in === c.src_in && prev.src_out === c.src_out && prev.anchor_kind === c.anchor_kind &&
      prev.cut_boundary_id === c.cut_boundary_id && prev.offset_before_cut === c.offset_before_cut));
  if (!incoming?.length) return;
  const ids = [...new Set([spec.aroll_source.clip_id, ...incoming.map(c => c.clip_id)])];
  const clips = new Map<string, ClipItem>();
  for (let i = 0; i < ids.length; i += 500) {
    for (const clip of await api.clipsById(ids.slice(i, i + 500))) clips.set(clip.id, clip);
  }
  const source = clips.get(spec.aroll_source.clip_id);
  for (const cover of incoming) {
    const clip = clips.get(cover.clip_id);
    if (!source || !clip || !clip.usable || clip.media_type !== 'video' || clip.media_role !== 'broll_video' ||
        clip.file_id === source.file_id) throw new ApiError(422, '请使用可用的同场补充镜头，不能选择口播原片');
    if (!delivery && !clip.online) throw new ApiError(422, '所选镜头已离线，请重新连接或选择其他镜头');
    const issue = consentIssue(clip, patch.event_id ?? spec.event_id, false, true);
    if (issue) throw new ApiError(422, issue, 'CONSENT_VIOLATION');
  }
}
