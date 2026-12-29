import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .paths import TMP_DIR
from .video import ScriptSegment, audio_duration, ffmpeg_exe, pick_category, run_ffmpeg, scan_categories


TIMESTAMP_MODEL = "iic/speech_timestamp_prediction-v1-16k-offline"
TIMESTAMP_MODEL_REVISION = "v2.0.4"
MIN_ALIGNED_CHARS = 4

_timestamp_pipeline: Any | None = None
_transcribe_model: Any | None = None
_whisper_model: Any | None = None


@dataclass
class TimelineResult:
    segments: list[ScriptSegment]
    source: str
    message: str = ""


def build_audio_timeline(audio_path: Path, script: str, engine: str = "auto") -> TimelineResult:
    if engine in {"", "disabled", "estimate"}:
        return TimelineResult([], "estimated", "声音时间轴识别已关闭。")
    if engine == "auto":
        whisper_result = build_whisper_timeline(audio_path, script)
        if whisper_result.segments:
            return whisper_result
        funasr_result = build_funasr_timeline(audio_path, script)
        if funasr_result.segments:
            return funasr_result
        return TimelineResult([], "estimated", f"{whisper_result.message}；{funasr_result.message}")
    if engine == "whisper_segment":
        return build_whisper_timeline(audio_path, script)
    if engine == "funasr_timestamp":
        return build_funasr_timeline(audio_path, script)
    return TimelineResult([], "estimated", f"暂不支持的时间轴引擎：{engine}")


def build_funasr_timeline(audio_path: Path, script: str) -> TimelineResult:
    try:
        wav_path = normalize_for_asr(audio_path)
        chars = _script_chars(script)
        if len(chars) < MIN_ALIGNED_CHARS:
            return TimelineResult([], "estimated", "文案有效字符过短，改用文案估算。")
        result = _pipeline()(input=(str(wav_path), " ".join(chars)), data_type=("sound", "text"))
        aligned = _extract_timestamps(result)
        if len(aligned) < MIN_ALIGNED_CHARS:
            return TimelineResult([], "estimated", "FunASR 未返回可用时间戳，改用文案估算。")
        segments = _segments_from_alignment(script, chars, aligned, audio_duration(audio_path))
        if not segments:
            return TimelineResult([], "estimated", "FunASR 时间戳无法切成文案段落，改用文案估算。")
        return TimelineResult(segments, "funasr_timestamp", f"FunASR 已对齐 {len(aligned)} 个字。")
    except Exception as exc:
        return TimelineResult([], "estimated", f"FunASR 时间轴失败，已改用文案估算：{exc}")


def build_whisper_timeline(audio_path: Path, script: str) -> TimelineResult:
    try:
        wav_path = normalize_for_asr(audio_path)
        result = _whisper_model_instance().transcribe(str(wav_path), language="zh", fp16=False, verbose=False)
        whisper_segments = [
            item for item in result.get("segments", [])
            if float(item.get("end", 0)) > float(item.get("start", 0))
        ]
        if not whisper_segments:
            return TimelineResult([], "estimated", "Whisper 未返回可用分段。")
        segments = _segments_from_whisper(script, whisper_segments)
        if not segments:
            return TimelineResult([], "estimated", "Whisper 分段无法映射到文案。")
        return TimelineResult(segments, "whisper_segment", f"Whisper 已生成 {len(segments)} 个句段时间轴。")
    except Exception as exc:
        return TimelineResult([], "estimated", f"Whisper 时间轴失败，已准备回退：{exc}")


def transcribe_audio(audio_path: Path) -> str:
    wav_path = normalize_for_asr(audio_path)
    result = _transcribe_model_instance().generate(input=str(wav_path), batch_size_s=300)
    if isinstance(result, list) and result:
        text = str(result[0].get("text", "")).strip()
    elif isinstance(result, dict):
        text = str(result.get("text", "")).strip()
    else:
        text = ""
    if not text:
        raise RuntimeError("没有识别出文字，请换一段人声更清晰的参考音频。")
    return text


def transcribe_timeline(audio_path: Path) -> dict:
    """Return speech segments with timestamps for talking-head rough cuts.

    Whisper is preferred because it returns sentence-level timing.  When the
    local model is unavailable we still return one segment with the full text
    and an estimated duration so the UI can offer manual editing.
    """
    total = 0.0
    try:
        from .video import audio_duration as _audio_duration

        total = float(_audio_duration(Path(audio_path)) or 0.0)
    except Exception:
        total = 0.0
    try:
        wav_path = normalize_for_asr(Path(audio_path))
        result = _whisper_model_instance().transcribe(
            str(wav_path), language="zh", fp16=False, verbose=False, word_timestamps=True
        )
        rows: list[dict] = []
        words: list[dict] = []
        for segment_index, item in enumerate(result.get("segments", []) or []):
            text_value = str(item.get("text") or "").strip()
            start = float(item.get("start") or 0.0)
            end = float(item.get("end") or 0.0)
            if not text_value or end <= start:
                continue
            rows.append({"text": text_value, "start": round(start, 3), "end": round(end, 3)})
            for word in item.get("words", []) or []:
                word_text = str(word.get("word") or "").strip()
                word_start = float(word.get("start") or start)
                word_end = float(word.get("end") or word_start)
                if not word_text or word_end <= word_start:
                    continue
                words.append(
                    {
                        "text": word_text,
                        "start": round(word_start, 3),
                        "end": round(word_end, 3),
                        "segment_index": segment_index,
                    }
                )
        if rows:
            return {
                "segments": rows,
                "words": words,
                "source": "whisper",
                "duration": round(max(total, rows[-1]["end"]), 3),
                "message": f"Whisper 已识别 {len(rows)} 段、{len(words)} 个词",
            }
    except Exception:
        pass
    text_value = transcribe_audio(Path(audio_path))
    duration = max(total, 1.0)
    return {
        "segments": [{"text": text_value, "start": 0.0, "end": round(duration, 3)}],
        "words": [],
        "source": "funasr",
        "duration": round(duration, 3),
        "message": "已识别全文，但当前引擎没有逐词时间戳，按整段处理。",
    }


def normalize_for_asr(audio_path: Path) -> Path:
    target = TMP_DIR / "asr" / f"{uuid.uuid4().hex[:10]}_16k.wav"
    target.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg([
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-sample_fmt",
        "s16",
        str(target),
    ])
    return target


def _pipeline() -> Any:
    global _timestamp_pipeline
    if _timestamp_pipeline is None:
        _prepend_ffmpeg_dir()
        from modelscope.pipelines import pipeline
        from modelscope.utils.constant import Tasks

        _timestamp_pipeline = pipeline(
            task=Tasks.speech_timestamp,
            model=TIMESTAMP_MODEL,
            model_revision=TIMESTAMP_MODEL_REVISION,
            output_dir=str(TMP_DIR / "asr"),
        )
    return _timestamp_pipeline


def _transcribe_model_instance() -> Any:
    global _transcribe_model
    if _transcribe_model is None:
        _prepend_ffmpeg_dir()
        from funasr import AutoModel

        _transcribe_model = AutoModel(
            model="paraformer-zh",
            vad_model="fsmn-vad",
            punc_model="ct-punc",
            disable_update=True,
        )
    return _transcribe_model


def _whisper_model_instance() -> Any:
    global _whisper_model
    if _whisper_model is None:
        _prepend_ffmpeg_dir()
        import whisper

        _whisper_model = whisper.load_model("tiny", download_root=os.getenv("WHISPER_CACHE_DIR") or None)
    return _whisper_model


def _prepend_ffmpeg_dir() -> None:
    ffmpeg_path = Path(ffmpeg_exe()).resolve()
    ffmpeg_dir = ffmpeg_path.parent
    if os.name == "nt" and ffmpeg_path.name.lower() != "ffmpeg.exe":
        shim_dir = TMP_DIR / "ffmpeg_bin"
        shim_dir.mkdir(parents=True, exist_ok=True)
        shim_path = shim_dir / "ffmpeg.exe"
        if not shim_path.exists() or shim_path.stat().st_size != ffmpeg_path.stat().st_size:
            shutil.copy2(ffmpeg_path, shim_path)
        ffmpeg_dir = shim_dir
    os.environ["PATH"] = str(ffmpeg_dir) + os.pathsep + os.environ.get("PATH", "")


def _script_chars(script: str) -> list[str]:
    return [char for char in script if _is_alignable_char(char)]


def _is_alignable_char(char: str) -> bool:
    return bool(re.match(r"[\u4e00-\u9fffA-Za-z0-9]", char))


def _extract_timestamps(result: Any) -> list[tuple[float, float]]:
    if isinstance(result, list) and result:
        item = result[0]
    elif isinstance(result, dict):
        item = result
    else:
        return []
    timestamps = item.get("timestamp") if isinstance(item, dict) else None
    aligned: list[tuple[float, float]] = []
    if not isinstance(timestamps, list):
        return aligned
    for pair in timestamps:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        start, end = float(pair[0]) / 1000.0, float(pair[1]) / 1000.0
        if end > start:
            aligned.append((start, end))
    return aligned


def _script_parts(script: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"[。！？!?；;，,、\n]+", script) if part.strip()]
    return parts or ([script.strip()] if script.strip() else [])


def _segments_from_alignment(
    script: str,
    chars: list[str],
    aligned: list[tuple[float, float]],
    total_duration: float,
) -> list[ScriptSegment]:
    available = list(scan_categories().keys())
    usable_count = min(len(chars), len(aligned))
    if usable_count < MIN_ALIGNED_CHARS:
        return []
    cursor = 0
    segments: list[ScriptSegment] = []
    parts = _script_parts(script)
    remaining_parts: list[str] = []
    for part_index, part in enumerate(parts):
        part_chars = _script_chars(part)
        if not part_chars:
            continue
        start_index = cursor
        end_index = min(cursor + len(part_chars), usable_count) - 1
        if end_index < start_index:
            remaining_parts.extend(parts[part_index:])
            break
        start = aligned[start_index][0]
        end = aligned[end_index][1]
        if end > start:
            segments.append(ScriptSegment(text=part, start=start, end=end, category=pick_category(part, available)))
        cursor += len(part_chars)
        if cursor >= usable_count:
            remaining_parts.extend(parts[part_index + 1:])
            break
    if remaining_parts:
        segments.extend(_estimate_remaining_segments(remaining_parts, segments, total_duration, available))
    return _smooth_segments(segments)


def _estimate_remaining_segments(
    parts: list[str],
    previous_segments: list[ScriptSegment],
    total_duration: float,
    available: list[str],
) -> list[ScriptSegment]:
    if not parts:
        return []
    start = previous_segments[-1].end if previous_segments else 0.0
    total_duration = max(total_duration, start + len(parts) * 0.25)
    remaining_duration = max(total_duration - start, len(parts) * 0.25)
    weights = [max(len(_script_chars(part)), 1) for part in parts]
    weight_total = sum(weights)
    cursor = start
    estimated: list[ScriptSegment] = []
    for index, part in enumerate(parts):
        if index == len(parts) - 1:
            end = total_duration
        else:
            end = cursor + remaining_duration * weights[index] / weight_total
        if end > cursor:
            estimated.append(ScriptSegment(part, cursor, end, pick_category(part, available)))
        cursor = end
    return estimated


def _segments_from_whisper(script: str, whisper_segments: list[dict]) -> list[ScriptSegment]:
    parts = _script_parts(script)
    if not parts:
        return []
    available = list(scan_categories().keys())
    recognized_text = "".join(str(item.get("text", "")).strip() for item in whisper_segments)
    recognized_count = max(len(_script_chars(recognized_text)), sum(max(len(_script_chars(part)), 1) for part in parts))
    points = _whisper_timeline_points(whisper_segments, recognized_count)
    script_count = sum(max(len(_script_chars(part)), 1) for part in parts)
    cursor = 0
    segments: list[ScriptSegment] = []
    for index, part in enumerate(parts):
        part_count = max(len(_script_chars(part)), 1)
        start_index = int(round(cursor / script_count * recognized_count))
        end_index = int(round((cursor + part_count) / script_count * recognized_count))
        start = _time_at_index(points, start_index)
        end = _time_at_index(points, max(end_index, start_index + 1))
        if index == len(parts) - 1:
            end = max(end, float(whisper_segments[-1].get("end", end)))
        if end > start:
            segments.append(ScriptSegment(part, start, end, pick_category(part, available)))
        cursor += part_count
    return _smooth_segments(segments)


def _whisper_timeline_points(whisper_segments: list[dict], fallback_count: int) -> list[tuple[int, float]]:
    points: list[tuple[int, float]] = []
    cursor = 0
    for item in whisper_segments:
        text_len = max(len(_script_chars(str(item.get("text", "")))), 1)
        start = float(item.get("start", 0))
        end = float(item.get("end", start + 0.2))
        if not points:
            points.append((0, start))
        cursor += text_len
        points.append((cursor, end))
    if cursor <= 0:
        points.append((fallback_count, float(whisper_segments[-1].get("end", 0))))
    return points


def _time_at_index(points: list[tuple[int, float]], target: int) -> float:
    if not points:
        return 0.0
    if target <= points[0][0]:
        return points[0][1]
    for (left_index, left_time), (right_index, right_time) in zip(points, points[1:]):
        if target <= right_index:
            span = max(right_index - left_index, 1)
            ratio = (target - left_index) / span
            return left_time + (right_time - left_time) * ratio
    return points[-1][1]


def _smooth_segments(segments: list[ScriptSegment]) -> list[ScriptSegment]:
    if not segments:
        return []
    normalized: list[ScriptSegment] = []
    for index, segment in enumerate(segments):
        start = max(0.0, segment.start)
        end = max(start + 0.2, segment.end)
        if index > 0:
            previous = normalized[-1]
            if start > previous.end:
                gap_mid = previous.end + (start - previous.end) / 2
                previous.end = gap_mid
                start = gap_mid
            elif start < previous.end:
                start = previous.end
                end = max(start + 0.2, end)
        normalized.append(
            ScriptSegment(
                segment.text,
                start,
                end,
                segment.category,
                segment.clip_type,
                list(segment.fallback_categories),
            )
        )
    return normalized
