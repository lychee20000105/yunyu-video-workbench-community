import { useCallback, useEffect, useRef, useState } from 'react';
import {liveSource, multi} from './multi';
import {scope} from './scope';
import { api, ApiError } from '../api';
import type { ProjectPatch, TimelineSpec } from '../types';
import { checkNewFootage } from './consent';
import { coverInputs } from './talkingHead';

type Move = 'edit' | 'undo' | 'redo' | 'structure';
type Write = (revision: number) => Promise<TimelineSpec>;
type Entry = {
  started:number;
  run: Write;
  move: Move;
  preview?: TimelineSpec;
  done: (value: TimelineSpec) => void;
  fail: (error: unknown) => void;
};

function snapshot(spec: TimelineSpec, current: TimelineSpec): ProjectPatch {
  const shared = {
    title: spec.title, event_id: spec.event_id,
    bgm_file: spec.bgm_file, bgm_volume: spec.bgm_volume, bgm_ducking: spec.bgm_ducking,
    subtitle_theme: spec.subtitle_theme, subtitle_font_size: spec.subtitle_font_size,
    subtitle_y_percent: spec.subtitle_y_percent,
  };
  if (liveSource(spec)) {
    const display = new Map(current.words.map(w => [w.word_id, w.display_text]));
    const words = spec.words.filter(w => w.display_text !== display.get(w.word_id))
      .map(({ word_id, display_text }) => ({ word_id, display_text }));
    const covers = coverInputs(spec.covers);
    const patch: ProjectPatch = {};
    // An unlock must also be a standalone edit when traversing history.
    for (const key of Object.keys(shared) as (keyof typeof shared)[]) {
      if (shared[key] !== current[key]) Object.assign(patch, { [key]: shared[key] });
    }
    if (multi(spec) && multi(current)) {
      const order=spec.aroll_sources.map(s=>s.source_id);
      if (order.some((id,i)=>id!==current.aroll_sources[i]?.source_id)) patch.source_order=order;
      for (const key of ['widgets','number_confirmations','emphasis_ranges','mix_preset'] as const)
        if (JSON.stringify(spec[key])!==JSON.stringify(current[key])) Object.assign(patch,{[key]:spec[key]});
    }
    if (words.length) patch.words = words;
    if (JSON.stringify(covers) !== JSON.stringify(coverInputs(current.covers))) patch.covers = covers;
    if (JSON.stringify(spec.keep_spans) !== JSON.stringify(current.keep_spans)) patch.keep_spans = spec.keep_spans;
    if (JSON.stringify(spec.user_locks) !== JSON.stringify(current.user_locks)) patch.user_locks = spec.user_locks;
    return patch;
  }
  return {
    ...shared, base_mode: spec.base_mode,
    ...(current.voice_profile_id !== spec.voice_profile_id && { voice_profile_id: spec.voice_profile_id }),
    beat_order: spec.beats.map(b => b.beat_id),
    beats: spec.beats.map(({ beat_id, text, words, audio_version, pause_after, subtitle_style, aroll_clip, cuts, widgets }) =>
      ({ beat_id, text, words, audio_version, pause_after, subtitle_style, aroll_clip, cuts, widgets })),
  };
}

// Only acknowledged changes enter history. Network errors keep the original
// write for explicit retry. A rejected edit cannot block a subsequent unlock.
export class EditorSession {
  conflict: { message: string; rejected: Entry[] } | null = null;
  past: TimelineSpec[] = [];
  future: TimelineSpec[] = [];
  pending: Entry[] = [];
  running: Promise<void> | null = null;
  failure: string | null = null;
  current: TimelineSpec | null = null;

  constructor(private notify: () => void, private saved: (spec: TimelineSpec) => void,
    private allowSupersede?: (count:number) => boolean) {}

  get timeline() {
    return (!this.failure && this.pending.at(-1)?.preview) || this.current;
  }

  async flush() {
    while (this.running) await this.running;
    if (this.failure || this.pending.length) throw new Error(this.failure || '仍有未保存编辑');
    return this.current;
  }

  // Draining the queue and leaving the editor are different operations. A
  // rejected edit has no write in flight, but still belongs to this project.
  async readyToLeave() {
    const spec = await this.flush();
    if (this.conflict) throw new Error('当前编辑有冲突，请重试或明确放弃未保存操作。');
    return spec;
  }

  retryConflict() {
    if (!this.current || !this.conflict || this.pending.length || this.failure) return;
    const {project_id} = this.current;
    const {rejected} = this.conflict;
    this.conflict = null;
    // Never fetch a newer base_revision to force a replay over a different
    // edit. Retain the original closures, including plan idempotency keys.
    return Promise.all(rejected.map(e=>this.write(project_id,e.run,e.preview,e.move)));
  }

  private start() {
    if (this.running || this.failure) return;
    this.running = Promise.resolve().then(async () => {
      while (this.pending.length && this.current) {
        const item = this.pending[0];
        try {
          const previous = this.current;
          const queued = performance.now();
          performance.measure('yunyu.write.queue',{start:item.started,end:queued});
          const spec = await item.run(previous.revision);
          if (spec.project_id !== previous.project_id || spec.revision !== previous.revision + 1) {
            throw new Error('保存响应的工程或版本不匹配');
          }
          if (item.move === 'structure' && !liveSource(previous)) {
            this.past = [];
            this.future = [];
          } else if (item.move === 'undo') {
            this.past.pop();
            this.future.push(previous);
          } else {
            this.past = [...this.past.slice(-19), previous];
            if (item.move === 'redo') this.future.pop();
            else this.future = [];
          }
          this.conflict = null;
          this.current = spec;
          this.pending.shift();
          performance.measure('yunyu.write.'+item.move,{start:item.started,end:performance.now()});
          this.saved(spec);
          item.done(spec);
          this.notify();
        } catch (err) {
          if (err instanceof ApiError && ([400, 409, 422].includes(err.status) || err.code === 'MEDIA_OFFLINE_TRANSIENT')) {
            const rejected = this.pending.splice(0);
            if (err.status === 409) {
              this.conflict = {
                message: `${err.message}。本次编辑未保存，请先解锁或刷新最新工程。`,
                rejected,
              };
            }
            for (const queued of rejected) queued.fail(err);
          } else {
            this.failure = '保存失败，' + (err instanceof Error ? err.message : String(err));
            for (const queued of this.pending) queued.fail(err);
          }
          break;
        }
      }
    }).finally(() => {
      this.running = null;
      if (this.pending.length && !this.failure) this.start();
      this.notify();
    });
  }

  retry() {
    this.failure = null;
    this.start();
    this.notify();
  }

  write(id: string, run: Write, preview?: TimelineSpec, move: Move = 'edit') {
    return new Promise<TimelineSpec>((done, fail) => {
      if (id !== this.current?.project_id || this.failure) return fail(new Error(this.failure || '工程已切换'));
      if (this.conflict && this.allowSupersede && !this.allowSupersede(this.conflict.rejected.length))
        return fail(new Error('已保留冲突操作'));
      this.pending.push({ run, move, preview, done, fail, started:performance.now() });
      this.start();
      this.notify();
    });
  }

  move(direction: 'undo' | 'redo') {
    const target = (direction === 'undo' ? this.past : this.future).at(-1);
    if (!target || !this.current || this.pending.length) return;
    const current = this.current;
    if (multi(target) && multi(current)) {
      const changed=target.aroll_sources.find(s=>current.aroll_sources.some(next=>s.source_id===next.source_id &&
        (next.clip_id!==s.clip_id||next.audio_stream_index!==s.audio_stream_index)));
      if(changed)return this.write(target.project_id,rev=>api.changeSource(target.project_id,rev,changed.source_id,
        changed.clip_id,changed.audio_stream_index),undefined,direction);
    }
    const patch = snapshot(target, current);
    return this.write(target.project_id, async rev => {
      await checkNewFootage(current, patch);
      return api.patchProject(target.project_id, patch, rev);
    }, liveSource(target) ? undefined : target, direction);
  }
}

export function useProjectHistory(onSaved: (spec: TimelineSpec) => void) {
  const [, update] = useState(0);
  const ref = useRef<EditorSession | null>(null);
  const session = ref.current ??= new EditorSession(() => update(n => n + 1), onSaved,
    count=>window.confirm('另行编辑会放弃之前发生冲突的 '+count+' 项未保存操作。确认继续？'));
  const reset = useCallback((next: TimelineSpec | null, discard = false) => {
    if (session.running || ((session.pending.length || session.conflict) && !discard)) throw new Error('请先处理未保存的编辑');
    session.pending = [];
    session.failure = null;
    session.conflict = null;
    session.current = next;
    session.past = [];
    session.future = [];
    update(n => n + 1);
  }, [session]);

  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => {
      if (session.pending.length || session.conflict) {
        event.preventDefault();
        event.returnValue = true;
      }
    };
    window.addEventListener('beforeunload', guard);
    window.flushStudio = async () => {
      try { await session.readyToLeave(); await scope.flush(); return true; } catch { return false; }
    };
    return () => {
      window.removeEventListener('beforeunload', guard);
      delete window.flushStudio;
    };
  }, [session]);
  return {
    timeline: session.timeline, reset, session,
    canUndo: !!session.past.length && !session.pending.length,
    canRedo: !!session.future.length && !session.pending.length,
    saveStatus: session.failure || session.conflict || !session.current ? 'idle' as const :
      session.pending.length ? 'saving' as const : 'saved' as const,
  };
}
