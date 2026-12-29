"""Shared process setup and shutdown for local media tools."""

import os
import shutil
import subprocess


def tool_environment(*, default_path: str = os.defpath) -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PATH", default_path)
    env.pop("YUNYU_IPC_TOKEN", None)
    return env


def media_binary(program: str) -> str:
    if program not in {"ffmpeg", "ffprobe"}:
        return program
    override = os.environ.get(f"YUNYU_{program.upper()}_BIN")
    if override:
        override = os.path.expanduser(override)
        if resolved := shutil.which(override):
            return os.path.abspath(resolved)
    return shutil.which(program) or program


def media_versions() -> dict:
    info = {"nonfree_warning": False}
    for tool in ("ffmpeg", "ffprobe"):
        try:
            result = subprocess.run([media_binary(tool), "-version"], capture_output=True,
                                    env=tool_environment(), timeout=4, text=True, errors="replace", check=True)
            banner = result.stdout + result.stderr
            info[f"{tool}_version"] = next(iter(banner.splitlines()), None)
            info["nonfree_warning"] |= "--enable-nonfree" in banner
        except (OSError, subprocess.SubprocessError):
            info[f"{tool}_version"] = None
    return info


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
