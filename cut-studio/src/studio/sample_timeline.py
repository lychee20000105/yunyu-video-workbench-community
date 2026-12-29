"""Version 2 timeline. All arithmetic up to the projection boundary uses PCM frames."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
import hashlib
import re

from .db import Conflict
from .timeline import (
    FPS, CaptionPage, CutBoundary, MappedWord, RenderSegment, TalkingHeadPlan, TimelineSpec, WidgetWindow,
)


def sample(t: float) -> int:
    return round(t * 48000)


def frame(samples: int) -> int:
    return (samples + 800) // 1600


def _unique(items, attr):
    keys = {getattr(item, attr) for item in items}
    if None in keys or len(keys) != len(items):
        raise ValueError(f"{attr} 缺失或重复")
    return keys


def compile_sources(spec: TimelineSpec) -> TalkingHeadPlan:
    if not spec.keep_spans:
        raise ValueError("不能删空工程")
    _unique(spec.sources, "source_id")
    order = {ref.source_id: i for i, ref in enumerate(spec.sources)}
    limits = {ref.source_id: sample(ref.duration) for ref in spec.sources}
    # Validators may receive already-validated nested models from another snapshot.
    # Keep normalized sample positions and emphasis projections local to this one.
    spec.keep_spans = [s.model_copy() for s in spec.keep_spans]
    spec.words = [w.model_copy() for w in spec.words]
    spec.widgets = [w.model_copy() for w in spec.widgets]
    for group in (spec.keep_spans, spec.words):
        if any(item.source_id not in order for item in group):
            raise ValueError("缺少已登记的源实例 ID")
        group.sort(key=lambda item: order[item.source_id])
        for item in group:
            start, end = sample(item.src_in), sample(item.src_out)
            if start >= end or end > limits[item.source_id]:
                raise ValueError("源区间越界或不足一个样本")
            item.src_in, item.src_out = start / 48000, end / 48000
    targets = {"keep_span": _unique(spec.keep_spans, "span_id"),
               "word": _unique(spec.words, "word_id"), "widget": _unique(spec.widgets, "widget_id")}
    _unique(spec.covers, "cover_id")
    _unique(spec.user_locks, "lock_id")
    base, boundaries = [], {}
    starts, ends, positions = defaultdict(list), defaultdict(list), defaultdict(list)
    cursor = 0
    previous = None
    for span in spec.keep_spans:
        sid = span.source_id
        start, end = sample(span.src_in), sample(span.src_out)
        if ends[sid] and start < ends[sid][-1]:
            raise ValueError("同一源内的保留区间须递增且不可重叠")
        a, b = frame(cursor), frame(cursor + end - start)
        if b <= a:
            raise ValueError("保留区间不足一帧，请与连续的同源区间合并")
        if previous and (sid != previous.source_id or sample(previous.src_out) != start):
            identity = (previous.source_id, sample(previous.src_out), sid, start)
            key = "cut_" + hashlib.sha256(repr(identity).encode()).hexdigest()[:32]
            boundaries[key] = CutBoundary(cut_boundary_id=key, out_f=a, out_sample=cursor,
                                          left_source_id=previous.source_id, right_source_id=sid,
                                          left_src_out=previous.src_out, right_src_in=span.src_in)
        starts[sid].append(start)
        ends[sid].append(end)
        positions[sid].append(cursor)
        cursor += end - start
        base.append(RenderSegment(track="aroll", span_id=span.span_id, source_id=sid,
                                  clip_id=spec.sources[order[sid]].clip_id, src_in=span.src_in,
                                  out_start_f=a, out_end_f=b, duration=(b-a)/FPS))
        previous = span

    def project(sid, start, end):
        if sid not in order or not 0 <= start < end <= limits[sid]:
            raise ValueError("锚点须对应有效源区间")
        left = bisect_right(ends[sid], start)
        right = bisect_left(starts[sid], end) - 1
        if left > right:
            return None
        return (positions[sid][left] + max(0, start-starts[sid][left]),
                positions[sid][right] + min(end, ends[sid][right])-starts[sid][right])

    words, times, mapped = {}, {}, []
    last = defaultdict(int)
    for token in spec.words:
        sid = token.source_id
        start = sample(token.src_in)
        if start < last[sid]:
            raise ValueError("词在源内须按时间排序")
        last[sid] = start
        words[token.word_id] = token
        interval = project(sid, start, sample(token.src_out))
        if interval:
            times[token.word_id] = interval
            a, b = map(frame, interval)
            word = MappedWord(**token.model_dump(exclude_computed_fields=True), out_start_f=a, out_end_f=b)
            word._out_start_sec = interval[0]/48000
            mapped.append(word)

    def anchor(cover):
        if cover.anchor_kind == "cut_boundary":
            point = boundaries.get(cover.cut_boundary_id)
            if not point:
                return None
            start = point.out_sample - sample(cover.offset_before_cut)
            stop = start + sample(cover.duration)
            if not frame(start) < point.out_f < frame(stop):
                raise ValueError("跨缝镜头须在接缝两侧各有画面")
            return start, stop
        if cover.start_word_id:
            if cover.start_word_id not in times or cover.end_word_id not in times:
                return None
            first, final = words[cover.start_word_id], words[cover.end_word_id]
            if first.source_id != final.source_id or cover.source_id not in (None, first.source_id):
                raise ValueError("语义词锚须属于同一源实例")
            if first.src_in > final.src_in:
                raise ValueError("语义锚点次序错误")
            start, stop = times[first.word_id][0], times[final.word_id][1]
        else:
            interval = project(cover.source_id, sample(cover.src_in), sample(cover.src_out))
            if not interval:
                return None
            start, stop = interval
        return start, start + sample(cover.duration) if cover.duration else stop

    locked = {(lock.target_kind, lock.target_id) for lock in spec.user_locks}
    protected = [(w.out_start_f, w.out_end_f) for w in mapped if w.protected_flags]
    lock_windows = _locked_frames(locked, mapped, base, boundaries.values())
    upper, covers = [], []
    for item in spec.covers:
        cover = item.model_copy()
        covers.append(cover)
        interval = anchor(cover)
        a, b = map(frame, interval) if interval else (-1, -1)
        cover._orphaned = not 0 <= a < b <= frame(cursor)
        if cover._orphaned:
            continue
        if any(a < end and b > start for start, end in lock_windows):
            raise Conflict("插镜与锁定的原话、保留段或剪口相交，请先单独解锁")
        if any(a < end and b > start for start, end in protected):
            raise ValueError("覆盖与受保护的原话相交")
        upper.append(RenderSegment(track="broll", cover_id=cover.cover_id, clip_id=cover.clip_id,
                                   source_id=cover.source_id, out_start_f=a, out_end_f=b,
                                   src_in=cover.broll_src_in, duration=(b-a)/FPS,
                                   camera_motion=cover.camera_motion, framing=cover.framing))
    upper.sort(key=lambda item: item.out_start_f)
    if any(a.out_end_f > b.out_start_f for a, b in zip(upper, upper[1:])):
        raise ValueError("同一覆盖轨上的镜头不能重叠")
    if 2 * sum(s.out_end_f-s.out_start_f for s in upper) > frame(cursor):
        raise ValueError("插镜总时长不可超过成片一半")
    targets.update(cut_boundary=set(boundaries), cover={s.cover_id for s in upper})
    if any(key not in targets[kind] for kind, key in locked):
        raise Conflict("锁定目标失效，请先单独解锁")
    return TalkingHeadPlan(render_segments=base+upper, mapped_words=mapped, cut_boundaries=list(boundaries.values()),
                           covers=covers, duration=cursor/48000)


def _locked_frames(locked, words, segments, cuts):
    windows = [(w.out_start_f, w.out_end_f) for w in words if ("word", w.word_id) in locked]
    windows.extend((s.out_start_f, s.out_end_f) for s in segments if ("keep_span", s.span_id) in locked)
    # A locked cut protects the first frame on its right. An overlay ending
    # exactly at the cut is disjoint under the timeline's half-open convention.
    windows.extend((c.out_f, c.out_f + 1) for c in cuts if ("cut_boundary", c.cut_boundary_id) in locked)
    return windows


def decorate(spec: TimelineSpec, plan: TalkingHeadPlan):
    """Resolve emphasis once, before paging. Keep a sentence identity across visual wraps."""
    by_id = {word.word_id: i for i, word in enumerate(spec.words)}
    sentence, current = [], 0
    previous = None
    for word in spec.words:
        if previous and (word.source_id != previous.source_id or re.search(r"[。！？!?]$", previous.display_text)
                         or word.src_in - previous.src_out > .55):
            current += 1
        sentence.append(current)
        previous = word
    selected, seen = set(), set()
    for group in spec.emphasis_ranges:
        i = by_id.get(group.start_word_id)
        j = by_id.get(group.end_word_id)
        if i is None or j is None or i > j or sentence[i] != sentence[j] or sentence[i] in seen:
            raise ValueError("每句最多标注一个连续重点词组")
        seen.add(sentence[i])
        selected.update(range(i, j+1))
    for word in [*spec.words, *plan.mapped_words]:
        word._emphasis = by_id[word.word_id] in selected

    pages, row = [], []
    width = 0.0
    source_ends = {s.source_id: s.out_end_f for s in plan.render_segments if s.track == "aroll"}
    if spec.aroll_sources and plan.mapped_words:
        from .motion_gfx import SS, _font
        font = _font(spec.subtitle_font_size)

    def flush():
        if row:
            page = CaptionPage(text="".join(w.display_text for w in row),
                               word_ids=[w.word_id for w in row], out_start_f=row[0].out_start_f,
                               out_end_f=max(w.out_end_f for w in row),
                               scale=1.06 if width * 1.06 <= 940 else 1.0)
            if spec.aroll_sources:
                # Recognition spans may overlap across sentences. The next
                # onset owns the frame in both the stage and burned ASS.
                # Never shorten a source token or alter its evidence.
                # A sub-frame final syllable must not spill into the next
                # source. Assign it the last displayed frame of its own source.
                page.out_start_f = min(page.out_start_f, source_ends[row[0].source_id] - 1)
                page.out_end_f = max(page.out_end_f, page.out_start_f + 1)
                if pages and pages[-1].out_start_f == page.out_start_f:
                    # Two onsets quantized to the same frame have no distinct
                    # display interval. Preserve both texts on a single page.
                    previous_page = pages.pop()
                    page.word_ids = previous_page.word_ids + page.word_ids
                    page.text = previous_page.text + page.text
                    page.out_end_f = max(previous_page.out_end_f, page.out_end_f)
                    page.scale = 1.06 if font.getlength(page.text) / SS * 1.06 <= 940 else 1.0
                if pages:
                    pages[-1].out_end_f = min(pages[-1].out_end_f, page.out_start_f)
            pages.append(page)
            row.clear()

    widths = {}
    for word in plan.mapped_words:
        if not word.display_text:
            continue
        if word.display_text not in widths:
            widths[word.display_text] = font.getlength(word.display_text)/SS if spec.aroll_sources else len(word.display_text)
        advance = widths[word.display_text]
        if row and (word.source_id != row[-1].source_id or (
                re.search(r"\w", word.display_text) and (
                    width + advance > (940 if spec.aroll_sources else 16)
                    or word.out_start_f - row[-1].out_end_f > .55*FPS
                    or re.search(r"[。！？!?]$", row[-1].display_text)))):
            flush()
            width = 0
        width += advance
        row.append(word)
    flush()
    windows = []
    mapped = {w.word_id: w for w in plan.mapped_words}
    locked = {(lock.target_kind, lock.target_id) for lock in spec.user_locks}
    lock_windows = _locked_frames(locked, plan.mapped_words, plan.render_segments, plan.cut_boundaries)
    for widget in spec.widgets:
        if widget.kind == "sticker_image" or widget.clip_id or widget.clip_ids:
            raise ValueError("新版口播仅支持文字字卡")
        if "sfx" not in widget.model_fields_set:
            widget.sfx = "none"
        origin = 0
        if widget.start_word_id:
            word = mapped.get(widget.start_word_id)
            if not word or widget.source_id not in (None, word.source_id):
                raise ValueError("字卡的原话已失效")
            origin = sample(word._out_start_sec)
        elif widget.source_id or widget.src_in is not None:
            cursor = 0
            for span in spec.keep_spans:
                if (widget.source_id == span.source_id and widget.src_in is not None
                        and span.src_in <= widget.src_in < span.src_out):
                    origin = cursor + sample(widget.src_in) - sample(span.src_in)
                    break
                cursor += sample(span.src_out) - sample(span.src_in)
            else:
                raise ValueError("字卡缺少可用的源锚点")
        start = origin + sample(widget.start_offset)
        a, b = frame(start), frame(start + sample(widget.duration or 2))
        if not 0 <= a < b <= frame(sample(plan.duration)):
            raise ValueError("字卡超出时间线范围")
        if abs(widget.y_percent - spec.subtitle_y_percent) < 13:
            raise ValueError("字卡与字幕安全区相交")
        if any(start < b and stop > a for start, stop in lock_windows):
            raise Conflict("字卡与锁定区相交")
        if any(seg.track == "broll" and seg.out_start_f < b and seg.out_end_f > a for seg in plan.render_segments):
            raise ValueError("字卡与全屏插镜相交")
        windows.append(WidgetWindow(widget_id=widget.widget_id, out_start_f=a, out_end_f=b))
    windows.sort(key=lambda win: win.out_start_f)
    for i, win in enumerate(windows):
        if i and windows[i-1].out_end_f > win.out_start_f:
            raise ValueError("字卡不能重叠")
        if i >= 4 and win.out_start_f-windows[i-4].out_start_f < FPS * 60:
            raise ValueError("任意连续 60 秒最多四张字卡")
    return pages, windows
