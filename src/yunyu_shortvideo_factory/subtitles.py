"""Subtitle planning for short vertical videos.

This module is our own implementation. It uses ideas visible in the reference
product (length-limited splitting, source coverage checking and three subtitle
styles) but shares no source code with it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

_TERMINALS = "。！？!?；;"
_SOFT = "，,、：:"
_PUNCT = set("，。！？；：、,.!?;:\"'“”‘’（）()【】[]《》<>—–-…· \t\r\n")
_UNIT_CHARS = set("年月日号点时分秒元块角斤克米公里厘米毫米千米万千百个件瓶袋折人成天晚夜家站层楼路街区市省岛湾滩")

KEYWORD_PATTERNS = (
    re.compile(r"\d+(?:\.\d+)?\s*(?:元|块|折|件|瓶|袋|小时|分钟|天|%|斤|克|g|G|ml|ML|毫升)"),
    re.compile(r"[一二三四五六七八九十百千万]+(?:大件|件|瓶|袋|小时|折|天)"),
    re.compile(r"(?:到手|立减|满减|赠|送|优惠|活动|价格|羊毛|薅|正装|补充装|留香|刚需|免费|限时)"),
)
EMPHASIS_WORDS = (
    "除非", "不然", "真的", "一定", "千万", "赶紧", "想不到", "拒绝", "重点", "核心", "千万别", "注意",
)
EMPHASIS_MARKERS = set("但是但可却不过然而没想到反而居然竟然其实原来")


@dataclass
class SubtitleLine:
    text: str
    start: float = 0.0
    end: float = 0.0
    style: str = "01"
    theme: str = "重点突出"

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "style": self.style,
            "theme": self.theme,
        }


@dataclass
class SubtitlePlan:
    source: str
    lines: list[SubtitleLine]
    coverage: float
    max_chars: int
    min_chars: int
    warnings: list[str] = field(default_factory=list)
    style_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "lines": [line.to_dict() for line in self.lines],
            "coverage": round(self.coverage, 4),
            "max_chars": self.max_chars,
            "min_chars": self.min_chars,
            "warnings": list(self.warnings),
            "style_counts": dict(self.style_counts),
            "line_count": len(self.lines),
        }


def visible_length(text: str) -> int:
    """Count visible characters; punctuation and whitespace do not count."""
    return sum(1 for char in str(text or "") if char not in _PUNCT)


def _hard_split(text: str, limit: int) -> list[str]:
    if visible_length(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if visible_length(candidate) > limit and current:
            pieces.append(current)
            current = char
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def _preferred_break_index(text: str, limit: int) -> int:
    """Return a character index near the limit, preferring punctuation and units."""
    count = 0
    best = -1
    for index, char in enumerate(text):
        count += 0 if char in _PUNCT else 1
        if count > limit:
            break
        if char in _SOFT or char in _TERMINALS:
            best = index + 1
        elif char in _UNIT_CHARS and index + 1 < len(text) and text[index + 1] not in _PUNCT:
            best = index + 1
    return best if best > 0 else -1


def split_long_line(text: str, limit: int) -> list[str]:
    text = str(text or "").strip()
    if not text:
        return []
    if visible_length(text) <= limit:
        return [text]
    pieces: list[str] = []
    remaining = text
    while remaining:
        if visible_length(remaining) <= limit:
            pieces.append(remaining)
            break
        index = _preferred_break_index(remaining, limit)
        if index <= 0:
            chunk = _hard_split(remaining, limit)[0]
            index = len(chunk)
        pieces.append(remaining[:index].strip())
        remaining = remaining[index:].strip()
    return [piece for piece in pieces if piece]


def split_subtitles(text: str, *, min_chars: int = 5, max_chars: int = 15) -> list[str]:
    """Split a script into subtitle lines without changing its visible text."""
    if max_chars < 2 or min_chars < 0 or min_chars >= max_chars:
        raise ValueError("字幕长度范围不正确")
    source = re.sub(r"\s+", "", str(text or ""))
    if not source:
        return []
    raw: list[str] = []
    buffer = ""
    for char in source:
        buffer += char
        if char in _TERMINALS:
            raw.append(buffer)
            buffer = ""
        elif char in _SOFT and visible_length(buffer) >= min_chars:
            raw.append(buffer)
            buffer = ""
    if buffer:
        raw.append(buffer)

    expanded: list[str] = []
    for item in raw:
        expanded.extend(split_long_line(item, max_chars))

    merged: list[str] = []
    for item in expanded:
        item = item.strip()
        if not item:
            continue
        if merged and visible_length(item) < min_chars:
            candidate = merged[-1] + item
            if visible_length(candidate) <= max_chars:
                merged[-1] = candidate
                continue
        merged.append(item)
    return merged


def _visible_sequence(text: str) -> str:
    return "".join(char for char in str(text or "") if char not in _PUNCT)


def _lcs_length(left: str, right: str) -> int:
    if not left or not right:
        return 0
    previous = [0] * (len(right) + 1)
    for char in left:
        current = [0] * (len(right) + 1)
        for index, other in enumerate(right, start=1):
            if char == other:
                current[index] = previous[index - 1] + 1
            else:
                current[index] = max(previous[index], current[index - 1])
        previous = current
    return previous[-1]


def source_coverage(source: str, lines: Iterable[str]) -> float:
    """LCS-based estimate of how much visible source text survived splitting."""
    origin = _visible_sequence(source)
    if not origin:
        return 1.0
    kept = _visible_sequence("".join(lines))
    return _lcs_length(origin, kept) / len(origin)


def _theme_for(text: str) -> str:
    if any(pattern.search(text) for pattern in KEYWORD_PATTERNS):
        return "价格利益"
    if any(word in text for word in ("没想到", "反而", "居然", "竟然", "但是", "却")):
        return "转折反差"
    if "?" in text or "？" in text or text.startswith(("为什么", "怎么", "你知道")):
        return "疑问悬疑"
    if any(word in text for word in ("千万", "别", "注意", "避坑", "不要")):
        return "提醒避坑"
    if any(word in text for word in ("结果", "成功", "变好", "省下", "赚")):
        return "正向结果"
    if any(word in text for word in ("震惊", "离谱", "惊呆")):
        return "惊讶冲击"
    return "重点突出"


def classify_style(text: str, index: int, total: int, emphasis_ratio: int = 30) -> str:
    """Choose 01 default / 02 emphasis / 03 keyword for one line."""
    if any(pattern.search(text) for pattern in KEYWORD_PATTERNS):
        return "03"
    if any(word in text for word in EMPHASIS_WORDS):
        return "02"
    if text and text[0] in EMPHASIS_MARKERS:
        return "02"
    if total > 0 and emphasis_ratio > 0:
        bucket = max(1, round(100 / emphasis_ratio))
        if index % bucket == 0 and index not in (0, total - 1):
            return "02"
    return "01"


def plan_subtitles(
    text: str,
    *,
    min_chars: int = 5,
    max_chars: int = 15,
    emphasis_ratio: int = 30,
    coverage_threshold: float = 0.7,
) -> SubtitlePlan:
    lines = split_subtitles(text, min_chars=min_chars, max_chars=max_chars)
    coverage = source_coverage(text, lines)
    warnings: list[str] = []
    if coverage < coverage_threshold:
        warnings.append(f"原文覆盖率 {coverage:.0%} 低于要求 {coverage_threshold:.0%}，请减少改写或重新拆分。")
    too_long = [line for line in lines if visible_length(line) > max_chars]
    if too_long:
        warnings.append(f"仍有 {len(too_long)} 行超过 {max_chars} 字。")
    styles = [
        classify_style(line, index, len(lines), emphasis_ratio)
        for index, line in enumerate(lines)
    ]
    counts = {key: styles.count(key) for key in ("01", "02", "03") if styles.count(key)}
    return SubtitlePlan(
        source=str(text or ""),
        lines=[SubtitleLine(text=line, style=style, theme=_theme_for(line)) for line, style in zip(lines, styles)],
        coverage=coverage,
        max_chars=max_chars,
        min_chars=min_chars,
        warnings=warnings,
        style_counts=counts,
    )


def plan_from_lines(
    source: str,
    lines: list[str],
    *,
    min_chars: int = 5,
    max_chars: int = 15,
    emphasis_ratio: int = 30,
    coverage_threshold: float = 0.98,
) -> SubtitlePlan:
    """Build a plan from externally supplied lines and audit source fidelity.

    AI rewriting is allowed only when the visible characters still match the
    source in order.  The coverage score is a subsequence ratio, so deletion,
    reordering or invented characters immediately lower the score.
    """
    cleaned = [str(line).strip() for line in (lines or []) if str(line).strip()]
    coverage = source_coverage(source, cleaned)
    warnings: list[str] = []
    if coverage < coverage_threshold:
        warnings.append(
            f"原文覆盖率 {coverage:.0%} 低于 {coverage_threshold:.0%}，这部分文案被改写或删减，请人工确认。"
        )
    too_long = [line for line in cleaned if visible_length(line) > max_chars]
    if too_long:
        warnings.append(f"仍有 {len(too_long)} 行超过 {max_chars} 字，建议重新拆分。")
    styles = [classify_style(line, index, len(cleaned), emphasis_ratio) for index, line in enumerate(cleaned)]
    counts = {key: styles.count(key) for key in ("01", "02", "03") if styles.count(key)}
    return SubtitlePlan(
        source=str(source or ""),
        lines=[SubtitleLine(text=line, style=style, theme=_theme_for(line)) for line, style in zip(cleaned, styles)],
        coverage=coverage,
        max_chars=max_chars,
        min_chars=min_chars,
        warnings=warnings,
        style_counts=counts,
    )


def assign_timeline(plan: SubtitlePlan, total_seconds: float) -> SubtitlePlan:
    """Distribute a duration across subtitle lines by visible character weight."""
    total = max(float(total_seconds or 0), 0.1)
    weights = [max(visible_length(line.text), 1) for line in plan.lines] or [1]
    unit = total / sum(weights)
    cursor = 0.0
    for line, weight in zip(plan.lines, weights):
        span = max(unit * weight, 0.35)
        line.start = cursor
        line.end = min(total, cursor + span)
        cursor = line.end
    if plan.lines:
        plan.lines[-1].end = total
    return plan


def _srt_time(seconds: float) -> str:
    milliseconds = max(0, int(round(float(seconds) * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def to_srt(plan: SubtitlePlan) -> str:
    blocks = []
    for index, line in enumerate(plan.lines, start=1):
        blocks.append(f"{index}\n{_srt_time(line.start)} --> {_srt_time(line.end)}\n{line.text}\n")
    return "\n".join(blocks)


def to_ass(plan: SubtitlePlan, *, font_size: int = 68, margin_v: int = 260, font_name: str = "Microsoft YaHei") -> str:
    """Render an ASS overlay with the three reference style tiers."""
    header = f"""[Script Info]
ScriptType: v4.00+
WrapStyle: 2
ScaledBorderAndShadow: yes
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Normal,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00202020,&H64000000,0,0,0,0,100,100,0,0,1,3,1,2,40,40,{margin_v},1
Style: Emphasis,{font_name},{max(font_size, 74)},&H0000D7FF,&H00FFFFFF,&H00101010,&H64000000,-1,0,0,0,108,108,1,0,1,4,2,2,40,40,{margin_v + 6},1
Style: Keyword,{font_name},{max(font_size, 80)},&H0000C8FF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,112,112,2,0,1,5,3,2,40,40,{margin_v + 10},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    style_names = {"01": "Normal", "02": "Emphasis", "03": "Keyword"}
    events = []
    for line in plan.lines:
        start = _ass_time(line.start)
        end = _ass_time(line.end)
        text = line.text.replace("\n", r"\N")
        events.append(f"Dialogue: 0,{start},{end},{style_names.get(line.style, 'Normal')},,0,0,0,,{text}")
    return header + "\n".join(events) + "\n"


def _ass_time(seconds: float) -> str:
    centiseconds = max(0, int(round(float(seconds) * 100)))
    hours, remainder = divmod(centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    secs, cs = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"
