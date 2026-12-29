"""Workspace-local exact cosine search and consent-first candidate retrieval."""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from itertools import batched
import json
from threading import RLock

import numpy as np

from .admission import digest
from .consent import validate_consent, ConsentViolation
from .db import Conflict
from .dialogue import OfflineMedia, online_source
from .taxonomy import match_tags, read_custom_domains


class MatrixPool:
    """Keep only immutable arrays. Eligibility is recomputed on every search."""
    def __init__(self, budget=256 * 1024 ** 2):
        self.budget = budget
        self.lock = RLock()
        self.entries = OrderedDict()

    def score(self, db, conn, space, query, eligible):
        if not eligible:
            return {}
        generation = conn.execute("SELECT vectors FROM v21_state").fetchone()[0]
        key = db, db.workspace_id, space, len(query), "float16-l2-v1", generation
        with self.lock:
            hit = self.entries.get(key)
            if hit:
                self.entries.move_to_end(key)
        if not hit:
            count = conn.execute("SELECT count(*) FROM vectors WHERE space=?", (space,)).fetchone()[0]
            if count * len(query) * 4 > self.budget:
                scores = {}
                for selected in batched(sorted(eligible), max(1, self.budget // max(1, len(query)*4))):
                    names, matrix = db.vectors(conn, space=space, clip_ids=selected)
                    if len(names) and matrix.shape[1] == len(query):
                        scores.update(zip(names, (matrix @ query).tolist(), strict=True))
                return scores
            names, matrix = db.vectors(conn, space=space)
            if not names or matrix.shape[1] != len(query):
                return {}
            matrix.setflags(write=False)
            hit = names, matrix
            with self.lock:
                for old in tuple(self.entries):
                    if old[:-1] == key[:-1]:
                        del self.entries[old]
                self.entries[key] = hit
                while sum(entry[1].nbytes for entry in self.entries.values()) > self.budget:
                    self.entries.popitem(last=False)
        names, matrix = hit
        if len(names) == len(eligible) and all(k in eligible for k in names):
            return dict(zip(names, (matrix @ query).tolist(), strict=True))
        selected = [i for i, name in enumerate(names) if name in eligible]
        return dict(zip((names[i] for i in selected), (matrix[selected] @ query).tolist(), strict=True))


MATRICES = MatrixPool()


def generation(conn):
    return conn.execute("SELECT media FROM v21_state").fetchone()[0]


def eligible_rows(library, spec, duration):
    with library.db.connect() as conn:
        validate_consent(conn, spec)
        gen = generation(conn)
        if not spec.event_id:
            return gen, []
        excluded = json.dumps([s.clip_id for s in spec.sources])
        sensitive = conn.execute("""SELECT 1 FROM clips c JOIN files f ON f.id=c.file_id
            WHERE c.file_id IN (SELECT file_id FROM clips WHERE id IN (SELECT value FROM json_each(?)))
            AND (f.contains_minor OR c.contains_minor) LIMIT 1""",
            (json.dumps([s.clip_id for s in spec.sources]+[c.clip_id for c in spec.covers]),)).fetchone()
        cross = bool(spec.allow_workspace_broll and not sensitive)
        rows = conn.execute("""
            WITH originals AS (SELECT DISTINCT f.id,f.content_hash FROM clips c JOIN files f ON f.id=c.file_id
                               WHERE c.id IN (SELECT value FROM json_each(?)))
            SELECT c.id,c.in_sec,c.out_sec,c.caption,c.open_tags_json,c.vec_row,f.id AS file_id,f.content_hash,
                coalesce(nullif(c.event_id,''),f.event_id)=? AS same_event,
                (SELECT json_group_array(tag) FROM effective_tags t WHERE t.clip_id=c.id AND t.state!='rejected') AS tags
            FROM clips c JOIN files f ON f.id=c.file_id JOIN roots r ON r.id=f.root_id
            WHERE NOT c.retired AND NOT f.hidden AND NOT f.manual_hidden AND c.usable AND f.online
            AND r.enabled AND NOT r.detached AND c.media_role='broll_video' AND c.out_sec-c.in_sec>=?
            AND f.content_hash IS NOT NULL AND f.id NOT IN (SELECT id FROM originals)
            AND f.content_hash NOT IN (SELECT content_hash FROM originals WHERE content_hash IS NOT NULL)
            AND (coalesce(nullif(c.event_id,''),f.event_id)=? OR
                 (? AND f.reusable AND coalesce(nullif(c.event_id,''),f.event_id)!=''))
            AND (c.event_id IS NULL OR f.event_id IS NULL OR c.event_id=f.event_id)
            AND c.publish_consent!='denied' AND f.publish_consent!='denied'
            AND ((c.publish_consent='approved' AND c.approved_hash=f.content_hash)
              OR (f.publish_consent='approved' AND f.approved_hash=f.content_hash))
            AND NOT f.contains_minor AND NOT EXISTS (
                SELECT 1 FROM clips s WHERE s.file_id=c.file_id AND NOT s.retired
                AND s.in_sec<c.in_sec+? AND s.out_sec>c.in_sec AND
                  (s.contains_minor OR s.publish_consent='denied' OR NOT s.usable OR
                   (s.event_id IS NOT NULL AND s.event_id<>coalesce(c.event_id,f.event_id)) OR
                   NOT (coalesce(s.publish_consent='approved' AND s.approved_hash=f.content_hash,0)
                     OR coalesce(f.publish_consent='approved' AND f.approved_hash=f.content_hash,0))))
            ORDER BY same_event DESC,c.id
        """, (excluded,spec.event_id,duration,spec.event_id,cross,duration)).fetchall()
    return gen, rows


def query_vectors(library, rows, texts):
    """Encode distinct caption windows in one call, with overlap for long names."""
    if not any(row["vec_row"] for row in rows):
        return {}
    parts = {}
    for text in dict.fromkeys(t.casefold() for t in texts if t):
        parts[text] = [text[i:i+48] for i in range(0,min(240,len(text)),42)]
    if not parts:
        return {}
    try:
        vectors = iter(library.models.embed_texts([p for chunks in parts.values() for p in chunks]))
        return {text:[next(vectors) for _ in chunks] for text,chunks in parts.items()}
    except (ImportError, RuntimeError, ValueError, OSError, StopIteration):
        return {}


_INDUSTRY_ALIASES = {
    "retail": {"拼布": ("布艺拼接", "拼接布料"), "手账": ("手帐", "手作笔记"),
               "烘焙": ("烘培",), "甜品": ("甜点", "甜食")},
    "food": {"门店环境": ("店内环境", "用餐环境"), "摆盘": ("装盘",), "后厨": ("厨房",)},
    "wedding": {"迎亲": ("接亲", "接新娘"), "交换戒指": ("互戴戒指", "交换婚戒")},
}


class RankingContext:
    """Prepare feedback and vocabulary once for all caption groups in a plan."""
    def __init__(self, library, rows):
        db = library.db
        with db.catalog.connect() as conn:
            industry = conn.execute("SELECT industry FROM workspaces WHERE id=?", (db.workspace_id,)).fetchone()[0]
        self.aliases = dict(_INDUSTRY_ALIASES.get(industry, {}))
        self.rejected = defaultdict(set)
        with db.connect() as conn:
            for domain in read_custom_domains(conn):
                self.aliases[domain["label"]] = domain["keywords"]
                for tag in domain["tags"]:
                    if tag["aliases"]:
                        self.aliases[tag["name"]] = tag["aliases"]
            for key, tag in conn.execute("SELECT clip_id,tag FROM clip_tags WHERE state='rejected'"):
                self.rejected[key].add(tag)
        self.tags = {row["id"]: set(json.loads(row["tags"]) + json.loads(row["open_tags_json"]))
                     - self.rejected.get(row["id"], set()) for row in rows}

    def matches(self, text):
        found = set(match_tags(text))
        for label, terms in self.aliases.items():
            if any(term and term.casefold() in text for term in terms):
                found.add(label)
        return found


def visual_vectors(library, rows):
    ids = [row["id"] for row in rows if row["vec_row"]]
    if not ids:
        return {}
    with library.db.connect() as conn:
        try:
            keys, data = library.db.vectors(conn, space=library.models.embedding_space, clip_ids=ids)
        except ValueError:  # Mixed legacy dimensions cannot be compared.
            return {}
    return dict(zip(keys, data, strict=True))


def visually_repeated(vector, previous):
    # A high image-to-image cosine is only used to *exclude* near-duplicates.
    # It can never grant eligibility or decide whether a query is a match.
    return vector is not None and any(
        vector.shape == seen.shape and vector @ seen >= .995 for seen in previous)


def rank(library, rows, text, *, vectors=None, context=None):
    if not rows or not text:
        return [(row, [], 0) for row in rows]
    text = text.casefold()
    if vectors is None:
        vectors = query_vectors(library,rows,[text])
    scores = {}
    if text in vectors:
        vector_ids = {r["id"] for r in rows if r["vec_row"]}
        try:
            with library.db.connect() as conn:
                for vector in vectors[text]:
                    result = MATRICES.score(library.db,conn,library.models.embedding_space,vector,vector_ids)
                    for key,value in result.items():
                        scores[key] = max(scores.get(key,-1),value)
        except (ImportError, RuntimeError, ValueError, OSError):
            pass
    context = context or RankingContext(library, rows)
    aliases = context.matches(text)
    terms = {text[i:i+2] for i in range(len(text)-1) if text[i:i+2].isalnum()}
    result = []
    for row in rows:
        key = row["id"]
        if any(tag in aliases or tag.casefold() in text for tag in context.rejected.get(key, ())):
            # An operator's explicit negative must override OCR/caption remnants.
            result.append((row, [], -1))
            continue
        tags = context.tags[key]
        caption = row["caption"].casefold()
        matches = {tag for tag in tags if tag and (tag.casefold() in text or tag in aliases)}
        matches.update(term for term in terms if term in caption)
        similarity = scores.get(row["id"],0)
        reason = sorted(matches, key=lambda item:(-len(item),item))[:3]
        score = min(len(matches),4) + similarity + row["same_event"]*.25
        if similarity:
            reason.append(f"向量相似度 {similarity:.2f}")
        result.append((row, reason, score))
    result.sort(key=lambda item: (-item[2],item[0]["id"]))
    return result


def candidates(library, spec, duration, limit, cursor, context):
    gen, rows = eligible_rows(library, spec, duration)
    scope = digest([str(library.db.path),spec.project_id,spec.revision,gen,duration,context])[:24]
    index = 0
    if cursor:
        key, _, pos = cursor.partition("_")
        if key != scope or not pos.isdecimal() or len(pos)>9:
            raise Conflict("候选已变化，请刷新")
        index = int(pos)
    text = context.get("q","")
    word_id = context.get("start_word_id")
    if not text and word_id:
        text = next((page.text for page in spec.caption_pages if word_id in page.word_ids), "")
    ranked = rank(library, rows, text)
    unique = {}
    for item in ranked:
        unique.setdefault(item[0]["content_hash"], item)
    ordered = list(unique.values())
    current = context.get("current_clip_id")
    current_reason = None
    if current:
        selected = next((item for item in ranked if item[0]["id"] == current), None)
        if selected:
            ordered = [selected] + [item for item in ordered if item[0]["content_hash"] != selected[0]["content_hash"]]
        else:
            current_reason = "当前镜头已失效、授权变化或可用时长不足"
    items = []
    # Suppress near-identical frames in the short list without running another
    # model or loading the entire vector table. A selected item is already first.
    seen_vectors, vectors, stop = [], {}, index
    while index < len(ordered) and len(items) < limit:
        if index >= stop:
            stop = min(len(ordered), index + max(15, limit))
            vectors = visual_vectors(library, (item[0] for item in ordered[index:stop]))
        row, reasons, _ = ordered[index]
        index += 1
        vector = vectors.get(row["id"])
        if visually_repeated(vector, seen_vectors):
            continue
        clip = library.get_clip(row["id"])
        try:
            if not clip:
                continue
            online_source(library, clip)
        except (OfflineMedia, ConsentViolation, OSError):
            if row["id"] == current:
                current_reason = "当前镜头离线或内容已变化"
            continue
        reasons.insert(0, "同场" if row["same_event"] else "获准复用空镜")
        items.append({"clip":clip,"reasons":reasons})
        if vector is not None:
            seen_vectors.append(vector)
    with library.db.connect() as conn:
        if gen != generation(conn):
            raise Conflict("候选已变化，请刷新")
    return {"items": items, "current_reason": current_reason, "next_cursor": f"{scope}_{index}" if index < len(ordered) else None}
