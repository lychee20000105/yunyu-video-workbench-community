from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlparse

import requests

from .agent_store import AgentStore, MAX_AGENT_INPUT_BYTES, MAX_AGENT_INPUT_CHARS
from .llm import check_sensitive_words
from .network_safety import assert_safe_outbound_url, safe_outbound_session
from .settings import load_settings


TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
DEFAULT_MAX_ACTIVE_RUNS = 4


class RuntimeBusyError(RuntimeError):
    """Raised when the server has reached its configured task concurrency."""


def _max_active_runs() -> int:
    try:
        value = int(os.getenv("YUNYU_MAX_AGENT_RUNS", str(DEFAULT_MAX_ACTIVE_RUNS)))
    except ValueError:
        value = DEFAULT_MAX_ACTIVE_RUNS
    return max(1, min(value, 32))


MAX_AGENT_OUTPUT_CHARS = 120_000
MAX_AGENT_OUTPUT_BYTES = 512 * 1024
ACTION_LABELS = {
    "cheat-init": "建立账号标尺",
    "cheat-learn-from": "学习对标账号",
    "cheat-seed": "生成冷启动选题",
    "write": "创作文案",
    "cheat-score": "单稿隔离评分",
    "cheat-predict": "锁定流量预测",
    "cheat-shoot": "登记已拍摄",
    "cheat-publish": "登记已发布",
    "cheat-retro": "回收数据并复盘",
    "cheat-persona": "更新受众画像",
    "cheat-bump": "升级评分规则",
    "cheat-recommend": "推荐下一条",
    "cheat-trends": "抓取热点候选",
    "cheat-status": "查看校准看板",
    "cheat-migrate": "迁移校准数据",
    "account_analysis": "分析账号",
    "data_analysis": "分析运营数据",
    "forbidden_check": "风险表达检查",
    "chat": "继续对话",
}

ACTION_SKILLS = {
    key: key for key in ACTION_LABELS if key.startswith("cheat-")
}
ACTION_SKILLS.update(
    {
        "write": "cheat-seed",
        "account_analysis": "yunyu-account-diagnosis",
        "data_analysis": "yunyu-funnel-analysis",
        "forbidden_check": "yunyu-risk-check",
        "chat": "cheat-status",
    }
)

BLIND_SCORE_ACTIONS = {"cheat-score", "cheat-predict"}
CHEAT_SOURCE_REF = "77b903f9aa17c1a9a60ab57ef64ab9eba8a41cba"


class AgentCancelled(RuntimeError):
    pass


class AgentRuntime:
    def __init__(self, store: AgentStore | None = None):
        self.store = store or AgentStore()
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.RLock()

    def start_run(
        self,
        owner_id: str,
        thread_id: str,
        message: str,
        *,
        action: str = "",
        project_id: str = "yunyu",
        account_id: str = "",
        is_admin: bool = False,
        series_id: str = "",
        completion_meta: dict | None = None,
        on_failure: Callable[[Exception], None] | None = None,
        template: dict | None = None,
    ) -> dict:
        text = str(message or "").strip()
        if not text:
            raise ValueError("请输入要处理的内容。")
        if len(text) > MAX_AGENT_INPUT_CHARS or len(text.encode("utf-8")) > MAX_AGENT_INPUT_BYTES:
            raise ValueError("Agent 输入内容过大，请控制在 32,000 字以内。")
        if not account_id:
            raise ValueError("请先选择一个运营账号。")
        self.store.ensure_account_ready(account_id, owner_id, is_admin=is_admin)
        self.store.ensure_series_for_account(series_id, account_id)
        if not thread_id:
            thread = self.store.create_thread(owner_id, _title_from_message(text), project_id, account_id, series_id)
            thread_id = thread["id"]
        else:
            thread = self.store.get_thread(thread_id, owner_id, account_id)
            if thread.get("title") == "新对话":
                self.store.update_thread(thread_id, owner_id, title=_title_from_message(text), account_id=account_id)
        routed_action = route_action(action, text)
        selected_template = dict(template or {})
        template_id = str(selected_template.get("id") or "")
        template_name = str(selected_template.get("name") or "")
        self.store.add_message(
            thread_id,
            owner_id,
            "user",
            text,
            {"action": routed_action, "template_id": template_id, "template_name": template_name},
            account_id,
        )
        run = self.store.create_run(
            thread_id,
            owner_id,
            routed_action,
            text,
            template_id=template_id,
            template_name=template_name,
            account_id=account_id,
            series_id=series_id,
        )
        worker = threading.Thread(
            target=self._execute_run,
            args=(run["id"], owner_id, thread_id, text, routed_action, project_id, account_id, is_admin, series_id, completion_meta or {}, on_failure, selected_template),
            name=f"yunyu-agent-{run['id'][-8:]}",
            daemon=True,
        )
        with self._lock:
            active = sum(1 for item in self._threads.values() if item.is_alive())
            if active >= _max_active_runs():
                message = "服务器当前任务较多，请稍后重试。"
                self.store.append_event(run["id"], owner_id, "run.failed", {"message": message}, account_id)
                self.store.set_run_status(run["id"], owner_id, "failed", message, account_id)
                raise RuntimeBusyError(message)
            self._threads[run["id"]] = worker
            try:
                worker.start()
            except Exception as exc:
                self._threads.pop(run["id"], None)
                message = "服务器无法启动任务，请稍后重试。"
                self.store.append_event(run["id"], owner_id, "run.failed", {"message": message}, account_id)
                self.store.set_run_status(run["id"], owner_id, "failed", message, account_id)
                raise RuntimeBusyError(message) from exc
        return {
            **run,
            "thread_id": thread_id,
            "action_label": ACTION_LABELS.get(routed_action, "智能创作"),
            "skill_key": ACTION_SKILLS.get(routed_action, "cheat-status"),
        }

    def cancel_run(self, run_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._lock:
            run = self.store.get_run(run_id, owner_id, account_id)
            if run["status"] in TERMINAL_STATUSES:
                return run
            return self.store.request_cancel(run_id, owner_id, account_id)

    def _execute_run(
        self,
        run_id: str,
        owner_id: str,
        thread_id: str,
        message: str,
        action: str,
        project_id: str,
        account_id: str,
        is_admin: bool,
        series_id: str,
        completion_meta: dict,
        on_failure: Callable[[Exception], None] | None,
        template: dict,
    ) -> None:
        try:
            self.store.set_run_status(run_id, owner_id, "running", account_id=account_id)
            self.store.append_event(run_id, owner_id, "run.started", {"action": action, "label": ACTION_LABELS.get(action, action)}, account_id)

            self._tool_event(run_id, owner_id, "route_intent", "started", {"input": ACTION_LABELS.get(action, action)}, account_id)
            self._tool_event(run_id, owner_id, "route_intent", "completed", {"action": action}, account_id)
            self._check_cancel(run_id, owner_id, account_id)

            skill_key = ACTION_SKILLS.get(action, "cheat-status")
            self._tool_event(run_id, owner_id, "select_skill", "started", {"skill": skill_key}, account_id)
            self._tool_event(
                run_id,
                owner_id,
                "select_skill",
                "completed",
                {"skill": skill_key, "source_ref": CHEAT_SOURCE_REF if skill_key.startswith("cheat-") else "local"},
                account_id,
            )
            self._check_cancel(run_id, owner_id, account_id)

            blind_score = None
            if action in BLIND_SCORE_ACTIONS:
                self._tool_event(run_id, owner_id, "cheat-score-blind", "started", {"mode": "isolated-context"}, account_id)
                blind_score = self._blind_score(message)
                self._tool_event(
                    run_id,
                    owner_id,
                    "cheat-score-blind",
                    "completed",
                    {"mode": "isolated-context", "composite": blind_score["composite"], "dimensions": blind_score["scores"]},
                    account_id,
                )
                self._check_cancel(run_id, owner_id, account_id)

            self._tool_event(run_id, owner_id, "search_memory", "started", {"query": message[:160]}, account_id)
            context = self.store.search_context(owner_id, message, project_id, limit=6, account_id=account_id)
            context["account_context"] = self.store.account_context(account_id, owner_id, is_admin=is_admin)
            context["calibration"] = self.store.get_calibration_status(owner_id, account_id)
            if template:
                context["selected_template"] = {
                    "id": str(template.get("id") or ""),
                    "name": str(template.get("name") or ""),
                    "prompt": str((template.get("payload") or {}).get("prompt") or "")[:8000],
                    "example": str((template.get("payload") or {}).get("example") or "")[:1200],
                }
            if blind_score:
                context["blind_score"] = blind_score
            self._tool_event(
                run_id,
                owner_id,
                "search_memory",
                "completed",
                {"memory_count": len(context["memories"]), "knowledge_count": len(context["knowledge"])},
                account_id,
            )
            self._check_cancel(run_id, owner_id, account_id)

            history = self.store.list_messages(thread_id, owner_id, limit=24, account_id=account_id)
            preferences = (self.store.get_preferences(owner_id).get("preferences") or {})
            if action == "forbidden_check":
                result = _format_sensitive_report(check_sensitive_words(message))
                streaming = False
                self.store.append_event(run_id, owner_id, "message.delta", {"text": result}, account_id)
            else:
                result_parts: list[str] = []
                stream_info: dict[str, bool] = {}
                output_chars = 0
                output_bytes = 0
                for chunk in self._stream_model(action, message, history, context, stream_info, preferences):
                    self._check_cancel(run_id, owner_id, account_id)
                    if not chunk:
                        continue
                    chunk_chars = len(chunk)
                    chunk_bytes = len(chunk.encode("utf-8"))
                    if (
                        output_chars + chunk_chars > MAX_AGENT_OUTPUT_CHARS
                        or output_bytes + chunk_bytes > MAX_AGENT_OUTPUT_BYTES
                    ):
                        raise RuntimeError("鏅鸿兘杈撳嚭瓒呭嚭闄愬埗锛岃缂╃煭瑕佹眰鍚庨噸璇曘€?")
                    output_chars += chunk_chars
                    output_bytes += chunk_bytes
                    result_parts.append(chunk)
                    self.store.append_event(run_id, owner_id, "message.delta", {"text": chunk}, account_id)
                result = "".join(result_parts).strip()
                if not result:
                    raise RuntimeError("模型没有返回内容。")
                streaming = bool(stream_info.get("supported"))

            with self._lock:
                self._check_cancel(run_id, owner_id, account_id)
                workflow_meta = self._finalize_workflow(owner_id, thread_id, action, message, result, blind_score, account_id, series_id)
                artifact_kind = _artifact_kind(action)
                artifact = self.store.create_artifact(
                    thread_id,
                    run_id,
                    owner_id,
                    artifact_kind,
                    ACTION_LABELS.get(action, "智能创作结果"),
                    result,
                    {
                        "action": action,
                        "streaming": streaming,
                        "skill_key": skill_key,
                        "skill_source_ref": CHEAT_SOURCE_REF if skill_key.startswith("cheat-") else "local",
                        "template_id": str(template.get("id") or ""),
                        "template_name": str(template.get("name") or ""),
                        **workflow_meta,
                    },
                    account_id=account_id,
                    series_id=series_id,
                )
                self.store.add_message(thread_id, owner_id, "assistant", result, {"run_id": run_id, "artifact_id": artifact["id"]}, account_id)
                self.store.append_event(
                    run_id,
                    owner_id,
                    "artifact.created",
                    {"artifact": {key: artifact[key] for key in ("id", "kind", "title", "created_at")}},
                    account_id,
                )
                saved_memory = self._capture_memory(owner_id, project_id, message, run_id, account_id) if preferences.get("auto_memory", True) else None
                completed_payload = {
                    "artifact_id": artifact["id"],
                    "streaming": streaming,
                    "memory_saved": bool(saved_memory),
                    **completion_meta,
                }
                self.store.append_event(run_id, owner_id, "run.completed", completed_payload, account_id)
                self.store.set_run_status(run_id, owner_id, "completed", account_id=account_id)
        except AgentCancelled:
            if on_failure:
                try:
                    on_failure(AgentCancelled("用户停止生成"))
                except Exception:
                    pass
            self.store.append_event(run_id, owner_id, "run.cancelled", {"message": "已停止生成。"}, account_id)
            self.store.set_run_status(run_id, owner_id, "cancelled", account_id=account_id)
        except Exception as exc:
            if on_failure:
                try:
                    on_failure(exc)
                except Exception:
                    pass
            safe_error = _safe_agent_error(exc)
            self.store.append_event(run_id, owner_id, "run.failed", {"message": safe_error}, account_id)
            self.store.set_run_status(run_id, owner_id, "failed", safe_error, account_id)
        finally:
            with self._lock:
                self._threads.pop(run_id, None)

    def _tool_event(self, run_id: str, owner_id: str, tool: str, state: str, payload: dict, account_id: str = "") -> None:
        event_type = "tool.started" if state == "started" else "tool.completed"
        self.store.record_tool_event(run_id, owner_id, tool, state, payload, account_id)
        self.store.append_event(run_id, owner_id, event_type, {"tool": tool, **payload}, account_id)

    def _check_cancel(self, run_id: str, owner_id: str, account_id: str = "") -> None:
        if self.store.is_cancel_requested(run_id, owner_id, account_id):
            raise AgentCancelled("cancelled")

    def _stream_model(self, action: str, message: str, history: list[dict], context: dict, stream_info: dict[str, bool], preferences: dict | None = None) -> Iterator[str]:
        settings = load_settings()
        api_key = (os.getenv("LLM_API_KEY") or settings.get("llm_api_key") or "").strip()
        api_base = (os.getenv("LLM_API_BASE") or settings.get("llm_api_base") or "https://api.openai.com/v1").strip()
        model = (os.getenv("LLM_MODEL") or settings.get("llm_model") or "").strip()
        if not api_key or not model:
            raise RuntimeError("文案模型尚未配置，请让管理员在设置中填写模型地址、密钥和模型名称。")
        messages = [
            {"role": "system", "content": build_system_prompt(action, context, settings, preferences or {})},
            *[
                {"role": item["role"], "content": str(item.get("content") or "")[:12000]}
                for item in history[-16:-1]
                if item.get("role") in {"user", "assistant"}
            ],
            {"role": "user", "content": message},
        ]
        payload = {"model": model, "messages": messages, "temperature": _temperature(action), "stream": True}
        url = f"{_canonical_api_base(api_base)}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "Accept": "text/event-stream"}
        with safe_outbound_session() as session:
            response = session.post(
                url,
                headers=headers,
                json=payload,
                timeout=(15, 180),
                stream=True,
                allow_redirects=False,
            )
            if response.status_code >= 300:
                raise RuntimeError(_http_error(response))
            content_type = str(response.headers.get("content-type") or "").lower()
            if "text/event-stream" not in content_type and "application/x-ndjson" not in content_type:
                stream_info["supported"] = False
                data = response.json()
                text = str(data.get("choices", [{}])[0].get("message", {}).get("content") or "")
                if text:
                    yield text
                return
            stream_info["supported"] = True
            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                line = str(raw_line).strip()
                if line.startswith("data:"):
                    line = line[5:].strip()
                if line == "[DONE]":
                    break
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                choice = (data.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                text = delta.get("content")
                if isinstance(text, str) and text:
                    yield text

    def _blind_score(self, draft: str) -> dict:
        settings = load_settings()
        api_key = (os.getenv("LLM_API_KEY") or settings.get("llm_api_key") or "").strip()
        api_base = (os.getenv("LLM_API_BASE") or settings.get("llm_api_base") or "https://api.openai.com/v1").strip()
        model = (os.getenv("LLM_MODEL") or settings.get("llm_model") or "").strip()
        if not api_key or not model:
            raise RuntimeError("内容模型尚未配置，无法执行隔离盲评。")
        system = """你是 cheat-on-content 的隔离盲评通道。你只能读取当前稿件和以下 v0 等权 rubric，不得猜测或索取发布后数据，也不得读取会话记忆。
七个维度均为 0-5 整数：ER 情感共鸣、SR 社会议题共振、HP 前三秒钩子、QL 可独立传播的金句、NA 叙事弧线、AB 受众广度、SAT 反讽或表达层次。
只输出 JSON，不要 Markdown：{"scores":{"ER":0,"SR":0,"HP":0,"QL":0,"NA":0,"AB":0,"SAT":0},"evidence":{"ER":"证据"},"warnings":["风险"]}。每项证据不超过 50 字。"""
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": draft[:16000]}],
            "temperature": 0.1,
            "stream": False,
        }
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        with safe_outbound_session() as session:
            response = session.post(
                f"{_canonical_api_base(api_base)}/chat/completions",
                headers=headers,
                json=payload,
                timeout=(15, 180),
                allow_redirects=False,
            )
            if response.status_code >= 300:
                raise RuntimeError(_http_error(response))
            content = str(response.json().get("choices", [{}])[0].get("message", {}).get("content") or "")
        data = _extract_json_object(content)
        dimensions = ("ER", "SR", "HP", "QL", "NA", "AB", "SAT")
        raw_scores = data.get("scores") if isinstance(data.get("scores"), dict) else {}
        scores: dict[str, int] = {}
        for dimension in dimensions:
            value = raw_scores.get(dimension)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise RuntimeError(f"隔离盲评缺少 {dimension} 分数，请重试。")
            scores[dimension] = max(0, min(5, int(round(value))))
        evidence = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
        warnings = data.get("warnings") if isinstance(data.get("warnings"), list) else []
        composite = round(sum(scores.values()) / 7 / 5 * 10, 2)
        return {
            "scores": scores,
            "evidence": {key: str(evidence.get(key) or "未提供证据")[:120] for key in dimensions},
            "warnings": [str(item)[:200] for item in warnings[:8]],
            "composite": composite,
            "scored_by": "isolated-context-v1",
        }

    def _finalize_workflow(
        self,
        owner_id: str,
        thread_id: str,
        action: str,
        message: str,
        result: str,
        blind_score: dict | None,
        account_id: str,
        series_id: str,
    ) -> dict:
        base = {"workflow": "cheat-on-content", "locked": False}

        def linked_or_resolved(statuses: set[str]) -> dict | None:
            items = self.store.list_content_items(owner_id, account_id)
            resolved = _resolve_content_item(items, message, statuses)
            if resolved:
                return resolved
            for artifact in self.store.list_artifacts(owner_id, thread_id, account_id):
                content_id = str((artifact.get("metadata") or {}).get("content_id") or "")
                if not content_id:
                    continue
                try:
                    linked = self.store.get_content_item(content_id, owner_id, account_id)
                except ValueError:
                    continue
                if linked.get("status") in statuses:
                    return linked
            return None

        if action == "cheat-bump":
            rubric_key = _rubric_key_for_message(message)
            settings = load_settings()
            reviewer_configured = bool(settings.get("review_model") or settings.get("review_model_name"))
            rubric = self.store.create_rubric_version(rubric_key, {}, reviewer_configured)
            return {
                **base,
                "rubric_key": rubric_key,
                "rubric_version": rubric["version"],
                "record_status": rubric["status"],
                "validation": rubric.get("validation") or {},
            }

        if action == "cheat-shoot":
            item = linked_or_resolved({"draft", "predicted"})
            if not item:
                return {**base, "record_status": "needs_content_title"}
            updated = self.store.update_content_status(item["id"], owner_id, "shot", account_id=account_id)
            return {**base, "content_id": updated["id"], "record_status": "shot"}
        if action == "cheat-publish":
            item = linked_or_resolved({"draft", "predicted", "shot"})
            if not item:
                return {**base, "record_status": "needs_content_title"}
            updated = self.store.update_content_status(
                item["id"],
                owner_id,
                "published",
                published_url=_extract_url(message),
                published_at=_extract_publish_time(message),
                account_id=account_id,
            )
            return {**base, "content_id": updated["id"], "record_status": "published"}
        if action == "cheat-retro":
            item = linked_or_resolved({"published"})
            if not item:
                return {**base, "record_status": "needs_content_title"}
            metrics = _extract_metrics(message)
            metric_record = self.store.add_metrics(item["id"], owner_id, {**metrics, "account_id": account_id}, "manual-agent") if metrics else None
            learnings = _extract_learnings(result)
            retro = self.store.create_retrospective(item["id"], owner_id, result, learnings, account_id)
            observation = self.store.create_observation(
                account_id,
                owner_id,
                {
                    "kind": "retro",
                    "statement": learnings[0] if learnings else "复盘已保存，等待下一轮数据验证。",
                    "status": _observation_status(result),
                    "direction": _observation_direction(result),
                    "source_content_id": item["id"],
                    "evidence": {"retrospective_id": retro["id"], "metrics_id": metric_record["id"] if metric_record else ""},
                },
            )
            return {
                **base,
                "content_id": item["id"],
                "retrospective_id": retro["id"],
                "metrics_id": metric_record["id"] if metric_record else "",
                "record_status": "retrospected",
                "metrics_saved": bool(metric_record),
                "observation_id": observation["id"],
            }
        if action != "cheat-predict":
            return base
        contract = _parse_prediction_contract(result, blind_score or {})
        item = self.store.create_content_item(
            owner_id,
            {
                "platform": contract.get("platform") or "douyin",
                "title": contract.get("title") or _title_from_message(message),
                "body": _draft_from_prediction_request(message),
                "status": "draft",
                "metadata": {
                    "created_by": "cheat-predict",
                    "skill_source_ref": CHEAT_SOURCE_REF,
                    "blind_scored_by": (blind_score or {}).get("scored_by", "unknown"),
                },
                "account_id": account_id,
                "series_id": series_id,
            },
        )
        prediction = self.store.create_prediction(
            item["id"],
            owner_id,
            {
                "rubric_key": "cheat-opinion-video-v0",
                "scores": contract,
                "prediction_text": result,
                "reconstructed": False,
                "account_id": account_id,
            },
        )
        return {
            "workflow": "cheat-on-content",
            "locked": True,
            "content_id": item["id"],
            "prediction_id": prediction["id"],
            "prediction": {
                "traffic_range": contract["traffic_range"],
                "center_estimate": contract["center_estimate"],
                "confidence": contract["confidence"],
                "probabilities": contract["probabilities"],
                "composite": contract["composite"],
                "immutable": True,
            },
        }

    def _capture_memory(self, owner_id: str, project_id: str, message: str, run_id: str, account_id: str) -> dict | None:
        normalized = re.sub(r"\s+", " ", message).strip()
        explicit = re.search(r"(?:请)?记住[：:，, ]*(.+)", normalized)
        preference = any(token in normalized for token in ("以后都", "以后默认", "我喜欢", "我不喜欢", "我负责"))
        if not explicit and not preference:
            return None
        content = explicit.group(1).strip() if explicit else normalized
        return self.store.add_memory(
            owner_id,
            content,
            scope="personal",
            category="explicit" if explicit else "preference",
            project_id=project_id,
            source_type="conversation",
            source_id=run_id,
            pinned=bool(explicit),
            confidence=1.0 if explicit else 0.85,
            account_id=account_id,
        )


def route_action(explicit: str, text: str) -> str:
    value = str(explicit or "").strip()
    value = {
        "score": "cheat-score",
        "predict": "cheat-predict",
        "retro": "cheat-retro",
        "breakdown": "cheat-learn-from",
        "topic_plan": "cheat-seed",
    }.get(value, value)
    if value in ACTION_LABELS:
        return value
    rules = [
        ("forbidden_check", ("违禁", "风险词", "敏感词")),
        ("cheat-migrate", ("迁移校准数据", "schema 版本", "升级 state")),
        ("cheat-bump", ("升级 rubric", "升级评分规则", "更新公式")),
        ("cheat-retro", ("T+3", "复盘", "发布数据", "为什么扑", "表现不好")),
        ("cheat-publish", ("已发布", "发布链接", "登记发布")),
        ("cheat-shoot", ("拍完了", "录完了", "已拍摄")),
        ("cheat-predict", ("锁定预测", "预测流量", "会不会爆", "发布前判断")),
        ("cheat-score", ("打分这篇", "单稿评分", "逐维评分")),
        ("cheat-learn-from", ("学习对标", "找对标", "拆对标账号", "导入对标")),
        ("cheat-persona", ("受众画像", "我的观众", "更新 persona")),
        ("cheat-trends", ("抓热点", "热点候选", "今天有什么可做")),
        ("cheat-recommend", ("推荐下一条", "下一条拍什么", "从候选池推荐")),
        ("cheat-seed", ("冷启动选题", "首批选题", "我不知道拍什么")),
        ("cheat-status", ("校准状态", "运营看板", "待复盘")),
        ("cheat-init", ("初始化账号", "建立账号标尺", "首次使用")),
        ("data_analysis", ("分析数据", "表格", "播放量", "转化率", "投放数据")),
        ("account_analysis", ("分析账号", "账号诊断", "账号定位")),
        ("cheat-learn-from", ("拆解", "参考文案", "对标内容", "爆款结构")),
        ("cheat-seed", ("选题", "内容日历", "运营计划", "下周发什么")),
        ("write", ("写文案", "生成文案", "口播", "改写", "润色")),
    ]
    return next((action for action, keywords in rules if any(keyword in text for keyword in keywords)), "chat")


def _rubric_key_for_message(text: str) -> str:
    value = str(text or "")
    if any(token in value for token in ("小红书", "摄影笔记", "照片笔记")):
        return "xiaohongshu-photography"
    if any(token in value for token in ("本地商家", "到店", "商家运营")):
        return "local-business-operations"
    return "douyin-local-spoken"


def build_system_prompt(action: str, context: dict, settings: dict, preferences: dict | None = None) -> str:
    preferences = preferences or {}
    action_prompts = {
        "cheat-init": "按 cheat-init 建立账号标尺。一次性收集平台、账号阶段、内容形态、典型时长、发布频率和历史播放基线；缺失信息用一个紧凑清单询问，不堆配置术语。输出初始化结果、当前置信度和第一轮动作。",
        "cheat-learn-from": "按 cheat-learn-from 学习对标账号。只分析用户有权使用或公开可引用的 5-10 个样本，提炼钩子、结构、情绪、传播机制和可迁移规律；不得复制独特表达。明确哪些是事实、观察和待验证假设。",
        "cheat-seed": "按 cheat-seed 生成冷启动选题。优先给 5 个维度组合差异明显的选题，覆盖 ER、SR、HP、QL、NA、AB、SAT，不把前 5 条都做成同款；每条给钩子、核心赌注和验证指标。",
        "write": "在 cheat-on-content 选题实验框架下把输入写成能直接拍的稿子。先锁定真实事实，再写前三秒钩子、具体细节、推进、可传播句和自然行动；默认输出成稿，并提醒下一步做隔离评分。",
        "cheat-score": "按 cheat-score 输出单稿评分。必须采用系统提供的隔离盲评分，不读取或猜测本稿发布后数据。逐项解释 ER、SR、HP、QL、NA、AB、SAT 与 composite，指出最强驱动和最强限制；评分本身不写成流量承诺。",
        "cheat-predict": "按 cheat-predict 生成正式发布前盲预测。必须采用系统提供的隔离盲评分，输出完整 7 组件：输入快照、预测主体、推理因素、锚点对比、反事实场景、关键校准假设、复盘占位。预测必须包含流量区间、中枢、5 桶概率且总和 100%、当前置信度、假设和风险。不得承诺必爆，不得引用本稿发布后数据。严格使用下方字段名，便于系统锁定记录。",
        "cheat-shoot": "按 cheat-shoot 登记拍摄完成，区分拍前稿和最终拍摄稿。提醒如果改稿超过约 30%，应新增 v2 预测而不是覆盖 v1；输出已拍未发 buffer 变化和下一步。",
        "cheat-publish": "按 cheat-publish 登记平台、发布时间和链接，把内容加入待 T+3 复盘；不得自动登录、自动发布或索取 Cookie。先列登记结果，再给到期复盘日期。",
        "cheat-retro": "按 cheat-retro 只追加复盘。对照锁定预测和真实 T+3 数据，计算赞播比、评播比、分播比等已有字段；逐条说明被验证和被推翻的判断，提取可追溯观察，并记录偏高、偏低或命中。不得事后修改预测。",
        "cheat-persona": "按 cheat-persona 从评论、线索和对标种子聚类受众画像。区分有数据支持的群体、语言和动机与待验证推断，不凭空虚构年龄、收入或规模。",
        "cheat-bump": "按 cheat-bump 升级 rubric。只有历史样本达到门槛才提案；必须全量重打历史样本、验证排序一致性并要求独立审核。样本不足或审核模型未配置时明确保持待审核，绝不假装通过。",
        "cheat-recommend": "按 cheat-recommend 从候选池推荐下一条，至少给一个稳妥选题和一个实验选题，展示各维度、锚点与推荐理由；不能只按 composite 最高值机械选择。",
        "cheat-trends": "按 cheat-trends 把公开热点转成候选项。标注来源与抓取时间，区分热点事实和适配推断，去除与账号定位无关的热度噪声。",
        "cheat-status": "按 cheat-status 汇总待写、待拍、已拍未发、待 T+3 复盘、校准样本、当前置信度、最近偏差方向和 rubric 状态。先给一个最需要处理的动作。",
        "cheat-migrate": "按 cheat-migrate 说明数据结构迁移影响和验证项。只做向前迁移，保留预测、复盘和审计历史，不静默改写旧预测。",
        "account_analysis": "从定位、人群、内容结构、信任、搜索、转化和数据记录诊断账号。先给结论，再给三个最优先动作。",
        "data_analysis": "只依据用户提供的数据计算。明确分开事实、计算结果和推断，指出数据缺口，给下一轮实验。",
        "chat": "作为内容运营 Agent 连续对话，优先沿 cheat-on-content 的选题、成稿、盲预测、发布、T+3 复盘和规则进化闭环推进。",
    }
    memory_lines = [f"- {item['content']}" for item in context.get("memories", [])[:6]]
    knowledge_lines = [f"- {item['title']}：{item['excerpt']}" for item in context.get("knowledge", [])[:6]]
    agent_names = ", ".join(item.get("name", "") for item in settings.get("script_agents", []) if item.get("name"))
    style = {"concise": "回复偏简洁：先给可直接使用的结果，解释控制在必要范围。", "detailed": "回复偏详细：给出结果后补充关键依据、风险和执行步骤。"}.get(str(preferences.get("agent_response_style") or "balanced"), "回复保持平衡：先给结果，再给少量关键依据和下一步。")
    platform = {"douyin": "抖音", "xiaohongshu": "小红书", "wechat": "视频号"}.get(str(preferences.get("default_platform") or "douyin"), "抖音")
    calibration = context.get("calibration") or {}
    account_context = context.get("account_context") or {}
    account = account_context.get("account") or {}
    intake = account_context.get("intake") or {}
    profile = account.get("profile") or {}
    account_line = (
        f"当前工作边界：商家项目《{account.get('merchant_name') or account.get('merchant_project_code') or '未命名'}》 / "
        f"运营账号《{account.get('name') or '未命名'}》 / 平台 {account.get('platform') or '未设置'}。"
        f"账号前采状态：{intake.get('status') or account.get('status') or 'draft'}。"
    )
    account_profile_line = "账号档案：" + json.dumps(profile, ensure_ascii=False)[:6000] if profile else "账号档案尚未补充。"
    blind_score = context.get("blind_score") or {}
    calibration_line = (
        f"当前校准状态：已完成 {calibration.get('calibration_samples', 0)} 个复盘样本，"
        f"置信度为 {calibration.get('confidence_label', '极低')}，"
        f"基准播放为 {calibration.get('baseline_plays') or '尚未建立'}，待复盘 {calibration.get('pending_retros', 0)} 条。"
    )
    blind_line = ""
    if blind_score:
        blind_line = (
            "隔离盲评结果（必须使用，不得偷偷重打）："
            + " / ".join(f"{key}={value}" for key, value in blind_score.get("scores", {}).items())
            + f"，composite={blind_score.get('composite')}。证据："
            + "；".join(f"{key}:{value}" for key, value in blind_score.get("evidence", {}).items())
        )
    prediction_contract = ""
    if action == "cheat-predict":
        prediction_contract = """预测结果开头必须逐行使用以下字段，值不可留空：
流量区间：<最可能区间>
中枢估计：<点估计>
置信度：<极低/低/偏低/中/较高/高 + 原因>
概率分布：
- 底部：N%
- 基础盘：N%
- 命中：N%
- 小爆：N%
- 大爆：N%
一句话判断：<最强驱动 + 最强限制>
之后再完整输出七维盲评、推理因素、锚点对比、反事实场景、关键校准假设和“复盘待 T+3 数据”占位。冷启动时概率要更平，不能照搬大号绝对流量桶。"""
    selected_template = context.get("selected_template") or {}
    template_instruction = ""
    if selected_template:
        template_instruction = (
            f"本轮已授权使用文案模板《{selected_template.get('name') or '未命名模板'}》。\n"
            f"模板写作要求：{selected_template.get('prompt') or '保持模板用途和结构。'}\n"
            f"模板示例仅用于理解结构，不得照抄：{selected_template.get('example') or '无'}"
        )
    return "\n\n".join(
        part
        for part in [
            "你是云屿内容运营 Agent，服务小城本地摄影工作室、小团队和本地实体商家。界面面向小白，所以回答先给结果和下一步，不堆技术解释。",
            account_line,
            account_profile_line,
            "硬规则：不得编造客户、价格、成交、播放、奖项和效果；不得自动发布或要求账号 Cookie；不输出绝对化承诺；事实不足时明确写待补充。",
            "cheat-on-content 三条原则：发布前盲预测不可回改；rubric 升级必须历史全量重打并审核；被数据推翻或已吸收的观察不长期堆在工作规则里。",
            action_prompts.get(action, action_prompts["chat"]),
            template_instruction,
            calibration_line,
            blind_line,
            prediction_contract,
            f"当前用户偏好：{style} 未特别说明平台时默认按{platform}处理。",
            "可用角色预设：" + agent_names if agent_names else "",
            "相关个人/项目记忆：\n" + "\n".join(memory_lines) if memory_lines else "",
            "相关只读知识：\n" + "\n".join(knowledge_lines) if knowledge_lines else "",
            "输出语言：简体中文。标题和列表只在能帮助小白快速使用时出现。",
        ]
        if part
    )


def _title_from_message(text: str) -> str:
    draft = _draft_from_prediction_request(text)
    value = next((line.strip() for line in draft.splitlines() if line.strip()), draft)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:30] + ("…" if len(value) > 30 else "")


def _artifact_kind(action: str) -> str:
    return {
        "write": "copy",
        "cheat-init": "account_baseline",
        "cheat-learn-from": "benchmark_report",
        "cheat-seed": "topic_candidates",
        "cheat-score": "scorecard",
        "cheat-predict": "prediction",
        "cheat-shoot": "shoot_record",
        "cheat-publish": "publish_record",
        "cheat-retro": "retrospective",
        "cheat-persona": "audience_profile",
        "cheat-bump": "rubric_proposal",
        "cheat-recommend": "topic_recommendation",
        "cheat-trends": "trend_candidates",
        "cheat-status": "calibration_status",
        "cheat-migrate": "migration_report",
        "account_analysis": "account_report",
        "data_analysis": "data_report",
        "forbidden_check": "risk_report",
    }.get(action, "note")


def _temperature(action: str) -> float:
    return 0.7 if action in {"write", "cheat-seed", "cheat-trends"} else 0.25 if action in BLIND_SCORE_ACTIONS else 0.35


def _extract_json_object(content: str) -> dict:
    text = str(content or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            raise RuntimeError("隔离盲评没有返回可解析结果，请重试。")
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise RuntimeError("隔离盲评结果格式不正确，请重试。") from exc
    if not isinstance(data, dict):
        raise RuntimeError("隔离盲评结果格式不正确，请重试。")
    return data


def _plain_prediction_text(content: str) -> str:
    return re.sub(r"[*`#>]", "", str(content or "")).replace("\r", "")


def _field_value(content: str, label: str) -> str:
    text = _plain_prediction_text(content)
    match = re.search(rf"(?:^|\n)\s*{re.escape(label)}\s*[：:]\s*([^\n]+)", text, flags=re.I)
    return match.group(1).strip() if match else ""


def _parse_prediction_contract(content: str, blind_score: dict) -> dict:
    traffic_range = _field_value(content, "流量区间")
    center_estimate = _field_value(content, "中枢估计")
    confidence = _field_value(content, "置信度")
    reason = _field_value(content, "一句话判断")
    if not traffic_range or not center_estimate or not confidence:
        raise RuntimeError("预测缺少流量区间、中枢或置信度，未写入锁定记录，请重试。")
    probabilities: list[dict[str, Any]] = []
    plain = _plain_prediction_text(content)
    for label in ("底部", "基础盘", "命中", "小爆", "大爆"):
        match = re.search(
            rf"(?:^|\n)\s*[-•]?\s*{label}(?:\s*[（(][^\n）)]{{0,80}}[）)])?\s*[：:]\s*(\d{{1,3}})%",
            plain,
        )
        if not match:
            raise RuntimeError(f"预测缺少“{label}”概率，未写入锁定记录，请重试。")
        probabilities.append({"bucket": label, "probability": int(match.group(1))})
    if sum(item["probability"] for item in probabilities) != 100:
        raise RuntimeError("预测概率合计不是 100%，未写入锁定记录，请重试。")
    scores = blind_score.get("scores") if isinstance(blind_score.get("scores"), dict) else {}
    return {
        "schema_version": "cheat-prediction-v1",
        "skill_source_ref": CHEAT_SOURCE_REF,
        "traffic_range": traffic_range[:120],
        "center_estimate": center_estimate[:120],
        "confidence": confidence[:200],
        "probabilities": probabilities,
        "one_line_reason": reason[:500],
        "dimensions": scores,
        "dimension_evidence": blind_score.get("evidence") or {},
        "blind_warnings": blind_score.get("warnings") or [],
        "composite": float(blind_score.get("composite") or 0),
        "blind_scored_by": str(blind_score.get("scored_by") or "isolated-context-v1"),
        "immutable": True,
    }


def _draft_from_prediction_request(message: str) -> str:
    text = str(message or "").strip()
    headed = re.match(r"^(.{0,80}?预测.{0,24}?)[：:]\s*([\s\S]+)$", text)
    if headed and any(token in headed.group(1) for token in ("发布前", "盲评", "盲预测", "流量", "锁定")):
        text = headed.group(2).strip()
    text = re.sub(r"^(?:请)?(?:帮我)?(?:给这(?:条|篇)?(?:文案|稿子)?)?(?:做|进行)?(?:一次)?(?:发布前)?(?:盲)?(?:流量)?预测[：:，,\s]*", "", text)
    return text or str(message or "").strip()


def _resolve_content_item(items: list[dict], message: str, statuses: set[str]) -> dict | None:
    candidates = [item for item in items if str(item.get("status") or "") in statuses]
    text = re.sub(r"\s+", "", str(message or "")).lower()
    matched = [
        item for item in candidates
        if len(re.sub(r"\s+", "", str(item.get("title") or "")).rstrip("…")) >= 3
        and re.sub(r"\s+", "", str(item.get("title") or "")).rstrip("…").lower() in text
    ]
    if len(matched) == 1:
        return matched[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _extract_url(text: str) -> str:
    match = re.search(r"https?://[^\s，。；;]+", str(text or ""), flags=re.I)
    return match.group(0)[:1000] if match else ""


def _extract_publish_time(text: str) -> str:
    match = re.search(r"(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}(?:日)?(?:[ T]\d{1,2}:\d{2})?)", str(text or ""))
    return match.group(1)[:80] if match else ""


def _metric_number(text: str, labels: tuple[str, ...]) -> float | int | None:
    aliases = "|".join(re.escape(label) for label in labels)
    match = re.search(rf"(?:{aliases})\s*(?:数|量)?\s*[：:=]?\s*([0-9][0-9,.]*)(?:\s*(万|w|W|k|K))?", text, flags=re.I)
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    unit = (match.group(2) or "").lower()
    if unit in {"万", "w"}:
        value *= 10_000
    elif unit == "k":
        value *= 1_000
    return int(value) if value.is_integer() else round(value, 2)


def _extract_metrics(text: str) -> dict:
    source = str(text or "")
    mapping = {
        "views": ("播放", "播放量", "观看", "views"),
        "likes": ("点赞", "赞", "likes"),
        "comments": ("评论", "comments"),
        "favorites": ("收藏", "favorites", "saves"),
        "shares": ("分享", "转发", "shares"),
        "messages": ("私信", "messages"),
        "wechat": ("加微", "加微信"),
        "visits": ("到店", "到访"),
        "orders": ("成交", "订单", "orders"),
        "revenue": ("金额", "成交额", "收入", "revenue"),
    }
    return {
        key: value
        for key, labels in mapping.items()
        if (value := _metric_number(source, labels)) is not None
    }


def _extract_learnings(result: str) -> list[str]:
    lines = [re.sub(r"^[-*\d.、\s]+", "", line).strip() for line in str(result or "").splitlines()]
    candidates = [line for line in lines if line and any(token in line for token in ("下次", "观察", "验证", "推翻", "规律"))]
    return candidates[:12]


def _observation_status(result: str) -> str:
    text = str(result or "")
    if "推翻" in text:
        return "refuted"
    if "已吸收" in text or "吸收" in text:
        return "absorbed"
    if "验证" in text or "命中" in text:
        return "verified"
    return "open"


def _observation_direction(result: str) -> str:
    text = str(result or "")
    if any(token in text for token in ("偏高", "高于预测", "高估")):
        return "higher"
    if any(token in text for token in ("偏低", "低于预测", "低估")):
        return "lower"
    if any(token in text for token in ("命中", "接近中枢", "符合预测")):
        return "matched"
    return "unknown"


def _canonical_api_base(api_base: str) -> str:
    value = api_base.strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.netloc.lower() == "api.deepseek.com" and parsed.path.rstrip("/") in {"", "/v1"}:
        value = "https://api.deepseek.com"
    return assert_safe_outbound_url(value)


def _http_error(response: requests.Response) -> str:
    try:
        data = response.json()
        detail = data.get("error", {}).get("message") or data.get("message") or data.get("detail")
    except Exception:
        detail = ""
    if response.status_code in {401, 403}:
        return "模型鉴权失败，请让管理员检查模型密钥。"
    if response.status_code == 429:
        return "模型当前请求过多或额度不足，请稍后重试。"
    return str(detail or f"模型服务返回 HTTP {response.status_code}")[:500]


def _safe_agent_error(exc: Exception) -> str:
    message = str(exc or "").strip()
    if not message:
        return "智能创作没有完成，请重试。"
    message = re.sub(r"[A-Za-z]:\\[^\s]+", "[本机路径]", message)
    message = re.sub(r"(?:sk-|Bearer\s+)[A-Za-z0-9._-]{12,}", "[已隐藏密钥]", message, flags=re.I)
    return message[:800]


def _format_sensitive_report(report: dict) -> str:
    if report.get("ok"):
        return "结果：未命中本地高风险词。发布前仍建议结合完整语境人工复核。"
    lines = [f"结果：风险等级 {report.get('level', 'medium')}，命中 {report.get('total', 0)} 处。"]
    for item in report.get("categories", []):
        hits = "、".join(str(hit.get("word")) for hit in item.get("hits", []))
        lines.append(f"{item.get('category')}：{hits}")
    lines.append("下一步：把绝对化、承诺式和强导流表达改成事实、体验或条件说明。")
    return "\n".join(lines)


_RUNTIME: AgentRuntime | None = None
_RUNTIME_LOCK = threading.Lock()


def get_agent_runtime() -> AgentRuntime:
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = AgentRuntime()
        return _RUNTIME


def _public_sse_event(event: dict) -> dict:
    """Keep progressive disclosure server-side, not only in the React details panel."""
    event_type = str(event.get("type") or "")
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    if event_type == "message.delta":
        visible_payload = {"text": str(payload.get("text") or "")}
    elif event_type == "run.completed":
        visible_payload = {
            key: payload[key]
            for key in ("streaming", "memory_saved", "credits")
            if key in payload
        }
    elif event_type == "run.failed":
        visible_payload = {"message": "生成未完成，请检查设置后重试。"}
    elif event_type == "run.cancelled":
        visible_payload = {"message": "已停止生成。"}
    elif event_type == "run.started":
        visible_payload = {"stage": "started"}
    elif event_type == "artifact.created":
        visible_payload = {"stage": "result_saved"}
    elif event_type.startswith("tool."):
        visible_payload = {"stage": "processing"}
    else:
        visible_payload = {"stage": "processing"}
    return {
        "sequence": event.get("sequence"),
        "run_id": event.get("run_id"),
        "type": event_type,
        "payload": visible_payload,
        "created_at": event.get("created_at"),
    }


def sse_event_stream(
    store: AgentStore,
    run_id: str,
    owner_id: str,
    after: int = 0,
    account_id: str = "",
    is_admin: bool = False,
) -> Iterator[str]:
    cursor = max(0, int(after))
    idle = 0
    while True:
        events = store.list_events(run_id, owner_id, cursor, limit=250, account_id=account_id)
        if events:
            idle = 0
            for event in events:
                cursor = int(event["sequence"])
                visible = event if is_admin else _public_sse_event(event)
                yield f"id: {cursor}\nevent: {event['type']}\ndata: {json.dumps(visible, ensure_ascii=False)}\n\n"
        else:
            idle += 1
            run = store.get_run(run_id, owner_id, account_id)
            if run.get("status") in TERMINAL_STATUSES:
                break
            if idle % 15 == 0:
                yield ": keep-alive\n\n"
            time.sleep(0.2)
