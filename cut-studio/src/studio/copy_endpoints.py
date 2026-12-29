"""Saved language-model endpoints and their HTTP protocols."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import re
import unicodedata
from time import monotonic
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import uuid4

import requests
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from .config import SettingsStore, public_llm_endpoint, validate_base_url
from .db import Database


Region = Literal["cn", "overseas", "local"]
_MARKER = re.compile(r"\[(?:NAME|PHONE|WECHAT|ORDER|AMOUNT|ADDRESS|EMAIL|ID|CARD|PRIVATE)_\d+\]")
_HAN = r"\u3400-\u9fff"
_SURNAME = ("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛"
            "奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费廉薛雷贺倪汤滕殷罗毕郝安常乐于时傅皮卞齐康伍"
            "余元顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴宋茅庞熊纪舒屈项祝董梁杜阮蓝闵"
            "席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田胡邓叶丁万崔石刘龙向肖程赖曾廖黎段白")
_FAMILY_NAME = rf"(?:欧阳|司马|上官|诸葛|[{_SURNAME}])"
# Patterns are applied to the complete transcript before token IDs are attached.
# Local-only fields (OCR, file paths, images) are never eligible for restoration.
_PRIVATE_TEXT = re.compile(
    r"(?i)data:image/[^\s\"}]+|(?:https?://|file:/{1,3}|[a-z]:[\\/]|\\\\|(?:~|\.\.?)/"
    r"|/(?:Users|Volumes|home|root|mnt|media|tmp|var|private)/|(?<![\w/])(?:/[\w.-]+/|(?:[\w.-]+/){2}))"
    r"[^\n，。；、,;\"}]*"
    r"|(?:ocr(?:_text)?|图片文字|截图原文)[\"'\s:=：]*[^\n]*"
    r"|[A-Za-z0-9+/]{96,}={0,2}|[^\s，。；、,;\"{}]{0,255}\.(?:jpg|png|jpeg|heic|gif|mov|mp4|webp)\b"
)
_PII = [
    ("EMAIL", re.compile(r"(?i)(?<![a-z0-9._%+-])[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")),
    ("ID", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("CARD", re.compile(r"(?<!\d)(?:\d{16,19}|\d{4}(?:[ -]\d{4}){3}(?:[ -]\d{1,3})?)(?!\d)")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?86[-\s]?)?(?:1[-\s.,、]*[3-9](?:[-\s.,、]*\d){9}"
                         r"|\(?0\d{2,3}\)?[-\s]?\d{3,4}[-\s]?\d{4}|[48]00(?:[-\s]?\d){7})(?!\d)"
                         r"|[一幺][-\s.,、]*[三四五六七八九](?:[-\s.,、]*[零〇一二两三四五六七八九幺]){9}")),
    ("WECHAT", re.compile(r"(?i)(?:微信(?:号码|号|id)?|微讯|wechat|vx|wx(?:id)?|加我?\s*v)"
                          r"[\s:：是为号叫_-]*[a-z0-9][a-z0-9_.-]{2,}")),
    ("ORDER", re.compile(r"(?i)(?:订单(?:编号|号码|号|\s*id)?|单号|流水号|交易号|order(?:\s*id)?)"
                         r"[\s#：:=是为-]*(?:no\.?\s*)?[a-z0-9][a-z0-9_.#-]{2,}")),
    ("AMOUNT", re.compile(r"(?:[¥￥$]|人民币|金额|总价|尾款|定金|订金|报价|实付|转账|支付|付了|收款|应付|预付|退款|价格|费用)"
                          r"[\s:：是为]*(?!\d+/\d)[\d一二两三四五六七八九十百千万亿零点]+(?:[,.]\d+)*\s*(?:元|块钱?)?"
                          r"|[\d一二两三四五六七八九十百千万亿零点]+(?:[,.]\d+)*\s*(?:万元|元|块钱?|人民币|美金|美元)")),
    ("ADDRESS", re.compile(r"(?:地址|住址|住在|寄到|送到|位于|地点)[\s:：是为]*[^，。！？；、,;\n\"}]+"
                           rf"|(?:(?![在到去])[{_HAN}a-zA-Z0-9·]){{2,32}}?(?:酒店|宾馆|宴会厅|婚宴厅|婚礼会馆|婚礼堂)"
                           rf"|[{_HAN}]{{2,12}}(?:省|市|区|县|街道|镇|乡|路|村|巷|弄|小区|公寓)"
                           r"[^，。！？；、,;\n\"}]{0,60}(?:\d+|[一二两三四五六七八九十百千万零〇]+(?:号|栋|楼|单元|室|层)"
                           r"|街道|大道|街|路|巷|弄|小区|公寓|村)[^，。！？；、,;\n\"}]*")),
    ("NAME", re.compile(rf"(?:姓名|联系人|收件人|我叫|叫做|称呼)[\s:：是为]*"
                        rf"(?:[{_HAN}]{{2,4}}|[A-Za-z]+(?: [A-Za-z]+){{0,2}})"
                        rf"|(?:客户|新娘|新郎|摄影师|我是)[\s:：是为]*(?:[A-Za-z]+(?: [A-Za-z]+){{0,2}}"
                        rf"|{_FAMILY_NAME}(?![{_HAN}]{{1,2}}(?:摄影|摄像|工作室|公司))[{_HAN}]{{1,2}})"
                        rf"|{_FAMILY_NAME}[ \t·]+[{_HAN}](?:[ \t·]*[{_HAN}])?"
                        rf"|{_FAMILY_NAME}[{_HAN}]{{1,2}}(?=转账|付款|收款|电话|手机|微信)"
                        rf"|[{_HAN}]{{1,3}}(?:先生|女士|小姐|老师)"
                        r"|\b[A-Z][a-z]+(?:[ -][A-Z][a-z]+){1,3}\b")),
]


class PrivacyMap:
    """Per-request map only. No placeholder or private value is persisted by the planner."""
    def __init__(self, overseas: bool):
        self.overseas = overseas
        self.values: dict[str, str] = {}
        self._ids = {}
        self._counts = {}

    def _marker(self, kind: str, value: str) -> str:
        key = kind, value
        if key not in self._ids:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            token = f"[{kind}_{self._counts[kind]}]"
            self._ids[key] = token
            self.values[token] = value if kind != "PRIVATE" else "[已移除]"
        return self._ids[key]

    def mask_parts(self, parts: list[str]) -> list[str]:
        original = "".join(parts)
        # Normalise full-width digits and remove zero-width separators without
        # breaking the mapping back to individual word IDs.
        text, offsets = [], []
        for i, char in enumerate(original):
            if char in "\u200b\u200c\u200d\ufeff":
                continue
            for plain in unicodedata.normalize("NFKC", char):
                text.append(plain)
                offsets.append(i)
        joined = "".join(text)
        rules = [("PRIVATE", _PRIVATE_TEXT), *(_PII if self.overseas else [])]
        spans = []
        for kind, pattern in rules:
            for match in pattern.finditer(joined):
                spans.append((offsets[match.start()], offsets[match.end()-1]+1, kind))
        merged = []
        for start, end, kind in sorted(spans, key=lambda s: (s[0], -s[1])):
            if merged and start < merged[-1][1]:
                old_start, old_end, old_kind = merged[-1]
                merged[-1] = (old_start, max(end, old_end), "PRIVATE" if "PRIVATE" in (kind, old_kind) else old_kind)
            else:
                merged.append((start, end, kind))
        chars = list(original)
        for start, end, kind in merged:
            chars[start] = self._marker(kind, original[start:end])
            for index in range(start+1, end):
                chars[index] = ""
        masked, offset = [], 0
        for part in parts:
            masked.append("".join(chars[offset:offset + len(part)]))
            offset += len(part)
        return masked

    def mask(self, text: str) -> str:
        return self.mask_parts([text])[0]

    def restore(self, text: str) -> str:
        if any(marker not in self.values for marker in _MARKER.findall(text)):
            raise ValueError("端点返回了未登记的隐私占位符")
        return _MARKER.sub(lambda m: self.values[m[0]], text)

    def restore_json(self, response: str) -> str:
        if not _MARKER.search(response):
            return response
        def unpack(value):
            if isinstance(value, list):
                return [unpack(v) for v in value]
            if isinstance(value, dict):
                return {k: unpack(v) for k, v in value.items()}
            return self.restore(value) if isinstance(value, str) else value
        return json.dumps(unpack(json.loads(response)), ensure_ascii=False)


Protocol = Literal["openai_compatible", "gemini_native", "anthropic"]
_MANUAL_MODELS = "此端点未提供可用的模型列表，请手动填写模型名。"


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EndpointForm(_Input):
    region: Region = "cn"
    protocol: Protocol
    base_url: str = Field(min_length=1, max_length=2048)
    api_key: SecretStr = SecretStr("")
    model_name: str = Field(default="", max_length=300)

    def private(self) -> dict:
        values = self.model_dump(exclude={"api_key"})
        values["base_url"] = validate_base_url(self.base_url)
        values["api_key"] = self.api_key.get_secret_value().strip()
        return values


class EndpointCreate(EndpointForm):
    name: str = Field(min_length=1, max_length=200)


class EndpointPatch(_Input):
    region: Region | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    protocol: Protocol | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=2048)
    api_key: SecretStr | None = None
    model_name: str | None = Field(default=None, max_length=300)


class LlmEndpointPublic(BaseModel):
    # Preserve the original response shape for the default domestic region.
    region: Region = Field(default="cn", exclude_if=lambda v: v == "cn")
    id: str
    name: str
    protocol: Protocol
    base_url: str
    model_name: str
    created_at: str
    has_api_key: bool


class EndpointProbe(_Input):
    endpoint_id: str | None = Field(default=None, min_length=1)
    endpoint: EndpointForm | None = None

    @model_validator(mode="after")
    def select_one(self):
        if (self.endpoint_id is None) == (self.endpoint is None):
            raise ValueError("请选择一个已保存端点或填写端点参数。")
        return self


class RemoteModels(BaseModel):
    models: list[str]
    note: str | None = None


class EndpointTestResult(BaseModel):
    ok: Literal[True]
    latency_ms: int
    model: str
    reply_preview: str


def _stored(conn, endpoint_id: str):
    row = conn.execute("SELECT * FROM llm_endpoints WHERE id=?", (endpoint_id,)).fetchone()
    if row is None:
        raise KeyError("端点不存在。")
    return row


def list_endpoints(db: Database) -> list[dict]:
    with db.connect() as conn:
        return [public_llm_endpoint(row) for row in conn.execute(
            "SELECT * FROM llm_endpoints ORDER BY created_at, id"
        )]


def resolve_endpoint(db: Database, settings: SettingsStore, endpoint_id: str | None = None) -> dict:
    with db.connect() as conn:
        if endpoint_id:
            return dict(_stored(conn, endpoint_id))
        default = settings.private()["copy"]["default_endpoint_id"]
        row = conn.execute(
            "SELECT * FROM llm_endpoints ORDER BY (id=?) DESC, created_at, id LIMIT 1", (default,)
        ).fetchone()
        if row is None:
            raise ValueError("请先在设置中添加文案大模型端点。")
        return dict(row)


def redact(text: str, endpoint: dict) -> str:
    key = endpoint["api_key"]
    return text.replace(key, "[已脱敏]") if key else text


def _coordinates(endpoint: dict) -> tuple[str, str, dict]:
    """Build the generation URL, model listing URL and authentication headers."""
    base = validate_base_url(endpoint["base_url"])
    key = endpoint["api_key"]
    model = endpoint["model_name"]
    protocol = endpoint["protocol"]
    if protocol == "openai_compatible":
        prefix = base.removesuffix("/chat/completions")
        if base.endswith("/chat/completions"):
            chat = base
        elif base.endswith(("/v1", "/openai")):
            chat = base + "/chat/completions"
        else:
            chat = base + "/v1/chat/completions"
        return chat, prefix + "/models", {"Authorization": "Bearer " + key} if key else {}
    if protocol == "gemini_native":
        if not {"v1beta", "v1"}.intersection(urlsplit(base).path.split("/")):
            base += "/v1beta"
        models = base + "/models"
        model_path = quote(model.removeprefix("models/"), safe="")
        return f"{models}/{model_path}:generateContent", models, {"x-goog-api-key": key}
    prefix = base.removesuffix("/messages")
    if not prefix.endswith("/v1"):
        prefix += "/v1"
    chat = base if base.endswith("/messages") else prefix + "/messages"
    return chat, prefix + "/models", {"x-api-key": key, "anthropic-version": "2023-06-01"}


def _request(method: str, url: str, headers: dict, **kwargs) -> requests.Response:
    try:
        return requests.request(method, url, headers=headers, timeout=kwargs.pop("timeout", (8, 90)),
                                allow_redirects=False, **kwargs)
    except requests.Timeout:
        raise ValueError("模型端点连接或响应超时，请检查代理及 Base URL。") from None
    except requests.exceptions.ProxyError:
        raise ValueError("无法连接模型端点代理，请检查代理设置及 Base URL。") from None
    except (requests.RequestException, ValueError, UnicodeError):
        raise ValueError("模型端点请求失败，请检查网络、API Key 格式及 Base URL。") from None


def _check_status(response: requests.Response) -> None:
    code = response.status_code
    if 200 <= code < 300:
        return
    if code in (401, 403):
        raise ValueError(f"端点鉴权失败（HTTP {code}），请检查 API Key 是否有效及模型访问权限。")
    if code == 404:
        raise ValueError("模型或请求路径不存在（HTTP 404），请检查模型名、协议及 Base URL。")
    raise ValueError(f"模型端点返回 HTTP {code}，请检查协议、模型名及服务状态。")


def list_remote_models(endpoint: dict) -> dict:
    chat_url, url, headers = _coordinates(endpoint)
    response = _request("GET", url, headers)
    if endpoint["protocol"] == "openai_compatible" and response.status_code in (404, 405):
        # Official APIs version the list, some gateways serve it directly below their base.
        sibling = chat_url.removesuffix("/chat/completions") + "/models"
        if sibling != url:
            response = _request("GET", sibling, headers)
    if response.status_code in (400, 404, 405, 501):
        return {"models": [], "note": _MANUAL_MODELS}
    _check_status(response)
    gemini = endpoint["protocol"] == "gemini_native"
    try:
        entries = response.json()["models" if gemini else "data"]
        names = []
        for entry in entries:
            name = entry.get("name" if gemini else "id")
            if isinstance(name, str) and name.strip():
                names.append(redact(name.removeprefix("models/") if gemini else name, endpoint))
    except (ValueError, KeyError, TypeError, AttributeError):
        names = []
    if not names:
        return {"models": [], "note": _MANUAL_MODELS}
    return {"models": list(dict.fromkeys(names))}


def complete(endpoint: dict, prompt: str, *, structured: bool = True, timeout: float | None = None,
             redact_prompt: bool = True) -> str:
    # The talking-head planner owns its map and masks the transcript before serialization.
    privacy = PrivacyMap(overseas=endpoint.get("region") == "overseas") if redact_prompt else None
    if privacy is not None:
        prompt = privacy.mask(prompt)
    model = endpoint["model_name"]
    if not model:
        raise ValueError("请填写文案大模型的模型名。")
    protocol = endpoint["protocol"]
    if structured:
        prompt += "\n只输出有效的 JSON 对象，不要 Markdown 代码块或解释。"
    messages = [{"role": "user", "content": prompt}]
    if protocol == "gemini_native":
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        if structured:
            body["generationConfig"] = {"responseMimeType": "application/json"}
    else:
        body = {"model": model, "messages": messages}
        if protocol == "anthropic":
            body["max_tokens"] = 4096 if structured else 64
        elif structured:
            body["response_format"] = {"type": "json_object"}
    url, _, headers = _coordinates(endpoint)
    options = {"timeout": timeout} if timeout is not None else {}
    response = _request("POST", url, headers, json=body, **options)
    if (timeout is None and "response_format" in body and response.status_code in (400, 415, 422, 501)
            and any(term in response.text.lower() for term in ("response_format", "json_object", "json mode"))):
        fallback = {key: value for key, value in body.items() if key != "response_format"}
        response = _request("POST", url, headers, json=fallback)
    _check_status(response)
    try:
        data = response.json()
        if protocol == "openai_compatible":
            text = data["choices"][0]["message"]["content"]
        elif protocol == "gemini_native":
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part["text"] for part in parts if "text" in part and not part.get("thought"))
        else:
            text = "".join(part["text"] for part in data["content"] if part.get("type") == "text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError()
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("模型端点未返回有效文本，请确认协议与模型名。") from None
    # The engine redacts parsed JSON values. Replacing text in raw JSON
    # could also alter field names or escape sequences.
    if privacy is not None and (privacy.overseas or privacy.values):
        text = privacy.restore_json(text) if structured else privacy.restore(text)
    return text.strip() if structured else redact(text.strip(), endpoint)


def test_endpoint(endpoint: dict) -> dict:
    started = monotonic()
    reply = complete(endpoint, "请只回复：连接成功", structured=False)
    return {"ok": True, "model": redact(endpoint["model_name"], endpoint),
            "latency_ms": round((monotonic() - started) * 1000), "reply_preview": reply[:160]}


def build_endpoint_router(db: Database, settings: SettingsStore) -> APIRouter:
    router = APIRouter(prefix="/api/llm-endpoints", tags=["文案大模型"])

    def probe_target(payload: EndpointProbe) -> dict:
        if payload.endpoint is not None:
            return payload.endpoint.private()
        return resolve_endpoint(db, settings, payload.endpoint_id)

    @router.get("", response_model=list[LlmEndpointPublic])
    def endpoints():
        return list_endpoints(db)

    @router.post("", status_code=201, response_model=LlmEndpointPublic)
    def create_endpoint(payload: EndpointCreate):
        values = payload.private() | {"id": uuid4().hex, "created_at": datetime.now(UTC).isoformat()}
        with db.connect(write=True) as conn:
            row = conn.execute("""
                INSERT INTO llm_endpoints(id,name,protocol,base_url,api_key,model_name,created_at,region)
                VALUES (:id,:name,:protocol,:base_url,:api_key,:model_name,:created_at,:region) RETURNING *
            """, values).fetchone()
            return public_llm_endpoint(row)

    @router.patch("/{id}", response_model=LlmEndpointPublic)
    def patch_endpoint(id: str, payload: EndpointPatch):
        with db.connect(write=True) as conn:
            values = dict(_stored(conn, id))
            values.update(payload.model_dump(exclude_none=True, exclude={"api_key"}))
            values["base_url"] = validate_base_url(values["base_url"])
            if payload.api_key and payload.api_key.get_secret_value().strip():
                values["api_key"] = payload.api_key.get_secret_value().strip()
            row = conn.execute("""
                UPDATE llm_endpoints SET name=:name,protocol=:protocol,base_url=:base_url,
                    api_key=:api_key,model_name=:model_name,region=:region WHERE id=:id RETURNING *
            """, values).fetchone()
            return public_llm_endpoint(row)

    @router.delete("/{id}", status_code=204)
    def delete_endpoint(id: str):
        with db.connect(write=True) as conn:
            if not conn.execute("DELETE FROM llm_endpoints WHERE id=?", (id,)).rowcount:
                raise KeyError("端点不存在。")
            settings.clear_default_llm_endpoint(id)
        return Response(status_code=204)

    @router.post("/models", response_model=RemoteModels, response_model_exclude_none=True)
    def models(payload: EndpointProbe):
        return list_remote_models(probe_target(payload))

    @router.post("/test", response_model=EndpointTestResult)
    def test_connection(payload: EndpointProbe):
        return test_endpoint(probe_target(payload))

    return router
