/** 仅供用户界面编辑的数据。新资源从 assets 选择，禁止写回 URL、路径或二进制。 */
export type OpeningId = 'A' | 'B' | 'C'
export type OpeningStyle = '反差悬念' | '结果前置' | '痛点共鸣'

export interface Opening {
  id: OpeningId
  style: OpeningStyle
  text: string
  clip_id: string | null
  refs?: string[]
}

/** 可选画布数据，总量最多 32 KiB UTF-8。保留节点 source、A、B、C 和 body。 */
export interface CanvasExtra {
  nodes?: Array<{
    id: string
    kind: 'note' | 'shot' | 'group' | 'text' | 'asset'
    text: string
    clip_id?: string | null
    refs?: string[]
  }>
  positions?: Record<string, [number, number]>
  links?: Array<{
    source: string
    target: string
    role: 'reference' | 'annotation' | 'input'
  }>
  sequence?: string[]
  viewport?: { x: number; y: number; zoom: number }
}

export interface BoardFields {
  title: string
  brief: string
  body: string
  /** 唯一选用的开场。卡片本体始终按 A、B、C 存放，画面顺序单独保留。 */
  pick: OpeningId
  cards: Opening[]
  extra?: CanvasExtra | null
}

export interface CanvasDocument extends BoardFields {
  unavailable_clip_ids?: string[]
  schema_version: 1
  id: string
  revision: number
}

export interface CanvasAsset {
  id: string
  label: string
  cover: string
  media_type: 'image' | 'video' | 'audio'
  online: boolean
}

export interface Preview {
  title: string
  script: string
  rawScript: string
  estimatedSec: number
  hookTooLong: boolean
  bannedCount: number
  oldDraft: boolean
  revision: number
}

export interface CanvasViewProps {
  boards?: Array<Pick<CanvasDocument, 'id' | 'title' | 'revision'>>
  onSelectBoard?: (id: string) => void
  onCreateBoard?: () => void
  workspaceId: string
  document: CanvasDocument
  saveState: 'clean' | 'dirty' | 'saving' | 'conflict' | 'error'
  assets: CanvasAsset[]
  /** 按顶层字段浅合并。传入 cards 或 extra 时应给完整新值。 */
  update: (patch: Partial<BoardFields>) => void
  reload: () => void
  onSaveAs: () => void
  /** 保存失败且客户被归档时，须明确确认后才允许丢弃本机编辑。 */
  onDiscardLocal?: () => void
  onSave: () => void
  preview: Preview | null
  onPreview: () => void
  onClosePreview: () => void
  /** 仅在用户已核对预览并明确确认后触发。 */
  onHandoff: () => void
  conflict: boolean
  busy: boolean
  message: string
}
