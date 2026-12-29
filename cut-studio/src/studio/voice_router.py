"""HTTP routes for voice endpoints, reference uploads and audio previews."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any, BinaryIO, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from .db import Conflict
from .voices import VoiceCenter, VoiceError


_REFERENCE_LIMIT = 64 * 1024 * 1024
_FIELDS_LIMIT = 128 * 1024
_AUDIO_HEADERS = {
    "X-Audio-Duration": {"description": "时长（秒）", "schema": {"type": "number"}},
    "X-Audio-Sample-Rate": {"description": "采样率（Hz）", "schema": {"type": "integer"}},
    "X-Waveform-Peaks": {"description": "64 个归一化峰值组成的 JSON 数组字符串", "schema": {"type": "string"}},
    "Cache-Control": {"description": "不缓存试听", "schema": {"type": "string", "const": "no-store"}},
}
_INPUT_ERRORS = {
    400: {"description": "HTTP 请求头无效"},
    413: {"description": "参考文件或表单字段超过大小限制"},
    415: {"description": "不支持的 Content-Type"},
    422: {"description": "请求字段无效"},
}
_NOT_FOUND = {404: {"description": "未找到指定声音档案或端点"}}
_PROVIDER_ERROR = {502: {"description": "声音提供方或音频转换失败"}}
_WAV_RESPONSE = {
    200: {
        "description": "24 kHz 单声道 WAV 试听",
        "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
        "headers": _AUDIO_HEADERS,
    },
    **_NOT_FOUND, **_INPUT_ERRORS, **_PROVIDER_ERROR,
}
VoiceProvider = Literal[
    "mlx_qwen3", "aliyun_bailian", "minimax", "fish_audio", "doubao", "custom_endpoint", "edge_preset"
]
VoiceProtocol = Literal["custom_openai", "custom_sovits", "custom_http"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VoiceEndpointInput(_Input):
    name: str = Field(min_length=1, max_length=200)
    protocol: VoiceProtocol
    base_url: str = Field(min_length=1, max_length=2048)
    api_key: SecretStr = SecretStr("")
    model_name: str = Field(default="", max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)

    def for_center(self) -> dict[str, Any]:
        return self.model_dump(exclude={"api_key"}) | {"api_key": self.api_key.get_secret_value()}


class VoiceEndpointPublic(BaseModel):
    id: str
    name: str
    protocol: VoiceProtocol
    base_url: str
    model_name: str
    created_at: str
    has_api_key: bool


class VoiceProfileInput(_Input):
    name: str = Field(min_length=1, max_length=200)
    provider: VoiceProvider = "mlx_qwen3"
    ref_text: str | None = Field(default=None, max_length=10_000)
    model_name: str = Field(default="", max_length=200)
    endpoint_id: str | None = Field(default=None, max_length=200)
    external_voice_id: str | None = Field(default=None, max_length=300)


class VoiceProfilePublic(BaseModel):
    id: str
    name: str
    provider: VoiceProvider
    endpoint_id: str | None
    model_name: str
    ref_text: str
    external_voice_id: str | None
    created_at: str
    has_reference: bool


class PreviewInput(_Input):
    text: str = Field(min_length=1, max_length=5000)


class EndpointPreviewInput(PreviewInput):
    endpoint_id: str | None = Field(default=None, min_length=1, max_length=200)
    endpoint: VoiceEndpointInput | None = None
    ref_text: str | None = Field(default=None, max_length=10_000)
    external_voice_id: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def one_endpoint(self) -> EndpointPreviewInput:
        if (self.endpoint_id is None) == (self.endpoint is None):
            raise ValueError("请选择一个已保存的端点或提供端点草稿。")
        return self


_Model = TypeVar("_Model", bound=_Input)


def _body_schema(model: type[_Input], *, multipart: bool = False) -> dict[str, Any]:
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def inline(value: Any) -> Any:
        if isinstance(value, dict):
            if "$ref" in value:
                return inline(definitions[value["$ref"].rsplit("/", 1)[1]])
            return {key: inline(item) for key, item in value.items()}
        if isinstance(value, list):
            return [inline(item) for item in value]
        return value

    schema = inline(schema)
    if model == EndpointPreviewInput:
        schema["oneOf"] = [
            {"required": ["endpoint_id"], "properties": {"endpoint_id": {"type": "string"}}},
            {"required": ["endpoint"], "properties": {"endpoint": {"type": "object"}}},
        ]
    content: dict[str, Any] = {"application/json": {"schema": schema}}
    if multipart:
        properties = {
            field: {"type": "string", "description": "音色端点草稿 JSON 对象字符串"}
            if field == "endpoint" else value
            for field, value in schema["properties"].items()
        }
        properties["reference"] = {"type": "string", "format": "binary", "description": "参考音频或视频，最大 64 MiB"}
        multipart_schema = {**schema, "properties": properties}
        if model == EndpointPreviewInput:
            multipart_schema["oneOf"] = [
                {"required": ["endpoint_id"], "properties": {"endpoint_id": {"type": "string"}}},
                {"required": ["endpoint"], "properties": {"endpoint": {"type": "string"}}},
            ]
        content["multipart/form-data"] = {"schema": multipart_schema}
    return {"requestBody": {"required": True, "content": content}}


async def _bounded_stream(request: Request, limit: int) -> AsyncIterator[bytes]:
    length = request.headers.get("content-length")
    if length:
        try:
            stated_size = int(length)
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Content-Length 格式无效。") from None
        if stated_size < 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Content-Length 格式无效。")
        if stated_size > limit:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "上传内容超过大小限制。")
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "上传内容超过大小限制。")
        if chunk:
            yield chunk


class _VoiceForm:
    """Persist at most one reference and bound both fields and raw form bytes."""

    def __init__(self, reference_path: Path, field_names: set[str]) -> None:
        self.reference_path = reference_path
        self.field_names = field_names
        self.fields: dict[str, Any] = {}
        self.upload: BinaryIO | None = None
        self.received = 0
        self.field_bytes = 0
        self.finished = False
        self.name = ""
        self.seen_names: set[str] = set()
        self.disposition = b""
        self.header_name = bytearray()
        self.header_value = bytearray()
        self.value = bytearray()

    @property
    def callbacks(self) -> dict[str, Callable]:
        return {
            "on_part_begin": self.part_begin, "on_header_field": self.field_header,
            "on_header_value": self.value_header, "on_header_end": self.header_end,
            "on_headers_finished": self.headers_finished, "on_part_data": self.part_data,
            "on_part_end": self.part_end, "on_end": self.end,
        }

    def part_begin(self) -> None:
        self.disposition = b""
        self.value.clear()
        self.name = ""

    def field_header(self, data: bytes, start: int, end: int) -> None:
        self.header_name.extend(data[start:end])

    def value_header(self, data: bytes, start: int, end: int) -> None:
        self.header_value.extend(data[start:end])

    def header_end(self) -> None:
        if self.header_name.lower() == b"content-disposition":
            self.disposition = bytes(self.header_value)
        self.header_name.clear()
        self.header_value.clear()

    def headers_finished(self) -> None:
        kind, params = parse_options_header(self.disposition)
        name = params.get(b"name")
        if kind != b"form-data" or not name:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Multipart 字段缺少名称。")
        self.name = name.decode("ascii")
        if self.name in self.seen_names or self.name not in self.field_names | {"reference"}:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Multipart 包含未知或重复的字段。")
        self.seen_names.add(self.name)
        if (b"filename" in params) != (self.name == "reference"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "参考音视频必须使用 reference 文件字段。")
        if self.name == "reference":
            self.upload = self.reference_path.open("xb")

    def part_data(self, data: bytes, start: int, end: int) -> None:
        length = end - start
        if self.upload is not None:
            self.received += length
            if self.received > _REFERENCE_LIMIT:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "参考音视频超过大小限制。")
            self.upload.write(memoryview(data)[start:end])
        else:
            self.field_bytes += length
            if self.field_bytes > _FIELDS_LIMIT:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Multipart 文字字段超过大小限制。")
            self.value.extend(data[start:end])

    def part_end(self) -> None:
        if self.upload is not None:
            self.close()
            if self.received == 0:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "上传的参考音视频为空。")
        else:
            self.fields[self.name] = self.value.decode("utf-8")

    def end(self) -> None:
        self.finished = True

    def close(self) -> None:
        if self.upload is not None:
            self.upload.close()
            self.upload = None


async def _read_input(
    request: Request, model: type[_Model], reference_path: Path | None = None,
) -> tuple[_Model, Path | None]:
    kind, params = parse_options_header(request.headers.get("content-type", "application/json"))
    try:
        if kind == b"application/json":
            body = bytearray()
            async for chunk in _bounded_stream(request, _FIELDS_LIMIT):
                body.extend(chunk)
            return model.model_validate_json(body), None
        if kind != b"multipart/form-data" or reference_path is None:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "不支持此请求的 Content-Type。")

        boundary = params.get(b"boundary", b"")
        if not 1 <= len(boundary) <= 70:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Multipart 边界无效。")
        form = _VoiceForm(reference_path, set(model.model_fields))
        multipart = MultipartParser(boundary, form.callbacks, max_header_count=8, max_header_size=4096)
        try:
            async for chunk in _bounded_stream(request, _REFERENCE_LIMIT + _FIELDS_LIMIT + 32 * 1024):
                await run_in_threadpool(multipart.write, chunk)
            multipart.finalize()
            if not form.finished:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Multipart 请求未正常结束。")
            if "endpoint" in form.fields:
                form.fields["endpoint"] = json.loads(form.fields["endpoint"])
            return model.model_validate(form.fields), reference_path if form.received else None
        finally:
            form.close()
    except ValidationError as error:
        details = [{
            "loc": ["body", *item["loc"]], "type": item["type"], "msg": item["msg"],
        } for item in error.errors(include_input=False, include_context=False, include_url=False)]
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, details) from None
    except (MultipartParseError, UnicodeError, json.JSONDecodeError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "上传内容格式无效。") from None


@contextmanager
def _voice_errors() -> Iterator[None]:
    try:
        yield
    except KeyError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error.args[0])) from None
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except VoiceError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "音频转换或声音提供方请求失败。") from None
    except Conflict as error:
        raise HTTPException(409, str(error)) from None
    except (OSError, RuntimeError):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "声音引擎暂时无法完成请求。") from None


def _preview_file(path: Path, metrics: dict[str, Any]) -> FileResponse:
    return FileResponse(path, media_type="audio/wav", headers={
        "Cache-Control": "no-store",
        "X-Audio-Duration": str(metrics["duration"]),
        "X-Audio-Sample-Rate": str(metrics["sample_rate"]),
        "X-Waveform-Peaks": json.dumps(metrics["waveform_peaks"], separators=(",", ":")),
    })


def build_voice_router(
    voices: VoiceCenter, storage_dependency: Callable[[], AsyncIterator[None]] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["Voices"])
    data_dir = voices.db.data_dir
    storage_dependencies = [Depends(storage_dependency)] if storage_dependency else []

    def voice_work_dir() -> Path:
        working = data_dir / "voice_requests"
        working.mkdir(mode=0o700, parents=True, exist_ok=True)
        if working.is_symlink() or not working.is_dir():
            raise OSError("声音请求目录无效。")
        return working

    async def preview_directory() -> AsyncIterator[Path]:
        with _voice_errors():
            directory = Path(mkdtemp(prefix="preview_", dir=voice_work_dir()))
        try:
            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    async def preview_input(request: Request) -> PreviewInput:
        parameters, _ = await _read_input(request, PreviewInput)
        return parameters

    @router.get("/voice-endpoints", response_model=list[VoiceEndpointPublic])
    def list_voice_endpoints():
        return voices.list_endpoints()

    @router.post(
        "/voice-endpoints", response_model=VoiceEndpointPublic, status_code=status.HTTP_201_CREATED,
        responses=_INPUT_ERRORS, openapi_extra=_body_schema(VoiceEndpointInput),
    )
    async def create_voice_endpoint(request: Request):
        endpoint, _ = await _read_input(request, VoiceEndpointInput)
        with _voice_errors():
            return await run_in_threadpool(voices.create_endpoint, **endpoint.for_center())

    @router.delete(
        "/voice-endpoints/{id}", status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response, responses={**_NOT_FOUND, **_INPUT_ERRORS},
    )
    def delete_voice_endpoint(id: str):
        with _voice_errors():
            voices.delete_endpoint(id)

    @router.post(
        "/voice-endpoints/test", response_class=FileResponse, responses=_WAV_RESPONSE,
        openapi_extra=_body_schema(EndpointPreviewInput, multipart=True),
        dependencies=storage_dependencies,
    )
    async def test_voice_endpoint(request: Request, work: Path = Depends(preview_directory, scope="request")):
        with _voice_errors():
            parameters, reference = await _read_input(request, EndpointPreviewInput, work / "reference.input")
            output = work / "preview.wav"
            draft = parameters.endpoint.for_center() if parameters.endpoint else None
            metrics = await run_in_threadpool(
                voices.test_endpoint, parameters.endpoint_id, parameters.text, output,
                reference=reference, ref_text=parameters.ref_text, endpoint=draft,
                external_voice_id=parameters.external_voice_id,
            )
            return _preview_file(output, metrics)

    @router.get("/voices", response_model=list[VoiceProfilePublic])
    def list_voice_profiles():
        return voices.list_profiles()

    @router.post(
        "/voices", response_model=VoiceProfilePublic, status_code=status.HTTP_201_CREATED,
        responses={**_INPUT_ERRORS, **_NOT_FOUND, **_PROVIDER_ERROR},
        openapi_extra=_body_schema(VoiceProfileInput, multipart=True),
        dependencies=storage_dependencies,
    )
    async def create_voice_profile(request: Request):
        with _voice_errors(), TemporaryDirectory(prefix="profile_", dir=voice_work_dir()) as work:
            profile, reference = await _read_input(request, VoiceProfileInput, Path(work) / "reference.input")
            return await run_in_threadpool(voices.create_profile, **profile.model_dump(), reference=reference)

    @router.delete(
        "/voices/{id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response, responses=_NOT_FOUND,
    )
    def delete_voice_profile(id: str, purge: bool = False):
        with _voice_errors():
            voices.delete_profile(id, purge=purge)

    @router.get(
        "/voices/{id}/reference.wav", response_class=FileResponse,
        responses={
            200: {"content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}}},
            206: {"description": "请求的部分参考音频", "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}}},
            404: {"description": "声音档案或本地参考音频不存在"},
        },
    )
    def reference_audio(id: str) -> FileResponse:
        try:
            path = voices.reference_path(id)
        except (KeyError, FileNotFoundError):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "本地参考音频不存在。") from None
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.post(
        "/voices/{id}/preview", response_class=FileResponse,
        responses=_WAV_RESPONSE, openapi_extra=_body_schema(PreviewInput),
        dependencies=storage_dependencies,
    )
    async def preview_voice(
        id: str, parameters: PreviewInput = Depends(preview_input),
        work: Path = Depends(preview_directory, scope="request"),
    ):
        with _voice_errors():
            voices.get_profile(id)
            output = work / "preview.wav"
            metrics = await run_in_threadpool(voices.synthesize, id, parameters.text, output)
            return _preview_file(output, metrics)

    return router
