import { useEffect } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { FolderOpen, Sparkle, Tag, X } from '@phosphor-icons/react';
import { api, clipMediaUrl } from '../api';
import type { ClipItem } from '../types';

interface QuickLookModalProps {
  clip?: ClipItem | null;
  directMediaUrl?: string | null;
  mediaType?: 'video' | 'image';
  title?: string;
  subtitle?: string;
  originRect?: DOMRect | null;
  onClose: () => void;
}

export function QuickLookModal({
  clip = null,
  directMediaUrl = null,
  mediaType = 'video',
  title,
  subtitle,
  originRect = null,
  onClose,
}: QuickLookModalProps) {
  const isOpen = Boolean(clip || directMediaUrl);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' || e.code === 'Space') {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [isOpen, onClose]);

  const initialOffset = (() => {
    if (!originRect) return { x: 0, y: 24, scale: 0.88 };
    const cx = window.innerWidth / 2;
    const cy = window.innerHeight / 2;
    const ox = originRect.left + originRect.width / 2 - cx;
    const oy = originRect.top + originRect.height / 2 - cy;
    return { x: ox * 0.45, y: oy * 0.45, scale: 0.72 };
  })();

  const effectiveMediaType = clip ? clip.media_type : mediaType;
  const mediaSrc = clip
    ? clipMediaUrl(clip.id, clip.media_type === 'video' ? 'proxy' : 'raw')
    : directMediaUrl || '';
  const displayTitle = clip ? clip.relative_path : title || '挂载前素材速览';
  const badgeText = clip
    ? clip.media_role === 'overlay_sticker'
      ? '好评 / 收款贴纸图'
      : clip.media_role === 'kenburns_photo'
        ? '运镜实拍照片'
        : '动态视频'
    : effectiveMediaType === 'video'
      ? '挂载前原片流播'
      : '挂载前图片预览';

  const mediaPreview = effectiveMediaType === 'video' ? (
    <video
      src={mediaSrc}
      controls
      autoPlay
      loop
      playsInline
      style={{ maxWidth: '100%', maxHeight: '100%', borderRadius: 10 }}
    />
  ) : (
    <img
      src={mediaSrc}
      alt={clip?.caption || displayTitle}
      style={{
        maxWidth: '100%',
        ...(clip ? { height: 'auto' } : { maxHeight: '100%', objectFit: 'contain' }),
        borderRadius: 10,
        boxShadow: '0 10px 30px rgba(0,0,0,0.45)',
      }}
    />
  );

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          className="modal-backdrop"
          style={{ zIndex: 105 }}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          data-testid="quicklook-modal"
        >
          {/* Motion #5: Origin-spring QuickLook zoom */}
          <motion.div
            className="modal-panel"
            style={{
              width: clip ? 'min(980px, 94vw)' : 'min(880px, 92vw)',
              height: 'min(84vh, 720px)',
            }}
            initial={{ opacity: 0, x: initialOffset.x, y: initialOffset.y, scale: initialOffset.scale }}
            animate={{ opacity: 1, x: 0, y: 0, scale: 1 }}
            exit={{ opacity: 0, x: initialOffset.x * 0.6, y: initialOffset.y * 0.6, scale: 0.82 }}
            transition={{ type: 'spring', stiffness: 360, damping: 30 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-header">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                <span className="badge badge-amber">{badgeText}</span>
                <span
                  style={{
                    fontWeight: 600,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {displayTitle}
                </span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {clip && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => void api.reveal({ clip_id: clip.id })}
                  >
                    <FolderOpen size={14} />
                    在访达中显示
                  </button>
                )}
                <button type="button" className="btn btn-ghost btn-icon" onClick={onClose}>
                  <X size={16} />
                </button>
              </div>
            </div>

            {clip ? (
              <div
                style={{
                  flex: 1,
                  minHeight: 0,
                  display: 'grid',
                  gridTemplateColumns: '1.45fr 1fr',
                  overflow: 'hidden',
                }}
              >
                <div
                  style={{
                    background: 'var(--stage-bezel)',
                    display: 'flex',
                    alignItems: clip.media_role === 'overlay_sticker' ? 'flex-start' : 'center',
                    justifyContent: 'center',
                    overflowY: 'auto',
                    padding: 18,
                  }}
                >
                  {mediaPreview}
                </div>

                <div
                  style={{
                    padding: 20,
                    overflowY: 'auto',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 16,
                    borderLeft: '1px solid var(--border-hairline)',
                  }}
                >
                  <div>
                    <div className="sidebar-section-title" style={{ padding: 0 }}>
                      画面描述
                    </div>
                    <p style={{ margin: '6px 0 0', fontSize: 13.5, lineHeight: 1.6 }}>
                      {clip.caption || '暂无视觉摘要'}
                    </p>
                  </div>

                  {clip.ocr_text && (
                    <div>
                      <div
                        className="sidebar-section-title"
                        style={{ padding: 0, color: 'var(--accent-amber-strong)' }}
                      >
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                          <Sparkle size={13} weight="fill" />
                          OCR 提取文字（聊天 / 金额 / 证书）
                        </span>
                      </div>
                      <pre
                        style={{
                          margin: '6px 0 0',
                          padding: 12,
                          borderRadius: 10,
                          background: 'var(--bg-subtle)',
                          border: '1px solid var(--border-hairline)',
                          whiteSpace: 'pre-wrap',
                          wordBreak: 'break-word',
                          fontFamily: 'var(--font-sans)',
                          fontSize: 12.5,
                          lineHeight: 1.6,
                        }}
                      >
                        {clip.ocr_text}
                      </pre>
                    </div>
                  )}

                  <div>
                    <div className="sidebar-section-title" style={{ padding: 0 }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                        <Tag size={13} />
                        已命中标签
                      </span>
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                      {clip.tags.length > 0 ? (
                        clip.tags.map((tag) => (
                          <span key={tag} className="tag-chip">
                            #{tag}
                          </span>
                        ))
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>暂无标签</span>
                      )}
                    </div>
                  </div>

                  <div
                    className="font-mono"
                    style={{
                      fontSize: 11.5,
                      color: 'var(--ink-muted)',
                      paddingTop: 12,
                      borderTop: '1px solid var(--border-hairline)',
                      display: 'grid',
                      gap: 4,
                    }}
                  >
                    <div>
                      分辨率：{clip.width} × {clip.height}
                      {clip.fps ? ` · ${clip.fps.toFixed(1)} fps` : ''}
                    </div>
                    {clip.media_type === 'video' && (
                      <div>
                        片段窗口：{clip.in_sec.toFixed(1)}s → {clip.out_sec.toFixed(1)}s（总{' '}
                        {clip.duration.toFixed(1)}s）
                      </div>
                    )}
                    <div>按 Space 或 Esc 关闭速览</div>
                  </div>
                </div>
              </div>
            ) : (
              <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
                <div
                  style={{
                    flex: 1,
                    minHeight: 0,
                    background: 'var(--stage-bezel)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    overflow: 'hidden',
                    padding: 20,
                  }}
                >
                  {mediaPreview}
                </div>
                <div
                  style={{
                    padding: '10px 20px',
                    borderTop: '1px solid var(--border-hairline)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    fontSize: 12,
                    color: 'var(--ink-muted)',
                  }}
                >
                  <span className="font-mono" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {subtitle || displayTitle}
                  </span>
                  <span>按 Space 或 Esc 关闭速览</span>
                </div>
              </div>
            )}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
