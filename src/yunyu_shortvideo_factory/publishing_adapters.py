from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AdapterCapabilities:
    platform: str
    mode: str
    official_api: bool
    manual_supported: bool
    reason: str


class PlatformAdapter:
    platform = ""

    def capabilities(self) -> AdapterCapabilities:
        raise NotImplementedError

    def authorize(self, *_args: Any, **_kwargs: Any) -> dict:
        return {"ok": False, "status": "not_configured", "message": "官方接口尚未配置。"}

    def check_account(self, *_args: Any, **_kwargs: Any) -> dict:
        return {"ok": False, "status": "not_configured", "message": "官方接口尚未配置。"}

    def preflight(self, *_args: Any, **_kwargs: Any) -> dict:
        return {"ok": True, "status": "manual_ready"}

    def submit(self, *_args: Any, **_kwargs: Any) -> dict:
        return {"ok": False, "status": "not_configured", "message": "该平台暂未启用官方发布接口。"}

    def poll_status(self, *_args: Any, **_kwargs: Any) -> dict:
        return {"ok": False, "status": "not_configured"}

    def cancel(self, *_args: Any, **_kwargs: Any) -> dict:
        return {"ok": False, "status": "not_configured"}


class ReservedOfficialAdapter(PlatformAdapter):
    def __init__(self, platform: str):
        self.platform = platform

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            self.platform,
            "official_api_reserved",
            False,
            True,
            "保留官方 API 接口位置，等待应用审核、授权和正式凭证。",
        )


class ManualAdapter(PlatformAdapter):
    def __init__(self, platform: str):
        self.platform = platform

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            self.platform,
            "manual",
            False,
            True,
            "通过独立账号环境准备素材和文案，由员工在平台页面确认发布。",
        )


ADAPTERS = {
    "douyin": ReservedOfficialAdapter("douyin"),
    "kuaishou": ReservedOfficialAdapter("kuaishou"),
    "xiaohongshu": ManualAdapter("xiaohongshu"),
    "shipinhao": ManualAdapter("shipinhao"),
}


def get_adapter(platform: str) -> PlatformAdapter:
    return ADAPTERS.get(str(platform or ""), ManualAdapter(str(platform or "")))


def capabilities_payload() -> list[dict]:
    return [
        {
            "platform": item.platform,
            "mode": item.mode,
            "official_api": item.official_api,
            "manual_supported": item.manual_supported,
            "reason": item.reason,
        }
        for item in (adapter.capabilities() for adapter in ADAPTERS.values())
    ]
