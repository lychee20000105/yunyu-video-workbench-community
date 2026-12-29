"""Verify upload writes reject symlinked directories and files."""

from __future__ import annotations

import asyncio
import io
import os
from collections import namedtuple
import tempfile
from pathlib import Path
from zipfile import ZipFile

from fastapi import HTTPException, UploadFile


async def verify_material_writer(root: Path) -> None:
    from yunyu_shortvideo_factory.app import _save_upload_file

    library = root / "library"
    outside = root / "outside"
    library.mkdir()
    outside.mkdir()
    target = library / "category" / "clip.mp4"
    await _save_upload_file(
        UploadFile(filename="clip.mp4", file=io.BytesIO(b"video")),
        target,
        {".mp4"},
        "test material",
        1024,
        library,
    )
    assert target.read_bytes() == b"video"

    # A rejected replacement must keep the original media intact.
    try:
        await _save_upload_file(
            UploadFile(filename="clip.mp4", file=io.BytesIO(b"replacement-is-too-large")),
            target,
            {".mp4"},
            "test material",
            8,
            library,
        )
    except HTTPException as exc:
        assert exc.status_code == 413
    else:
        raise AssertionError("oversized replacement was accepted")
    assert target.read_bytes() == b"video"
    assert not list(target.parent.glob(".*.upload"))

    outside_file = outside / "outside.mp4"
    outside_file.write_bytes(b"keep")
    linked_target = library / "linked.mp4"
    if not _symlink(outside_file, linked_target):
        return
    try:
        await _save_upload_file(
            UploadFile(filename="linked.mp4", file=io.BytesIO(b"overwrite")),
            linked_target,
            {".mp4"},
            "test material",
            1024,
            library,
        )
    except HTTPException:
        pass
    else:
        raise AssertionError("a symlinked upload target was accepted")
    assert outside_file.read_bytes() == b"keep"

    linked_dir = library / "linked-category"
    if _symlink(outside, linked_dir, directory=True):
        try:
            await _save_upload_file(
                UploadFile(filename="escape.mp4", file=io.BytesIO(b"escape")),
                linked_dir / "escape.mp4",
                {".mp4"},
                "test material",
                1024,
                library,
            )
        except HTTPException:
            pass
        else:
            raise AssertionError("a symlinked upload directory was accepted")
        assert not (outside / "escape.mp4").exists()


def verify_template_writer(root: Path) -> None:
    import yunyu_shortvideo_factory.templates as templates

    templates.TEMPLATE_STORE_PATH = root / "templates.json"
    templates.TEMPLATE_ASSET_DIR = root / "template_assets"
    item = templates.create_template({"type": "video", "name": "upload-boundary"}, {"sub": "tester", "role": "admin"})
    outside = root / "outside-template"
    outside.mkdir()
    templates.TEMPLATE_ASSET_DIR = root / "linked-template-assets"
    if not _symlink(outside, templates.TEMPLATE_ASSET_DIR, directory=True):
        return
    try:
        templates.attach_preview_media(item["id"], ".mp4", b"video", {"sub": "tester", "role": "admin"})
    except ValueError:
        pass
    else:
        raise AssertionError("a symlinked template asset directory was accepted")
    assert not list(outside.iterdir())


def verify_xlsx_shape_guard() -> None:
    import openpyxl
    from yunyu_shortvideo_factory import agent_data

    class OversizedSheet:
        max_row = agent_data.MAX_TABULAR_ROWS + 2
        max_column = 2

        def iter_rows(self, **_kwargs):
            raise AssertionError("oversized worksheet must be rejected before row iteration")

    class OversizedWorkbook:
        active = OversizedSheet()

        def close(self) -> None:
            return

    original_loader = openpyxl.load_workbook
    openpyxl.load_workbook = lambda *_args, **_kwargs: OversizedWorkbook()
    try:
        archive = io.BytesIO()
        with ZipFile(archive, "w") as workbook:
            workbook.writestr("[Content_Types].xml", "<Types/>")
        try:
            agent_data._tabular_rows(".xlsx", archive.getvalue())
        except ValueError as exc:
            assert f"{agent_data.MAX_TABULAR_ROWS:,}" in str(exc)
        else:
            raise AssertionError("oversized worksheet was accepted")
    finally:
        openpyxl.load_workbook = original_loader


def verify_upload_reservations(root: Path) -> None:
    """Different upload classes share disk headroom, but not class quotas."""
    import yunyu_shortvideo_factory.security as security

    usage = namedtuple("DiskUsage", "total used free")
    original_data_dir = security.DATA_DIR
    original_disk_usage = security.shutil.disk_usage
    env_names = (
        "YUNYU_UPLOAD_MIN_FREE_GB",
        "YUNYU_MAX_MATERIAL_STORAGE_GB",
        "YUNYU_MAX_VOICE_STORAGE_GB",
    )
    old_env = {name: os.environ.get(name) for name in env_names}
    security.DATA_DIR = root / "reservation-data"
    security.shutil.disk_usage = lambda _path: usage(1_000_000_000, 0, 100)
    os.environ["YUNYU_UPLOAD_MIN_FREE_GB"] = "0"
    first_token = ""
    try:
        # A voice reservation must count against the shared disk headroom even
        # though the existing reservation belongs to the material class.
        first_token = security._reserve_upload_space("material", (), 60)
        try:
            security._reserve_upload_space("voice", (), 50)
        except security.InsufficientDiskSpace:
            pass
        else:
            raise AssertionError("cross-class reservations exceeded disk headroom")
        security._release_upload_reservation(first_token)
        first_token = ""

        # Per-class storage limits still count only reservations of that class.
        os.environ["YUNYU_MAX_MATERIAL_STORAGE_GB"] = "1"
        os.environ["YUNYU_MAX_VOICE_STORAGE_GB"] = "1"
        security.shutil.disk_usage = lambda _path: usage(10**12, 0, 10**12)
        material_token = security._reserve_upload_space("material", (), 600 * 1024**2)
        voice_token = security._reserve_upload_space("voice", (), 600 * 1024**2)
        try:
            security._reserve_upload_space("material", (), 500 * 1024**2)
        except security.UploadQuotaExceeded:
            pass
        else:
            raise AssertionError("same-class reservations exceeded the class quota")
        finally:
            security._release_upload_reservation(material_token)
            security._release_upload_reservation(voice_token)
    finally:
        if first_token:
            security._release_upload_reservation(first_token)
        security.DATA_DIR = original_data_dir
        security.shutil.disk_usage = original_disk_usage
        for name, value in old_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _symlink(source: Path, link: Path, *, directory: bool = False) -> bool:
    try:
        os.symlink(source, link, target_is_directory=directory)
        return True
    except (OSError, NotImplementedError):
        return False


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-upload-boundary-") as raw_root:
        root = Path(raw_root)
        asyncio.run(verify_material_writer(root))
        verify_template_writer(root)
        verify_xlsx_shape_guard()
        verify_upload_reservations(root)
    print("upload boundary verification passed")


if __name__ == "__main__":
    main()
