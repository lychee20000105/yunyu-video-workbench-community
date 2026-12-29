from __future__ import annotations

import os
import tempfile
from pathlib import Path


def symlink_or_skip(source: Path, link: Path, *, directory: bool = False) -> bool:
    try:
        os.symlink(source, link, target_is_directory=directory)
        return True
    except (OSError, NotImplementedError):
        return False


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-path-boundary-") as raw_root:
        root = Path(raw_root)
        library = root / "library"
        outside = root / "outside"
        library.mkdir()
        outside.mkdir()
        outside_audio = outside / "secret.mp3"
        outside_video = outside / "secret.mp4"
        outside_audio.write_bytes(b"outside-audio")
        outside_video.write_bytes(b"outside-video")
        disguised_directory = library / "fake.mp3"
        disguised_directory.mkdir()

        from yunyu_shortvideo_factory.path_safety import safe_directory, safe_file
        from yunyu_shortvideo_factory.video import scan_categories, scan_music_library

        audio_link = library / "music-link.mp3"
        video_dir_link = library / "linked-category"
        links_available = symlink_or_skip(outside_audio, audio_link)
        links_available = symlink_or_skip(outside, video_dir_link, directory=True) and links_available

        if links_available:
            assert safe_file(audio_link, library, {".mp3"}) is None
            assert safe_directory(video_dir_link, library) is None
            assert all(item["name"] != "secret.mp3" for item in scan_music_library(library)["files"])
            assert "linked-category" not in scan_categories(library)
        assert safe_file(disguised_directory, library, {".mp3"}) is None

        os.environ["YUNYU_LIBRARY_ROOT"] = str(library)
        os.environ["YUNYU_PROJECTS_PATH"] = str(root / "projects.json")
        from yunyu_shortvideo_factory.projects import create_project

        try:
            create_project("outside-root", str(outside / "project"))
        except ValueError:
            pass
        else:
            raise AssertionError("a project root outside YUNYU_LIBRARY_ROOT was accepted")

        create_project("inside-root", str(library / "project"))
        print({"path_symlink_checks": "passed" if links_available else "skipped-no-symlink-permission"})


if __name__ == "__main__":
    main()
