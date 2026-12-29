import {textCard} from '../store/card';
import { useMemo, useState } from 'react';
import type { NumberWarning, TimelineSpec, WordToken, ProjectPatch } from '../types';
import './NumberReview.css';

const digits = '[0-9０-９一二三四五六七八九十百千万亿两零〇]+';
const value = `(?:[0-9０-９]{1,3}(?:,[0-9０-９]{3})+|${digits})(?:[点.]${digits})?`;
const numberPattern = new RegExp(
  `(?:${digits}年)?${digits}月${digits}[日号]?|[0-9]{2,4}[-/][0-9]{1,2}[-/][0-9]{1,2}|` +
  `(?:[¥￥$]|人民币|第)?${value}(?:个工作日|天|晚|元|块钱?|美金|人民币|日|号|月|年|张|次|套|单)?`, 'g',
);
const correction = /不对|说错|应该是|更正|改成|口误|^vs\.?$/i;
const noWarnings: NumberWarning[] = [];

function unit(text: string) {
  if (/^[¥￥$]|元|块|美金|人民币/.test(text)) return '金额';
  if (/[年月日号/-]/.test(text) && !text.endsWith('工作日')) return '日期';
  if (text.startsWith('第')) return '序号';
  return text.match(/个工作日|天|晚|张|次|套|单/)?.[0] ?? '数字';
}

// Match whole phrases even when the recognizer splits 十 / 三 / 天. Offsets
// here index transcript characters only, never source or output time.
function readNumbers(words: WordToken[], field: 'display_text' | 'asr_text') {
  let length = 0;
  const parts = words.map(w => w[field].replace(/\s/g, ''));
  const ends = parts.map(part => length += part.length);
  const text = parts.join('');
  let cursor = 0;
  const owner = (offset: number) => {
    while (ends[cursor] <= offset) cursor++;
    return cursor;
  };
  const numbers = Array.from(text.matchAll(numberPattern), match => ({
    value: match[0], unit: unit(match[0]), index: match.index,
    start: owner(match.index), end: owner(match.index + match[0].length - 1),
  }));
  return { numbers, text };
}

function conflicts(words: WordToken[], warnings: NumberWarning[]) {
  const marked = words.map(w => w.protected_flags.includes('number_conflict'));
  const index = new Map(words.map((w, i) => [w.word_id, i]));
  for (const warning of warnings) {
    const start = index.get(warning.start_word_id);
    const end = index.get(warning.end_word_id);
    if (start !== undefined && end !== undefined) marked.fill(true, start, end + 1);
  }

  const display = readNumbers(words, 'display_text');
  const edited = words.some(w => w.display_text !== w.asr_text);
  const original = edited ? readNumbers(words, 'asr_text') : display;
  // A correction may introduce a conflict before a new planning request.
  const previous = new Map<string, typeof display.numbers[number]>();
  for (const n of display.numbers) {
    const last = previous.get(n.unit);
    if (last && last.value !== n.value) {
      const gap = display.text.slice(last.index + last.value.length, n.index);
      if (gap.length <= 36 && correction.test(gap)) marked.fill(true, last.start, n.end + 1);
    }
    previous.set(n.unit, n);
  }
  if (edited) {
    const key = (n: typeof display.numbers[number]) => `${n.start}-${n.end}-${n.value}`;
    const unchanged = new Set(original.numbers.map(key));
    const displayed = new Set(display.numbers.map(key));
    for (const n of [...display.numbers, ...original.numbers]) {
      if (unchanged.has(key(n)) && displayed.has(key(n))) continue;
      if (n.unit !== '数字' || words[n.start].protected_flags.length || /[0-9０-９]/.test(n.value)) {
        marked.fill(true, n.start, n.end + 1);
      }
    }
  }

  const groups = [];
  const sources = (edited ? [display, original] : [display]).map(({ numbers }) => ({ numbers, cursor: 0 }));
  for (let i = 0; i < marked.length; i++) {
    if (!marked[i]) continue;
    const start = i;
    while (marked[i + 1]) i++;
    const selected = words.slice(start, i + 1);
    const context = selected.map(w => w.display_text).join('');
    const options = new Map<string, Set<string>>();
    for (const source of sources) {
      while (source.numbers[source.cursor]?.start <= i) {
        const n = source.numbers[source.cursor++];
        if (n.end < start) continue;
        const values = options.get(n.unit) ?? new Set<string>();
        values.add(n.value);
        options.set(n.unit, values);
      }
    }
    const disputed = [...options].filter(([, values]) => values.size > 1);
    for (const [kind, values] of disputed.length ? disputed : options) {
      groups.push({ id: words[start].word_id, kind, context, values: [...values] });
    }
  }
  return groups;
}

// Mode B accepts no beat widgets. Supply the confirmed number as a standalone
// static card without changing the source dialogue or the rendered timeline.
function numberCard(value: string) {
  const safe = value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
  const font = Math.min(116, Math.floor(790 / Math.max(1, Array.from(value).length)));
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="960" height="240" viewBox="0 0 960 240">
    <rect x="8" y="8" width="944" height="224" rx="48" fill="#17231f"/>
    <path d="M60 80V160M900 80V160" stroke="#f2b757" stroke-width="10" stroke-linecap="round"/>
    <text x="480" y="120" dy=".35em" text-anchor="middle" font-family="PingFang SC, sans-serif"
      font-size="${font}" font-weight="700" fill="#fff8e9">${safe}</text>
  </svg>`;
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
}

function ReviewForm({ groups }: { groups: ReturnType<typeof conflicts> }) {
  const [selected, setSelected] = useState<Record<number, string>>({});
  const [generated, setGenerated] = useState(false);
  const [copyStatus, setCopyStatus] = useState('');
  const remaining = groups.filter((group, i) => !group.values.includes(selected[i])).length;
  const copy = groups.map((_, i) => selected[i]).join('\n');

  return (
    <section className="number-review" aria-label="数字冲突复核">
      <div className="number-review-title">
        <strong>数字冲突 · {remaining ? `待复核 ${remaining} 处` : '已确认'}</strong>
        <button type="button" className="btn btn-sm" disabled={remaining > 0}
          data-testid="number-generate" onClick={() => setGenerated(true)}>生成数字字卡</button>
      </div>
      {groups.map((group, i) => (
        <fieldset key={i}>
          <legend title={group.context}>{group.context || group.kind}</legend>
          {group.values.map(option => (
            <label key={option}>
              <input type="radio" name={`number-review-${i}`} checked={selected[i] === option}
                onChange={() => {
                  setSelected(prev => ({ ...prev, [i]: option }));
                  setGenerated(false);
                  setCopyStatus('');
                }} />
              保留 {option}
            </label>
          ))}
        </fieldset>
      ))}
      {generated && (
        <div className="number-review-preview">
          {groups.map((_, i) => {
            const src = numberCard(selected[i]);
            return <a key={i} className="number-card" download={`口播数字字卡-${i + 1}.svg`} href={src}>
              <img alt={selected[i]} src={src} />保存 SVG 字卡
            </a>;
          })}
          <button type="button" className="btn btn-sm" onClick={async () => {
            try { await navigator.clipboard.writeText(copy); setCopyStatus('已复制'); }
            catch { setCopyStatus('请选中文案手动复制'); }
          }}>复制文案</button>
          <span role="status">{copyStatus}</span>
        </div>
      )}
      <small>字卡可单独保存为 SVG，不改原声，不写入工程或成片。</small>
    </section>
  );
}

export function NumberReview({ timeline, warnings,onSave,seek,disabled }: {
  timeline: TimelineSpec;warnings:NumberWarning[];onSave?:(patch:ProjectPatch)=>Promise<TimelineSpec|undefined>;
  seek?:(sec:number,until?:number)=>void;disabled?:boolean;
}) {
  const alerts = warnings.length ? warnings : noWarnings;
  const groups = useMemo(() => conflicts(timeline.mapped_words, alerts), [timeline.mapped_words, alerts]);
  const confirmations=timeline.number_confirmations??[];
  const [choices,setChoices]=useState<Record<string,string>>({});
  return <>
    {groups.length>0 && <ReviewForm key={JSON.stringify([timeline.project_id, groups])} groups={groups}/>}
    {onSave&&warnings.map(w=>{
      const hash=w.evidence_hash;
      if(!hash||!w.options)return null;
      const accepted=confirmations.find(c=>c.evidence_hash===hash);
      const choice=choices[hash]??accepted?.value;
      return <section className="number-review" key={hash}>
        <strong>数字证据 · {accepted?'已确认 '+accepted.value:'待核对，原话变化后需重新确认'}</strong>
        <div className="th-line">
          {[w.start_word_id,w.end_word_id].map((id,i)=>{
            const word=timeline.mapped_words.find(s=>s.word_id===id);
            return <button key={i} disabled={!word} className="btn btn-sm" onClick={()=>{
              if(word)seek?.(Math.max(0,word.out_start_f/30-1),Math.min(timeline.duration,word.out_end_f/30+1));
            }}>听第 {i+1} 处</button>;
          })}
          {w.options.map(value=><label key={value}><input type="radio" name={hash} checked={choice===value}
            onChange={()=>setChoices({...choices,[hash]:value})}/>{value}</label>)}
          <button className="btn btn-sm" disabled={disabled||!choice||accepted?.value===choice} onClick={()=>
            void onSave({number_confirmations:[...confirmations.filter(c=>c.evidence_hash!==hash),
              {start_word_id:w.start_word_id,end_word_id:w.end_word_id,evidence_hash:hash,value:choice}]})}>确认数字</button>
        </div>
      </section>;
    })}
    {onSave&&confirmations.map(c=>{
      const word=timeline.mapped_words.find(w=>w.word_id===c.start_word_id);
      return <button key={c.evidence_hash} className="btn btn-sm" disabled={disabled||!word}
        onClick={()=>word&&void onSave({widgets:[...timeline.widgets??[],textCard('key_stat_callout',c.value,word)]})}>
        已确认 {c.value} · 加入成片
      </button>;
    })}
  </>;
}
