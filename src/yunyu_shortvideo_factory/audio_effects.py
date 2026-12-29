"""Local sound-effect library scanning and subtitle-driven matching."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .path_safety import safe_file
from .video import AUDIO_EXTS

EFFECT_FOLDERS = ("音效", "音效库", "sound_effects", "sound-effects", "sfx")

RULES: list[tuple[str, tuple[str, ...], int]] = [
    ("转场", ("转场", "切换", "下一段", "接着", "然后"), 18),
    ("强调", ("重点", "注意", "一定", "千万", "记住", "关键"), 22),
    ("疑问", ("为什么", "怎么", "吗", "?", "？", "是不是"), 20),
    ("惊喜", ("惊喜", "没想到", "居然", "竟然", "居然", "哇"), 24),
    ("笑声", ("搞笑", "好笑", "笑死", "哈哈", "开玩笑"), 22),
    ("价格", ("元", "块", "价格", "优惠", "便宜", "划算", "到手"), 20),
    ("提示", ("提示", "提醒", "建议", "tips", "注意"), 16),
    ("点击", ("点击", "评论区", "主页", "关注", "私信"), 18),
    ("鼓点", ("节奏", "卡点", "开场", "开头"), 14),
    ("掌声", ("欢迎", "恭喜", "成功", "完成", "交付"), 16),
]


@dataclass
class SoundEffectMatch:
    line: str
    keyword: str
    path: str
    name: str
    score: int
    time: float = 0.0
    duration: float = 1.2
    volume: float = 0.7

    def to_dict(self) -> dict:
        return {
            "line": self.line,
            "keyword": self.keyword,
            "path": self.path,
            "name": self.name,
            "score": self.score,
            "time": round(self.time, 3),
            "duration": round(self.duration, 3),
            "volume": self.volume,
        }


def effect_root(music_library_dir: Path) -> Path | None:
    root = Path(music_library_dir)
    for name in EFFECT_FOLDERS:
        candidate = root / name
        if candidate.is_dir():
            return candidate
    return None


def scan_sound_effects(music_library_dir: Path) -> dict:
    root = Path(music_library_dir)
    candidates = [root / name for name in EFFECT_FOLDERS if (root / name).is_dir()]
    files: list[dict] = []
    for folder in candidates:
        trusted = folder.resolve(strict=False)
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() not in AUDIO_EXTS:
                continue
            resolved = safe_file(path, trusted, AUDIO_EXTS)
            if not resolved:
                continue
            files.append({"name": resolved.name, "path": str(resolved), "folder": folder.name})
    return {"root": str(candidates[0]) if candidates else "", "files": files, "total": len(files)}


def _score_line(text: str, effect_name: str) -> tuple[int, str]:
    score = 0
    keyword = ""
    for tag, words, weight in RULES:
        if tag in effect_name or any(word in effect_name for word in words):
            if any(word in text for word in words):
                if weight > score:
                    score, keyword = weight, tag
    if effect_name and effect_name in text:
        score = max(score, 26)
        keyword = effect_name
    return score, keyword


def match_effects(
    lines: list[str],
    library: dict,
    *,
    min_gap: float = 2.2,
    max_per_minute: int = 12,
    duration: float = 0.0,
    line_times: list[dict] | None = None,
) -> list[SoundEffectMatch]:
    files = [item for item in library.get("files", []) if item.get("path")]
    if not files:
        return []
    times = line_times or []
    matches: list[SoundEffectMatch] = []
    used_cursor = -999.0
    for index, text in enumerate(lines):
        best: tuple[int, dict, str] | None = None
        for item in files:
            score, keyword = _score_line(text, str(item.get("name") or ""))
            if score <= 0:
                continue
            if not best or score > best[0]:
                best = (score, item, keyword)
        if not best:
            continue
        score, item, keyword = best
        at = 0.0
        if index < len(times):
            at = max(0.0, float(times[index].get("start") or 0.0))
        elif duration > 0:
            at = duration * index / max(len(lines), 1)
        if at - used_cursor < min_gap:
            continue
        if duration > 0 and len(matches) >= max(1, int(max_per_minute * duration / 60)):
            break
        used_cursor = at
        matches.append(
            SoundEffectMatch(
                line=text,
                keyword=keyword or "音效",
                path=str(item.get("path") or ""),
                name=str(item.get("name") or ""),
                score=score,
                time=at,
            )
        )
    return matches
