import { useEffect, useRef, useState } from 'react';
import { api, OFFLINE_MEDIA_EVENT } from '../api';
import type { ClipItem, TimelineSpec } from '../types';

function references(spec: TimelineSpec | null) {
  if (!spec) return [];
  if (spec.aroll_source || spec.aroll_sources?.length) return spec.render_segments.map(s => s.clip_id);
  return spec.beats.flatMap(b => [
    b.aroll_clip?.clip_id, ...b.cuts.map(c => c.clip_id),
    ...b.widgets.flatMap(w => [w.clip_id, ...w.clip_ids]),
  ]).filter((id): id is string => !!id);
}

export function OfflineNotice({ timeline }: { timeline: TimelineSpec | null }) {
  const [names, setNames] = useState<string[]>([]);
  const sequence = useRef(0);
  useEffect(() => {
    setNames([]);
    return () => { sequence.current++; };
  }, [timeline?.project_id]);
  useEffect(() => {
    const onOffline = (event: Event) => {
      const explicit = (event as CustomEvent<string[]>).detail;
      const ids = [...new Set(explicit.length ? explicit : references(timeline))];
      // Several media elements can fail together. Only a project change or a
      // dismissal should discard another lookup for the same project.
      const request = sequence.current;
      const lookup = async () => {
        const clips: ClipItem[] = [];
        for (let i = 0; i < ids.length; i += 500) clips.push(...await api.clipsById(ids.slice(i, i + 500)));
        const affected = explicit.length ? clips : clips.filter(c => !c.online);
        const files = affected.map(c => c.relative_path?.split('/').pop() || c.id);
        if (files.length) return files;
        if (clips.length === 1) return [clips[0].relative_path || clips[0].id];
        return explicit.length ? explicit : ['服务未指明离线文件，请核对原片挂载或文件变更'];
      };
      void lookup().catch(() => explicit.length ? explicit : ['无法读取离线文件名']).then(files => {
        if (request === sequence.current) setNames(prev => [...new Set([...prev, ...files])]);
      });
    };
    window.addEventListener(OFFLINE_MEDIA_EVENT, onOffline);
    return () => window.removeEventListener(OFFLINE_MEDIA_EVENT, onOffline);
  }, [timeline]);
  if (!names.length) return null;
  return <div role="status" data-testid="media-offline" style={{
    background: 'var(--status-warn-soft)', color: 'var(--status-warn)', padding: '6px 18px 6px 88px',
    display: 'flex', gap: 12, fontSize: 12, alignItems: 'center',
  }}>
    <strong>素材离线</strong>
    <span title={names.join('、')} style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{names.join('、')}</span>
    <span>当前使用本地缓存继续粗剪，重连 NAS 后可正式导出</span>
    <button className="btn btn-sm" onClick={() => { sequence.current++; setNames([]); }}>关闭</button>
  </div>;
}
