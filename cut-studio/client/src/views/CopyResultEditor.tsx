import { Fragment, useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { ArrowsClockwise, Copy, Plus, Trash, Sparkle } from '@phosphor-icons/react';
import { api } from '../api';
import type { BannedWordHit, CopyBeat, CopyDiagnostics, CopyGenerateResult, CopyTargetSec } from '../types';

interface Props {
  result: CopyGenerateResult;
  target: CopyTargetSec;
  customWords: string;
  clone: boolean;
  busy: boolean;
  canGenerate: boolean;
  ignored: string[];
  onIgnore: (keys: string[]) => void;
  onChange: (result: CopyGenerateResult) => void;
  onGenerate: (action: 'hooks_only' | 'rewrite_beat', index?: number) => void;
  onClean: (value: { key: string; script: string }) => void;
  onCopy: (text: string) => void;
}

function hitId(id: string, hit: BannedWordHit, shift = 0) {
  return JSON.stringify([id, hit.word, hit.start + shift]);
}

function HighlightedLine({ text, hits }: { text: string; hits: BannedWordHit[] }) {
  const chars = Array.from(text);
  let offset = 0;
  return <>{hits.map(hit => {
    const prefix = chars.slice(offset, hit.start).join('');
    offset = hit.end;
    return <Fragment key={hit.start}>{prefix}<mark className="copy-hit">{chars.slice(hit.start, hit.end).join('')}</mark></Fragment>;
  })}{chars.slice(offset).join('')}{'\u200b'}</>;
}

export function CopyResultEditor({
  result, target, customWords, clone, busy, canGenerate, onChange, onGenerate, onCopy, onClean, ignored, onIgnore,
}: Props) {
  const skipped = new Set(ignored);
  const [retry, setRetry] = useState(0);
  const [checked, setChecked] = useState<{ signature: string; report?: CopyDiagnostics; error?: string }>();
  const signature = JSON.stringify([result.beats.map(beat => beat.text), target, customWords]);
  const awaitingFocus = useRef('');
  const listRef = useRef<HTMLDivElement>(null);
  const { beats, hooks, selected_hook_index: selected } = result;
  const hasSpoken = !result.needs_user_story;

  useEffect(() => {
    if (!hasSpoken) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      const [lines, seconds] = JSON.parse(signature) as [string[], CopyTargetSec, string];
      try {
        const report = await api.checkCopy({ beats: lines, target_sec: seconds }, controller.signal);
        if (!controller.signal.aborted) {
          setChecked({ signature, report });
          onClean({ key: JSON.stringify(lines), script: report.clean_script });
        }
      } catch (err) {
        if (!controller.signal.aborted) setChecked({ signature, error: err instanceof Error ? err.message : '体检失败' });
      }
    }, 260);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [signature, retry, hasSpoken, onClean]);

  useEffect(() => {
    if (!awaitingFocus.current) return;
    const editor = listRef.current?.querySelector<HTMLTextAreaElement>(`textarea[data-id="${awaitingFocus.current}"]`);
    editor?.focus();
    awaitingFocus.current = '';
  }, [beats]);

  const current = checked?.signature === signature ? checked : undefined;
  const report = current?.report;
  const allHits = report?.banned_hits || [];
  const activeHits = allHits.filter(hit => beats[hit.beat_index] && !skipped.has(hitId(beats[hit.beat_index].id, hit)));
  const validBody = beats.length >= 2 && beats.every(beat => beat.text.trim()) && hooks.length === 3;
  const canRewrite = !busy && canGenerate && validBody;

  function updateBeats(next: CopyBeat[], selection = selected) {
    const updatedHooks = hooks.map((hook, i) => i === selection && next[0] ? { ...hook, text: next[0].text } : hook);
    onChange({ ...result, beats: next, hooks: updatedHooks, selected_hook_index: selection, clean_script: '' });
  }

  function forgetLine(id: string) {
    const prefix = JSON.stringify([id]).slice(0, -1) + ',';
    if (ignored.some(key => key.startsWith(prefix))) onIgnore(ignored.filter(key => !key.startsWith(prefix)));
  }

  function edit(index: number, text: string) {
    forgetLine(beats[index].id);
    updateBeats(beats.map((beat, i) => i === index ? { ...beat, text } : beat));
  }

  function remove(index: number) {
    forgetLine(beats[index].id);
    const remaining = beats.filter((_, i) => i !== index);
    if (remaining.length && index === 0) remaining[0] = { ...remaining[0], role: '钩子' };
    updateBeats(remaining);
  }

  function selectHook(index: number) {
    const first = { id: beats[0]?.id || crypto.randomUUID(), role: '钩子', visual_hint: beats[0]?.visual_hint || '', text: hooks[index].text };
    forgetLine(first.id);
    updateBeats([first, ...beats.slice(1)], index);
  }

  function addLine() {
    const id = crypto.randomUUID();
    awaitingFocus.current = id;
    updateBeats([...beats, { id, role: beats.length ? '过程' : '钩子', text: '', visual_hint: '' }]);
  }

  function replaceHits() {
    const nextIgnored = new Set<string>();
    const next = beats.map((beat, index) => {
      const hits = allHits.filter(hit => hit.beat_index === index);
      const chars = Array.from(beat.text);
      let start = 0, delta = 0;
      let text = '';
      for (const hit of hits) {
        const skip = skipped.has(hitId(beat.id, hit));
        if (skip) nextIgnored.add(hitId(beat.id, hit, delta));
        const replacement = skip || !hit.suggestion ? chars.slice(hit.start, hit.end).join('') : hit.suggestion;
        text += chars.slice(start, hit.start).join('') + replacement;
        delta += Array.from(replacement).length - (hit.end - hit.start);
        start = hit.end;
      }
      return { ...beat, text: text + chars.slice(start).join('') };
    });
    onIgnore([...nextIgnored]);
    updateBeats(next);
  }

  return <>
    {clone && result.structure_breakdown && <div className="copy-note"><strong>结构拆解</strong><p>{result.structure_breakdown}</p></div>}
    {hasSpoken && <>
      <div className="copy-section-head">
        <h2>黄金开头</h2>
        <button className="btn btn-ghost btn-sm" disabled={!canRewrite} onClick={() => onGenerate('hooks_only')}><ArrowsClockwise />再换 3 个钩子</button>
      </div>
      <div className="copy-hooks">{hooks.map((hook, index) =>
        <button key={hook.style} className="copy-hook" aria-pressed={selected === index} disabled={busy} onClick={() => selectHook(index)}>
          <strong>{hook.style}</strong><span>{hook.text}</span>
        </button>)}</div>
      <div className="copy-section-head"><h2>逐句口播</h2>
        <button className="btn btn-ghost btn-sm" disabled={busy} onClick={addLine}><Plus />新增一句</button>
      </div>
      <div ref={listRef} className="copy-beats">{beats.map((beat, index) => {
        const hits = activeHits.filter(hit => hit.beat_index === index);
        return <motion.article initial={{ opacity: 0, y: 3 }} animate={{ opacity: 1, y: 0 }} key={beat.id} className="copy-beat">
          <div className="copy-beat-main">
            <span className="badge">{beat.role}</span>
            <div className="copy-beat-editor">
              <div aria-hidden="true" className="copy-beat-highlight"><HighlightedLine text={beat.text} hits={hits} /></div>
              <textarea rows={1} data-id={beat.id} className="copy-beat-text" aria-label={`第 ${index + 1} 句口播`}
                disabled={busy} value={beat.text} onChange={e => edit(index, e.target.value)} />
            </div>
            {!!hits.length && <div className="copy-hit-actions">{hits.map(hit =>
              <span key={hit.start}>{hit.word} · {hit.suggestion ? `建议「${hit.suggestion}」` : '请手动改写'}
                <button className="btn btn-ghost btn-sm" disabled={busy} aria-label={`忽略第 ${index + 1} 句中的${hit.word}（位置 ${hit.start + 1}）`}
                  onClick={() => onIgnore([...ignored, hitId(beat.id, hit)])}>忽略</button>
              </span>)}</div>}
          </div>
          <div className="copy-beat-aside">{beat.visual_hint && <small title="镜头建议">{beat.visual_hint}</small>}
            <div className="copy-row"><button className="btn btn-ghost btn-sm" disabled={!canRewrite} aria-label={`AI 重写第 ${index + 1} 句`} onClick={() => onGenerate('rewrite_beat', index)}><Sparkle />AI 重写</button>
              <button className="btn btn-ghost btn-icon" disabled={busy} aria-label={`删除第 ${index + 1} 句`} onClick={() => remove(index)}><Trash /></button></div>
          </div>
        </motion.article>;
      })}</div>

      <div className="copy-diagnostics" aria-live="polite">
        <strong>口播体检</strong>
        {report ? <>
          <span>{report.char_count} 字</span><span>预计 {report.estimated_sec} 秒 / 目标 {target} 秒</span>
          <span>{({ ok: '时长合适', short: '偏短', long: '偏长' })[report.duration_status]}</span>
          <span>违禁词 {activeHits.length} 处</span>
          {report.hook_too_long && <span className="copy-warning">首句 {report.hook_char_count} 字，前 3 秒建议压到 18 字以内</span>}
          <button className="btn btn-sm" disabled={busy || !activeHits.some(hit => hit.suggestion)} onClick={replaceHits}>一键安全替换</button>
        </> : current?.error ? <><span className="copy-error">{current.error}</span><button className="btn btn-sm" onClick={() => { setChecked(undefined); setRetry(i => i + 1); }}>重新体检</button></> : <span>正在体检…</span>}
      </div>
      <details className="copy-fold">
        <summary>推荐标题 &amp; #话题</summary>
        <p>{result.title}</p><p>{result.hashtags.join(' ')}</p>
        <button className="btn btn-sm" onClick={() => onCopy([result.title, result.hashtags.join(' ')].filter(Boolean).join('\n'))}><Copy />复制标题和话题</button>
      </details>
    </>}
  </>;
}
