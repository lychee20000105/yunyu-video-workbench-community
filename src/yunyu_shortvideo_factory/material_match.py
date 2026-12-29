"""Match subtitle lines to local material folders with transparent scores."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .video import scan_categories

_TRIGGERS: list[tuple[tuple[str, ...], tuple[str, ...], int]] = [
    (("婚礼", "新娘", "新郎", "接亲", "晚宴", "仪式", "订婚"), ("婚礼", "新娘", "接亲", "仪式", "宴会"), 26),
    (("宝宝", "满月", "周岁", "生日", "儿童", "孩子"), ("宝宝", "儿童", "生日", "满月"), 24),
    (("门店", "店里", "工作室", "店面", "空间"), ("门店", "工作室", "环境", "空间"), 22),
    (("团队", "员工", "伙伴", "大家", "老板"), ("团队", "员工", "出镜"), 20),
    (("客户", "到店", "接待", "沟通", "好评"), ("客户", "接待", "互动", "好评"), 20),
    (("拍摄", "跟拍", "镜头", "花絮", "现场"), ("拍摄", "花絮", "现场", "过程"), 18),
    (("修图", "调色", "后期", "精修"), ("修图", "调色", "后期"), 18),
    (("照片", "成片", "作品", "写真", "肖像"), ("成片", "写真", "作品", "照片"), 16),
    (("县城", "小城", "街道", "本地"), ("县城", "街道", "本地"), 10),
    (("产品", "蛋糕", "甜品", "新品"), ("产品", "蛋糕", "甜品", "新品"), 16),
]


@dataclass
class MaterialMatch:
    category: str
    files: list[str]
    score: int
    reason: str
    alternatives: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "files": list(self.files),
            "score": self.score,
            "reason": self.reason,
            "alternatives": list(self.alternatives),
        }


def _category_score(text: str, category: str) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    for triggers, terms, weight in _TRIGGERS:
        if any(term in text for term in triggers) and any(term in category for term in terms):
            score += weight
            reasons.append(f"{'、'.join(terms)} 命中")
    if category and category in text:
        score += 12
        reasons.append("分类名直接出现")
    tokens = [token for token in re.split(r"[\s_\-\\/]+", category) if len(token) >= 2]
    if not tokens and len(category) >= 2:
        tokens = [category[index:index + 2] for index in range(max(len(category) - 1, 0))]
    for token in tokens:
        if token and token in text:
            score += 4
            reasons.append(f"词元 {token}")
    return score, reasons


def rank_categories(text: str, categories: list[str]) -> list[tuple[str, int]]:
    scored = [(_category_score(text, category)[0], category) for category in categories]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(category, score) for score, category in scored]


def match_line(text: str, categories: dict[str, list[str]], used: set[Path] | None = None) -> MaterialMatch:
    used = used or set()
    available = [name for name, files in categories.items() if files]
    if not available:
        return MaterialMatch(category="", files=[], score=0, reason="素材库为空")
    ranked = rank_categories(text, available)
    chosen = ""
    score = 0
    reasons: list[str] = []
    for category, candidate_score in ranked:
        unused = [path for path in categories.get(category, []) if Path(path).resolve() not in used]
        if unused:
            chosen, score = category, candidate_score
            reasons = _category_score(text, category)[1]
            break
    if not chosen:
        chosen = ranked[0][0]
        score = 0
        reasons = ["素材全部使用过，允许重复"]
    files = list(categories.get(chosen, []))
    alternatives = [
        {"category": category, "score": candidate_score}
        for category, candidate_score in ranked[:4]
        if category != chosen
    ]
    return MaterialMatch(
        category=chosen,
        files=files,
        score=score,
        reason="；".join(reasons) or "无强匹配，按可用素材回退",
        alternatives=alternatives,
    )


def plan_material_matches(lines: list[str], categories: dict[str, list[str]] | None = None) -> dict:
    library = categories if categories is not None else scan_categories()
    matches = []
    for text in lines:
        match = match_line(text, library)
        matches.append({**match.to_dict(), "line": text})
    return {
        "categories": {name: len(files) for name, files in library.items()},
        "matches": matches,
        "unmatched": sum(1 for item in matches if not item.get("files")),
    }


def list_library_files(categories: dict[str, list[str]] | None = None) -> dict:
    library = categories if categories is not None else scan_categories()
    return {
        "categories": [
            {"name": name, "count": len(files), "files": [Path(path).name for path in files[:8]]}
            for name, files in library.items()
        ],
        "total": sum(len(files) for files in library.values()),
    }
