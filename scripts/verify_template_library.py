"""Contract checks for the local template library and Doubao preset routing."""

from __future__ import annotations

import tempfile
from pathlib import Path

from yunyu_shortvideo_factory import templates, tts


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-template-check-") as temp_dir:
        root = Path(temp_dir)
        original_store = templates.TEMPLATE_STORE_PATH
        original_assets = templates.TEMPLATE_ASSET_DIR
        original_data = templates.DATA_DIR
        templates.TEMPLATE_STORE_PATH = root / "templates.json"
        templates.DATA_DIR = root
        templates.TEMPLATE_ASSET_DIR = root / "assets"
        try:
            verify_library_contract(root)
            verify_doubao_preset_routing(root)
        finally:
            templates.TEMPLATE_STORE_PATH = original_store
            templates.TEMPLATE_ASSET_DIR = original_assets
            templates.DATA_DIR = original_data
    print("template library verification passed")


def verify_library_contract(root: Path) -> None:
    admin = {"sub": "admin-1", "username": "admin", "display_name": "管理员", "role": "admin"}
    employee = {"sub": "user-1", "username": "13800000000", "display_name": "员工", "role": "user"}
    other = {"sub": "user-2", "username": "13900000000", "display_name": "其他员工", "role": "user"}

    builtins = templates.list_templates(employee)
    assert not any(item["type"] == "voice" and item["builtin"] for item in builtins)
    assert {item["type"] for item in builtins} == {"copy", "editing", "video"}

    created = templates.create_template(
        {
            "type": "copy",
            "name": "我的探店模板",
            "description": "员工可独立保存",
            "tags": "探店，本地",
            "payload": {"prompt": "只写真实到店细节", "example": "先看产品细节。"},
        },
        employee,
    )
    assert created["can_edit"] and created["is_mine"]
    try:
        templates.get_template(created["id"], other)
    except ValueError:
        pass
    else:
        raise AssertionError("non-owner template should not be readable")
    try:
        templates.preview_media_path(created["id"], other)
    except ValueError:
        pass
    else:
        raise AssertionError("non-owner template preview should fail")
    try:
        templates.update_template(created["id"], {"name": "越权修改"}, other)
    except ValueError:
        pass
    else:
        raise AssertionError("non-owner template update should fail")

    voice = templates.create_template(
        {
            "type": "voice",
            "name": "我的真实声音",
            "payload": {"engine": "doubao", "speaker_id": "owned-speaker-id"},
        },
        employee,
    )
    assert not any(item["id"] == voice["id"] for item in templates.list_templates(employee))
    assert any(item["id"] == voice["id"] for item in templates.list_templates(admin, include_pending=True))
    voice = templates.attach_preview_media(voice["id"], ".wav", b"RIFF-real-preview", employee)
    assert voice["available"] is True
    assert any(item["id"] == voice["id"] for item in templates.list_templates(employee))
    assert templates.preview_media_path(voice["id"], employee).read_bytes() == b"RIFF-real-preview"

    video = templates.create_template(
        {"type": "video", "name": "我的视频模板", "payload": {"storyboard": ["门头", "产品", "人物"]}},
        employee,
    )
    video = templates.attach_preview_media(video["id"], ".mp4", b"preview-video", employee)
    assert video["preview_url"].endswith("/media")
    assert templates.preview_media_path(video["id"], employee).read_bytes() == b"preview-video"

    try:
        templates.delete_template(created["id"], "确认", employee)
    except ValueError as exc:
        assert "永久删除" in str(exc)
    else:
        raise AssertionError("template delete should require typed confirmation")
    result = templates.delete_template(created["id"], "永久删除", employee)
    assert result["ok"] and not any(item["id"] == created["id"] for item in templates.list_templates(admin))
    assert (root / "templates.json").exists()


def verify_doubao_preset_routing(root: Path) -> None:
    calls: list[str] = []
    original_load_settings = tts.load_settings
    original_require_key = tts._require_doubao_api_key
    original_chunk = tts._doubao_synthesize_chunk
    tts.load_settings = lambda: {"doubao_voice_model": "seed-tts-2.0-standard"}
    tts._require_doubao_api_key = lambda _settings: "local-test-key"
    tts._doubao_synthesize_chunk = lambda _payload, _key, resource_id=tts.DOUBAO_CLONE_RESOURCE_ID: calls.append(resource_id) or (b"\x00\x00" * 1200)
    try:
        output = root / "preset.wav"
        tts._synthesize_doubao("模板试听", output, "preset:zh_female_vv_mars_bigtts")
        assert output.exists() and output.stat().st_size > 1024
        assert calls == [tts.DOUBAO_PRESET_RESOURCE_ID]
    finally:
        tts.load_settings = original_load_settings
        tts._require_doubao_api_key = original_require_key
        tts._doubao_synthesize_chunk = original_chunk


if __name__ == "__main__":
    main()
