"""Immutable selection snapshots, media identity and reversible release decisions."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from time import time
from uuid import uuid4

from .db import Conflict
from .indexer import content_hash, directory_clause
from .v21_schema import PreviewBatch, CommitBatch
from .workspaces import Mismatch


_FILE_FIELDS = {"manual_hidden", "reusable"}


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def remember(conn, kind, body, seconds=900):
    key = uuid4().hex
    expires = int(time()) + seconds
    conn.execute("DELETE FROM v21_snapshots WHERE expires<?", (time(),))
    conn.execute("INSERT INTO v21_snapshots VALUES (?,?,?,?)", (key, kind, json.dumps(body), expires))
    return key, expires


def recall(conn, kind, key):
    row = conn.execute("SELECT body FROM v21_snapshots WHERE id=? AND kind=? AND expires>?",
                       (key, kind, time())).fetchone()
    if not row:
        raise Conflict("计划或快照已失效，请重新预览")
    return json.loads(row[0])


def replay(conn, payload, scope=None):
    row = conn.execute("SELECT * FROM v21_receipts WHERE key=?", (payload.idempotency_key,)).fetchone()
    if row:
        if digest([scope, payload.model_dump()]) != row["payload_hash"]:
            raise Conflict("幂等键已用于其他操作")
        return json.loads(row["response"])


def receipt(conn, payload, result, scope=None):
    conn.execute("INSERT INTO v21_receipts VALUES(?,?,?)", (
        payload.idempotency_key, digest([scope, payload.model_dump()]), json.dumps(result)))
    return result


def _rows(conn, intent):
    if intent.root_id:
        if not conn.execute("SELECT 1 FROM roots WHERE id=?", (intent.root_id,)).fetchone():
            raise Mismatch()
        clause, args = directory_clause(intent.rel_dir, intent.recursive)
        clause += " AND f.root_id=?"
        args.append(intent.root_id)
    else:
        clause = ("f.id" if intent.file_ids else "c.id") + " IN (SELECT value FROM json_each(?))"
        args = (json.dumps(intent.file_ids or intent.clip_ids),)
    rows = [dict(row) for row in conn.execute(f"""
        SELECT c.id,c.file_id,c.in_sec,c.out_sec,c.usable,c.media_role,c.publish_consent,c.event_id,
               c.contains_minor,c.approved_hash,c.consent_version,c.minor_guardian_consent,c.redacted_asset_hash,
               f.path,r.path AS root,f.content_hash,f.online,f.manual_hidden,f.hidden,f.reusable,r.enabled,r.detached,
               f.publish_consent AS file_consent,f.contains_minor AS file_minor,f.event_id AS file_event,
               f.size,f.mtime_ns,f.fingerprint,f.media_type,
               EXISTS(SELECT 1 FROM clips s WHERE s.file_id=f.id AND NOT s.retired AND s.contains_minor) AS sensitive,
               (SELECT count(*) FROM clips s WHERE s.file_id=f.id AND NOT s.retired) AS window_count
        FROM files f JOIN roots r ON r.id=f.root_id JOIN clips c ON c.file_id=f.id
        WHERE NOT c.retired AND {clause} ORDER BY f.id,c.in_sec,c.id
    """, args)]
    if (intent.clip_ids and {r["id"] for r in rows} != set(intent.clip_ids)) or (
            intent.file_ids and {r["file_id"] for r in rows} != set(intent.file_ids)):
        raise Mismatch()
    return rows


def _affected_projects(conn, rows):
    """A source ID can represent a whole file, even when it points at window 1."""
    from .consent import _source_ranges, references
    from .timeline import TimelineSpec

    windows = defaultdict(list)
    for row in rows:
        windows[row["file_id"]].append((row["in_sec"], row["out_sec"]))
    projects = defaultdict(dict)
    for project_id, clip_id, file_id in conn.execute("""
        SELECT p.project_id,c.id,c.file_id FROM clips c
        JOIN project_clip_ids p ON p.clip_id=c.id
        WHERE c.file_id IN (SELECT value FROM json_each(?))
    """, (json.dumps(list(windows)),)):
        projects[project_id][clip_id] = file_id
    affected = 0
    for project_id, ids in projects.items():
        value = conn.execute("SELECT timeline_json FROM projects WHERE id=?", (project_id,)).fetchone()
        if not value:
            continue
        try:
            timeline = TimelineSpec.model_validate_json(value[0])
            ranges = list(_source_ranges(timeline))
            unbounded = references(timeline).keys() - {key for key, _, _ in ranges}
        except ValueError:
            # An old, unparseable project needs review if its index mentions this file.
            affected += 1
            continue
        if unbounded & ids.keys() or any(
            a < end and b > start or a == b == 0
            for key, start, end in ranges if key in ids for a, b in windows[ids[key]]
        ):
            affected += 1
    return affected


def checked_hash(row):
    path = Path(row["root"]) / row["path"]
    if path.is_symlink() or not path.resolve(strict=True).is_relative_to(Path(row["root"])):
        raise OSError("素材位置已变更")
    stat = path.stat()
    if stat.st_size != row["size"] or stat.st_mtime_ns != row["mtime_ns"]:
        return ""
    return content_hash(path)


def _group(db, intent):
    changes = intent.changes
    with db.connect() as conn:
        rows = _rows(conn, intent)
        gen = conn.execute("SELECT media FROM v21_state").fetchone()[0]
        affected = _affected_projects(conn, rows)
    by_file = defaultdict(list)
    for row in rows:
        by_file[row["file_id"]].append(row)
    exclusions, approved, stats, hashes = [], [], Counter(), {}
    for key, group in by_file.items():
        first = group[0]
        reasons = set()
        if _FILE_FIELDS & changes.model_fields_set and len(group) != first["window_count"]:
            reasons.add("whole_file_required")
        if first["hidden"] or not first["enabled"] or first["detached"] or first["manual_hidden"]:
            reasons.add("hidden")
        if not first["online"]:
            reasons.add("offline")
        if first["file_consent"] == "denied" or any(r["publish_consent"] == "denied" for r in group):
            reasons.add("denied")
        if first["file_minor"] or first["sensitive"]:
            reasons.add("contains_minor")
        if any(not r["usable"] or (r["media_type"] == "video" and r["in_sec"] >= r["out_sec"]) for r in group):
            reasons.add("damaged")
        if any(r["media_role"] == "overlay_sticker" for r in group):
            reasons.add("redaction_required")
        if changes.event_id and first["file_event"] and first["file_event"] != changes.event_id:
            reasons.add("event_conflict")
        if changes.event_id and changes.publish_consent != "approved" and any(
                r["event_id"] != changes.event_id and r["publish_consent"] == "approved" for r in group):
            reasons.add("evidence_missing")
        if changes.publish_consent == "approved" and not changes.event_id and any(
                not (r["event_id"] or r["file_event"]) for r in group):
            reasons.add("evidence_missing")
        try:
            h = checked_hash(first)
            if not h or first["content_hash"] and h != first["content_hash"]:
                reasons.add("changed")
            hashes[key] = h
        except OSError:
            reasons.add("offline")
        stats.update(reasons)
        restrictive = changes.model_fields_set <= {"manual_hidden","contains_minor","publish_consent","evidence"} and (
            changes.publish_consent != "approved")
        if "whole_file_required" in reasons or reasons and not restrictive:
            exclusions.append({"file_id": key, "path": first["path"], "reasons": sorted(reasons)})
        else:
            approved.extend(group)
    seconds = round(sum(max(0, r["out_sec"] - r["in_sec"]) for r in approved if r["usable"]), 6)
    report = {"files": len(by_file), "clips": len(rows), "usable_seconds": seconds, "affected_projects": affected,
              "groups": [{"id": "eligible", "files": len(by_file) - len(exclusions), "clips": len(approved),
                          "usable_seconds": seconds}] if approved else [],
              "excluded": exclusions, "reasons": dict(stats)}
    return report, approved, hashes, gen, digest([intent.model_dump(), rows, hashes, report, gen])


def batch(db, payload):
    if isinstance(payload, PreviewBatch):
        report, _, _, _, fingerprint = _group(db, payload)
        body = {"intent": payload.model_dump(exclude_unset=True), "digest": fingerprint}
        with db.connect(write=True) as conn:
            key, _ = remember(conn, "batch", body)
        return {**report, "snapshot_id": key}
    with db.connect() as conn:
        if response := replay(conn, payload):
            return response
        if isinstance(payload, CommitBatch):
            snapshot = recall(conn, "batch", payload.snapshot_id)
    if isinstance(payload, CommitBatch):
        intent = PreviewBatch.model_validate(snapshot["intent"])
        try:
            _, selected, hashes, generation, fingerprint = _group(db, intent)
        except Mismatch:
            raise Conflict("已选素材发生变化，请刷新") from None
        if not selected or fingerprint != snapshot["digest"]:
            raise Conflict("目录、素材或授权已变更，请重新预览")
        changes = intent.changes.model_dump(exclude_none=True, exclude={"evidence"})
        updates = []
        for r in selected:
            delta = dict(changes)
            if delta.get("publish_consent"):
                delta["approved_hash"] = hashes[r["file_id"]] if delta["publish_consent"] == "approved" else None
            updates.append({"id": r["id"], "file_id": r["file_id"], "hash": hashes.get(r["file_id"]),
                            "old": {k: r[k] for k in delta}, "new": delta, "version": r["consent_version"]})
    with db.connect(write=True) as conn:
        if response := replay(conn, payload):
            return response
        if not isinstance(payload, CommitBatch):
            return receipt(conn, payload, _undo(conn, payload.batch_id))
        recall(conn, "batch", payload.snapshot_id)
        if generation != conn.execute("SELECT media FROM v21_state").fetchone()[0]:
            raise Conflict("素材已变更，请刷新")
        bid = uuid4().hex
        encoded = json.dumps(updates)
        file_fields = _FILE_FIELDS & updates[0]["new"].keys()
        for table, columns, key in [
            ("clips", updates[0]["new"].keys() - file_fields, "id"),
            ("files", updates[0]["new"].keys() & file_fields, "file_id")
        ]:
            assignments = [f"{k}=json_extract(u.value,'$.new.{k}')" for k in sorted(columns)]
            # The approval_version trigger covers every clip-field change. Bump
            # the same per-window generation for file-only decisions as well.
            if table == "clips" and not assignments and file_fields:
                assignments.append("consent_version=consent_version+1")
            if table == "files":
                assignments.append("content_hash=coalesce(content_hash,json_extract(u.value,'$.hash'))")
            if assignments:
                conn.execute(f"""UPDATE {table} SET {','.join(assignments)} FROM json_each(?) AS u
                                 WHERE {table}.id=json_extract(u.value,'$.{key}')""", (encoded,))
        conn.execute("INSERT INTO admission_log(id,intent,changes) VALUES(?,?,?)",
                     (bid, intent.model_dump_json(), encoded))
        return receipt(conn, payload, {"batch_id": bid, "updated": len(updates)})


def _undo(conn, batch_id):
    record = conn.execute("SELECT changes FROM admission_log WHERE id=?", (batch_id,)).fetchone()
    if not record:
        raise KeyError(batch_id)
    skipped, restored = [], 0
    ready, blocked_files = [], set()
    file_counts = Counter()
    for change in json.loads(record[0]):
        old, new = change["old"], change["new"]
        file_fields = _FILE_FIELDS & new.keys()
        clip_fields = new.keys() - file_fields
        file_id = change["file_id"]
        if file_fields:
            file_counts[file_id] += 1
        row = conn.execute("SELECT c.*,f.manual_hidden,f.reusable,f.content_hash FROM clips c JOIN files f ON f.id=c.file_id "
                           "WHERE c.id=?", (change["id"],)).fetchone()
        if (not row or row["retired"] or row["file_id"] != file_id or
                row["content_hash"] != change["hash"] or row["consent_version"] != change["version"] + 1
                or any(row[k] != v for k, v in new.items()) or new.get("publish_consent") == "denied"
                or new.get("reusable") is False and old.get("reusable")
                or new.get("contains_minor") or old.get("publish_consent") == "approved" and new.get("publish_consent") != "approved"):
            skipped.append(change["id"])
            if file_fields:
                blocked_files.add(file_id)
            continue
        ready.append((change, file_fields, clip_fields))
    for key, count in file_counts.items():
        if conn.execute("SELECT count(*) FROM clips WHERE file_id=? AND NOT retired", (key,)).fetchone()[0] != count:
            blocked_files.add(key)
    files = {}
    for change, file_fields, clip_fields in ready:
        file_id, old = change["file_id"], change["old"]
        if file_id in blocked_files:
            skipped.append(change["id"])
            continue
        if clip_fields:
            conn.execute("UPDATE clips SET " + ",".join(f"{k}=?" for k in clip_fields) + " WHERE id=?",
                         [*(old[k] for k in clip_fields), change["id"]])
        else:
            conn.execute("UPDATE clips SET consent_version=consent_version+1 WHERE id=?", (change["id"],))
        if file_fields:
            files[file_id] = {k: old[k] for k in file_fields}
        restored += 1
    for key, fields in files.items():
        conn.execute("UPDATE files SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?", [*fields.values(), key])
    return {"restored": restored, "skipped": skipped}
