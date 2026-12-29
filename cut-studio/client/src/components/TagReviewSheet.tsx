import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  Check,
  CheckCircle,
  MagnifyingGlassPlus,
  Sparkle,
  Tag,
  X,
} from '@phosphor-icons/react';
import { api, clipMediaUrl } from '../api';
import type { ClipItem, ReviewCandidate } from '../types';

interface TagReviewSheetProps {
  open: boolean;
  reviewCounts: Record<string, number>;
  initialTag?: string | null;
  clips?: ClipItem[];
  disableEscape?: boolean;
  onInspectClip?: (clip: ClipItem, rect: DOMRect | null) => void;
  onBatch?: ()=>void;
  onClose: () => void;
  onSubmitted: (tag: string, savedCount: number) => void;
}

function formatCandidateRelevance(score: number): string {
  const pct = Math.round(score * 100);
  if (pct <= 0) return '待确认候选';
  return `相关度 ${Math.min(99, pct)}%`;
}

function candidateToFallbackClip(item: ReviewCandidate): ClipItem {
  return {
    id: item.clip_id,
    file_id: item.clip_id,
    root_id: '',
    path: '',
    relative_path: item.caption || item.clip_id,
    event: '',
    event_id: null,
    publish_consent: 'unknown',
    contains_minor: false,
    minor_guardian_consent: 'na',
    redacted_asset_hash: null,
    media_type: item.media_role === 'aroll_video' || item.media_role === 'broll_video' ? 'video' : 'image',
    media_role: item.media_role,
    media_role_source: 'auto',
    in_sec: 0,
    out_sec: 0,
    caption: item.caption,
    ocr_text: item.ocr_text,
    open_tags: [],
    tags: item.tag ? [item.tag] : [],
    tag_details: [],
    domain_group: item.domain_group,
    subject_x: 0.5,
    usable: true,
    duration: 0,
    width: 0,
    height: 0,
    fps: 0,
    shot_at: null,
    online: true,
    score: item.score,
  };
}

export function TagReviewSheet({
  open,
  reviewCounts,
  initialTag,
  clips = [],
  disableEscape = false,
  onInspectClip,
  onBatch, onClose,
  onSubmitted,
}: TagReviewSheetProps) {
  const tags = Object.entries(reviewCounts)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);

  const [activeTag, setActiveTag] = useState<string>('');
  const [candidates, setCandidates] = useState<ReviewCandidate[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const sequence = useRef(0);
  const batch = useRef<{ tag: string; ticket: number } | null>(null);
  const submitting = useRef(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [bouncedTag, setBouncedTag] = useState<string | null>(null);
  const [confirmedTotals, setConfirmedTotals] = useState<Record<string, number>>({});

  useEffect(() => {
    if (!open) return;
    const nextTag = initialTag && reviewCounts[initialTag] ? initialTag : tags[0]?.[0] || '';
    setActiveTag(prev => prev && reviewCounts[prev] ? prev : nextTag);
  }, [open, initialTag, reviewCounts]);

  const loadCandidates = useCallback(async (tag: string) => {
    const ticket = ++sequence.current;
    batch.current = null;
    setError('');
    setCandidates([]);
    setSelectedIds(new Set());
    if (!tag) {
      setCandidates([]);
      setSelectedIds(new Set());
      return;
    }
    setLoading(true);
    try {
      const res = await api.getReviewCandidates(tag, 24);
      if (ticket !== sequence.current || res.tag !== tag) return;
      if (res.candidates.some(c => c.tag !== tag)) throw new Error('候选标签不一致，请重新加载');
      batch.current = { ticket, tag };
      setCandidates(res.candidates);
      // Apple Photos style: pre-select high-confidence candidates (or top candidate if batch scores are low)
      const autoSelected = res.candidates.filter((c) => c.score >= 0.2).map((c) => c.clip_id);
      setSelectedIds(
        new Set(autoSelected.length > 0 ? autoSelected : res.candidates.slice(0, 1).map((c) => c.clip_id)),
      );
    } catch (err) {
      if (ticket === sequence.current) setError(String(err));
    } finally {
      if (ticket === sequence.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open && activeTag) {
      void loadCandidates(activeTag);
    }
    return () => { ++sequence.current; batch.current = null; };
  }, [open, activeTag, loadCandidates]);

  const toggleCandidate = (clipId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(clipId)) next.delete(clipId);
      else next.add(clipId);
      return next;
    });
  };

  const handleConfirmBatch = useCallback(async () => {
    const current = batch.current;
    if (!open || loading || !current || current.tag !== activeTag || current.ticket !== sequence.current ||
        !candidates.length || submitting.current) return;
    submitting.current = true;
    setError('');
    setArchiving(true);
    const decisions = candidates.map((c) => ({
      clip_id: c.clip_id,
      tag: current.tag,
      state: (selectedIds.has(c.clip_id) ? 'confirmed' : 'rejected') as 'confirmed' | 'rejected',
    }));
    const confirmedCount = decisions.filter((d) => d.state === 'confirmed').length;

    // Motion #4: Trigger magnetic arc-fly archive & tag badge bounce
    setBouncedTag(activeTag);
    try {
      const res = await api.submitReview(decisions);
      if (res.saved !== decisions.length) throw new Error('确认条数与本批数量不符，请核对');
      setConfirmedTotals(prev => ({ ...prev, [current.tag]: (prev[current.tag] || 0) + confirmedCount }));
      onSubmitted(current.tag, res.saved);
      if (current === batch.current) await loadCandidates(current.tag);
    } catch (err) {
      if (current === batch.current) setError(`提交失败，可重试。${String(err)}`);
    } finally {
      submitting.current = false;
      setArchiving(false);
      window.setTimeout(() => setBouncedTag(null), 550);
    }
  }, [open, loading, activeTag, candidates, archiving, selectedIds, onSubmitted, loadCandidates]);

  useEffect(() => {
    if (!open || disableEscape) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        void handleConfirmBatch();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, disableEscape, onClose, handleConfirmBatch]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="modal-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onClick={onClose}
          data-testid="tag-review-sheet"
        >
          <motion.div
            className="modal-panel"
            style={{ width: 'min(1040px, 95vw)', height: 'min(84vh, 740px)' }}
            initial={{ opacity: 0, y: 28, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 24, scale: 0.96 }}
            transition={{ type: 'spring', stiffness: 340, damping: 30 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-header">
              {onBatch && <button className="btn btn-sm" onClick={onBatch}>批量准入</button>}
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <Sparkle size={18} weight="fill" color="var(--accent-amber)" />
                <div>
                  <div className="font-serif" style={{ fontSize: 17, fontWeight: 600 }}>
                    苹果相册式标签确认学习
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                    已为你默认预勾选疑似画面：点选取消误判，按 <span className="kbd">Enter</span> 一键磁吸归档并强化本地检索
                  </div>
                </div>
              </div>
              <button type="button" className="btn btn-ghost btn-icon" onClick={onClose}>
                <X size={16} />
              </button>
            </div>

            <div
              style={{
                flex: 1,
                minHeight: 0,
                display: 'grid',
                gridTemplateColumns: '230px 1fr',
                overflow: 'hidden',
              }}
            >
              {/* Left tag list with elastic scale bounce on archive */}
              <aside
                style={{
                  borderRight: '1px solid var(--border-hairline)',
                  background: 'var(--bg-subtle)',
                  padding: 12,
                  overflowY: 'auto',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div className="sidebar-section-title">待确认标签</div>
                {tags.length === 0 ? (
                  <div style={{ padding: 12, fontSize: 12.5, color: 'var(--ink-muted)' }}>
                    全部待确认标签已学习完毕
                  </div>
                ) : (
                  tags.map(([tag, count]) => {
                    const active = tag === activeTag;
                    const bouncing = bouncedTag === tag;
                    return (
                      <button
                        key={tag}
                        type="button"
                        className="domain-group-btn"
                        data-active={active}
                        disabled={archiving}
                        onClick={() => {
                          if (tag === activeTag) return;
                          batch.current = null;
                          ++sequence.current;
                          setLoading(true);
                          setCandidates([]);
                          setSelectedIds(new Set());
                          setActiveTag(tag);
                        }}
                      >
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                          <Tag size={13} />
                          #{tag}
                        </span>
                        <motion.span
                          className="badge badge-amber font-mono"
                          animate={bouncing ? { scale: [1, 1.28, 1] } : { scale: 1 }}
                          transition={{ duration: 0.42, ease: 'easeOut' }}
                          style={{ padding: '1px 7px', fontSize: 11 }}
                        >
                          {count}
                          {confirmedTotals[tag] ? ` · +${confirmedTotals[tag]}` : ''}
                        </motion.span>
                      </button>
                    );
                  })
                )}
              </aside>

              {/* Right candidate grid */}
              <div style={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}>
                <div
                  style={{
                    flex: 1,
                    overflowY: 'auto',
                    padding: 18,
                  }}
                >
                  {error && <div role="alert">{error}
                    {!candidates.length && <button onClick={() => void loadCandidates(activeTag)}>重新加载</button>}
                  </div>}
                  {loading ? (
                    <div style={{ padding: 40, textAlign: 'center', color: 'var(--ink-muted)' }}>
                      正在拉取候选画面…
                    </div>
                  ) : candidates.length === 0 ? (
                    <div
                      style={{
                        padding: 48,
                        textAlign: 'center',
                        display: 'flex',
                        flexDirection: 'column',
                        alignItems: 'center',
                        gap: 10,
                      }}
                    >
                      <CheckCircle size={34} weight="duotone" color="var(--status-ok)" />
                      <div className="font-serif" style={{ fontSize: 17 }}>
                        该标签暂无更多待确认样本
                      </div>
                      <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                        可以在左侧切换到下一个标签继续学习，或关闭面板返回素材库。
                      </div>
                    </div>
                  ) : (
                    <motion.div
                      key={`${activeTag}-${candidates.length}`}
                      initial={{ opacity: 0, y: 18 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ type: 'spring', stiffness: 320, damping: 28 }}
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(auto-fill, minmax(175px, 1fr))',
                        gap: 12,
                      }}
                    >
                      {candidates.map((item, i) => {
                        const checked = selectedIds.has(item.clip_id);
                        const flyingOut = archiving && checked;
                        return (
                          <motion.div
                            key={item.clip_id}
                            layout
                            onClick={() => toggleCandidate(item.clip_id)}
                            initial={{ opacity: 0, y: 16, scale: 0.94 }}
                            animate={
                              flyingOut
                                ? {
                                    x: -260,
                                    y: -60 - (i % 3) * 28,
                                    scale: 0.24,
                                    opacity: 0,
                                    rotate: -8,
                                  }
                                : { x: 0, y: 0, scale: 1, opacity: 1, rotate: 0 }
                            }
                            transition={{
                              type: 'spring',
                              stiffness: 290,
                              damping: 26,
                              delay: flyingOut ? i * 0.025 : i * 0.02,
                            }}
                            style={{
                              borderRadius: 12,
                              overflow: 'hidden',
                              border: checked
                                ? '2px solid var(--accent-amber)'
                                : '1px solid var(--border-hairline)',
                              background: 'var(--bg-canvas)',
                              cursor: 'pointer',
                              position: 'relative',
                              boxShadow: checked ? '0 0 0 2px var(--accent-amber-soft)' : undefined,
                            }}
                          >
                            <div style={{ aspectRatio: '4 / 3', background: 'var(--stage-bezel)', position: 'relative' }}>
                              <img
                                src={clipMediaUrl(item.clip_id, 'cover')}
                                alt={item.caption}
                                style={{
                                  width: '100%',
                                  height: '100%',
                                  objectFit: 'cover',
                                  opacity: checked ? 1 : 0.52,
                                }}
                              />
                              <div
                                style={{
                                  position: 'absolute',
                                  top: 8,
                                  right: 8,
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: 5,
                                }}
                              >
                                {onInspectClip && (
                                  <button
                                    type="button"
                                    title="高清放大查看画面与 OCR 聊天文字"
                                    data-testid={`btn-review-quicklook-${item.clip_id}`}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      const cardRect = e.currentTarget.getBoundingClientRect();
                                      const fullClip =
                                        clips.find((c) => c.id === item.clip_id) ||
                                        candidateToFallbackClip(item);
                                      onInspectClip(fullClip, cardRect);
                                    }}
                                    style={{
                                      width: 24,
                                      height: 24,
                                      borderRadius: 999,
                                      background: 'rgba(18,18,20,0.72)',
                                      color: '#faf8f5',
                                      display: 'flex',
                                      alignItems: 'center',
                                      justifyContent: 'center',
                                      border: '1px solid rgba(255,255,255,0.65)',
                                      padding: 0,
                                    }}
                                  >
                                    <MagnifyingGlassPlus size={13} weight="bold" />
                                  </button>
                                )}
                                <span
                                  style={{
                                    width: 24,
                                    height: 24,
                                    borderRadius: 999,
                                    background: checked ? 'var(--accent-amber)' : 'rgba(18,18,20,0.65)',
                                    color: '#fff',
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'center',
                                    border: '1.5px solid rgba(255,255,255,0.85)',
                                  }}
                                >
                                  {checked ? <Check size={14} weight="bold" /> : <X size={12} />}
                                </span>
                              </div>
                              <span
                                className="font-mono"
                                style={{
                                  position: 'absolute',
                                  bottom: 6,
                                  left: 6,
                                  fontSize: 10,
                                  padding: '1px 6px',
                                  borderRadius: 5,
                                  background: 'rgba(18,18,20,0.72)',
                                  color: '#faf8f5',
                                }}
                              >
                                {formatCandidateRelevance(item.score)}
                              </span>
                            </div>
                            <div style={{ padding: '8px 9px', fontSize: 11.5, color: 'var(--ink-secondary)' }}>
                              <div
                                style={{
                                  whiteSpace: 'nowrap',
                                  overflow: 'hidden',
                                  textOverflow: 'ellipsis',
                                }}
                              >
                                {item.caption || item.ocr_text || item.clip_id}
                              </div>
                            </div>
                          </motion.div>
                        );
                      })}
                    </motion.div>
                  )}
                </div>

                <div
                  style={{
                    padding: '12px 18px',
                    borderTop: '1px solid var(--border-hairline)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    background: 'var(--bg-subtle)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 12.5 }}>
                    <span>
                      本批共 <strong className="font-mono">{candidates.length}</strong> 张，已选「是」
                      <strong className="font-mono" style={{ color: 'var(--accent-amber-strong)' }}>
                        {' '}
                        {selectedIds.size}{' '}
                      </strong>
                      张
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={() => setSelectedIds(new Set(candidates.map((c) => c.clip_id)))}
                    >
                      全选是
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={() => setSelectedIds(new Set())}
                    >
                      全选不是
                    </button>
                  </div>

                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={loading || batch.current?.tag !== activeTag || candidates.length === 0 || archiving}
                    onClick={() => void handleConfirmBatch()}
                    data-testid="btn-confirm-review-batch"
                  >
                    <Check size={15} weight="bold" />
                    <span>{archiving ? '正在磁吸归档…' : '确认本批 (Enter)'}</span>
                  </button>
                </div>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
