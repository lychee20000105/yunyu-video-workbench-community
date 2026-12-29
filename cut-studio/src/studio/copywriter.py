"""Short-video copy generation, spoken-text cleanup and local diagnostics."""

from __future__ import annotations

import json
import re
from time import perf_counter
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, ValidationError, model_validator

from . import copy_endpoints
from .config import SettingsStore
from .copy_drafts import CopyOptions, TargetSeconds
from .db import Database
from .taxonomy import DOMAIN_LABELS


class CopyHook(BaseModel):
    style: Literal["反差悬念", "结果前置", "痛点共鸣"]
    text: str


class CopyBeat(BaseModel):
    text: str
    id: str = ""
    role: str = "过程"
    visual_hint: str = ""


class CopyContent(BaseModel):
    title: str = ""
    hooks: list[CopyHook] = Field(default_factory=list)
    selected_hook_index: int = Field(default=0, ge=0, le=2)
    beats: list[CopyBeat] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    viral_notes: str = ""
    structure_breakdown: str = ""


class GenerateRequest(CopyOptions):
    endpoint_id: str | None = None
    action: Literal["generate", "hooks_only", "rewrite_beat"] = "generate"
    use_library_context: bool = True
    source_text: str = ""
    reference_text: str = ""
    extra_instruction: str = ""
    existing_result: CopyContent | None = None
    beat_index: int | None = Field(default=None, ge=0)


class BannedHit(BaseModel):
    word: str
    category: str
    suggestion: str
    beat_index: int
    start: int = Field(description="该句中从 0 起算的 Unicode 字符偏移。")
    end: int = Field(description="该命中的结束偏移，不包含此位置。")


class Diagnostics(BaseModel):
    char_count: int
    estimated_sec: float
    target_sec: TargetSeconds
    hook_char_count: int
    hook_too_long: bool
    duration_status: Literal["short", "ok", "long"]
    banned_hits: list[BannedHit]


class GenerateResult(CopyContent):
    needs_user_story: bool
    clean_script: str
    diagnostics: Diagnostics
    model_used: str
    latency_ms: int


class CheckRequest(BaseModel):
    beats: list[CopyBeat | str] | None = Field(default=None, description="按实际口播顺序排列，首项为选中的钩子。")
    text: str | None = Field(default=None, description="也可传入换行分句的文本。")
    target_sec: TargetSeconds = 60
    apply_replacements: bool = False

    @model_validator(mode="after")
    def one_source(self):
        if (self.beats is None) == (self.text is None):
            raise ValueError("请选择 beats 或 text 提交待检口播。")
        return self


class CheckResult(Diagnostics):
    clean_script: str
    replaced_lines: list[str] | None = Field(default=None, description="按原句位置返回替换后的文本，纯提示词保留原文。")


_WORD_GROUPS = {
    "引流导流": {
        "加微信": "看置顶", "加V": "看主页", "微信号": "主页简介", "vx": "主页",
        "私信领": "评论区交流", "私信我": "评论区聊聊", "二维码": "主页信息", "淘宝": "线上门店",
    },
    "极限词": {
        "最好": "超满意", "最牛": "超稳", "最低": "超划算", "全网第一": "口碑很稳", "第一": "首选",
        "顶级": "高定质感", "绝对": "基本", "100%": "几乎每次", "永久": "长久", "国家级": "专业级", "天花板": "标杆级",
    },
    "虚假承诺": {"包过": "稳妥配合", "稳赚": "更省心", "零风险": "更放心"},
}


def _word_rules(custom: str) -> dict[str, tuple[str, str]]:
    rules = {word.lower(): (group, replacement)
             for group, words in _WORD_GROUPS.items() for word, replacement in words.items()}
    for entry in re.split(r"[\r\n,，、]+", custom):
        word, _, replacement = entry.partition("=")
        if word.strip():
            rules[word.strip().lower()] = ("自定义", replacement.strip())
    return rules


def replace_banned(lines: list[str], hits: list[BannedHit]) -> list[str]:
    corrected = lines.copy()
    positions = {}
    # Right-to-left edits preserve the original code-point offsets.
    for hit in reversed(hits):
        if hit.suggestion:
            line = corrected[hit.beat_index]
            # A spoken match may cross a camera note or Markdown marker. Replace
            # only spoken characters and keep non-spoken source material intact.
            if hit.beat_index not in positions:
                positions[hit.beat_index] = set(_spoken_offsets(lines[hit.beat_index])[1])
            spoken = positions[hit.beat_index]
            annotations = "".join(line[i] for i in range(hit.start, hit.end) if i not in spoken)
            corrected[hit.beat_index] = line[:hit.start] + hit.suggestion + annotations + line[hit.end:]
    return corrected


def check_copy(lines: list[str], target_sec: TargetSeconds = 60, custom_words: str = "") -> Diagnostics:
    rules = _word_rules(custom_words)
    # Named alternatives keep the configured word and its replacement together
    # even when Unicode case-insensitive matching changes the spelling.
    ordered = sorted(rules, key=len, reverse=True)
    pattern = re.compile("|".join(f"(?P<w{i}>{re.escape(w)})" for i, w in enumerate(ordered)), re.I)
    hits = []
    spoken = [_spoken_offsets(line) for line in lines]
    for index, (line, offsets) in enumerate(spoken):
        for match in pattern.finditer(line):
            word = match.group()
            category, suggestion = rules[ordered[match.lastindex - 1]]
            hits.append(BannedHit(word=word, category=category, suggestion=suggestion, beat_index=index,
                                  start=offsets[match.start()], end=offsets[match.end() - 1] + 1))
    counts = [sum(ch.isalnum() for ch in line) for line, _ in spoken if line]
    count = sum(counts)
    duration = count / 4.5
    status = "ok"
    if duration < 0.9 * target_sec:
        status = "short"
    elif duration > 1.1 * target_sec:
        status = "long"
    first = counts[0] if counts else 0
    return Diagnostics(char_count=count, estimated_sec=round(duration, 1), target_sec=target_sec,
                       hook_char_count=first, hook_too_long=first > 18, duration_status=status, banned_hits=hits)


_STAGE = re.compile(r"【[^】]*】|\[[^\]]*\]|[（(]\s*(?:画面|镜头|转场|音效|配乐|字幕|旁白|停顿|动作|提示)[^）)]*[）)]")
_PREFIX = re.compile(r"^\s*(?:(?:[-+•]\s+)|(?:\d+|[一二三四五六七八九十]+)(?:[、．)）]|\.(?!\d))\s*)+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF"
                   "\u2194-\u21AA\u200D\uFE0E\uFE0F\U000E0020-\U000E007F©®™〰〽㊗㊙]+")
_MARKDOWN = str.maketrans("", "", "*#>`~_")


def _spoken_offsets(text: str) -> tuple[str, list[int]]:
    """Keep a source code-point index through each cleanup pass."""
    chars = list(enumerate(text))

    def strip_pattern(pattern: re.Pattern, keep_label: bool = False) -> None:
        retained = []
        cursor = 0
        for match in pattern.finditer("".join(ch for _, ch in chars)):
            retained.extend(chars[cursor:match.start()])
            if keep_label:
                retained.extend(chars[match.start(1):match.end(1)])
            cursor = match.end()
        retained.extend(chars[cursor:])
        chars[:] = retained

    strip_pattern(re.compile(r"!?\[([^\]]*)\]\(https?://[^)]*\)"), True)
    strip_pattern(_STAGE)
    strip_pattern(re.compile(r"[0-9#*]\ufe0f?\u20e3"))
    strip_pattern(_EMOJI)
    chars = [(i, ch) for i, ch in chars if ord(ch) not in _MARKDOWN]
    mapped = []
    cleaned = "".join(ch for _, ch in chars)
    for match in re.finditer(r"[^\r\n]+", cleaned):
        line = match.group()
        body = _PREFIX.sub("", line)
        if part := body.strip():
            start = match.start() + len(line) - len(body.lstrip())
            if mapped:
                mapped.append((chars[start - 1][0], " "))
            mapped.extend(chars[start:start + len(part)])
    return "".join(ch for _, ch in mapped), [i for i, _ in mapped]


def _sanitize_spoken(text: str) -> str:
    return _spoken_offsets(text)[0]


def library_summary(db: Database) -> str:
    with db.connect() as conn:
        custom = conn.execute("SELECT id, label FROM custom_domains ORDER BY sort_order, id").fetchall()
        assigned = {row[0] for row in conn.execute("""
            SELECT default_domain FROM roots WHERE enabled=1 AND default_domain IS NOT NULL
            UNION
            SELECT rr.domain_group FROM root_rules rr JOIN roots r ON r.id=rr.root_id
            WHERE r.enabled=1 AND rr.action='include' AND rr.domain_group IS NOT NULL
        """)}
        rows = conn.execute("""
            SELECT coalesce(c.rule_domain,c.domain_group) AS domain_group, count(*) AS clips,
                   sum(c.media_role='overlay_sticker' AND (
                       coalesce(c.rule_domain,c.domain_group)='social_proof' OR EXISTS (
                           SELECT 1 FROM effective_tags t WHERE t.clip_id=c.id AND t.state!='rejected'
                           AND (t.tag LIKE '%好评%' OR t.tag LIKE '%收款%' OR t.tag LIKE '%支付%')
                       )
                   )) AS proof
            FROM clips c JOIN files f ON c.file_id=f.id JOIN roots r ON f.root_id=r.id
            WHERE c.usable=1 AND f.online=1 AND NOT f.hidden AND NOT f.manual_hidden AND r.enabled=1 GROUP BY coalesce(c.rule_domain,c.domain_group)
        """).fetchall()
    counts = {row["domain_group"]: row["clips"] for row in rows}
    active = assigned | counts.keys()
    labels = {domain: label for domain, label in DOMAIN_LABELS.items() if domain in active}
    labels.update(custom)
    proof = sum(row["proof"] or 0 for row in rows)
    summary = f"好评/收款贴纸{proof}张；分类可用片段："
    omitted = False
    for domain in sorted(labels, key=lambda key: -counts.get(key, 0)):
        label = " ".join(labels[domain].split())
        item = f"{label}{counts.get(domain, 0)}、"
        if len(item) + len(summary) <= 149:
            summary += item
        else:
            omitted = True
    if not labels:
        return summary + "无"
    return summary.rstrip("、") + ("等" if omitted else "")


def _json_object(reply: str) -> dict:
    # raw_decode respects braces inside quoted strings and ignores trailing prose.
    decoder = json.JSONDecoder()
    for block in re.finditer(r"```(?:json)?\s*(.*?)```", reply, re.I | re.S):
        try:
            data = json.loads(block[1])
            if isinstance(data, dict) and data:
                return data
        except json.JSONDecodeError:
            pass
    for opening in re.finditer(r"\{", reply):
        try:
            data, _ = decoder.raw_decode(reply, opening.start())
        except json.JSONDecodeError:
            continue
        if data:
            return data
    raise ValueError("模型没有返回有效的 JSON 对象，请重新生成。")


_HOOK_STYLES = ("反差悬念", "结果前置", "痛点共鸣")
_MODE = {"polish": "保留原稿事实与口吻，润色、精简", "expand": "围绕一句话扩写，避免捏造事实",
         "clone": "先拆解对标原文的叙事结构，仅用用户自己的真实经历仿写，不照搬原句"}
_PLATFORM = {"douyin": "抖音：开门见山，短句推动节奏", "channels": "视频号：亲切可信，适合熟人间分享",
             "xiaohongshu": "小红书：第一人称经验，具体且方便收藏"}
_STYLE = {"story": "纪实故事：行动、转折、回收", "tips": "干货避坑：问题、原因、做法",
          "pain_contrast": "反差痛点：困扰、对比、改变"}


def _build_prompt(req: GenerateRequest, persona: str, summary: str, analysis_only: bool) -> str:
    instructions = (
        f"你是短视频中文口播编辑。人设：{persona}。平台：{_PLATFORM[req.platform]}。套路：{_STYLE[req.style]}。"
        f"任务：{_MODE[req.mode]}。选中一个钩子后的整篇口播目标 {req.target_sec} 秒，约 {round(req.target_sec * 4.5)} 字。"
        "只用提交的真实事实，不编造客户评价、收入或具体经历。口播文本只写能直接朗读的句子，"
        "镜头建议单独放在 visual_hint。只返回符合下述格式的 JSON 对象。"
    )
    if analysis_only:
        shape = '只分析参考文本的开头、中段和结尾分别起什么作用。只返回 {"structure_breakdown":"结构拆解"}。'
    elif req.action == "rewrite_beat":
        shape = ('仅重写指定下标的一句，保持与上下文连贯，返回 {"beat":{"text":"口播","visual_hint":"画面建议"}}。')
    else:
        shape = ('hooks 必须是三个 {style,text} 对象，按反差悬念、结果前置、痛点共鸣分别创作，三句不可重复。')
        if req.action == "hooks_only":
            shape += '为已有正文换一批开头，只返回 {"hooks":[...]}。'
        else:
            shape += ('返回 title,hooks,beats,hashtags,viral_notes,structure_breakdown。'
                      'beats 是逐句对象 {id,role,text,visual_hint} 的数组，首句 role 为“钩子”，随后至少一句正文。'
                      'hashtags 是字符串数组。viral_notes 写具体创作理由，仿写时在 structure_breakdown 拆解参考结构。')
    material = {"原稿或真实经历": req.source_text, "参考文本": req.reference_text, "额外要求": req.extra_instruction}
    if summary:
        material["素材库摘要"] = summary
    if not analysis_only and req.action != "generate":
        material["现有文案"] = req.existing_result.model_dump()
        if req.action == "rewrite_beat":
            material["句子下标（从零起）"] = req.beat_index
    return instructions + "\n" + shape + "\n用户素材：" + json.dumps(material, ensure_ascii=False)


def _clean_result(content: CopyContent) -> None:
    if len(content.hooks) != 3 or {h.style for h in content.hooks} != set(_HOOK_STYLES):
        raise ValueError("文案须包含三条不同路线的开头。")
    for hook in content.hooks:
        hook.text = _sanitize_spoken(hook.text)
    texts = {hook.text for hook in content.hooks}
    if "" in texts or len(texts) != 3:
        raise ValueError("开头清洗后为空或重复，请重新生成。")

    for beat in content.beats:
        beat.text = _sanitize_spoken(beat.text)
    chosen = content.hooks[content.selected_hook_index].text
    if content.beats and (content.beats[0].role == "钩子" or content.beats[0].text in texts):
        content.beats[0].text = chosen
        content.beats[0].role = "钩子"
    else:
        content.beats.insert(0, CopyBeat(role="钩子", text=chosen))
    if len(content.beats) < 2 or any(not beat.text for beat in content.beats):
        raise ValueError("模型缺少可朗读的正文，请重新生成。")
    # Preserve supplied card IDs where possible, including across single-beat rewrites.
    reserved = {beat.id for beat in content.beats if beat.id}
    seen = set()
    counter = 0
    for beat in content.beats:
        if not beat.id or beat.id in seen:
            counter += 1
            while f"b{counter}" in reserved:
                counter += 1
            beat.id = f"b{counter}"
            reserved.add(beat.id)
        seen.add(beat.id)


def _merge_reply(req: GenerateRequest, data: dict) -> CopyContent:
    if req.action == "generate":
        content = CopyContent.model_validate(data)
        if not content.title.strip() or not content.hashtags or not content.viral_notes.strip():
            raise ValueError("模型缺少标题、话题或创作说明，请重新生成。")
        if req.mode == "clone" and not content.structure_breakdown.strip():
            raise ValueError("模型缺少对标结构拆解，请重新生成。")
        return content
    content = req.existing_result.model_copy(deep=True)
    if req.action == "hooks_only":
        content.hooks = CopyContent.model_validate({"hooks": data.get("hooks")}).hooks
    else:
        beat = CopyBeat.model_validate(data.get("beat"))
        old = content.beats[req.beat_index]
        old.text = beat.text
        if "visual_hint" in beat.model_fields_set:
            old.visual_hint = beat.visual_hint
        if req.beat_index == 0:
            content.hooks[content.selected_hook_index].text = beat.text
    return content


def _redact_values(value, key: str):
    if isinstance(value, str):
        return value.replace(key, "已脱敏")
    if isinstance(value, list):
        return [_redact_values(item, key) for item in value]
    if isinstance(value, dict):
        return {name: _redact_values(item, key) for name, item in value.items()}
    return value


def generate(db: Database, settings: SettingsStore, req: GenerateRequest) -> GenerateResult:
    copy_config = settings.private()["copy"]
    analysis_only = req.mode == "clone" and not req.source_text.strip()
    if req.action == "generate" and not analysis_only and not req.source_text.strip():
        raise ValueError("请填写待润色的原稿或一句话灵感。")
    if not analysis_only and req.action != "generate":
        if req.existing_result is None:
            raise ValueError("请提供需要修改的现有文案。")
        _clean_result(req.existing_result)
        if req.action == "rewrite_beat" and (req.beat_index is None or req.beat_index >= len(req.existing_result.beats)):
            raise ValueError("请选择有效的逐句卡片。")

    content = CopyContent()
    endpoint = None
    model_name = ""
    elapsed_ms = 0
    if analysis_only and not req.reference_text.strip():
        content.structure_breakdown = "请先提供对标文案以拆解结构，再补充自己的真实经历。"
    else:
        endpoint = copy_endpoints.resolve_endpoint(db, settings, req.endpoint_id)
        from .workspaces import check_remote
        check_remote(db,endpoint.get("base_url"))
        summary = library_summary(db) if req.use_library_context and not analysis_only else ""
        prompt = _build_prompt(req, copy_config["persona"], summary, analysis_only)
        start = perf_counter()
        reply = copy_endpoints.complete(endpoint, prompt, structured=True)
        elapsed_ms = round((perf_counter() - start) * 1000)
        model_name = copy_endpoints.redact(endpoint["model_name"], endpoint)
        data = _json_object(reply)
        if analysis_only:
            breakdown = data.get("structure_breakdown")
            if not isinstance(breakdown, str) or not breakdown.strip():
                raise ValueError("模型未返回结构拆解，请重新分析。")
            content.structure_breakdown = breakdown.strip()
        else:
            try:
                content = _merge_reply(req, data)
            except ValidationError:
                raise ValueError("模型返回的文案字段格式无效，请重新生成。") from None

    if not analysis_only:
        _clean_result(content)
    # Redact decoded string values after TTS cleanup. JSON escapes or Markdown
    # in an upstream response can conceal a credential until this point.
    if endpoint and endpoint["api_key"]:
        try:
            content = CopyContent.model_validate(_redact_values(content.model_dump(), endpoint["api_key"]))
        except ValidationError:
            raise ValueError("模型返回的内容包含密钥，请检查端点配置。") from None
    lines = [beat.text for beat in content.beats]
    diagnostics = check_copy(lines, req.target_sec, copy_config["custom_banned_words"])
    return GenerateResult(**content.model_dump(), needs_user_story=analysis_only, clean_script="\n".join(lines),
                          diagnostics=diagnostics, model_used=model_name, latency_ms=elapsed_ms)


def build_engine_router(db: Database, settings: SettingsStore) -> APIRouter:
    router = APIRouter(prefix="/api/copy", tags=["文案工坊"])

    @router.post("/generate", description="生成口播，或只刷新钩子、重写指定句。空经历仿写只返回结构拆解。")
    def generate_copy(payload: GenerateRequest) -> GenerateResult:
        return generate(db, settings, payload)

    @router.post("/check", description="按字母、汉字和数字计数，每秒 4.5 字。目标时长上下 10% 内为 ok。")
    def inspect_copy(payload: CheckRequest) -> CheckResult:
        if payload.beats is None:
            lines = payload.text.splitlines()
        else:
            lines = [item.text if isinstance(item, CopyBeat) else item for item in payload.beats]
        result = check_copy(lines, payload.target_sec, settings.private()["copy"]["custom_banned_words"])
        replaced = replace_banned(lines, result.banned_hits) if payload.apply_replacements else None
        clean = "\n".join(filter(None, map(_sanitize_spoken, lines)))
        return CheckResult(**result.model_dump(), replaced_lines=replaced, clean_script=clean)

    return router
