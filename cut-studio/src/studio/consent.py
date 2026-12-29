"""Resolve permissions locally. Suggestions are never part of a render manifest."""
from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .timeline import TimelineSpec


class ConsentViolation(ValueError):
    code = "CONSENT_VIOLATION"


# File-wide denials and minor flags cannot be cleared by a clip override.
PERMISSIONS = """
    SELECT c.id, c.media_role, coalesce(nullif(c.event_id,''), f.event_id) AS event_id,
        CASE WHEN 'denied' IN (c.publish_consent, f.publish_consent) THEN 'denied'
             WHEN 'approved' IN (c.publish_consent, f.publish_consent) THEN 'approved'
             ELSE 'unknown' END AS publish_consent,
        (c.contains_minor OR f.contains_minor) AS contains_minor,
        CASE WHEN c.minor_guardian_consent='na' THEN f.minor_guardian_consent
             ELSE c.minor_guardian_consent END AS minor_guardian_consent,
        coalesce(nullif(trim(c.redacted_asset_hash),''), trim(f.redacted_asset_hash)) AS redacted_asset_hash,
        (nullif(c.event_id,'') IS NOT NULL AND nullif(f.event_id,'') IS NOT NULL
         AND c.event_id <> f.event_id) AS event_conflict
    FROM clips c JOIN files f ON f.id=c.file_id
"""


def references(timeline: TimelineSpec, *, include_inactive: bool = False) -> dict[str, bool]:
    """Map actual references to whether they need image redaction."""
    refs = {}
    if timeline.is_talking_head:
        refs.update({segment.clip_id: False for segment in timeline.render_segments})
        if include_inactive:
            refs.update({s.clip_id: False for s in timeline.sources})
            refs.update({cover.clip_id: False for cover in timeline.covers})
    for beat in timeline.beats:
        for cut in [beat.aroll_clip, *beat.cuts]:
            if cut:
                refs.setdefault(cut.clip_id, False)
        for widget in beat.widgets:
            ids = [key for key in (widget.clip_id, *widget.clip_ids) if key]
            if widget.kind == "sticker_image" and not ids:
                raise ConsentViolation("贴纸缺少可核验的素材")
            for key in ids:
                refs[key] = refs.get(key, False) or widget.kind == "sticker_image"
    return refs


def permitted(row, event_id: str | None, sticker: bool = False) -> bool:
    return bool(
        event_id and event_id.strip() and row["event_id"] == event_id and not row["event_conflict"]
        and row["publish_consent"] == "approved"
        and (not sticker or (row["redacted_asset_hash"] or "").strip())
        and (not row["contains_minor"] or row["minor_guardian_consent"] == "approved")
    )


def _source_ranges(timeline: TimelineSpec):
    """Source in/out are file-relative. A clip ID can address more than one indexed window."""
    from .timeline import visual_segments

    if timeline.is_talking_head:
        clips = {s.source_id: s.clip_id for s in timeline.sources}
        for span in timeline.keep_spans:
            yield (timeline.aroll_source.clip_id if timeline.aroll_source else clips[span.source_id]), span.src_in, span.src_out
        for segment in timeline.render_segments:
            if segment.track == "broll":
                yield segment.clip_id, segment.src_in, segment.src_in + segment.duration
        return
    for piece in visual_segments(timeline):
        if cut := piece.cut:
            yield cut.clip_id, cut.source_in, cut.source_in + piece.duration + cut.transition_out.duration
    for beat in timeline.beats:
        if cut := beat.aroll_clip:
            yield cut.clip_id, cut.source_in, cut.source_in + beat.audio_duration


def _strict(conn, timeline, full_files):
    from collections import defaultdict
    from .workspaces import Mismatch

    # Keep dormant IDs local even when an edit temporarily removes their range.
    # Recheck release and content only when those IDs contribute actual media.
    registered = references(timeline, include_inactive=True)
    refs = references(timeline)
    rows = {r["id"]: r for r in conn.execute("""
        SELECT c.id,c.file_id,f.duration,f.media_type,f.content_hash,f.reusable,f.publish_consent AS file_release,
               f.approved_hash AS file_hash,f.event_id AS file_event,f.contains_minor AS file_minor,
               f.hidden,f.manual_hidden,f.online,r.enabled,r.detached,c.retired,c.usable
        FROM clips c JOIN files f ON f.id=c.file_id JOIN roots r ON r.id=f.root_id
        WHERE c.id IN (SELECT value FROM json_each(?))
    """, (json.dumps(list(registered)),))}
    if rows.keys() != registered.keys():
        raise Mismatch()
    sources = {s.clip_id: s for s in timeline.sources}
    if any(cover.clip_id in sources for cover in timeline.covers):
        raise ConsentViolation("插镜不能使用口播原片")
    for source in timeline.sources:
        row = rows[source.clip_id]
        if source.file_id and source.file_id != row["file_id"]:
            raise Mismatch()
        if source.clip_id in refs and source.content_hash and row["content_hash"] != source.content_hash:
            raise ConsentViolation("源片已替换，请重新核实")
    windows = defaultdict(list)
    for row in conn.execute(f"""
            SELECT p.*,c.file_id,c.in_sec,c.out_sec,c.approved_hash,c.usable FROM ({PERMISSIONS}) p
            JOIN clips c ON p.id=c.id WHERE NOT c.retired
            AND c.file_id IN (SELECT value FROM json_each(?)) ORDER BY c.file_id,c.in_sec""",
            (json.dumps([r["file_id"] for r in rows.values()]),)):
        windows[row["file_id"]].append(row)
    sensitive = mixed = False
    spans = [] if full_files else list(_source_ranges(timeline))
    used = {k for k,_,_ in spans}
    # Mode A stickers and photographs have no time-bearing visual cut.
    spans.extend((k,0,v["duration"]) for k,v in rows.items() if k in refs and k not in used and
                 (full_files or v["media_type"]=="image" or k not in sources))
    for clip_id, start, end in spans:
        file = rows[clip_id]
        still = file["media_type"]=="image"
        if still:
            start = end = 0
        elif start >= end or not file["duration"]:
            raise ConsentViolation("引用时间范围不可核验")
        if file["retired"] or file["file_release"] == "denied" or start < 0 or round(end*48000) > round(file["duration"]*48000):
            raise ConsentViolation("引用已拒绝、失效或超出文件范围")
        if clip_id not in sources:
            if file["manual_hidden"] or file["hidden"] or not file["usable"] or not file["enabled"] or file["detached"]:
                raise ConsentViolation("插镜已停用或隐藏")
            if any(file["file_id"] == rows[k]["file_id"] or file["content_hash"] == rows[k]["content_hash"] for k in sources):
                raise ConsentViolation("不能使用口播原片或副本作为插镜")
        cursor = start
        for window in windows[file["file_id"]]:
            if not still and (window["in_sec"] >= end-1e-9 or window["out_sec"] <= start+1e-9):
                continue
            if not window["usable"] or window["publish_consent"] != "approved" or window["event_conflict"]:
                raise ConsentViolation("实际引用区间未完整获批")
            if (not file["content_hash"] or (window["approved_hash"] != file["content_hash"] and
                    (file["file_release"] != "approved" or file["file_hash"] != file["content_hash"]))):
                raise ConsentViolation("请重新核对素材内容与批准依据")
            sticker = window["media_role"] == "overlay_sticker" or refs[clip_id]
            if sticker or window["contains_minor"]:
                sensitive = True
                if not permitted(window, timeline.event_id, sticker) or (
                        sticker and window["redacted_asset_hash"] != file["content_hash"]):
                    raise ConsentViolation("需核对同场、监护同意或实际脱敏成品")
            if not timeline.event_id or not window["event_id"] or window["event_id"] != timeline.event_id:
                if not (timeline.event_id and window["event_id"] and clip_id not in sources
                        and timeline.allow_workspace_broll and file["reusable"]):
                    raise ConsentViolation("素材与工程需绑定同一事件")
                mixed = True
            if round(window["in_sec"]*48000) > round(cursor*48000):
                raise ConsentViolation("实际引用区间存在授权空档")
            cursor = max(cursor, window["out_sec"])
        if round(cursor*48000) < round(end*48000):
            raise ConsentViolation("实际引用区间未完整获批")
    if sensitive and mixed:
        raise ConsentViolation("敏感工程禁止跨场混用")


def validate_consent(conn: sqlite3.Connection, timeline: TimelineSpec, *, full_files=False, publication=False) -> None:
    if timeline.aroll_sources or publication:
        return _strict(conn, timeline, full_files)
    refs = references(timeline)
    if not refs:
        return
    # Resolve overlapping windows before evaluating permissions, in the same SQLite snapshot.
    ranges = list(_source_ranges(timeline))
    if full_files:
        ranges = [(k, 0, 1e12) for k in refs]
    if ranges:
        siblings = conn.execute("""
            SELECT DISTINCT sibling.id FROM json_each(?) used
            JOIN clips selected ON selected.id=json_extract(used.value,'$[0]')
            JOIN files f ON f.id=selected.file_id AND f.media_type='video'
            JOIN clips sibling ON sibling.file_id=f.id AND NOT sibling.retired
            WHERE (sibling.contains_minor OR f.contains_minor OR sibling.publish_consent='denied')
              AND sibling.in_sec < json_extract(used.value,'$[2]') - 1e-9
              AND sibling.out_sec > json_extract(used.value,'$[1]') + 1e-9
        """, (json.dumps(ranges),))
        for sibling in siblings:
            refs.setdefault(sibling["id"], False)
    rows = conn.execute(PERMISSIONS + " WHERE c.id IN (SELECT value FROM json_each(?))",
                        (json.dumps(list(refs)),))
    sensitive = event_conflict = False
    for row in rows:
        if row["publish_consent"] == "denied":
            raise ConsentViolation("工程引用了已明确拒绝发布的素材")
        sticker = refs.pop(row["id"]) or row["media_role"] == "overlay_sticker"
        if row["event_conflict"] or (row["event_id"] and row["event_id"] != timeline.event_id):
            event_conflict = True
        if sticker or row["contains_minor"]:
            sensitive = True
            if not permitted(row, timeline.event_id, sticker):
                raise ConsentViolation("请核对同一事件的发布授权、贴纸脱敏记录与未成年人监护人同意")
    if sensitive and event_conflict:
        raise ConsentViolation("敏感素材与工程引用的事件不一致")
    if any(refs.values()):
        raise ConsentViolation("贴纸素材不存在，无法核验授权")


def validate_source_ids(library, inputs, event_id):
    """Reject unknown, foreign and incomplete releases before accepting an asynchronous job."""
    from .workspaces import Mismatch
    from .dialogue import online_source
    for source in inputs:
        clip = library.get_clip(source.clip_id)
        if not clip:
            raise Mismatch()
        if not event_id or not event_id.strip() or clip["event_id"] != event_id:
            raise ConsentViolation("请先为所有口播原片绑定相同的拍摄事件")
        if clip["media_type"] != "video" or not clip["usable"] or clip["detached"] or clip["manual_hidden"]:
            raise ConsentViolation("存在已停用的原片")
        with library.db.connect() as conn:
            rows = conn.execute(f"""
                SELECT p.*,c.in_sec,c.out_sec,c.approved_hash,f.approved_hash AS file_hash,f.publish_consent AS release
                FROM ({PERMISSIONS}) p JOIN clips c ON p.id=c.id JOIN files f ON f.id=c.file_id
                WHERE c.file_id=? AND NOT c.retired ORDER BY c.in_sec
            """, (clip["file_id"],)).fetchall()
        position = 0
        for row in rows:
            if (not permitted(row, event_id) or round(row["in_sec"]*48000) > round(position*48000) or not clip["content_hash"] or
                    (row["approved_hash"] != clip["content_hash"] and not (
                        row["file_hash"] == clip["content_hash"] and row["release"] == "approved"))):
                raise ConsentViolation("原片每个使用区间均须核实发布授权")
            position = max(position, row["out_sec"])
        if round(position*48000) < round(clip["duration"]*48000):
            raise ConsentViolation("口播原片存在授权空档")
        online_source(library, clip)
