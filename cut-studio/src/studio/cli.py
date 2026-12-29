"""Run editing operations without starting the local HTTP service."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import default_data_dir
from .processes import media_binary, tool_environment


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yunyu-studio", description=__doc__)
    parser.add_argument("--workspace-id", help="多空间启用后，数据操作须明确选择客户")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查运行工具和 Concat")
    commands.add_parser("install-concat", help="校验并安装官方 Concat 应用")

    scan = commands.add_parser("scan", help="增量扫描挂载的素材目录")
    scan.add_argument("path", type=Path, nargs="?", help="可选。添加或选中该目录后扫描")
    scan.add_argument("--root-id", help="只扫描指定已挂载目录")
    scan.add_argument("--allow-api", action="store_true", help="允许新挂载目录使用配置的视觉 API")

    voice = commands.add_parser("clone-voice", help="创建音色并录入参考音频")
    voice.add_argument("name")
    voice.add_argument("reference", type=Path, nargs="?")
    voice.add_argument("--ref-text")
    voice.add_argument("--provider", default="mlx_qwen3")
    voice.add_argument("--model", default="")
    voice.add_argument("--endpoint-id")
    voice.add_argument("--external-voice-id")

    remix = commands.add_parser("remix", help="按文案生成配音和自动混剪工程")
    remix.add_argument("--title", required=True)
    remix.add_argument("--voice", required=True, help="配音音色 ID")
    script = remix.add_mutually_exclusive_group(required=True)
    script.add_argument("--text")
    script.add_argument("--script-file", type=Path, help="UTF-8 文案文件")
    remix.add_argument("--bgm", help="data/bgm 中的文件名")

    render = commands.add_parser("render", help="将工程导出为 1080×1920 MP4")
    render.add_argument("project_id")
    render.add_argument("--output", type=Path, help="可选。数据目录 exports/ 下未占用的 MP4 路径")
    return parser


def _doctor() -> dict:
    from .concat_install import describe_concat

    tools = {tool: shutil.which(media_binary(tool)) for tool in ("uv", "ffmpeg", "ffprobe")}
    videotoolbox = False
    if tools["ffmpeg"]:
        encoders = subprocess.run(
            [tools["ffmpeg"], "-hide_banner", "-encoders"], env=tool_environment(),
            capture_output=True, text=True, timeout=10, check=True,
        )
        videotoolbox = "h264_videotoolbox" in encoders.stdout
    return {
        "version": __version__, "arch": platform.machine(), "data_dir": str(default_data_dir()),
        "tools": tools, "videotoolbox": videotoolbox, "concat": describe_concat(),
    }


def _dispatch(args: argparse.Namespace) -> dict:
    if args.command == "doctor":
        return _doctor()
    if args.command == "install-concat":
        from .concat_install import install_concat
        return install_concat()

    from .workspaces import _explicit_scope
    token = _explicit_scope.set(bool(getattr(args, "workspace_id", None)))
    try:
        return _scoped_dispatch(args)
    finally:
        _explicit_scope.reset(token)


def _scoped_dispatch(args: argparse.Namespace) -> dict:
    from .db import Database
    from .indexer import AssetLibrary
    from .storage import storage_process_lock

    from .workspaces import resolve, shard
    catalog = Database(default_data_dir())
    workspace = resolve(catalog, getattr(args, "workspace_id", None))
    if workspace["archived"] or workspace["pending"]:
        raise ValueError("空间不可用，请先恢复或核对归属")
    db = shard(catalog, workspace["id"])
    library = AssetLibrary(db)
    if args.command == "scan":
        if args.path and args.root_id or args.allow_api and not args.path:
            raise ValueError("path 与 --root-id 只能选一项，--allow-api 仅用于新挂载")
        with storage_process_lock(db):
            root_id = args.root_id
            if args.path:
                path = args.path.expanduser().resolve(strict=True)
                existing = next((root for root in library.list_roots() if Path(root["path"]) == path), None)
                if existing and args.allow_api and not existing["allow_api"]:
                    raise ValueError("已有挂载的视觉 API 权限可通过 /api/roots 修改")
                root_id = (existing or library.add_root(path, allow_api=args.allow_api))["id"]
            return library.scan(root_id)

    from .voices import VoiceCenter

    voices = VoiceCenter(db)
    if args.command == "clone-voice":
        with storage_process_lock(db):
            return voices.create_profile(
                args.name, args.provider, reference=args.reference, ref_text=args.ref_text,
                model_name=args.model, endpoint_id=args.endpoint_id, external_voice_id=args.external_voice_id,
            )

    from .matcher import ProjectDirector

    project = ProjectDirector(db, library, voices)
    if args.command == "remix":
        text = args.text if args.script_file is None else args.script_file.read_text(encoding="utf-8")
        with storage_process_lock(db):
            return project.create(args.title, text, args.voice, bgm_file=args.bgm).model_dump(mode="json")

    from .renderer import Renderer
    from .timeline import project_guard

    with storage_process_lock(db), project_guard(db.data_dir, args.project_id):
        timeline = project.get(args.project_id)
        renderer = Renderer(db, library, publication=bool(getattr(args,"workspace_id",None)))
        # A rejected path never starts a render or invalidates an earlier delivery.
        renderer.check_destination(args.project_id, args.output)
        with db.connect(write=True) as conn:
            conn.execute("UPDATE projects SET render_token=NULL WHERE id=?", (args.project_id,))
        result = renderer.render(timeline, args.output)
        with db.connect(write=True) as conn:
            conn.execute("UPDATE projects SET output_path=?,output_revision=? WHERE id=?", (str(result["path"]), timeline.revision, args.project_id))
    return result


def main() -> int:
    os.environ["PATH"] = tool_environment()["PATH"]
    args = _parser().parse_args()
    try:
        result = _dispatch(args)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        if args.json:
            print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        else:
            print(str(error), file=sys.stderr)
        return 1
    output = {"ok": True, "result": result} if args.json else result
    print(json.dumps(output, ensure_ascii=False, indent=None if args.json else 2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
