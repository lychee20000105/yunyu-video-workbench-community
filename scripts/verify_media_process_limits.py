"""Ensure malformed media cannot leave FFmpeg duration probes unbounded."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

from yunyu_shortvideo_factory import video


def main() -> None:
    timeout = subprocess.TimeoutExpired(["ffmpeg"], video.MEDIA_PROBE_TIMEOUT_SECONDS)
    with patch.object(video.subprocess, "run", side_effect=timeout) as run:
        assert video.audio_duration(Path("blocked.wav")) == 30.0
        assert video.video_duration(Path("blocked.mp4")) == 0.0
        assert run.call_count == 2
        for call in run.call_args_list:
            command = call.args[0]
            assert "-nostdin" in command
            assert call.kwargs["timeout"] == video.MEDIA_PROBE_TIMEOUT_SECONDS
    print("media process limit checks: PASS")


if __name__ == "__main__":
    main()
