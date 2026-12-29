"""Local, immutable audio derivatives keyed by the SQLite media generation."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from .config import _private_lock, atomic_writer, managed_directory
from .consent import ConsentViolation, references
from .indexer import AssetLibrary, _media_command, _video_metadata, content_hash
from .timeline import ArollSourceRef, KeepSpan, TimelineBeat, TimelineSpec, beat_file


RATE = 48_000


class MissingMedia(FileNotFoundError):
    code = "MEDIA_NOT_FOUND"


class OfflineMedia(RuntimeError):
    code = "MEDIA_OFFLINE_TRANSIENT"


class UnusableAudio(ValueError):
    pass


def media_record(library: AssetLibrary, clip_id: str) -> dict:
    clip = library.get_clip(clip_id)  # Metadata only. Never stat the mount here.
    if clip is None:
        raise MissingMedia("素材未登记或已移除")
    return clip


def check_content(path: Path, expected: str | None) -> None:
    if expected and content_hash(path) != expected:
        raise ConsentViolation("原片内容已更换，请重新扫描并核实授权")


def online_source(library: AssetLibrary, clip: dict, *, normalized: bool = False) -> Path:
    try:
        path = library.source_path(clip["id"])
        stat = path.stat()
        if clip.get("content_hash") and stat.st_size != clip["size"]:
            raise ConsentViolation("原片大小已变化，请重新扫描并核实授权")
        check_content(path, clip.get("content_hash"))
        if (stat.st_size, stat.st_mtime_ns) != (clip["size"], clip["mtime_ns"]):
            raise OfflineMedia("源素材已变化，请重新扫描后再导出")
        return library.source_path(clip["id"], normalized=True) if normalized else path
    except OSError as error:
        raise OfflineMedia("已登记的源素材暂时离线，请恢复挂载后重试") from error


def require_online(library: AssetLibrary, timeline: TimelineSpec) -> None:
    ids = set(references(timeline))
    if timeline.is_talking_head:
        ids = {item.clip_id for item in timeline.render_segments}
    for key in ids:
        clip = media_record(library, key)
        path = online_source(library, clip)
        for ref in timeline.sources:
            if ref.clip_id == key and ref.content_hash != clip.get("content_hash"):
                check_content(path, ref.content_hash)


def _key(*parts) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()


@contextmanager
def cache_guard(path: Path) -> Iterator[bool]:
    # Single writer across both worker threads and processes. The lock lives on SSD.
    if path.is_symlink():
        raise ValueError("不接受符号链接缓存")
    if path.is_file() and path.stat().st_size > 0:
        yield True
        return
    with _private_lock(path.with_suffix(".lock")):
        yield path.is_file() and path.stat().st_size > 0


def _master_path(cache: Path, clip: dict, ref: ArollSourceRef) -> Path:
    if digest := ref.content_hash or clip.get("content_hash"):
        identity = _key("v2", digest, ref.audio_stream_index, ref.av_offset_sec, ref.duration)
        return cache / f"master48-{identity}.wav"
    key = _key(ref.clip_id, clip["size"], clip["mtime_ns"], ref.audio_stream_index, ref.av_offset_sec, ref.duration)
    return cache / f"master48-{key}.wav"


def _master(library: AssetLibrary, cache: Path, clip: dict, ref: ArollSourceRef,
            *, legacy_source: Path | None = None) -> Path:
    path = _master_path(cache, clip, ref)
    with cache_guard(path) as hit:
        if hit:
            return path
        source = legacy_source or online_source(library, clip)
        if ref.content_hash != clip.get("content_hash"):
            check_content(source, ref.content_hash)
        offset = round(ref.av_offset_sec * RATE)
        filters = [f"aresample={RATE}", "asetpts=PTS-STARTPTS"]
        if offset > 0:
            filters.append(f"adelay={offset}S:all=1")
        elif offset < 0:
            filters.extend([f"atrim=start_sample={-offset}", "asetpts=PTS-STARTPTS"])
        with atomic_writer(path, suffix=".wav") as temp:
            try:
                _media_command("ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-protocol_whitelist",
                               "file,pipe", "-i", source, "-map", f"0:a:{ref.audio_stream_index}", "-vn",
                               "-af", ",".join(filters), "-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le",
                               temp.name, timeout=max(120, ref.duration))
                if sf.info(temp.name).frames <= max(0, offset) or offset >= round(ref.duration * RATE):
                    raise UnusableAudio("指定音轨未包含与画面重叠的音频")
            except RuntimeError as error:
                if not source.is_file():
                    raise OfflineMedia("抽取音轨时源素材离线") from error
                raise UnusableAudio("无法解码所选音轨") from error
    return path


def audition_file(library: AssetLibrary, ref: ArollSourceRef) -> Path:
    """Expose only the video interval, even for a cached master with a longer audio stream."""
    clip = media_record(library, ref.clip_id)
    cache = managed_directory(library.db.data_dir, "media_cache", create=True)
    master = _master(library, cache, clip, ref)
    if sf.info(master).frames == round(ref.duration * RATE):
        return master
    # Use the same trim and zero-fill as the project, without running ASR or
    # applying any gain. Do not modify a derivative in use by another window.
    return _splice(master, [KeepSpan(span_id="audition", src_in=0, src_out=ref.duration)])


def prepare_dialogue(library: AssetLibrary, ref: ArollSourceRef) -> tuple[Path, Path]:
    clip = media_record(library, ref.clip_id)
    cache = managed_directory(library.db.data_dir, "media_cache", create=True)
    master = _master(library, cache, clip, ref)
    asr = cache / master.name.replace("master48-", "asr16-")
    with cache_guard(asr) as hit:
        if not hit:
            with atomic_writer(asr, suffix=".wav") as temp:
                _media_command("ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", master,
                               "-t", str(ref.duration), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                               temp.name, timeout=max(120, ref.duration))
    return master, asr


def _splice(master: Path, spans: list[KeepSpan], ensure_master: Callable[[], Path] | None = None) -> Path:
    samples = [(round(span.src_in * RATE), round(span.src_out * RATE), span.fade_ms) for span in spans]
    target = master.parent / f"dialogue-{_key(master.name, samples)}.wav"
    with cache_guard(target) as hit:
        if hit:
            return target
        if ensure_master:
            ensure_master()
        with sf.SoundFile(master) as src, atomic_writer(target, suffix=".wav") as temp, sf.SoundFile(
            temp.name, "w", samplerate=RATE, channels=2, subtype="PCM_16",
        ) as dst:
            for i, (start, end, fade_ms) in enumerate(samples):
                src.seek(min(start, len(src)))
                length = end - start
                fade = min(length // 2, round(RATE * fade_ms / 1000))
                fade_in = i > 0 and start != samples[i-1][1]
                fade_out = i + 1 < len(samples) and end != samples[i+1][0]
                for offset in range(0, length, 65536):
                    count = min(65536, length - offset)
                    data = src.read(count, dtype="float32", always_2d=True, fill_value=0)
                    if fade and (fade_in or fade_out):
                        positions = np.arange(offset, offset + count)
                        if fade_in:
                            data *= np.minimum(positions / fade, 1)[:, None]
                        if fade_out:
                            data *= np.minimum((length - 1 - positions) / fade, 1)[:, None]
                    dst.write(data)
    return target


def dialogue_file(library: AssetLibrary, data_dir: Path, timeline: TimelineSpec,
                  beat: TimelineBeat | None = None) -> Path:
    if timeline.aroll_sources:
        return _multisource_dialogue(library, timeline)
    if ref := timeline.aroll_source:
        cache = managed_directory(data_dir, "media_cache", create=True)
        clip = media_record(library, ref.clip_id)
        if clip.get("content_hash"):
            try:
                online_source(library, clip)
            except OfflineMedia:
                pass
        return _splice(_master_path(cache, clip, ref), timeline.keep_spans, lambda: _master(library, cache, clip, ref))
    if not beat:
        raise ValueError("此工程没有整轨口播对白")
    # Pre-upgrade mixed timelines may explicitly contain both a shot and a saved WAV.
    # Only these older records retain their existing dialogue selection.
    if timeline.base_mode == "talking_head_aroll" and beat.aroll_clip and beat.audio_duration:
        cut = beat.aroll_clip
        cache = managed_directory(data_dir, "media_cache", create=True)
        if hasattr(library, "get_clip"):
            clip = media_record(library, cut.clip_id)
            source = None
            identity = (cut.clip_id, clip["size"], clip["mtime_ns"])
        else:
            source = library.source_path(cut.clip_id)
            stat = source.stat()
            clip = dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
            identity = (str(source), clip["size"], clip["mtime_ns"])
        metadata_file = cache / f"legacy-audio-{_key(identity)}.json"
        with cache_guard(metadata_file) as hit:
            if hit:
                ref = json.loads(metadata_file.read_text())
            else:
                source = source or online_source(library, clip)
                metadata = _video_metadata(source)
                ref = {"duration": metadata["duration"], "streams": metadata["audio_streams"]}
                with atomic_writer(metadata_file) as temp:
                    temp.write(json.dumps(ref).encode())
        if ref["streams"]:
            stream = ref["streams"][0]
            if (stream["duration"] or ref["duration"]) + stream["av_offset_sec"] > cut.source_in:
                spec = ArollSourceRef(clip_id=cut.clip_id, duration=ref["duration"], av_offset_sec=stream["av_offset_sec"])
                master = _master(library, cache, clip, spec, legacy_source=source)
                return _splice(master, [KeepSpan(span_id=beat.beat_id, src_in=cut.source_in,
                                                 src_out=cut.source_in + beat.audio_duration)])
    return beat_file(data_dir, timeline.project_id, beat.audio_version or beat.beat_id)


def _multisource_dialogue(library: AssetLibrary, timeline: TimelineSpec) -> Path:
    cache = managed_directory(library.db.data_dir, "media_cache", create=True)
    target = cache / f"dialogue-{timeline.dialogue_key}.wav"
    refs = {ref.source_id: ref for ref in timeline.sources}
    samples = [(s.source_id, round(s.src_in * RATE), round(s.src_out * RATE), min(480, s.fade_ms * 48))
               for s in timeline.keep_spans]
    records = {}
    for key in dict.fromkeys(row[0] for row in samples):
        ref = refs[key]
        clip = media_record(library, ref.clip_id)
        if clip.get("content_hash") and clip["content_hash"] != ref.content_hash:
            raise ConsentViolation("原片版本已变化，请重新核实授权")
        # An approved local derivative remains available when a mount goes offline.
        try:
            online_source(library, clip)
        except OfflineMedia:
            pass
        records[key] = clip
    with cache_guard(target) as hit:
        if hit:
            return target
        masters = {key: _master(library, cache, clip, refs[key]) for key, clip in records.items()}
        with atomic_writer(target, suffix=".wav") as temp, sf.SoundFile(
            temp.name, "w", samplerate=RATE, channels=2, subtype="PCM_16"
        ) as dst:
            for i, (sid, start, end, fade) in enumerate(samples):
                left = i > 0 and (sid != samples[i-1][0] or start != samples[i-1][2])
                right = i+1 < len(samples) and (sid != samples[i+1][0] or end != samples[i+1][1])
                length = end-start
                fade = min(fade, length//2)
                gain = 10 ** (refs[sid].gain_db / 20)
                with sf.SoundFile(masters[sid]) as src:
                    src.seek(min(start, len(src)))
                    for offset in range(0, length, 65536):
                        count = min(65536, length-offset)
                        data = src.read(count, dtype="float32", always_2d=True, fill_value=0)
                        data *= gain
                        if fade and (left or right):
                            x = np.arange(offset, offset+count)
                            if left:
                                data *= np.minimum(x / fade, 1)[:, None]
                            if right:
                                data *= np.minimum((length-1-x)/fade, 1)[:, None]
                        dst.write(data)
    return target
