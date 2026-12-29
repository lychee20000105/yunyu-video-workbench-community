import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { ApiError } from '../api'
import { scope } from '../store/scope'
import {
  availableAssets, blank, checkVersion, createBoard, editable, fetchBoards,
  MediaChanged, preparePreview, protectOldDraft, readBoard, readSketch, writeBoard, writeId, type BoardSummary, type Draft
} from './bridge'
import type { BoardFields, CanvasAsset, CanvasDocument, CanvasViewProps, Preview } from './types'
import CanvasView from './CanvasView'

type HostProps = {
  leaveRef: RefObject<(() => Promise<void>) | null>
  sketchCache: RefObject<Draft | null>
  checkTarget: () => Promise<void>
  receive: (draft: Draft) => void
}

const issue = (e: unknown) => e instanceof Error ? e.message : '未能完成操作，请稍后重试'
const stale = (e: unknown) => e instanceof ApiError && e.code === 'CANVAS_CONFLICT'
const mediaHint = (d: CanvasDocument | null) => d?.unavailable_clip_ids?.length
  ? '部分素材已失联，仍保留原引用。仅交接标题和口播。' : ''
const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

export default function CanvasHost({ leaveRef, sketchCache, checkTarget, receive }: HostProps) {
  const workspaceId = scope.id
  const rememberKey = 'yy.last.canvas:' + workspaceId
  const [boards, setBoards] = useState<BoardSummary[]>([])
  const [doc, setDoc] = useState<CanvasDocument | null>(null)
  const [assets, setAssets] = useState<CanvasAsset[]>([])
  const [saveState, setSaveState] = useState<CanvasViewProps['saveState']>('clean')
  const [message, setMessage] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const live = useRef(false)
  const current = useRef<CanvasDocument | null>(null)
  const modified = useRef(false)
  const blocked = useRef(false)
  const pending = useRef<{ snapshot: CanvasDocument; id: string } | null>(null)
  const inflight = useRef<Promise<void> | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const action = useRef(false)
  const checked = useRef<{ value: Preview; old: Draft | null } | null>(null)
  const confirmed = useRef<CanvasDocument | null>(null)
  const newIntent = useRef<{ id: string; fields: BoardFields } | null>(null)
  const stillHere = useCallback(() => live.current && scope.active && scope.id === workspaceId, [workspaceId])

  const closePreview = useCallback(() => {
    checked.current = null
    setPreview(null)
  }, [])
  const install = useCallback((item: CanvasDocument) => {
    current.current = item
    confirmed.current = item
    if (item.unavailable_clip_ids?.length) setAssets(list => list.filter(it => !item.unavailable_clip_ids?.includes(it.id)))
    setDoc(item)
    setBoards(rows => [{ id: item.id, revision: item.revision, title: item.title }, ...rows.filter(row => row.id !== item.id)])
    try { sessionStorage.setItem(rememberKey, item.id) } catch { /* 只是恢复选中项的偏好。 */ }
  }, [rememberKey])
  const noteIssue = useCallback((error: unknown) => {
    if (!stillHere()) return
    if (error instanceof MediaChanged) {
      closePreview()
      setAssets(list => list.filter(asset => !error.missing.includes(asset.id)))
    }
    if (stale(error)) {
      blocked.current = true
      setSaveState('conflict')
      closePreview()
    }
    setMessage(issue(error))
  }, [stillHere, closePreview])

  const flush = useCallback(async () => {
    clearTimeout(timer.current)
    if (blocked.current) throw Error('请先处理画布冲突，再离开当前页')
    if (inflight.current) return inflight.current
    if (!modified.current) return
    const drain = async () => {
      setSaveState('saving')
      while (modified.current && current.current) {
        const op = pending.current ?? { snapshot: current.current, id: writeId() }
        pending.current = op
        try {
          const saved = await writeBoard(op.snapshot, op.id)
          if (!stillHere()) throw Error('客户空间已变化')
          pending.current = null
          confirmed.current = saved
          if (op.snapshot === current.current) {
            modified.current = false
            install(saved)
          } else {
            // 请求期间仍在编辑。保留最新字段，用先前回复的修订号继续提交。
            current.current = { ...saved, ...editable(current.current) }
            setDoc(current.current)
          }
        } catch (error) {
          if (error instanceof ApiError && error.status < 500) pending.current = null
          if (!stale(error)) setSaveState('error')
          noteIssue(error)
          throw error
        }
      }
      setSaveState('clean')
      setMessage(mediaHint(current.current))
    }
    inflight.current = drain().finally(() => { inflight.current = null })
    return inflight.current
  }, [stillHere, install, noteIssue])

  const leave = useCallback(async () => {
    if (action.current) throw Error('正在处理画布，请完成后再切换')
    await flush()
  }, [flush])

  useLayoutEffect(() => {
    live.current = true
    leaveRef.current = leave
    const unbind = scope.beforeLeave(leave)
    const guard = (e: BeforeUnloadEvent) => {
      if (modified.current || action.current) {
        e.preventDefault()
        e.returnValue = true
      }
    }
    window.addEventListener('beforeunload', guard)
    return () => {
      live.current = false
      clearTimeout(timer.current)
      unbind()
      if (leaveRef.current === leave) leaveRef.current = null
      window.removeEventListener('beforeunload', guard)
    }
  }, [leaveRef, leave])

  const show = useCallback(async (item: CanvasDocument, cancelled: () => boolean = () => false) => {
    if (item.schema_version !== 1) throw Error('此画布格式较新，请升级后打开')
    let media: CanvasAsset[] = []
    let warning = ''
    try { media = await availableAssets(item) }
    catch { warning = '素材读取暂时失败，文字仍可编辑。请重新载入画布以刷新素材。' }
    if (cancelled() || !stillHere()) return
    modified.current = blocked.current = false
    pending.current = null
    setSaveState('clean')
    setAssets(media)
    setMessage(warning || mediaHint(item))
    closePreview()
    install(item)
  }, [stillHere, install, closePreview])

  useEffect(() => {
    let skip = false
    const load = async () => {
      const rows = await fetchBoards()
      if (skip) return
      setBoards(rows)
      let selected: string | null = null
      try { selected = sessionStorage.getItem(rememberKey) } catch { /* 从最近的画布开始。 */ }
      const row = rows.find(r => r.id === selected) || rows[0]
      if (row) await show(await readBoard(row.id), () => skip)
    }
    void load().catch(e => { if (!skip) noteIssue(e) }).finally(() => { if (!skip) setLoading(false) })
    return () => { skip = true }
  }, [rememberKey, show, noteIssue])

  function run(work: () => Promise<void>) {
    if (!stillHere() || action.current || loading) return
    action.current = true
    setBusy(true)
    void work().catch(noteIssue).finally(() => {
      action.current = false
      if (stillHere()) setBusy(false)
    })
  }
  function update(patch: Partial<BoardFields>) {
    if (!current.current || !stillHere() || action.current) return
    const item = current.current
    const next = { ...item, ...structuredClone(editable({ ...item, ...patch })) }
    if (equal(editable(item), editable(next))) return
    current.current = next
    setDoc(next)
    closePreview()
    modified.current = true
    clearTimeout(timer.current)
    if (blocked.current) return
    setSaveState(inflight.current ? 'saving' : 'dirty')
    timer.current = window.setTimeout(() => { void flush().catch(noteIssue) }, 520)
  }
  function open(id: string, reload = false) {
    run(async () => {
      if (reload) {
        if (inflight.current) await inflight.current.catch(() => undefined)
        if ((modified.current || blocked.current) && !window.confirm('重新载入会放弃本窗口尚未保存的修改，继续吗？')) return
        clearTimeout(timer.current)
      } else await flush()
      await show(await readBoard(id))
    })
  }
  function create(copy = false) {
    run(async () => {
      if (!copy) await flush()
      else {
        clearTimeout(timer.current)
        if (inflight.current) await inflight.current.catch(() => undefined)
      }
      const fields = copy && current.current ? editable(current.current) : blank()
      if (copy) fields.title = Array.from(fields.title).slice(0, 94).join('') + ' · 副本'
      if (!equal(newIntent.current?.fields, fields)) newIntent.current = { id: writeId(), fields }
      const saved = await createBoard(fields, newIntent.current!.id)
      newIntent.current = null
      await show(saved)
    })
  }
  function discardLocal() {
    if (!confirmed.current || action.current || inflight.current || !modified.current || !stillHere()) return
    if (!window.confirm('放弃本机未确认的修改，回到最近一次确认的版本？服务端已接收的内容不会撤销。')) return
    clearTimeout(timer.current)
    pending.current = null
    blocked.current = modified.current = false
    closePreview()
    install(confirmed.current)
    setSaveState('clean')
    setMessage('本机改动已放弃。继续编辑前请重新载入，或切换客户。')
  }
  function onPreview() {
    run(async () => {
      closePreview()
      await flush()
      const item = current.current
      if (!item) return
      await checkTarget()
      const old = readSketch(sketchCache.current)
      const value = await preparePreview(item, old)
      await checkVersion(item)
      if (!stillHere()) return
      checked.current = { old, value }
      setMessage(mediaHint(item))
      setPreview(value)
    })
  }
  function onHandoff() {
    run(async () => {
      const verified = checked.current
      const item = current.current
      if (!verified || !item || modified.current || item.revision !== verified.value.revision) {
        throw Error('交接前请重新核对一遍口播')
      }
      const { old, value } = verified
      await checkTarget()
      await checkVersion(item)
      const fresh = await preparePreview(item, readSketch(sketchCache.current))
      if (!equal(fresh, value) || !equal(old, readSketch(sketchCache.current))) {
        closePreview()
        throw Error('旧稿或口播检查结果已变化，请重新核对')
      }
      const marker = value.oldDraft && old ? await protectOldDraft(item.id, old) : null
      await checkTarget()
      await checkVersion(item)
      if (!stillHere() || checked.current !== verified || !equal(old, readSketch(sketchCache.current))) {
        closePreview()
        throw Error('交接对象已变化，请重新核对')
      }
      receive({ title: value.title, script: value.script })
      if (marker) {
        try { sessionStorage.removeItem(marker) } catch { /* 后续重试仍能按内容核对。 */ }
      }
      closePreview()
    })
  }

  return (
    <div data-testid="canvas-host" style={{ flex: 1, minHeight: 0, minWidth: 0, overflow: 'hidden', position: 'relative' }}>
      {loading ? <p role="status">正在读取画布…</p> : !doc
        ? <div style={{ padding: 40 }}>
            <h2 className="font-serif">灵感画布</h2>
            {message && <p role="alert">{message}</p>}
            <button className="btn btn-primary" data-testid="canvas-create" disabled={busy}
              onClick={() => create()}>新建画布</button>
            {boards.map(row => <button key={row.id} className="btn" disabled={busy}
              onClick={() => open(row.id)}>{row.title}</button>)}
          </div>
        : <CanvasView key={doc.id} workspaceId={workspaceId} boards={boards} document={doc} assets={assets}
            onSelectBoard={id => open(id)} onCreateBoard={() => create()} onSaveAs={() => create(true)}
            onDiscardLocal={discardLocal} update={update} reload={() => open(doc.id, true)} onSave={() => { void flush().catch(noteIssue) }}
            preview={preview} onPreview={onPreview} onClosePreview={closePreview} onHandoff={onHandoff}
            busy={busy} message={message} conflict={blocked.current} saveState={saveState} />}
    </div>
  )
}
