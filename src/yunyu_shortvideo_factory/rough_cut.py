"""Talking-head rough-cut planning with word-level deletion.

The planner keeps two layers explicit:

* sentence decisions (keep / delete) with automatic filler detection;
* word decisions inside each kept sentence, so a single "嗯" or false start can
  be removed without deleting the whole sentence.

All time calculations are source-time first; the final timeline is compressed
after every deletion has been subtracted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .subtitles import split_subtitles, visible_length

FILLER_WORDS = {
    "嗯", "呃", "啊", "哦", "唉", "那个", "然后", "就是", "这个",
    "嗯嗯", "呃呃", "啊啊", "对对", "好好", "行行",
}
RESTART_PATTERNS = (
    re.compile(r"^(.{2,6})[，,、]?\1$"),
    re.compile(r"^(然后|就是|那个|这个)[，,、]?(然后|就是|那个|这个)"),
)
PUNCT = re.compile(r"[\s，。！？；：、,.!?;:\"'“”‘’（）()【】\[\]《》<>—–\-…·]")


@dataclass
class RoughSegment:
    index: int
    text: str
    start: float
    end: float
    keep: bool = True
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "text": self.text,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(max(self.end - self.start, 0.0), 3),
            "keep": self.keep,
            "reason": self.reason,
        }


@dataclass
class RoughWord:
    index: int
    text: str
    start: float
    end: float
    segment_index: int
    keep: bool = True
    reason: str = ""
    synthetic: bool = False

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "text": self.text,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(max(self.end - self.start, 0.0), 3),
            "segment_index": self.segment_index,
            "keep": self.keep,
            "reason": self.reason,
            "synthetic": self.synthetic,
        }


def _clean(text: str) -> str:
    return PUNCT.sub("", str(text or "")).strip()


def classify_segment(text: str) -> tuple[bool, str]:
    clean = _clean(text)
    if not clean:
        return False, "空句"
    if clean in FILLER_WORDS:
        return False, "语气词"
    if len(clean) <= 2:
        return False, "过短"
    for pattern in RESTART_PATTERNS:
        if pattern.match(clean):
            return False, "重复口误"
    if clean.startswith(("嗯", "呃", "啊")) and len(clean) <= 6:
        return False, "开头语气词"
    return True, ""


def classify_word(text: str) -> tuple[bool, str]:
    clean = _clean(text)
    if not clean:
        return False, "标点"
    if clean in FILLER_WORDS:
        return False, "语气词"
    if clean in {"啊", "呀", "吧", "呢", "嘛"}:
        return False, "句尾语气词"
    return True, ""


def _merge_ranges(ranges: list[list[float]]) -> list[list[float]]:
    ordered = sorted(([float(a), float(b)] for a, b in ranges if b > a), key=lambda row: (row[0], row[1]))
    merged: list[list[float]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1] + 0.001:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return merged


def _subtract_ranges(base: list[list[float]], cuts: list[list[float]]) -> list[list[float]]:
    if not cuts:
        return base
    result: list[list[float]] = []
    for start, end in base:
        pieces = [[start, end]]
        for cut_start, cut_end in cuts:
            next_pieces: list[list[float]] = []
            for left, right in pieces:
                if cut_end <= left or cut_start >= right:
                    next_pieces.append([left, right])
                    continue
                if cut_start > left:
                    next_pieces.append([left, min(cut_start, right)])
                if cut_end < right:
                    next_pieces.append([max(cut_end, left), right])
            pieces = next_pieces
        result.extend(piece for piece in pieces if piece[1] - piece[0] > 0.04)
    return _merge_ranges(result)


def _timeline_for_range(start: float, end: float, keeps: list[dict]) -> tuple[float, float] | None:
    for keep in keeps:
        source_start = float(keep["source_start"])
        source_end = float(keep["source_end"])
        left = max(start, source_start)
        right = min(end, source_end)
        if right <= left:
            continue
        timeline_start = float(keep["timeline_start"])
        return (
            timeline_start + (left - source_start),
            timeline_start + (right - source_start),
        )
    return None


def _normalize_words(words: list[dict] | None, segments: list[RoughSegment]) -> list[RoughWord]:
    rows: list[RoughWord] = []
    for index, item in enumerate(words or []):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or item.get("word") or "").strip()
        start = max(0.0, float(item.get("start") or 0.0))
        end = max(start, float(item.get("end") or start))
        segment_index = int(item.get("segment_index", item.get("segment", -1)) or -1)
        if segment_index < 0:
            segment_index = next(
                (row.index for row in segments if start >= row.start - 0.02 and start < row.end + 0.02),
                -1,
            )
        keep, reason = classify_word(text)
        rows.append(
            RoughWord(
                index=index,
                text=text,
                start=start,
                end=end,
                segment_index=segment_index,
                keep=keep,
                reason=reason,
                synthetic=bool(item.get("synthetic")),
            )
        )
    return rows


def _words_by_segment(words: list[RoughWord]) -> dict[int, list[RoughWord]]:
    result: dict[int, list[RoughWord]] = {}
    for word in words:
        result.setdefault(word.segment_index, []).append(word)
    return result


def plan_rough_cut(
    segments: list[dict],
    *,
    duration: float = 0.0,
    padding: float = 0.08,
    max_gap: float = 0.9,
    keep_overrides: dict[int, bool] | None = None,
    min_keep: float = 0.35,
    words: list[dict] | None = None,
    delete_word_indices: list[int] | None = None,
    keep_word_indices: list[int] | None = None,
) -> dict:
    rows: list[RoughSegment] = []
    for index, item in enumerate(segments):
        text = str(item.get("text") or "").strip()
        start = max(0.0, float(item.get("start") or 0.0))
        end = max(start, float(item.get("end") or start))
        keep, reason = classify_segment(text)
        if keep_overrides and index in keep_overrides:
            keep = bool(keep_overrides[index])
            reason = "人工保留" if keep else "人工删除"
        rows.append(RoughSegment(index=index, text=text, start=start, end=end, keep=keep, reason=reason))

    if not words:
        synthetic: list[dict] = []
        for segment in rows:
            chars = [char for char in str(segment.text or "") if char not in PUNCT.pattern]
            if not chars:
                continue
            span = max(segment.end - segment.start, 0.15) / len(chars)
            for char_index, char in enumerate(chars):
                word_start = segment.start + char_index * span
                synthetic.append(
                    {
                        "text": char,
                        "start": round(word_start, 4),
                        "end": round(word_start + span, 4),
                        "segment_index": segment.index,
                        "synthetic": True,
                    }
                )
        words = synthetic
    word_rows = _normalize_words(words, rows)
    deleted_words = {int(index) for index in (delete_word_indices or [])}
    protected_words = {int(index) for index in (keep_word_indices or [])}
    for word in word_rows:
        if word.index in protected_words:
            word.keep, word.reason = True, "人工保留"
        elif word.index in deleted_words:
            word.keep, word.reason = False, "人工删除"
    grouped_words = _words_by_segment(word_rows)

    kept_sentences = [row for row in rows if row.keep and row.end > row.start]
    base_ranges = _merge_ranges(
        [
            [max(0.0, row.start - padding), min(duration, row.end + padding) if duration else row.end + padding]
            for row in kept_sentences
        ]
    )

    word_cut_ranges: list[list[float]] = []
    for word in word_rows:
        if word.keep or word.end <= word.start:
            continue
        parent = next((row for row in rows if row.index == word.segment_index), None)
        if parent and not parent.keep:
            continue
        word_cut_ranges.append([word.start, word.end])
    word_cut_ranges = _merge_ranges(word_cut_ranges)
    final_ranges = _subtract_ranges(base_ranges, word_cut_ranges)
    if not final_ranges and base_ranges:
        final_ranges = base_ranges

    keeps: list[dict] = []
    cursor = 0.0
    for start, end in final_ranges:
        span = max(end - start, min_keep)
        keeps.append(
            {
                "source_start": round(start, 3),
                "source_end": round(end, 3),
                "duration": round(span, 3),
                "timeline_start": round(cursor, 3),
            }
        )
        cursor += span

    cuts: list[dict] = []
    previous = 0.0
    for start, end in final_ranges:
        if start - previous > 0.08:
            cuts.append({"start": round(previous, 3), "end": round(start, 3), "reason": "静音或删除"})
        previous = max(previous, end)
    total = duration or (rows[-1].end if rows else 0.0)
    if total - previous > 0.08:
        cuts.append({"start": round(previous, 3), "end": round(total, 3), "reason": "尾部静音"})

    subtitles: list[dict] = []
    for row in kept_sentences:
        segment_words = [word for word in grouped_words.get(row.index, []) if word.keep and word.end > word.start]
        runs = _word_runs(segment_words)
        if runs:
            for run in runs:
                start, end = _timeline_for_range(run[0].start, run[-1].end, keeps) or (0.0, 0.0)
                if end <= start:
                    continue
                text = "".join(word.text for word in run)
                _append_subtitles(subtitles, text, start, end, row.index)
            continue
        mapped = _timeline_for_range(row.start, row.end, keeps)
        if mapped:
            _append_subtitles(subtitles, row.text, mapped[0], mapped[1], row.index)

    retained = sum(item["duration"] for item in keeps)
    return {
        "duration": round(total, 3),
        "segments": [row.to_dict() for row in rows],
        "words": [word.to_dict() for word in word_rows],
        "keeps": keeps,
        "cuts": cuts,
        "subtitles": subtitles,
        "retained_seconds": round(retained, 3),
        "removed_seconds": round(max(total - retained, 0.0), 3),
        "compression_ratio": round(retained / total, 3) if total > 0 else 0.0,
        "kept_count": len(kept_sentences),
        "deleted_count": len(rows) - len(kept_sentences),
        "deleted_word_count": sum(1 for word in word_rows if not word.keep),
        "word_count": len(word_rows),
    }


def _word_runs(words: list[RoughWord]) -> list[list[RoughWord]]:
    runs: list[list[RoughWord]] = []
    for word in words:
        if runs and word.start - runs[-1][-1].end <= 0.35:
            runs[-1].append(word)
        else:
            runs.append([word])
    return runs


def _append_subtitles(subtitles: list[dict], text: str, start: float, end: float, source_index: int) -> None:
    lines = split_subtitles(text, min_chars=5, max_chars=15)
    if not lines:
        return
    weights = [max(visible_length(line), 1) for line in lines]
    total_weight = sum(weights) or 1
    cursor = start
    for line, weight in zip(lines, weights):
        span = (end - start) * weight / total_weight
        subtitles.append(
            {
                "text": line,
                "start": round(cursor, 3),
                "end": round(min(end, cursor + span), 3),
                "style": "01",
                "source_index": source_index,
            }
        )
        cursor += span


def clips_from_keeps(source_path: Path, keeps: list[dict]) -> list[dict]:
    return [
        {
            "path": str(source_path),
            "start": float(item["timeline_start"]),
            "duration": float(item["duration"]),
            "source_start": float(item["source_start"]),
        }
        for item in keeps
    ]