"""Create and verify/restore an explicit Yunyu data snapshot."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from yunyu_shortvideo_factory.storage_backup import create_backup, restore_backup, verify_backup


def main() -> None:
    parser = argparse.ArgumentParser(description="云屿短视频工作台数据备份管理")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="创建数据快照（不包含媒体库）")
    create.add_argument("--output-dir", type=Path)
    verify = sub.add_parser("verify", help="校验备份完整性")
    verify.add_argument("archive", type=Path)
    restore = sub.add_parser("restore", help="恢复到新目录或明确覆盖目标目录")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--target", type=Path, required=True)
    restore.add_argument("--overwrite", action="store_true", help="明确允许替换现有目标目录")
    args = parser.parse_args()
    if args.command == "create":
        print(create_backup(args.output_dir))
    elif args.command == "verify":
        print(verify_backup(args.archive))
    else:
        print(restore_backup(args.archive, args.target, overwrite=args.overwrite))


if __name__ == "__main__":
    main()
