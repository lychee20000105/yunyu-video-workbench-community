"""Verify the stream and decoded presentation clock before any MP4 becomes visible."""
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path

from .indexer import _media_command
from .timeline import FPS

# VT on FFmpeg 4.4 still reorders pictures with -bf 0. Duplicate encoder DTS
# are otherwise repaired to one tick by the muxer, shortening the last sample.
# Preserve the encoder's presentation order. Space *decode* timestamps uniformly
# in the MP4 track time base, with preroll for reordered pictures.
VT_CLOCK = ("-video_track_timescale", str(FPS * 512), "-bsf:v", "setts=pts=PTS:dts=(N-3)*512")


def inspect_clock(path: Path, expected: int) -> dict:
    raw = json.loads(_media_command(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "v:0",
        "-show_entries", "stream=profile,time_base,start_pts,duration_ts,avg_frame_rate,r_frame_rate,"
        "bit_rate,has_b_frames,nb_frames:frame=best_effort_timestamp,duration,pict_type",
        "-of", "json", path, timeout=max(90, expected / FPS)))
    stream, frames = raw["streams"][0], raw.get("frames", [])
    step = Fraction(1, FPS) / Fraction(stream["time_base"])
    pts = [frame["best_effort_timestamp"] for frame in frames]
    drift = max((abs(time - i * step) for i, time in enumerate(pts)), default=0)
    ticks = stream.get("duration_ts", 0)
    return dict(stream=stream, expected=expected, decoded=len(pts),
                types=dict(Counter(f.get("pict_type") for f in frames)),
                presentation_steps=dict(Counter(b-a for a, b in zip(pts, pts[1:]))),
                first_pts=pts[0] if pts else None, last_pts=pts[-1] if pts else None,
                max_error_ticks=float(drift), frame_ticks=float(step),
                tail_ticks=ticks - pts[-1] if pts else 0,
                last_duration=frames[-1].get("duration") if frames else None)


def verify_clock(clock: dict) -> None:
    stream, expected = clock["stream"], clock["expected"]
    tick = clock["frame_ticks"]
    if (clock["decoded"] != expected or int(stream.get("nb_frames", 0)) != expected
            or stream.get("start_pts") != 0 or clock["first_pts"] != 0
            or clock["max_error_ticks"] > 1
            or any(abs(int(k) - tick) > 1 for k in clock["presentation_steps"])
            or abs(clock["tail_ticks"] - tick) > 1
            or (clock["last_duration"] is not None and abs(clock["last_duration"] - tick) > 1)
            or Fraction(stream["avg_frame_rate"]) != FPS
            or Fraction(stream["r_frame_rate"]) != FPS):
        raise RuntimeError("视频展示时钟或尾帧异常，已阻止发布")


def inspect_audio(path: Path, expected: int) -> dict:
    """Decode AAC, count samples after priming and account for the container edit list."""
    raw = json.loads(_media_command(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0",
        "-show_entries", "stream=sample_rate,time_base,start_pts,duration_ts,channels:"
        "frame=nb_samples,best_effort_timestamp", "-of", "json", path, timeout=max(90, expected / 48000)))
    info = raw["streams"][0]
    scale = Fraction(info["time_base"]) * 48000
    declared = round(info["duration_ts"] * scale)
    decoded = drift = 0
    for block in raw["frames"]:
        drift = max(drift, abs(round(block["best_effort_timestamp"] * scale) - decoded))
        decoded += block["nb_samples"]
    return dict(expected=expected, stream=info, decoded_samples=decoded, presented_samples=min(declared, decoded),
                padding_samples=max(decoded-declared, 0), max_error_samples=drift)


def verify_audio(audio: dict) -> None:
    stream = audio["stream"]
    if (int(stream["sample_rate"]) != 48000 or stream["channels"] != 2
            or audio["max_error_samples"] > 1 or audio["padding_samples"] > 1024
            or abs(audio["presented_samples"] - audio["expected"]) > 1600):
        raise RuntimeError("解码音频采样数或时间戳异常，已阻止发布")
