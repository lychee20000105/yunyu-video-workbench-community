import json
import os
import re
import time
from typing import Optional
from urllib.parse import urlparse

import requests

from .network_safety import assert_safe_outbound_url, safe_outbound_session
from .settings import load_settings


DEFAULT_SYSTEM_PROMPT = """你是云屿摄影的短视频运营文案助手。请输出适合抖音竖版口播的中文文案，短句、口语、有本地县城真实感。人物为小云，云屿摄影主理人，地点为示例小城。业务包含跟拍、肖像写真、本地商家短视频运营。不要输出标题解释，只输出可直接口播的正文。"""


def generate_script_with_api(topic: str, extra_prompt: str = "", agent_name: str = "") -> str:
    settings = load_settings()
    api_key = (os.getenv("LLM_API_KEY") or settings.get("llm_api_key") or "").strip()
    api_base = (os.getenv("LLM_API_BASE") or settings.get("llm_api_base") or "https://api.openai.com/v1").rstrip("/")
    model = (os.getenv("LLM_MODEL") or settings.get("llm_model") or "").strip()
    if not api_key or not model:
        raise RuntimeError("未配置 LLM_API_KEY 或 LLM_MODEL，无法调用第三方文案 API。")

    fixed_prompt = _script_agent_prompt(settings, agent_name)
    extra = extra_prompt.strip()
    system_prompt = f"{fixed_prompt}\n\n本次补充要求：\n{extra}" if extra else fixed_prompt
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": topic},
        ],
        "temperature": 0.8,
    }
    response = _post_openai_chat(api_base, api_key, payload, timeout=90)
    data = response.json()
    content: Optional[str] = data.get("choices", [{}])[0].get("message", {}).get("content")
    if not content:
        raise RuntimeError("第三方文案 API 没有返回正文。")
    return content.strip()


def _script_agent_prompt(settings: dict, agent_name: str = "") -> str:
    agents = settings.get("script_agents") if isinstance(settings.get("script_agents"), list) else []
    selected = str(agent_name or settings.get("default_script_agent") or "").strip()
    for agent in agents:
        if isinstance(agent, dict) and str(agent.get("name") or "").strip() == selected:
            prompt = str(agent.get("prompt") or "").strip()
            if prompt:
                return prompt
    legacy = str(settings.get("llm_prompt") or "").strip()
    return legacy or DEFAULT_SYSTEM_PROMPT


def classify_segments_with_api(segments: list[dict], categories: list[str]) -> tuple[dict[int, list[str]], str, str]:
    settings = load_settings()
    provider = _category_provider(settings)
    clean_categories, clean_segments = _clean_classification_input(segments, categories)
    if not clean_segments or not clean_categories:
        return {}, "没有可分类的文案段或有效素材文件夹，使用规则兜底。", "keyword"
    if provider == "disabled":
        return _rule_labels(clean_segments, clean_categories), "AI 分类已关闭，使用文件夹名规则匹配。", "keyword"
    if provider == "ollama":
        labels, message, source = _classify_with_ollama(settings, clean_segments, clean_categories)
    else:
        labels, message, source = _classify_with_openai_api(settings, clean_segments, clean_categories)
    if not labels:
        labels = _rule_labels(clean_segments, clean_categories)
        if source in {"llm_local", "llm_api"}:
            message = f"{message}；模型未返回有效分类，已用文件夹名称规则补齐。"
            source = f"{source}_fallback"
        else:
            source = "keyword"
    labels = _guard_labels(clean_segments, clean_categories, labels)
    return labels, message, source


def summarize_script_with_local_ai(script: str) -> tuple[str, str]:
    """Return a filename-safe content summary no longer than six Chinese chars."""
    fallback = _fallback_summary(script)
    settings = load_settings()
    api_base = str(settings.get("ollama_api_base") or "http://127.0.0.1:11434").rstrip("/")
    model = str(settings.get("ollama_model") or "qwen2.5:3b").strip()
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "你只负责给短视频文案生成一个中文文件名摘要。要求：2到6个汉字，不要标点，不要解释，不要英文。",
            },
            {"role": "user", "content": script[:800]},
        ],
        "stream": False,
        "options": {"temperature": 0.1},
    }
    try:
        api_base = assert_safe_outbound_url(api_base)
        with safe_outbound_session() as session:
            response = session.post(
                f"{api_base}/api/chat",
                json=payload,
                timeout=45,
                allow_redirects=False,
            )
        if 300 <= response.status_code < 400:
            raise RuntimeError("模型服务重定向已被拒绝。")
        response.raise_for_status()
        content = response.json().get("message", {}).get("content", "")
        summary = _clean_summary(content)
        if summary:
            return summary, "llm_local"
    except Exception:
        pass
    return fallback, "fallback"


def ollama_status() -> dict:
    settings = load_settings()
    api_base = str(settings.get("ollama_api_base") or "http://127.0.0.1:11434").rstrip("/")
    model = str(settings.get("ollama_model") or "qwen2.5:3b").strip()
    status = {"ok": False, "api_base": api_base, "model": model, "running": False, "model_installed": False, "reachable": False, "message": ""}
    try:
        api_base = assert_safe_outbound_url(api_base)
        with safe_outbound_session() as session:
            version_response = session.get(f"{api_base}/api/version", timeout=3, allow_redirects=False)
        if 300 <= version_response.status_code < 400:
            raise RuntimeError("Ollama 服务重定向已被拒绝。")
        version_response.raise_for_status()
        status["running"] = True
        status["reachable"] = True
    except Exception as exc:
        status["message"] = f"Ollama 未启动或无法连接：{exc}"
        return status
    try:
        with safe_outbound_session() as session:
            tags_response = session.get(f"{api_base}/api/tags", timeout=10, allow_redirects=False)
        if 300 <= tags_response.status_code < 400:
            raise RuntimeError("Ollama 服务重定向已被拒绝。")
        tags_response.raise_for_status()
        models = tags_response.json().get("models", [])
        names = {item.get("name") for item in models if isinstance(item, dict)}
        status["model_installed"] = model in names
        status["ok"] = bool(status["model_installed"])
        status["message"] = "本地模型可用。" if status["ok"] else f"Ollama 已启动，但未找到模型 {model}。"
    except Exception as exc:
        status["message"] = f"Ollama 已启动，但读取模型列表失败：{exc}"
    return status


def _category_provider(settings: dict) -> str:
    if not settings.get("llm_category_enabled", True):
        return "disabled"
    provider = str(settings.get("llm_category_provider") or "ollama").strip()
    if provider not in {"ollama", "api", "disabled"}:
        return "ollama"
    return provider


def _clean_classification_input(segments: list[dict], categories: list[str]) -> tuple[list[str], list[dict]]:
    clean_categories = [str(category).strip() for category in categories if str(category).strip()]
    clean_segments = [
        {"index": index, "text": str(segment.get("text", "")).strip()}
        for index, segment in enumerate(segments)
        if str(segment.get("text", "")).strip()
    ]
    return clean_categories, clean_segments


def _classify_with_openai_api(settings: dict, clean_segments: list[dict], clean_categories: list[str]) -> tuple[dict[int, list[str]], str, str]:
    api_key = (os.getenv("LLM_API_KEY") or settings.get("llm_api_key") or "").strip()
    api_base = (os.getenv("LLM_API_BASE") or settings.get("llm_api_base") or "https://api.openai.com/v1").rstrip("/")
    model = (os.getenv("LLM_MODEL") or settings.get("llm_model") or "").strip()
    if not api_key or not model:
        return {}, "未配置第三方 API，使用规则兜底。", "keyword"
    try:
        response = _post_openai_chat(api_base, api_key, _openai_payload(model, clean_segments, clean_categories), timeout=90)
        content: Optional[str] = response.json().get("choices", [{}])[0].get("message", {}).get("content")
        parsed = _parse_json_list(content or "")
    except Exception as exc:
        return {}, f"第三方 API 分类失败，使用规则兜底：{exc}", "keyword"
    labels = _valid_labels(parsed, clean_categories)
    return labels, f"第三方 API 已为 {len(labels)} 段文案匹配素材分类。", "llm_api"


def _classify_with_ollama(settings: dict, clean_segments: list[dict], clean_categories: list[str]) -> tuple[dict[int, list[str]], str, str]:
    api_base = str(settings.get("ollama_api_base") or "http://127.0.0.1:11434").rstrip("/")
    model = str(settings.get("ollama_model") or "qwen2.5:3b").strip()
    payload = {
        "model": model,
        "messages": _classification_messages(clean_segments, clean_categories),
        "stream": False,
        "options": {"temperature": 0.05},
    }
    try:
        api_base = assert_safe_outbound_url(api_base)
        with safe_outbound_session() as session:
            response = session.post(
                f"{api_base}/api/chat",
                json=payload,
                timeout=120,
                allow_redirects=False,
            )
        if 300 <= response.status_code < 400:
            raise RuntimeError("Ollama 服务重定向已被拒绝。")
        response.raise_for_status()
        content = response.json().get("message", {}).get("content", "")
        parsed = _parse_json_list(content or "")
    except Exception as exc:
        return {}, f"本地 Ollama 分类失败，使用规则兜底：{exc}", "keyword"
    labels = _valid_labels(parsed, clean_categories)
    return labels, f"本地 Ollama 已为 {len(labels)} 段文案匹配素材分类。", "llm_local"


def _openai_payload(model: str, clean_segments: list[dict], clean_categories: list[str]) -> dict:
    return {
        "model": model,
        "messages": _classification_messages(clean_segments, clean_categories),
        "temperature": 0.05,
    }


def _classification_messages(clean_segments: list[dict], clean_categories: list[str]) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "你是短视频混剪素材分类助手。候选分类只来自当前素材库中真实有视频的文件夹名。"
                "必须从给定 categories 里选择，禁止发明新分类。"
                "按文案语义选择最应该出现的画面：说工作室、门店、300平、店里、空间，优先匹配门店/工作室/环境/内景类文件夹；"
                "只有明确说学习、进修、外出提升技术时才匹配学习进修；说客户、沟通、互动时匹配客户相关；说拍摄、摄影师、镜头时匹配拍摄过程或摄影师操作。"
                "每段输出 1 个主分类和最多 2 个备用分类。"
                "输出严格 JSON：[{\"index\":0,\"category\":\"分类名\",\"fallback_categories\":[\"备用1\",\"备用2\"]}]。"
                "不要输出解释、Markdown 或多余文字。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps({"categories": clean_categories, "segments": clean_segments}, ensure_ascii=False),
        },
    ]


def _valid_labels(parsed: list, clean_categories: list[str]) -> dict[int, list[str]]:
    category_set = set(clean_categories)
    labels: dict[int, list[str]] = {}
    for position, item in enumerate(parsed):
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index", position))
        except (TypeError, ValueError):
            continue
        candidates: list[str] = []
        category = str(item.get("category", "")).strip()
        if category:
            candidates.append(category)
        for key in ("fallback_categories", "fallbacks", "backup_categories", "alternates"):
            value = item.get(key)
            if isinstance(value, list):
                candidates.extend(str(category).strip() for category in value)
        valid = _dedupe([category_name for category_name in candidates if category_name in category_set])
        if valid:
            labels[index] = valid[:3]
    return labels


def _guard_labels(clean_segments: list[dict], clean_categories: list[str], labels: dict[int, list[str]]) -> dict[int, list[str]]:
    guarded = dict(labels)
    for segment in clean_segments:
        index = int(segment["index"])
        text = str(segment["text"])
        preferred = _rule_categories_for_text(text, clean_categories)
        if not preferred:
            continue
        current = guarded.get(index, [])
        if current and current[0] == preferred[0]:
            guarded[index] = _dedupe([*current, *preferred])[:3]
        else:
            guarded[index] = _dedupe([*preferred, *current])[:3]
    return guarded


def _rule_labels(clean_segments: list[dict], clean_categories: list[str]) -> dict[int, list[str]]:
    labels: dict[int, list[str]] = {}
    for segment in clean_segments:
        index = int(segment["index"])
        labels[index] = _rule_categories_for_text(str(segment["text"]), clean_categories)[:3]
    return {index: value for index, value in labels.items() if value}


def _rule_categories_for_text(text: str, categories: list[str]) -> list[str]:
    rules = [
        (("工作室", "300平", "三百平", "店里", "门店", "空间", "开了", "开出", "县城开"), ("门店", "工作室", "内景", "外景", "环境", "空间", "摄影棚"), 24),
        (("团队", "员工", "伙伴", "我们几个人", "大家一起", "老板和员工", "员工出镜"), ("团队", "员工", "老板员工", "出镜"), 22),
        (("我是", "小云", "主理人", "我自己"), ("摄影师", "拍摄", "门店", "工作室", "出镜"), 16),
        (("学习", "进修", "提升技术", "外出学", "培训"), ("学习", "进修", "培训"), 18),
        (("客户", "沟通", "互动", "接待", "到店", "好评"), ("客户", "沟通", "互动", "到店", "好评"), 18),
        (("拍摄", "跟拍", "摄影师", "镜头", "花絮", "现场"), ("拍摄", "摄影师", "花絮", "过程", "现场"), 16),
        (("修图", "调色", "后期", "精修"), ("修图", "调色", "后期"), 16),
        (("照片", "成片", "作品", "写真", "肖像"), ("成片", "写真", "作品", "照片"), 14),
        (("县城", "小城", "小地方", "家乡", "街道"), ("县城", "街道", "本地"), 8),
    ]
    scored: list[tuple[str, int]] = []
    for category in categories:
        score = 0
        if any(term in category for term in ("老板员工", "员工", "团队")) and not any(
            term in text for term in ("团队", "员工", "伙伴", "我们", "大家", "老板和员工", "员工出镜")
        ):
            score -= 18
        for triggers, category_terms, weight in rules:
            if any(term in text for term in triggers) and any(term in category for term in category_terms):
                score += weight
        if category in text:
            score += 8
        for token in _category_tokens(category):
            if token in text:
                score += 3
        score += sum(1 for char in category if char in text)
        if score > 0:
            scored.append((category, score))
    return [category for category, _ in sorted(scored, key=lambda item: item[1], reverse=True)]


def _category_tokens(category: str) -> list[str]:
    normalized = re.sub(r"[_\-\\/]+", " ", category)
    tokens = [token for token in re.split(r"\s+", normalized) if len(token) >= 2]
    if tokens:
        return tokens
    return [normalized[index:index + 2] for index in range(max(len(normalized) - 1, 0))]


def _parse_json_list(content: str) -> list:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\[[\s\S]*\]", text)
    if match:
        text = match.group(0)
    parsed = json.loads(text)
    if not isinstance(parsed, list):
        return []
    flattened: list = []
    for item in parsed:
        if isinstance(item, list):
            flattened.extend(item)
        else:
            flattened.append(item)
    return flattened


def _clean_summary(text: str) -> str:
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", text or "")
    chinese = "".join(re.findall(r"[\u4e00-\u9fff]", text))
    if len(chinese) >= 2:
        return chinese[:6]
    ascii_text = "".join(re.findall(r"[0-9A-Za-z]", text))
    return ascii_text[:6] or ""


def _fallback_summary(script: str) -> str:
    candidates = [
        ("工作室", "开店故事"),
        ("300平", "工作室"),
        ("学习", "学习进修"),
        ("进修", "学习进修"),
        ("客户", "客户互动"),
        ("拍摄", "拍摄花絮"),
        ("写真", "肖像写真"),
        ("县城", "县城创业"),
        ("小城", "小城创业"),
    ]
    for keyword, summary in candidates:
        if keyword in script:
            return summary[:6]
    chars = re.findall(r"[\u4e00-\u9fff]", script)
    return ("".join(chars[:6]) or "短视频")[:6]


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    for item in items:
        if item and item not in result:
            result.append(item)
    return result

# Copy Agent: local prompt skills distilled from public writing methods.
COPY_AGENT_SKILL_VERSION = "2026.07.10"
COPY_AGENT_SKILLS = [
    {
        "key": "douyin_script_v2",
        "name": "抖音创作总编 V2",
        "description": "从选题到成稿：3 秒钩子、真实细节、价值推进、自然互动，默认输出可直接口播正文。",
    },
    {"key": "keyword_script", "name": "关键词生成文案", "description": "输入主题、关键词或卖点，生成抖音口播文案。"},
    {"key": "hook_generator", "name": "钩子话题生成", "description": "围绕一个主题拆出开头钩子、冲突话题和互动问题。"},
    {"key": "competitor_breakdown", "name": "拆解别人文案", "description": "拆解爆款文案的钩子、情绪、结构、金句和可复用套路。"},
    {"key": "skill_polish", "name": "技能润色文案", "description": "按短句、口语、去 AI 味、本地县城真实感润色已有文案。"},
    {"key": "forbidden_check", "name": "违禁词检测", "description": "检测绝对化、效果承诺、价格刺激、导流等高风险表达。"},
    {"key": "blogger_distill", "name": "蒸馏博主风格", "description": "从多条博主文案里提炼可复用的写作风格卡和智能体提示词。"},
    {"key": "matrix_expand", "name": "选题矩阵扩展", "description": "把一个主题扩展成多角度选题、钩子、卖点和结尾互动。"},
]

SENSITIVE_WORD_RULES = {
    "绝对化": ["最", "第一", "顶级", "唯一", "全网", "必定", "百分百", "100%", "永久", "永远", "无敌", "国家级"],
    "效果承诺": ["保证", "保赚", "稳赚", "包过", "包治", "立刻见效", "马上爆单", "一定涨粉", "必火", "必爆"],
    "价格刺激": ["亏本", "跳楼价", "全城最低", "最低价", "秒杀价", "不要钱", "免费送"],
    "医疗健康": ["治疗", "治愈", "疗效", "根治", "药到病除"],
    "金融收益": ["稳赚不赔", "高收益", "躺赚", "日赚", "月入", "暴富"],
    "过度贬低": ["垃圾", "骗子", "坑爹", "割韭菜", "智商税"],
    "导流风险": ["加微信", "私信领", "扫码", "VX", "v信", "联系方式", "电话咨询"],
}


def list_copy_agent_skills() -> list[dict[str, str]]:
    return [dict(skill) for skill in COPY_AGENT_SKILLS]


def copy_agent_sources() -> dict:
    return {
        "version": COPY_AGENT_SKILL_VERSION,
        "integrated_methods": [
            "参考 yao-open-prompts 的 3 秒钩子与 60 秒口播节奏结构。",
            "参考 5tldr/claude-skills 的抖音脚本时间段拆分与口语化检查清单。",
            "参考 Viral Writer Skill 的核心观点、说服、情绪曲线、视角转换和互动钩子等 11 维拆解。",
            "参考 houbb/sensitive-word、wordscheck、funNLP 的敏感词分组检测思路，先做本地规则兜底。",
            "结合云屿摄影在小城的真实业务边界，加入事实锁定、县城语感和去夸大承诺规则。",
        ],
        "links": [
            "https://github.com/yaojingang/yao-open-prompts/blob/main/prompts/06-ai-content/douyin-viral-planner.md",
            "https://github.com/yaojingang/yao-open-prompts/blob/main/prompts/06-ai-content/spoken-viral-script.md",
            "https://github.com/5tldr/claude-skills/blob/main/skills/douyin-script/SKILL.md",
            "https://github.com/nashsu/Viral_Writer_Skill/blob/main/SKILL.md",
        ],
        "boundary": "只融合方法和提示词结构，不接入抖音爬虫、账号登录、Cookie 或自动搬运流程。",
    }


def run_copy_agent(
    action: str,
    content: str,
    extra_prompt: str = "",
    agent_name: str = "",
    history: list[dict] | None = None,
) -> dict:
    action = str(action or "").strip()
    content = str(content or "").strip()
    extra_prompt = str(extra_prompt or "").strip()
    agent_name = str(agent_name or "").strip()
    valid_actions = {skill["key"] for skill in COPY_AGENT_SKILLS}
    if action not in valid_actions:
        raise RuntimeError("未知的文案 Agent 动作。")
    if not content:
        raise RuntimeError("请输入要处理的关键词、文案或博主样本。")

    sensitive = check_sensitive_words(content)
    if action == "forbidden_check":
        return {
            "action": action,
            "result": _format_sensitive_report(sensitive),
            "sensitive": sensitive,
            "meta": {
                "source": "local_rules",
                "skill_version": COPY_AGENT_SKILL_VERSION,
                "can_apply_to_script": False,
                "can_save_as_agent": False,
            },
        }

    result = _run_copy_agent_llm(action, content, extra_prompt, agent_name, sensitive, history or [])
    response = {
        "action": action,
        "result": result.strip(),
        "sensitive": sensitive,
        "meta": {
            "source": "llm_api",
            "skill_version": COPY_AGENT_SKILL_VERSION,
            "can_apply_to_script": action in {"douyin_script_v2", "keyword_script", "skill_polish"},
            "can_save_as_agent": action == "blogger_distill",
        },
    }
    if action == "blogger_distill":
        response["agent_prompt"] = _extract_rewrite_prompt(result)
    return response


def check_sensitive_words(text: str) -> dict:
    text = str(text or "")
    categories: list[dict] = []
    total = 0
    for category, words in SENSITIVE_WORD_RULES.items():
        hits: list[dict] = []
        for word in words:
            count = text.count(word)
            if count:
                hits.append({"word": word, "count": count})
                total += count
        if hits:
            categories.append({"category": category, "hits": hits})
    level = "low"
    if total >= 5 or any(item["category"] in {"效果承诺", "金融收益", "医疗健康"} for item in categories):
        level = "high"
    elif total >= 2 or categories:
        level = "medium"
    return {"ok": total == 0, "level": level, "total": total, "categories": categories}


def _run_copy_agent_llm(
    action: str,
    content: str,
    extra_prompt: str,
    agent_name: str,
    sensitive: dict,
    history: list[dict],
) -> str:
    settings = load_settings()
    api_key = (os.getenv("LLM_API_KEY") or settings.get("llm_api_key") or "").strip()
    api_base = (os.getenv("LLM_API_BASE") or settings.get("llm_api_base") or "https://api.openai.com/v1").rstrip("/")
    model = (os.getenv("LLM_MODEL") or settings.get("llm_model") or "").strip()
    if not api_key or not model:
        raise RuntimeError("未配置 LLM_API_KEY 或 LLM_MODEL，文案 Agent 暂时只能做本地违禁词检测。")

    base_prompt = _script_agent_prompt(settings, agent_name)
    action_prompts = {
        "douyin_script_v2": """你是“抖音创作总编 V2”，负责把零散想法变成一条能直接拍、直接念的本地生活口播稿。
默认目标为 45-60 秒，除非用户指定其他时长。内部按 0-3 秒钩子、3-15 秒痛点或反差、15-45 秒真实细节与价值、45-55 秒收束、最后自然互动组织，但最终只输出连续口播正文，不输出时间码、标题或分析。
写作时检查：一个核心观点、具体支撑、可信说服、情绪触发、记忆句、情绪曲线、视角转换和自然互动。第一句必须让目标用户知道“这和我有关”，后续每 2-3 句推进一条新信息。
不得编造客户案例、成交数据、价格、奖项、人物经历；输入没有的事实，用稳妥表达或保留占位提醒，不得为了“爆款”虚构。不要写“家人们”“宝子们”“一定要看到最后”等模板腔，不强迫点赞关注。""",
        "keyword_script": "你是抖音本地生活口播文案生成 Agent。根据用户给的关键词、主题或卖点，生成一条可直接口播的短视频文案。结构必须包含：前3秒钩子、自我身份/地域/业务、观点或故事细节、自然互动结尾。句子要短，口语化，不要标题。",
        "hook_generator": "你是抖音选题钩子 Agent。围绕用户主题输出 8 组钩子方案。每组包含：钩子、冲突点、适合画面、结尾互动问题。优先使用年龄反差、县城创业、性别选择、客户质疑、技术追求、本地服务差异化等角度。",
        "competitor_breakdown": "你是短视频爆款文案拆解 Agent。拆解用户提供的文案，不抄袭原文，不复刻独特表达，只提炼方法。按 11 个维度输出：核心观点、支撑观点、说服方式、情绪触发、记忆句机制、情绪曲线、情绪层次、论证路径、视角转换、语言参数、互动钩子；最后给出可迁移到云屿摄影或本地商家的改写方向。",
        "skill_polish": "你是短视频文案润色 Agent。保留用户原意，按抖音口播节奏重写。要求：短句、口语、去 AI 味、有真实细节、有本地县城语感、减少空话套话，结尾自然引导评论。只输出润色后的正文。",
        "blogger_distill": "你是博主风格蒸馏 Agent。根据用户提供的多条样本文案，提炼可复用风格卡。输出必须包含：1. 风格定位；2. 常用钩子；3. 叙事结构；4. 情绪按钮；5. 禁止模仿的风险；6. 可保存为文案智能体的提示词。最后一段必须以【可保存提示词】开头，写成完整 system prompt。",
        "matrix_expand": "你是本地商家短视频选题矩阵 Agent。把用户主题扩成 12 条可拍选题。每条包含：选题、开头钩子、核心观点、建议素材分类、互动问题。优先适配摄影工作室和本地实体商家。",
    }
    sensitive_hint = _format_sensitive_report(sensitive)
    system_prompt = "\n\n".join(
        part
        for part in [
            base_prompt,
            action_prompts[action],
            f"内置 Skill 版本：{COPY_AGENT_SKILL_VERSION}。融合方法：3 秒钩子、时间段推进、11 维拆解、内容矩阵、去 AI 味润色、风格卡蒸馏和敏感词风险提示。",
            "不得输出违法违规、夸大承诺、绝对化广告语；发现风险表达要主动改成更稳妥的说法。",
            "本地生活事实规则：只使用用户输入或固定智能体提示词里明确给出的事实；县城语感来自具体人、地点、场景和动作，不靠堆砌‘接地气’形容词。",
            f"本地敏感词预检：\n{sensitive_hint}",
            f"本次补充要求：\n{extra_prompt}" if extra_prompt else "",
        ]
        if part
    )
    history_messages = _normalize_copy_agent_history(history)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            *history_messages,
            {"role": "user", "content": content},
        ],
        "temperature": 0.72 if action in {"douyin_script_v2", "keyword_script", "hook_generator", "matrix_expand"} else 0.45,
    }
    response = _post_openai_chat(api_base, api_key, payload, timeout=120)
    data = response.json()
    result: Optional[str] = data.get("choices", [{}])[0].get("message", {}).get("content")
    if not result:
        raise RuntimeError("文案 Agent 没有返回内容。")
    return result


def _normalize_copy_agent_history(history: list[dict]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in history[-12:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        normalized.append({"role": role, "content": content[:6000]})
    return normalized


def _format_sensitive_report(report: dict) -> str:
    if report.get("ok"):
        return "未命中本地高风险词，可继续人工复核语境。"
    lines = [f"风险等级：{report.get('level', 'medium')}；命中 {report.get('total', 0)} 处。"]
    for item in report.get("categories", []):
        hits = "、".join(f"{hit['word']}({hit['count']})" for hit in item.get("hits", []))
        lines.append(f"- {item.get('category')}：{hits}")
    lines.append("建议：把绝对化、承诺式、导流式表达改成事实描述、体验描述或引导到评论区自然互动。")
    return "\n".join(lines)


def _extract_rewrite_prompt(result: str) -> str:
    marker = "【可保存提示词】"
    text = str(result or "").strip()
    if marker in text:
        prompt = text.split(marker, 1)[1].strip()
    else:
        prompt = text
    prompt = re.sub(r"^```(?:text|markdown)?\s*", "", prompt)
    prompt = re.sub(r"\s*```$", "", prompt).strip()
    return prompt or DEFAULT_SYSTEM_PROMPT


def split_subtitles_with_api(
    text: str,
    *,
    min_chars: int = 5,
    max_chars: int = 15,
    style_hint: str = "",
    feedback: str = "",
) -> list[str]:
    """Ask the configured model to split a script into subtitle lines.

    The model may only add line breaks and remove punctuation.  The caller must
    still run the LCS coverage check, because an LLM cannot be trusted to obey
    a "do not rewrite" instruction on its own.
    """
    source = str(text or "").strip()
    if not source:
        return []
    settings = load_settings()
    api_key = (os.getenv("LLM_API_KEY") or settings.get("llm_api_key") or "").strip()
    api_base = (os.getenv("LLM_API_BASE") or settings.get("llm_api_base") or "https://api.openai.com/v1").rstrip("/")
    model = (os.getenv("LLM_MODEL") or settings.get("llm_model") or "").strip()
    if not api_key or not model:
        raise RuntimeError("未配置 LLM_API_KEY 或 LLM_MODEL，无法使用 AI 分行。")
    system_prompt = (
        "你是竖屏短视频字幕拆分器。只能断句和换行，禁止改写、增删、替换、调整顺序。"
        f"每行最多 {int(max_chars)} 个汉字，最少 {int(min_chars)} 个；删除所有标点符号。"
        "只输出 JSON 数组，例如 [\"第一行\",\"第二行\"]，不要输出解释。"
    )
    if style_hint.strip():
        system_prompt += f"\n风格要求：{style_hint.strip()[:500]}"
    if feedback.strip():
        system_prompt += f"\n上一版不合格，必须修正：{feedback.strip()[:500]}"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": source},
        ],
        "temperature": 0.1,
    }
    response = _post_openai_chat(api_base, api_key, payload, timeout=90)
    data = response.json()
    content = str(data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
    if not content:
        raise RuntimeError("模型没有返回字幕分行结果。")
    match = re.search(r"\[[\s\S]*\]", content)
    if not match:
        raise RuntimeError("模型返回的字幕不是 JSON 数组。")
    try:
        items = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise RuntimeError("模型返回的字幕 JSON 无法解析。") from exc
    lines = [str(item).strip() for item in items if str(item).strip()]
    if not lines:
        raise RuntimeError("模型返回了空字幕。")
    return lines


def _post_openai_chat(api_base: str, api_key: str, payload: dict, timeout: int = 90, retries: int = 2) -> requests.Response:
    """Call an OpenAI-compatible chat API with small network retries and user-readable errors."""
    try:
        canonical_base = _canonical_openai_api_base(api_base)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    url = f"{canonical_base.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "close",
    }
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = _send_openai_request(url, headers, payload, timeout)
            if response.status_code in {408, 409, 425, 429, 500, 502, 503, 504} and attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            if 300 <= response.status_code < 400:
                raise RuntimeError("模型服务重定向已被拒绝。")
            response.raise_for_status()
            return response
        except requests.exceptions.HTTPError as exc:
            raise RuntimeError(_openai_http_error_message(exc.response)) from exc
        except (
            requests.exceptions.SSLError,
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
        ) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(_openai_network_error_message(exc)) from exc
    raise RuntimeError(_openai_network_error_message(last_exc))


def _canonical_openai_api_base(api_base: str) -> str:
    value = str(api_base or "https://api.openai.com/v1").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.netloc.lower() == "api.deepseek.com" and parsed.path.rstrip("/") in {"", "/v1"}:
        value = "https://api.deepseek.com"
    return assert_safe_outbound_url(value)


def _send_openai_request(url: str, headers: dict, payload: dict, timeout: int) -> requests.Response:
    with safe_outbound_session() as session:
        return session.post(
            url,
            headers=headers,
            json=payload,
            timeout=(15, timeout),
            allow_redirects=False,
        )


def _openai_http_error_message(response: requests.Response | None) -> str:
    status = response.status_code if response is not None else "未知"
    body = ""
    if response is not None:
        try:
            data = response.json()
            if isinstance(data, dict):
                error = data.get("error")
                if isinstance(error, dict):
                    body = str(error.get("message") or error.get("code") or "")[:240]
                else:
                    body = str(data)[:240]
        except Exception:
            body = response.text[:240]
    suffix = f"：{body}" if body else ""
    return f"第三方文案 API 返回 HTTP {status}{suffix}。请检查模型名称、余额、Key 权限或 API 地址。"


def _openai_network_error_message(exc: Exception | None) -> str:
    raw = str(exc or "")[:260]
    if isinstance(exc, requests.exceptions.SSLError) or "SSL" in raw or "EOF" in raw:
        reason = "SSL 连接被提前关闭"
    elif isinstance(exc, requests.exceptions.Timeout) or "timed out" in raw.lower():
        reason = "请求超时"
    elif isinstance(exc, requests.exceptions.ConnectionError):
        reason = "网络连接失败"
    else:
        reason = "网络请求失败"
    return (
        f"第三方文案 API {reason}，已自动重试仍未成功。"
        "这通常是网络、代理、运营商链路或 API 服务临时波动，不是文案内容问题。"
        "请稍后重试；如果频繁出现，可以在配置中心把 API 地址切换到稳定的中转地址。"
    )
