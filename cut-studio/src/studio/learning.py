"""Persist clip feedback and rank new candidates against labeled exemplars."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .db import Database


REVIEW_STATES = {"confirmed", "rejected"}
MEDIA_ROLES = {"aroll_video", "broll_video", "kenburns_photo", "overlay_sticker"}


def prototype_scores(
    candidates: np.ndarray, positives: np.ndarray, negatives: np.ndarray,
) -> np.ndarray:
    """Score L2-normalized vectors in the same embedding space."""
    scores = np.max(candidates @ positives.T, axis=1)
    if len(negatives):
        penalties = np.maximum(0, np.max(candidates @ negatives.T, axis=1))
        scores -= 0.35 * penalties
    return scores


def review_candidates(
    db: Database, tag: str, *, space: str, limit: int = 60,
) -> list[dict]:
    with db.connect() as conn:
        labels = dict(conn.execute(
            "SELECT clip_id, state FROM effective_tags WHERE tag = ?",
            (tag,),
        ).fetchall())
        rows = conn.execute(
            """
            SELECT c.id AS clip_id, c.caption, c.ocr_text, c.media_role, coalesce(c.rule_domain,c.domain_group) AS domain_group
            FROM clips c JOIN files f ON f.id = c.file_id JOIN roots r ON r.id = f.root_id
            WHERE r.enabled AND NOT r.detached AND f.online AND NOT f.hidden AND NOT f.manual_hidden AND c.usable AND NOT c.retired
            ORDER BY c.id
            """,
        ).fetchall()
        samples = {clip_id for clip_id, state in labels.items() if state in REVIEW_STATES}
        ids, matrix = db.vectors(
            conn, space=space, clip_ids=samples | {row["clip_id"] for row in rows},
        )
    positions = {clip_id: index for index, clip_id in enumerate(ids)}
    positives = matrix[
        [positions[clip_id] for clip_id, state in labels.items()
         if state == "confirmed" and clip_id in positions]
    ]
    negatives = matrix[
        [positions[clip_id] for clip_id, state in labels.items()
         if state == "rejected" and clip_id in positions]
    ]
    eligible = [row for row in rows if labels.get(row["clip_id"]) not in REVIEW_STATES]
    vector_rows = [row for row in eligible if row["clip_id"] in positions]
    scores: dict[str, float] = {}
    if len(positives) and vector_rows:
        ranked_ids = [row["clip_id"] for row in vector_rows]
        vectors = matrix[[positions[clip_id] for clip_id in ranked_ids]]
        scores = dict(zip(ranked_ids, prototype_scores(vectors, positives, negatives), strict=True))
    matches = [
        {**dict(row), "tag": tag, "score": float(scores.get(row["clip_id"], 0.0))}
        for row in eligible
        if labels.get(row["clip_id"]) == "auto" or scores.get(row["clip_id"], 0.0) > 0
    ]
    matches.sort(key=lambda row: (-row["score"], row["clip_id"]))
    return matches[:limit]


def review_counts(db: Database) -> dict[str, int]:
    with db.connect() as conn:
        return dict(conn.execute(
            """
            SELECT t.tag, COUNT(*) FROM effective_tags t
            JOIN clips c ON c.id = t.clip_id JOIN files f ON f.id = c.file_id
            JOIN roots r ON r.id = f.root_id
            WHERE t.state = 'auto' AND r.enabled AND NOT r.detached AND f.online AND NOT f.hidden AND NOT f.manual_hidden AND c.usable AND NOT c.retired
            GROUP BY t.tag
            """,
        ).fetchall())


def _write_feedback(conn, decisions: Iterable[tuple[str, str, str]]) -> int:
    count = 0
    for clip_id, tag, state in decisions:
        tag = tag.strip()
        if not tag or len(tag) > 128 or state not in REVIEW_STATES:
            raise ValueError("标签须为 1 至 128 个字符，状态须为 confirmed 或 rejected")
        if not conn.execute("SELECT 1 FROM clips WHERE id = ?", (clip_id,)).fetchone():
            raise KeyError(clip_id)
        conn.execute(
            """
            INSERT INTO clip_tags(clip_id, tag, source, state) VALUES (?, ?, 'user', ?)
            ON CONFLICT(clip_id, tag) DO UPDATE SET source = 'user', state = excluded.state
            """,
            (clip_id, tag, state),
        )
        count += 1
    return count


def save_feedback(db: Database, decisions: Iterable[tuple[str, str, str]]) -> int:
    with db.connect(write=True) as conn:
        return _write_feedback(conn, decisions)


def edit_clip(
    db: Database, clip_id: str, tags: dict[str, str], *, media_role: str | None = None, consent: dict | None = None,
    strict: bool = False,
) -> None:
    identity = None
    needs_identity = consent and (consent.get("publish_consent") == "approved" or consent.get("redacted_asset_hash")
                                  or consent.get("minor_guardian_consent") == "approved")
    if needs_identity:
        from .admission import checked_hash
        from .consent import ConsentViolation
        with db.connect() as conn:
            item = conn.execute("""SELECT f.*, r.path AS root FROM clips c JOIN files f ON f.id=c.file_id
                                   JOIN roots r ON r.id=f.root_id WHERE c.id=?""", (clip_id,)).fetchone()
            if not item:
                raise KeyError(clip_id)
        identity = checked_hash(item)
        if not identity or item["content_hash"] and item["content_hash"] != identity:
            raise ConsentViolation("素材内容已变，请重扫后重新核验")
    with db.connect(write=True) as conn:
        row = conn.execute(
            """SELECT f.media_type,c.event_id,c.publish_consent,f.event_id AS file_event,f.publish_consent AS file_consent
            FROM clips c JOIN files f ON f.id = c.file_id WHERE c.id = ?""",
            (clip_id,),
        ).fetchone()
        if row is None:
            raise KeyError(clip_id)
        if strict and consent and "event_id" in consent and consent["event_id"] != row["event_id"]:
            if ("approved" in {row["publish_consent"],row["file_consent"]}
                    and "publish_consent" not in consent):
                from .consent import ConsentViolation
                raise ConsentViolation("变更场次需同步撤销原许可或重新核验")
        if media_role is not None:
            if media_role not in MEDIA_ROLES or (media_role in {"aroll_video", "broll_video"}) != (row[0] == "video"):
                raise ValueError("镜头用途与原始素材类型不匹配")
            conn.execute(
                "UPDATE clips SET media_role = ?, media_role_source = 'user' WHERE id = ?",
                (media_role, clip_id),
            )
        if identity:
            if not conn.execute("""UPDATE files SET content_hash=? WHERE id=? AND size=? AND mtime_ns=?
                                  AND (content_hash IS NULL OR content_hash=?)""",
                                (identity, item["id"], item["size"], item["mtime_ns"], identity)).rowcount:
                from .db import Conflict
                raise Conflict("素材已变更")
            if consent.get("publish_consent") == "approved":
                conn.execute("UPDATE clips SET approved_hash=? WHERE id=?", (identity, clip_id))
        if consent:
            from .db import _CONSENT_COLUMNS
            for key, value in consent.items():
                if key not in _CONSENT_COLUMNS or (value is None and key not in {"event_id", "redacted_asset_hash"}):
                    raise ValueError("素材授权字段无效")
                conn.execute(f"UPDATE clips SET {key}=? WHERE id=?", (value, clip_id))
        _write_feedback(conn, ((clip_id, tag, state) for tag, state in tags.items()))
