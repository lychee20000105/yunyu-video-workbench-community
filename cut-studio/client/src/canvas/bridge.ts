import { api, ApiError, clipMediaUrl, requestJson } from '../api'
import { scope } from '../store/scope'
import type { CanvasAsset, CanvasDocument, CanvasViewProps, BoardFields, Preview } from './types'

export type Draft = { title: string; script: string }
export type BoardSummary = NonNullable<CanvasViewProps['boards']>[number]
export const url = '/api/canvas/boards'
export const writeId = () => crypto.randomUUID().replaceAll('-', '')
export const fetchBoards = () => requestJson<BoardSummary[]>(url)
export const readBoard = (id: string) => requestJson<CanvasDocument>(url + '/' + encodeURIComponent(id))
export const createBoard = (fields: BoardFields, request_id: string) =>
  requestJson<CanvasDocument>(url, 'POST', { request_id, fields })
export const writeBoard = (doc: CanvasDocument, request_id: string) =>
  requestJson<CanvasDocument>(url + '/' + encodeURIComponent(doc.id), 'PUT', {
    request_id, base_revision: doc.revision, fields: editable(doc)
  })

export function blank(): BoardFields {
  return {
    title: '未命名画布', brief: '', body: '', pick: 'A', cards: [
      { id: 'A', style: '反差悬念', text: '', clip_id: null },
      { id: 'B', style: '结果前置', text: '', clip_id: null },
      { id: 'C', style: '痛点共鸣', text: '', clip_id: null }
    ]
  }
}

export function editable(doc: BoardFields): BoardFields {
  const { title, brief, body, pick, cards, extra } = doc
  return { title, brief, body, pick, cards, extra }
}

export async function availableAssets(doc: CanvasDocument): Promise<CanvasAsset[]> {
  const clips = await api.listClips({ limit: 36 })
  const known = new Set(clips.map(clip => clip.id))
  const missing = new Set(doc.unavailable_clip_ids)
  const ids = [...new Set([...doc.cards, ...doc.extra?.nodes || []].map(it => it.clip_id)
    .filter((id): id is string => !!id && !known.has(id) && !missing.has(id)))]
  if (ids.length) clips.push(...await api.clipsById(ids))
  return clips.filter(clip => !missing.has(clip.id) && clip.online && !clip.manual_hidden).map(clip => ({
    id: clip.id,
    label: clip.relative_path.split('/').at(-1) || '素材',
    cover: clipMediaUrl(clip.id, 'cover'),
    media_type: clip.media_type,
    online: clip.online
  }))
}

export function readSketch(current: Draft | null): Draft | null {
  if (current) return current
  const raw = sessionStorage.getItem('sketch:' + scope.id)
  if (!raw) return null
  try {
    const value = JSON.parse(raw)
    if (typeof value?.title === 'string' && typeof value?.script === 'string') {
      return { title: value.title, script: value.script }
    }
  } catch { /* 无法识别旧稿时禁止覆盖。 */ }
  throw Error('已有速写板无法读取，请先检查旧稿')
}

/** 仅在上次提交结果未知时核对本客户的最近草稿，标记里不写正文。 */
export async function protectOldDraft(boardId: string, old: Draft) {
  const key = 'yy.canvas.backup.pending:' + scope.id + ':' + boardId
  if (sessionStorage.getItem(key)) {
    const prior = await api.listCopyDrafts()
    if (prior.some(d => d.id && d.source_text === old.script && d.title === old.title)) return key
  }
  sessionStorage.setItem(key, '1')
  const saved = await api.saveCopyDraft({ title: old.title, source_text: old.script })
  if (!saved.id || saved.source_text !== old.script || saved.title !== old.title) {
    throw Error('旧稿备份未能核实，已暂停交接')
  }
  return key
}

export class MediaChanged extends Error {
  constructor(readonly missing: string[]) {
    super('关联素材状态已变化，重新载入后再核对口播')
  }
}

export async function checkVersion(doc: CanvasDocument) {
  const latest = await readBoard(doc.id)
  if (latest.revision !== doc.revision || latest.schema_version !== doc.schema_version) {
    throw new ApiError(409, '另一窗口已经保存，请另存副本或重新载入', 'CANVAS_CONFLICT')
  }
  if (JSON.stringify(latest.unavailable_clip_ids || []) !== JSON.stringify(doc.unavailable_clip_ids || [])) {
    throw new MediaChanged(latest.unavailable_clip_ids || [])
  }
}

export async function preparePreview(doc: CanvasDocument, old: Draft | null): Promise<Preview> {
  const opening = doc.cards.find(it => it.id === doc.pick)?.text.trim()
  if (!opening) throw Error('请先填写选中的开场')
  const head = await api.checkCopy({ text: opening, target_sec: 30, apply_replacements: false })
  if (!head.clean_script.trim() || !head.char_count) throw Error('开场清洗后没有口播文字，请补充一句')
  const rawScript = [opening, doc.body.trim()].filter(Boolean).join('\n')
  const full = await api.checkCopy({ text: rawScript, target_sec: 30, apply_replacements: false })
  if (!full.clean_script.trim()) throw Error('清洗后没有口播文字，请重新编辑')
  return {
    title: doc.title, script: full.clean_script, rawScript,
    estimatedSec: full.estimated_sec, hookTooLong: head.hook_too_long,
    bannedCount: full.banned_hits.length, oldDraft: !!(old?.script || old?.title),
    revision: doc.revision
  }
}
