"""Evidence-bound local edits. Only server-stored suggestions can be simulated or applied."""
from __future__ import annotations

from contextlib import contextmanager
import json
import re
from uuid import uuid4

import numpy as np
import soundfile as sf

from . import copy_endpoints
from .admission import digest, recall, receipt, remember, replay
from .consent import ConsentViolation, validate_consent
from .db import Conflict
from .dialogue import OfflineMedia, online_source, prepare_dialogue, require_online
from .matcher import InvalidEdit, check_locks
from .retrieval import RankingContext, eligible_rows, generation, query_vectors, rank, visual_vectors, visually_repeated
from .talking_head import detect_silences, number_matches, protect_words, token_text
from .timeline import TimelineSpec, project_guard
from .workspaces import Mismatch, remote_allowed, resolve, _workspace


def evidence(words):
    original = protect_words(words)
    display = protect_words([w.model_copy(update={"asr_text":w.display_text}) for w in original])
    for token, corrected in zip(original, display, strict=True):
        token.protected_flags = corrected.protected_flags
    return original


def number_warnings(spec):
    # Source ASR tokens retain their original protection flags after trimming.
    # Rebuild conflicts from the surviving context without weakening those flags
    # on the source, which may still be restored by the editor.
    words = spec.mapped_words
    pairs = {}
    for field in ("asr_text", "display_text"):
        text, owners = token_text(words, field)
        for current, unit, original in number_matches(text):
            if original:
                key = (owners[original.start()], owners[current.end()-1], unit)
                pairs.setdefault(key, []).extend([original.group(), current.group()])
    result = []
    for (i, j, unit), options in pairs.items():
        options = list(dict.fromkeys(options))
        identity = [(w.source_id,w.word_id,w.asr_text,w.display_text,w.src_in,w.src_out)
                    for w in words[max(0,i-3):j+4]]
        result.append({"kind": "number_conflict", "start_word_id": words[i].word_id,
                       "end_word_id": words[j].word_id, "options": options,
                       "evidence_hash": digest([identity, unit, options, [s.content_hash for s in spec.sources]])})
    return result


def _prior_confirmation(db, spec):
    if db is None:
        return False
    expected = json.loads(spec.persisted_json())
    expected.pop("revision")
    with db.connect() as conn:
        for record in conn.execute("SELECT old,new FROM edit_history WHERE project_id=? AND id LIKE 'manual_%'",
                                   (spec.project_id,)):
            for value in record:
                state = json.loads(value)
                state.pop("revision",None)
                if state == expected:
                    return True
    return False


def validate_manual(before, spec, submitting=False, *, db=None):
    check_locks(before,spec)
    warnings = number_warnings(spec) if spec.number_confirmations else []
    allowed = {(w["start_word_id"],w["end_word_id"],w["evidence_hash"]):w["options"] for w in warnings}
    kept, used = [], set()
    for item in spec.number_confirmations:
        key = item.start_word_id,item.end_word_id,item.evidence_hash
        if item.value not in allowed.get(key,[]) or key in used:
            if submitting:
                raise Conflict("确认值缺少有效原话依据，请重新核对")
            continue
        kept.append(item)
        used.add(key)
    spec.number_confirmations = kept
    if submitting and spec.number_confirmations != before.number_confirmations:
        changes = {"number_confirmations"}
        if before.model_dump(exclude=changes,exclude_computed_fields=True) != spec.model_dump(
                exclude=changes,exclude_computed_fields=True):
            if not _prior_confirmation(db,spec):
                raise Conflict("数字确认需单独提交")
    if any(w.kind == "key_stat_callout" and not any(
            w.primary_text == r.value and w.start_word_id in {r.start_word_id,r.end_word_id} for r in kept)
            for w in spec.widgets):
        raise InvalidEdit("请先单独确认数值与原话依据")
    if not spec.covers:
        return
    original = {w.word_id:w for w in evidence(spec.mapped_words)}
    for segment in spec.render_segments:
        if segment.track == "broll" and any(w.protected_flags and w.out_start_f < segment.out_end_f
                                           and w.out_end_f > segment.out_start_f for w in original.values()):
            raise InvalidEdit("插镜不得遮挡受保护词")

def _proposal(kind, reason, *, safe=True, **fields):
    sid = digest([kind,fields])[:24]
    return {"kind":kind,"reason":reason,"safe":safe,"suggestion_id":sid,**fields}


def _quiet(library, spec, ref, words):
    # ASR agreement, silence detector and peak envelope must all agree.
    if ref.transcription_status != "ready" or not ref.single_speaker or len(words)<2:
        return
    _, wav = prepare_dialogue(library, ref)
    with sf.SoundFile(wav) as stream:
        for left,right in detect_silences(wav):
            if left <= .15 or right >= ref.duration-.15 or right-left < .65:
                continue
            if any(w.src_in < right and w.src_out > left for w in words):
                continue
            previous = next((w for w in reversed(words) if w.src_out <= left), None)
            following = next((w for w in words if w.src_in >= right), None)
            if not previous or not following or min(previous.confidence,following.confidence)<.8 or (
                    previous.protected_flags or following.protected_flags or
                    re.search(r"[。！？…!?]",previous.display_text)):
                continue
            span = next((s for s in spec.keep_spans if s.source_id==ref.source_id
                         and s.src_in < left and s.src_out > right), None)
            if not span or any(lock.target_id in {span.span_id,previous.word_id,following.word_id}
                               for lock in spec.user_locks):
                continue
            a,b = round((left+.15)*48000), round((right-.15)*48000)
            stream.seek(a//3)
            pcm = stream.read((b-a)//3,dtype="float32")
            if pcm.size == 0 or np.abs(pcm).max() > .0056 or np.sqrt(np.mean(pcm**2))>.0018:
                continue
            yield _proposal("silence","单人低噪，双侧保留 150 ms",source_id=ref.source_id,src_in=a/48000,
                            src_out=b/48000,preselected=spec.auto_trim_silences,
                            start_word_id=previous.word_id,end_word_id=following.word_id)


def _local(library, spec):
    suggestions = []
    words = evidence(spec.mapped_words)
    by_id = {word.word_id:word for word in words}
    locked = {lock.target_id for lock in spec.user_locks}
    for ref in spec.sources:
        group = [w for w in words if w.source_id==ref.source_id]
        suggestions.extend(_quiet(library,spec,ref,group))
    _, rows = eligible_rows(library,spec,1.5)
    vectors = query_vectors(library,rows,(page.text.strip() for page in spec.caption_pages[:200]))
    ranking = RankingContext(library, rows) if rows else None
    existing = {c.clip_id for c in spec.covers if not c.orphaned}
    used = {library.get_clip(key)["content_hash"] for key in existing}
    seen_vectors = list(visual_vectors(library, (r for r in rows if r["id"] in existing)).values())
    previous_text, previous_id = "", None
    seen = set()
    for page in spec.caption_pages:
        group = [by_id[key] for key in page.word_ids]
        first,last = group[0], group[-1]
        text = page.text.strip()
        anchor = {"source_id":first.source_id,"start_word_id":first.word_id,"end_word_id":last.word_id}
        if text and (previous_text==text or re.fullmatch(r"[呃啊额嗯唔，。 ]+",text)):
            suggestions.append(_proposal("retake","疑似重录或口癖，仅供对听",safe=False,
                                         previous_word_id=previous_id,**anchor))
            previous_text,previous_id = text,first.word_id
            continue
        previous_text,previous_id = text,first.word_id
        if not text or any(w.protected_flags or w.word_id in locked or w.confidence < .65 for w in group):
            continue
        if any(s.span_id in locked and s.out_start_f<page.out_end_f and s.out_end_f>page.out_start_f
               for s in spec.render_segments):
            continue
        if not any(w.emphasis for w in group):
            candidates = [w for w in group if len(w.display_text.strip("，。？！、 "))>=2]
            target = max(candidates,key=lambda w:len(w.display_text)) if candidates else first
            final = target if candidates or len(group)==1 else group[1]
            suggestions.append(_proposal("emphasis_words","突出原话中的连续词组",source_id=target.source_id,
                                         start_word_id=target.word_id,end_word_id=final.word_id))
        if (not spec.widgets and not seen and 2<=len(text)<=12 and first.out_start_f+45<=spec.total_frames
                and all(w.display_text==w.asr_text for w in group)):
            suggestions.append(_proposal("widget","开场字卡摘自原话，请核对人脸与动作",safe=False,primary_text=text,**anchor))
        seen.add(first.source_id)
        if rows and first.out_start_f+45<=spec.total_frames and len(used)<12:
            shortlist = rank(library,rows,text,vectors=vectors,context=ranking)[:15]
            images = visual_vectors(library, (row for row,_,_ in shortlist))
            for row, reasons, score in shortlist:
                image = images.get(row["id"])
                if row["content_hash"] in used or not reasons or score<1 or not any(
                        not reason.startswith("向量") and len(reason)>1 for reason in reasons):
                    continue
                if visually_repeated(image, seen_vectors):
                    continue
                try:
                    online_source(library, library.get_clip(row["id"]))
                except (OfflineMedia, ConsentViolation, OSError):
                    continue
                used.add(row["content_hash"])
                if image is not None:
                    seen_vectors.append(image)
                # Only use the exact 45-frame interval authorized by eligible_rows.
                duration = 1.5
                suggestions.append(_proposal("broll","、".join(reasons),**anchor,clip_id=row["id"],
                                             duration=duration,broll_src_in=row["in_sec"]))
                break
        if len(suggestions)>=200:
            break
    return suggestions[:200]


def _enhance(db, settings, request, suggestions):
    # A remote reviewer can only remove local ideas. No transcript, title, raw ID or path leaves this module.
    if not request.allow_remote:
        return suggestions,"local",None
    if not remote_allowed(db, explicit=True):
        return suggestions,"local","workspace_permission_required"
    try:
        endpoint = copy_endpoints.resolve_endpoint(db,settings,request.endpoint_id)
        aliases = {str(i):p["kind"] for i,p in enumerate(suggestions)}
        prompt = '仅从这些匿名建议中返回保留项编号，例如 {"keep":["0"]}。' + json.dumps(aliases)
        response = copy_endpoints.complete(endpoint,prompt,structured=True,timeout=8)
        body = json.loads(response)
        if (not isinstance(body,dict) or set(body)!={"keep"} or not isinstance(body["keep"],list)
                or not all(isinstance(k,str) and k in aliases for k in body["keep"])):
            raise ValueError
        return [p for i,p in enumerate(suggestions) if str(i) in body["keep"]],"llm",None
    except (OSError, RuntimeError, ValueError, KeyError, TimeoutError, TypeError):
        return suggestions,"local","remote_unavailable"


def _identity(spec, gen, workspace):
    return digest(["v21-safe-1",workspace["id"],workspace["version"],spec.persisted_json(),gen])


@contextmanager
def _publication_transaction(db, expected):
    # Do not let a concurrent privacy change race the final revision check.
    # Like workspace updates, always take the catalog before the child.
    with db.catalog.connect(write=True) as catalog:
        current = _workspace(catalog,db.workspace_id)
        if current["version"] != expected["version"] or current["archived"] or current["pending"]:
            raise Conflict("客户策略已变化，请重新规划")
        if db is db.catalog:
            yield catalog
        else:
            with db.connect(write=True) as conn:
                yield conn


def plan(director, settings, spec, request):
    db,library = director.db,director.library
    workspace = resolve(db.catalog,db.workspace_id)
    if request.base_revision is None:
        raise InvalidEdit("缺少 base_revision")
    with db.connect() as conn:
        validate_consent(conn,spec)
        gen = generation(conn)
    require_online(library,spec)
    suggestions, mode, fallback = _enhance(db,settings,request,_local(library,spec))
    result = {"project_id":spec.project_id,"base_revision":spec.revision,"mode":mode,
              "suggestions":suggestions, "warnings":number_warnings(spec),
              "fallback_reason":fallback if spec.mapped_words else "no_transcript"}
    _, rejected = _compose(spec,[p for p in suggestions if p["safe"]])
    for proposal in suggestions:
        if proposal["suggestion_id"] in rejected:
            proposal.update(safe=False,reason="与已有编辑、保护区或预算冲突")
    director.get(spec.project_id,spec.revision)
    with _publication_transaction(db,workspace) as conn:
        if generation(conn)!=gen:
            raise Conflict("规划期间素材或许可已变化")
        key,expiry = remember(conn,"plan",{"identity":_identity(spec,gen,workspace),"result":result})
    return {**result,"plan_id":key,"expires_at":expiry}


def _change(value, proposal):
    sid = proposal["suggestion_id"]
    kind = proposal["kind"]
    if kind=="silence":
        a,b = proposal["src_in"],proposal["src_out"]
        spans = value["keep_spans"]
        for index,span in enumerate(spans):
            if span["source_id"]==proposal["source_id"] and span["src_in"]<a<b<span["src_out"]:
                spans[index:index+1] = [{**span,"src_out":a},{**span,"span_id":"s_"+sid,"src_in":b}]
                break
        else:
            raise InvalidEdit("静音区间已失效")
    elif kind=="emphasis_words":
        value["emphasis_ranges"].append({k:proposal[k] for k in ("start_word_id","end_word_id")})
    elif kind=="broll":
        cover = {k:proposal[k] for k in ("clip_id","start_word_id","end_word_id","duration","broll_src_in","source_id")}
        value["covers"].append({**cover,"cover_id":"c_"+sid})
    elif kind=="widget":
        value["widgets"].append({"widget_id":"w_"+sid,"kind":"chapter_headline","primary_text":proposal["primary_text"],
                                 "start_word_id":proposal["start_word_id"],"duration":1.5,"sfx":"none","y_percent":15})
    else:
        raise InvalidEdit("此建议不能自动应用")


def _compile(spec, proposals):
    value = spec.model_dump(exclude_computed_fields=True)
    for proposal in proposals:
        _change(value,proposal)
    result = TimelineSpec.model_validate(value)
    validate_manual(spec,result)
    if any(c.orphaned and c.cover_id not in {o.cover_id for o in spec.covers if o.orphaned} for c in result.covers):
        raise Conflict("编辑导致已有插镜失效")
    return result


def _compose(spec, proposals):
    """Recompile once per stage, splitting only conflicting groups in stable order."""
    rejected = []

    def accept(current, group):
        if not group:
            return current
        try:
            return _compile(current,group)
        except (ValueError,Conflict):
            if len(group)==1:
                rejected.append(group[0]["suggestion_id"])
                return current
        mid = len(group)//2
        return accept(accept(current,group[:mid]),group[mid:])

    for kind in ("silence","emphasis_words","broll","widget"):
        spec = accept(spec,[p for p in proposals if p["kind"]==kind])
    return spec,rejected


def simulate(director, project_id, selection, committing=False):
    db = director.db
    with db.connect() as conn:
        if committing and (old := replay(conn,selection,project_id)):
            return old
        saved = recall(conn,"plan",selection.plan_id)
        gen = generation(conn)
    try:
        spec = director.get(project_id,selection.base_revision)
    except Conflict:
        if committing:
            with db.connect() as conn:
                if old := replay(conn,selection,project_id):
                    return old
        raise
    workspace = resolve(db.catalog,db.workspace_id)
    if saved["identity"]!=_identity(spec,gen,workspace):
        raise Conflict("计划已过期，工程或许可发生变化")
    selected = set(selection.selected_ids)
    proposals = saved["result"]["suggestions"]
    if len(selected)!=len(selection.selected_ids) or not selected <= {p["suggestion_id"] for p in proposals if p["safe"]}:
        raise InvalidEdit("仅能应用本次计划已核准的安全建议")
    result,rejected = _compose(spec,[p for p in proposals if p["suggestion_id"] in selected])
    skipped = [sid+" 与当前编辑冲突" for sid in rejected]
    if result is spec:
        raise Conflict("选中项目全部失效")
    with db.connect() as conn:
        validate_consent(conn,result)
    require_online(director.library,result)
    diff = {"removed_seconds": round(spec.duration-result.duration,6),
            "covers":len(result.covers)-len(spec.covers),
            "widgets":len(result.widgets)-len(spec.widgets),
            "emphasis":len(result.emphasis_ranges)-len(spec.emphasis_ranges),
            "coverage":sum(s.out_end_f-s.out_start_f for s in result.render_segments if s.track=="broll")/result.total_frames}
    checksum = digest([selection.plan_id,saved["identity"],sorted(selected),result.persisted_json(),diff,skipped])
    if not committing:
        return {"preview_digest":checksum,"diff":diff,"skipped":skipped,"timeline":result.model_dump(mode="json")}
    if checksum!=selection.preview_digest:
        raise Conflict("预览与当前结果不一致")
    with project_guard(db.data_dir,project_id), _publication_transaction(db,workspace) as conn:
        if old := replay(conn,selection,project_id):
            return old
        recall(conn,"plan",selection.plan_id)
        if generation(conn)!=gen:
            raise Conflict("素材或授权已变更")
        director._save(conn,result)
        history = uuid4().hex
        conn.execute("INSERT INTO edit_history(id,project_id,old,new) VALUES(?,?,?,?)",
                     (history,project_id,spec.persisted_json(),result.persisted_json()))
        return receipt(conn,selection,{"timeline":result.model_dump(mode="json"),"history_group_id":history,
                                      "diff":diff,"skipped":skipped},project_id)
