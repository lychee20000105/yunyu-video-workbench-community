import type { NumberWarning, TimelineSpec } from '../types';
import {checkedTimeline} from './multi';
import {requestJson} from '../api';

export type SuggestionKind='silence'|'broll'|'emphasis_words'|'widget'|'retake'|'unknown';
interface Common { id:string; safe:boolean; reason:string; label:string }
export type Suggestion = Common & (
  | {kind:'silence'; source_id:string;src_in:number;src_out:number;preselected:boolean}
  | {kind:'broll'; clip_id:string; duration:number}
  | {kind:'emphasis_words'|'retake'; start_word_id:string;end_word_id:string}
  | {kind:'widget'}
  | {kind:'unknown'}
);
export interface Plan {
  plan_id:string; base_revision:number; expires_at:number;
  suggestions:Suggestion[];warnings:NumberWarning[];fallback:string;
}
export interface Selection {plan_id:string; base_revision:number; selected_ids:string[]}
export interface Preview {
  preview_digest:string; diff:{removed_seconds:number;coverage:number;covers:number;emphasis:number;widgets:number};
  skipped:unknown[];timeline:TimelineSpec;
}
export type WriteAction=(run:(revision:number)=>Promise<TimelineSpec>)=>Promise<TimelineSpec>;
export const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const number=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
const identifier=(v:unknown):v is string=>typeof v==='string'&&/^[a-zA-Z0-9_-]{1,128}$/.test(v);
export function decodeSuggestion(raw:unknown):Suggestion {
  const unknown:Suggestion={kind:'unknown',id:'',safe:false,reason:'请更新客户端或重新规划',label:'未知或缺少证据，已停用'};
  if (!record(raw)||!identifier(raw.suggestion_id)||typeof raw.reason!=='string') return unknown;
  const common={id:raw.suggestion_id,reason:raw.reason,safe:raw.safe===true};
  switch(raw.kind){
    case 'silence':
      if (!identifier(raw.source_id)||!number(raw.src_in)||!number(raw.src_out)||raw.src_in<0||raw.src_out<=raw.src_in) return unknown;
      return {...common,kind:raw.kind,source_id:raw.source_id,src_in:raw.src_in,src_out:raw.src_out,preselected:raw.preselected===true,
        label:'收短静音 '+(raw.src_out-raw.src_in).toFixed(2)+' 秒'};
    case 'broll':
      if (!identifier(raw.clip_id)||!number(raw.duration)||raw.duration<1.5||raw.duration>4)return unknown;
      return {...common,kind:raw.kind,clip_id:raw.clip_id,duration:raw.duration,label:'插镜 '+raw.duration.toFixed(2)+' 秒'};
    case 'retake':
    case 'emphasis_words':
      if(!identifier(raw.start_word_id)||!identifier(raw.end_word_id))return unknown;
      return {...common,kind:raw.kind,start_word_id:raw.start_word_id,end_word_id:raw.end_word_id,
        safe:common.safe&&raw.kind==='emphasis_words',label:raw.kind==='retake'?'疑似重录 · 人工对听':'字幕重点'};
    case 'widget':
      if(!identifier(raw.start_word_id)||typeof raw.primary_text!=='string')return unknown;
      return {...common,kind:raw.kind,label:'字卡 · '+raw.primary_text};
    default:return unknown;
  }
}
function numberWarning(v:unknown):v is NumberWarning {
  return record(v)&&v.kind==='number_conflict'&&identifier(v.start_word_id)&&identifier(v.end_word_id)&&
    identifier(v.evidence_hash)&&Array.isArray(v.options)&&v.options.every(n=>typeof n==='string');
}
export function decodePlan(raw:unknown,spec:TimelineSpec):Plan {
  if (!record(raw)||!identifier(raw.plan_id)||raw.project_id!==spec.project_id||raw.base_revision!==spec.revision||
      !number(raw.expires_at)||!Array.isArray(raw.suggestions)||!Array.isArray(raw.warnings)||!raw.warnings.every(numberWarning))
    throw Error('规划与当前工程版本或 2.1 协议不一致');
  const words=spec.mapped_words;
  const anchors=new Map(words.map((word,i)=>[word.word_id,i]));
  const suggestions=raw.suggestions.map(item=>{
    const s=decodeSuggestion(item);
    if (!s.safe || !record(item)) return s;
    const start=typeof item.start_word_id==='string'?anchors.get(item.start_word_id):undefined;
    const end=typeof item.end_word_id==='string'?anchors.get(item.end_word_id):undefined;
    const invalid={...s,safe:false,reason:'原话、原片或区间失效'};
    if (start===undefined || end===undefined || start>end) return invalid;
    const source=words[start].source_id;
    const ref=spec.aroll_sources?.find(ref=>ref.source_id===source);
    if(!ref||words[end].source_id!==source||item.source_id!==undefined&&item.source_id!==source)return invalid;
    if(s.kind==='silence'&&(!ref.single_speaker||ref.transcription_status!=='ready'||s.src_out>ref.duration||
      s.src_in<words[start].src_out || s.src_out>words[end].src_in || s.src_out-s.src_in<.34998||
      !spec.keep_spans.some(p=>p.source_id===source&&p.src_in<s.src_in&&p.src_out>s.src_out)))return invalid;
    if (s.kind==='widget'&&(!item.primary_text||words.slice(start,end+1).map(w=>w.asr_text).join('').trim()!==item.primary_text))return invalid;
    if (s.kind==='broll'&&(!number(item.broll_src_in)||item.broll_src_in<0||spec.aroll_sources?.some(a=>a.clip_id===s.clip_id)))return invalid;
    return s;
  });
  const ids=suggestions.map(s=>s.id).filter(Boolean);
  if(new Set(ids).size!==ids.length)throw Error('建议编号重复，请重新规划');
  return {plan_id:raw.plan_id,base_revision:spec.revision,suggestions,warnings:raw.warnings,
    expires_at:raw.expires_at,fallback:typeof raw.fallback_reason==='string'?raw.fallback_reason:''};
}
export const route=(spec:TimelineSpec)=>'/api/projects/'+encodeURIComponent(spec.project_id)+'/';
export async function previewPlan(spec:TimelineSpec,selection:Selection,signal:AbortSignal) {
  const preview=await requestJson<Preview>(route(spec)+'preview-plan','POST',selection,signal);
  if(!identifier(preview.preview_digest)||!Array.isArray(preview.skipped)||!record(preview.diff)||
    ![preview.diff.removed_seconds,preview.diff.coverage,preview.diff.covers,preview.diff.emphasis,preview.diff.widgets].every(number)
    ||checkedTimeline(preview.timeline).project_id!==spec.project_id) throw Error('预览缺少完整帧表或差异');
  return preview;
}
export async function applyPlan(spec:TimelineSpec,selection:Selection,preview_digest:string,idempotency_key:string) {
  const result=await requestJson<{history_group_id:string;timeline:TimelineSpec}>(route(spec)+'apply-plan','POST',
    {...selection,preview_digest,idempotency_key});
  if(!identifier(result.history_group_id)||checkedTimeline(result.timeline).project_id!==spec.project_id||
     result.timeline.revision!==selection.base_revision+1)throw Error('未收到完整的提交回执');
  return result;
}
