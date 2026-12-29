"""Offline contract checks for the Douyin Copy Agent V2 conversation flow."""

from __future__ import annotations

from typing import Any

import yunyu_shortvideo_factory.llm as llm


class FakeResponse:
    def json(self) -> dict[str, Any]:
        return {"choices": [{"message": {"content": "这是一条可直接口播的验证文案。"}}]}


def main() -> None:
    captured: dict[str, Any] = {}
    original_settings = llm.load_settings
    original_post = llm._post_openai_chat
    try:
        llm.load_settings = lambda: {
            "llm_api_key": "local-test-key",
            "llm_api_base": "https://example.invalid/v1",
            "llm_model": "test-model",
            "script_agents": [{"name": "云屿摄影IP口播", "prompt": "只使用用户明确提供的真实事实。"}],
            "default_script_agent": "云屿摄影IP口播",
        }

        def fake_post(api_base: str, api_key: str, payload: dict, timeout: int = 90, retries: int = 2):
            del timeout, retries
            captured.update({"api_base": api_base, "api_key": api_key, "payload": payload})
            return FakeResponse()

        llm._post_openai_chat = fake_post
        result = llm.run_copy_agent(
            "douyin_script_v2",
            "主题是县城摄影店持续学习，不编造客户数据。",
            extra_prompt="45 秒，语气克制。",
            agent_name="云屿摄影IP口播",
            history=[
                {"role": "user", "content": "先给我一个方向。"},
                {"role": "assistant", "content": "可以从长期主义切入。"},
                {"role": "system", "content": "这条不应被带入。"},
            ],
        )
    finally:
        llm.load_settings = original_settings
        llm._post_openai_chat = original_post

    assert result["result"] == "这是一条可直接口播的验证文案。"
    assert result["meta"]["can_apply_to_script"] is True
    assert result["meta"]["skill_version"] == llm.COPY_AGENT_SKILL_VERSION
    messages = captured["payload"]["messages"]
    assert [item["role"] for item in messages] == ["system", "user", "assistant", "user"]
    assert "抖音创作总编 V2" in messages[0]["content"]
    assert "45 秒，语气克制" in messages[0]["content"]
    assert messages[-1]["content"].startswith("主题是县城摄影店")
    assert any(item["key"] == "douyin_script_v2" for item in llm.list_copy_agent_skills())
    assert llm.copy_agent_sources()["version"] == llm.COPY_AGENT_SKILL_VERSION
    print("Douyin Copy Agent V2 contract: PASS")


if __name__ == "__main__":
    main()
