"""Probe and analyse registered instances outside project write transactions."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import subprocess
from uuid import uuid4

import soundfile as sf

from . import models
from .config import atomic_writer
from .consent import validate_consent, validate_source_ids
from .db import Conflict
from .dialogue import (
    UnusableAudio, audition_file, cache_guard, content_hash, media_record, online_source, prepare_dialogue,
)
from .indexer import AssetLibrary, _video_metadata
from .processes import media_binary, tool_environment
from .talking_head import protect_words
from .timeline import ArollSourceRef, KeepSpan, TimelineSpec, WordToken


def _probe(library, clip_id, ordinal, speaker, sid) -> ArollSourceRef:
    clip = media_record(library, clip_id)
    if clip["media_type"] != "video":
        raise ValueError("口播来源必须是视频")
    source = online_source(library, clip)
    meta = _video_metadata(source)
    streams = meta["audio_streams"]
    if not 0 <= ordinal < len(streams) or not streams[ordinal].get("channels"):
        raise UnusableAudio(f"{source.name} 没有可用的音轨 {ordinal+1}，请换轨或移除")
    return ArollSourceRef(
        source_id=sid, file_id=clip["file_id"], clip_id=clip_id, filename=source.name,
        content_hash=clip.get("content_hash") or content_hash(source),
        single_speaker=speaker, stream_index=streams[ordinal]["index"], audio_stream_index=ordinal,
        source_fps=meta["fps"], duration=meta["duration"], width=meta["width"], height=meta["height"],
        is_vfr=meta["is_vfr"], av_offset_sec=streams[ordinal]["av_offset_sec"],
        start_pts_sec=meta["start_pts_sec"], is_hdr=meta["is_hdr"], color_transfer=meta["color_transfer"])


def audition(library: AssetLibrary, clip_id: str, audio_stream_index: int) -> Path:
    """Read the full, ungained selected track on the source's video clock."""
    from types import SimpleNamespace
    event = media_record(library, clip_id)["event_id"]
    validate_source_ids(library, [SimpleNamespace(clip_id=clip_id)], event)
    ref = _probe(library, clip_id, audio_stream_index, False, uuid4().hex)
    track = audition_file(library, ref)
    validate_source_ids(library, [ref], event)
    return track


def _speech_gain(master, words, ref):
    if not ref.single_speaker or not words:
        return 0.0, "未确认单人或没有可靠人声，保留原增益"
    # Measure the same stereo master used for playback. Only include confident
    # speech; exclude missing audio, pauses, overlapping tokens and silent tails.
    parts = []
    with sf.SoundFile(master) as source:
        end = 0
        for word in words:
            if word.confidence < .7:
                continue
            start = max(end, round(word.src_in * 48000))
            end = max(start, min(len(source), round(word.src_out * 48000)))
            if end > start:
                source.seek(start)
                parts.append(source.buffer_read(end-start, dtype="int16"))
    if sum(map(len, parts)) < 48000 * 4:
        return 0.0, "有效人声不足一秒"
    result = subprocess.run([media_binary("ffmpeg"), "-hide_banner", "-f", "s16le", "-ar", "48000",
                             "-ac", "2", "-i", "pipe:0", "-af", "loudnorm=I=-18:TP=-2:print_format=json",
                             "-f", "null", "-"], env=tool_environment(), input=b"".join(parts),
                            capture_output=True, check=True, timeout=max(60, ref.duration))
    info = json.loads(result.stderr[result.stderr.rfind(b"{"):])
    level, peak = float(info["input_i"]), float(info["input_tp"])
    if not math.isfinite(level) or level < -45:
        return 0.0, "人声电平过低"
    gain = min(6.0, -18-level, -2-peak)
    return round(max(-6.0, gain), 3), f"对白 {level:.1f} LUFS" + ("，请复听" if abs(level+18) > 8 else "")


def _words(library, ref, script, master, asr):
    key = hashlib.sha256(repr((asr.name, script, "asr-v2", models.WHISPER)).encode()).hexdigest()
    stage = asr.parent / f"words-{key}.json"
    try:
        with cache_guard(stage) as hit:
            if hit:
                tokens = [WordToken.model_validate(w) for w in json.loads(stage.read_text())]
            else:
                tokens = models.transcribe_words(asr, script, duration=ref.duration, data_dir=library.db.model_dir)
                tokens = [w.model_copy(update={"src_out": min(w.src_out, ref.duration)})
                          for w in tokens if w.src_in < ref.duration]
                with atomic_writer(stage) as tmp:
                    tmp.write(json.dumps([w.model_dump(exclude_computed_fields=True) for w in tokens]).encode())
    except (ImportError, OSError, RuntimeError, ValueError):
        ref.transcription_status = "unavailable"
        ref.failure_reason = "未能本地转写，可重试或按原声手剪"
        ref.retryable = True
        tokens = []
    else:
        ref.transcription_status = "ready" if tokens else "no_speech"
        if not tokens:
            ref.failure_reason = "未检测到语音"
    try:
        ref.gain_db, ref.gain_note = _speech_gain(master, tokens, ref)
    except (ValueError, OSError, subprocess.SubprocessError, KeyError):
        ref.gain_note = "响度不可测，保留原增益"
    return [w.model_copy(update={"source_id": ref.source_id,
                                 "word_id": f"w_{ref.source_id}_{ref.content_hash[:8]}_{ref.audio_stream_index}_{i}"})
            for i, w in enumerate(tokens)]


def _finalize(spec, words):
    current = spec.model_dump(exclude_computed_fields=True)
    current["words"] = protect_words(words)
    statuses = {s.transcription_status for s in spec.sources}
    current["transcription_status"] = "ready" if words else "unavailable" if "unavailable" in statuses else "no_speech"
    return TimelineSpec.model_validate(current)


def build_timeline(library: AssetLibrary, title: str, aroll_sources: list[dict], event_id=None,
                   reference_script=None, allow_workspace_broll=False, auto_trim_silences=False,
                   allow_duplicate_sources=False, progress=lambda value, message: None,
                   checkpoint=lambda: None) -> TimelineSpec:
    refs, spans, words = [], [], []
    if not 1 <= len(aroll_sources) <= 128:
        raise ValueError("请选择 1 至 128 条口播原片")
    count = len(aroll_sources)
    for i, selection in enumerate(aroll_sources):
        checkpoint()
        progress(.15*i/count, f"探测原片 {i+1}/{count}")
        ref = _probe(library, selection["clip_id"], selection.get("audio_stream_index", 0),
                     selection.get("single_speaker", False), uuid4().hex)
        if not allow_duplicate_sources and any(s.content_hash == ref.content_hash for s in refs):
            raise ValueError("重复使用同一文件或相同内容，须显式确认")
        refs.append(ref)
        spans.append(KeepSpan(source_id=ref.source_id, span_id=uuid4().hex, src_in=0, src_out=ref.duration))
    spec = TimelineSpec(project_id=uuid4().hex, title=title.strip(), timeline_version=2,
                        base_mode="talking_head_aroll", event_id=event_id, reference_script=reference_script,
                        aroll_sources=refs, keep_spans=spans, auto_trim_silences=auto_trim_silences,
                        allow_workspace_broll=allow_workspace_broll)
    with library.db.connect() as conn:
        validate_consent(conn, spec)
    for i, ref in enumerate(spec.sources):
        checkpoint()
        progress(.15 + .8*i/count, f"提取母带 {i+1}/{count} · {ref.filename}")
        try:
            master, asr = prepare_dialogue(library, ref)
        except UnusableAudio as error:
            raise UnusableAudio(f"{ref.filename} · 音轨 {ref.audio_stream_index+1} · {error}") from error
        checkpoint()
        progress(.15 + .8*(i+.5)/count, f"识别 {i+1}/{count} · {ref.filename}")
        words.extend(_words(library, ref, reference_script, master, asr))
    checkpoint()
    progress(.97, "整理可编辑文稿与接缝")
    return _finalize(spec, words)


def _undo_id(current, source_id, clip_id, track):
    body = current.model_dump_json(exclude={"revision"}, exclude_computed_fields=True)
    return "track_" + hashlib.sha256(repr((body, source_id, clip_id, track)).encode()).hexdigest()


def remember_reprobe(conn, before: TimelineSpec, after: TimelineSpec):
    """Record a reversible source switch as part of the project transaction."""
    for old, new in zip(before.sources, after.sources, strict=True):
        if (old.clip_id, old.audio_stream_index) != (new.clip_id, new.audio_stream_index):
            key = _undo_id(after, old.source_id, old.clip_id, old.audio_stream_index)
            conn.execute("INSERT INTO edit_history(id,project_id,old,new) VALUES(?,?,?,?)",
                         (key + "_" + uuid4().hex, before.project_id, before.persisted_json(), after.persisted_json()))


def _inverse(library, spec, ref, tokens):
    key = _undo_id(spec, ref.source_id, ref.clip_id, ref.audio_stream_index)
    with library.db.connect() as conn:
        row = conn.execute("""SELECT old FROM edit_history WHERE id GLOB ? AND project_id=?
                            ORDER BY rowid DESC LIMIT 1""", (key + "_*", spec.project_id)).fetchone()
    if row is None:
        return None
    prior = TimelineSpec.model_validate_json(row[0])
    target = next(s for s in prior.sources if s.source_id == ref.source_id)
    if (target.content_hash, target.file_id, target.duration, target.av_offset_sec, target.stream_index) != (
            ref.content_hash, ref.file_id, ref.duration, ref.av_offset_sec, ref.stream_index):
        raise Conflict("原片或音轨已变化，不能恢复旧文稿")
    def fingerprint(words):
        return [(w.word_id, round(w.src_in*48000), round(w.src_out*48000), w.asr_text)
                for w in words if w.source_id == ref.source_id]
    if fingerprint(prior.words) != fingerprint(tokens):
        raise Conflict("识别原文或词时钟已变化，不能恢复旧文稿")
    prior.revision = spec.revision
    from .packaging import validate_manual
    validate_manual(spec, prior)
    with library.db.connect() as conn:
        validate_consent(conn, prior, full_files=True)
    return prior


def reprobe(library, spec, source_id, clip_id, audio_stream_index) -> TimelineSpec:
    old = next((s for s in spec.aroll_sources if s.source_id == source_id), None)
    if not old:
        raise ValueError("源实例不存在")
    if spec.user_locks:
        # A span ID alone survives a change of soundtrack. Compare its actual
        # provenance and all dependent locks before reading from the new source.
        targets = {("keep_span", s.span_id) for s in spec.keep_spans if s.source_id == source_id}
        words = {w.word_id for w in spec.words if w.source_id == source_id}
        cuts = {c.cut_boundary_id for c in spec.cut_boundaries
                if source_id in (c.left_source_id, c.right_source_id)}
        targets.update(("word", key) for key in words)
        targets.update(("cut_boundary", key) for key in cuts)
        targets.update(("cover", c.cover_id) for c in spec.covers if c.source_id == source_id
                       or c.start_word_id in words or c.cut_boundary_id in cuts)
        targets.update(("widget", w.widget_id) for w in spec.widgets
                       if w.source_id == source_id or w.start_word_id in words)
        if any((lock.target_kind, lock.target_id) in targets for lock in spec.user_locks):
            raise Conflict("原片或音轨仍有关联锁，请先单独解锁")
    ref = _probe(library, clip_id, audio_stream_index, old.single_speaker if clip_id == old.clip_id else False, source_id)
    if old.content_hash != ref.content_hash and any(s.content_hash == ref.content_hash for s in spec.sources):
        raise ValueError("替换将造成未确认的重复使用")
    changes = spec.model_dump(exclude_computed_fields=True)
    changes["aroll_sources"] = [ref if s.source_id == source_id else s for s in spec.sources]
    candidate = TimelineSpec.model_validate(changes)
    with library.db.connect() as conn:
        validate_consent(conn, candidate, full_files=True)
    words = _words(library, ref, spec.reference_script, *prepare_dialogue(library, ref))
    if restored := _inverse(library, spec, ref, words):
        return restored
    # Never retarget a user correction, number confirmation or word lock by sequence number.
    previous = {w.word_id: w for w in spec.words if w.source_id == source_id}
    for word in words:
        before = previous.get(word.word_id)
        if (before and before.asr_text == word.asr_text and round(before.src_in*48000) == round(word.src_in*48000)
                and round(before.src_out*48000) == round(word.src_out*48000)):
            word.display_text = before.display_text
    changes["emphasis_ranges"] = [e for e in spec.emphasis_ranges if e.start_word_id not in previous]
    changes["number_confirmations"] = [e for e in spec.number_confirmations
                                       if e.start_word_id not in previous and e.end_word_id not in previous]
    changes["words"] = [w for w in spec.words if w.source_id != source_id] + words
    candidate = TimelineSpec.model_validate(changes)
    final = _finalize(candidate, candidate.words)
    from .packaging import validate_manual
    validate_manual(spec, final)
    return final
