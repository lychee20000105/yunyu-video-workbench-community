import shutil
import subprocess
import re
import platform
from dataclasses import asdict, dataclass


@dataclass
class HardwareReport:
    cpu: str
    memory_gb: float | None
    gpu: str
    vram_gb: float | None
    nvidia_smi: bool
    python_ok: bool
    node_ok: bool
    git_ok: bool
    ffmpeg_on_path: bool
    verdict: str

    def to_dict(self) -> dict:
        return asdict(self)


def _ps(command: str) -> str:
    if shutil.which("powershell") is None:
        return ""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    return result.stdout.strip()


def _linux_cpu() -> str:
    try:
        for line in open("/proc/cpuinfo", encoding="utf-8", errors="replace"):
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _linux_memory_gb() -> float | None:
    try:
        for line in open("/proc/meminfo", encoding="ascii", errors="replace"):
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return None


def collect_hardware_report() -> HardwareReport:
    if shutil.which("powershell"):
        cpu = _ps("(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)")
        memory_raw = _ps("[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)")
        gpu = _ps("(Get-CimInstance Win32_VideoController | Where-Object {$_.Name -like '*NVIDIA*'} | Select-Object -First 1 -ExpandProperty Name)")
        vram_raw = _ps("[math]::Round(((Get-CimInstance Win32_VideoController | Where-Object {$_.Name -like '*NVIDIA*'} | Select-Object -First 1).AdapterRAM) / 1GB, 1)")
    else:
        cpu = _linux_cpu()
        memory_raw = str(_linux_memory_gb() or "")
        gpu = ""
        vram_raw = ""
    nvidia_smi = shutil.which("nvidia-smi") is not None

    try:
        memory_gb = float(memory_raw) if memory_raw else None
    except ValueError:
        memory_gb = None
    try:
        vram_gb = float(vram_raw) if vram_raw else None
    except ValueError:
        vram_gb = None
    smi_vram = _nvidia_smi_vram_gb() if nvidia_smi else None
    if smi_vram:
        vram_gb = smi_vram

    ffmpeg_on_path = shutil.which("ffmpeg") is not None
    python_ok = shutil.which("python") is not None
    node_ok = shutil.which("node") is not None
    git_ok = shutil.which("git") is not None

    if (vram_gb or 0) >= 8 and (memory_gb or 0) >= 48:
        verdict = "满足自动混剪；可尝试本地声音克隆，VoxCPM2 可能需要关闭占显存软件后测试。"
    elif (memory_gb or 0) >= 16:
        verdict = "满足自动混剪；本地声音克隆可能较慢或失败，建议先用兜底语音或云端接口。"
    else:
        verdict = "只建议做轻量混剪；声音克隆和批量视频生成会比较吃力。"

    return HardwareReport(
        cpu=cpu or "unknown",
        memory_gb=memory_gb,
        gpu=gpu or "unknown",
        vram_gb=vram_gb,
        nvidia_smi=nvidia_smi,
        python_ok=python_ok,
        node_ok=node_ok,
        git_ok=git_ok,
        ffmpeg_on_path=ffmpeg_on_path,
        verdict=verdict,
    )


def _nvidia_smi_vram_gb() -> float | None:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except Exception:
        return None
    if result.returncode != 0:
        return None
    match = re.search(r"(\d+)", result.stdout)
    if not match:
        return None
    return round(int(match.group(1)) / 1024, 1)
