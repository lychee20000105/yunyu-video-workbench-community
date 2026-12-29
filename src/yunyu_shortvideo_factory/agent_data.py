from __future__ import annotations

import csv
import io
import json
import re
from zipfile import BadZipFile, ZipFile
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any


FIELD_ALIASES = {
    "platform": ("平台", "platform", "渠道"),
    "published_at": ("发布日期", "发布时间", "date", "published_at", "时间"),
    "title": ("标题", "文案", "内容", "title", "caption"),
    "views": ("播放", "播放量", "曝光", "views", "view"),
    "likes": ("点赞", "点赞量", "likes", "like"),
    "comments": ("评论", "评论量", "comments", "comment"),
    "favorites": ("收藏", "收藏量", "favorites", "saves"),
    "shares": ("分享", "转发", "shares", "share"),
    "messages": ("私信", "咨询", "messages", "dm"),
    "wechat": ("加微", "加微信", "wechat", "leads"),
    "visits": ("到店", "到访", "visits"),
    "orders": ("成交", "订单", "orders", "sales"),
    "revenue": ("金额", "成交额", "收入", "revenue", "gmv"),
}

NUMERIC_FIELDS = {"views", "likes", "comments", "favorites", "shares", "messages", "wechat", "visits", "orders", "revenue"}
SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".json", ".md", ".txt", ".pdf", ".docx"}
MAX_TABULAR_ROWS = 50_000
MAX_TABULAR_COLUMNS = 100
MAX_ARCHIVE_MEMBERS = 5_000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_COMPRESSION_RATIO = 200
MAX_REFERENCE_PAGES = 500
MAX_REFERENCE_TEXT_CHARS = 500_000


def analyze_uploaded_file(filename: str, data: bytes, field_overrides: dict[str, str] | None = None) -> dict:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError("仅支持 CSV、XLSX、JSON、Markdown、TXT、PDF 和 DOCX。")
    if len(data) > 25 * 1024 * 1024:
        raise ValueError("文件不能超过 25MB。")
    if suffix in {".csv", ".xlsx", ".json"}:
        rows = _tabular_rows(suffix, data)
        return _analyze_rows(filename, rows, field_overrides or {})
    text = _reference_text(suffix, data)
    return {
        "filename": Path(filename).name,
        "kind": "reference",
        "text": text[:120_000],
        "facts": {"characters": len(text), "paragraphs": len([part for part in text.splitlines() if part.strip()])},
        "calculations": {},
        "inferences": ["这是参考材料，系统只提取原文，不会把其中的案例数字当成当前账号数据。"],
        "needs_confirmation": False,
    }


def normalize_uploaded_rows(filename: str, data: bytes, field_overrides: dict[str, str] | None = None) -> list[dict[str, Any]]:
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".xlsx", ".json"}:
        raise ValueError("只有 CSV、XLSX 和 JSON 可以导入为运营记录。")
    if len(data) > 25 * 1024 * 1024:
        raise ValueError("文件不能超过 25MB。")
    rows = _tabular_rows(suffix, data)
    if not rows:
        raise ValueError("文件中没有可导入的数据记录。")
    # Collect the headers from the complete bounded input.  Looking only at the
    # first few rows made valid columns disappear when an export had sparse
    # leading rows.
    headers = list(dict.fromkeys(str(key).strip() for row in rows for key in row.keys()))
    mapping, _ = detect_fields(headers)
    for field, source in (field_overrides or {}).items():
        if field not in FIELD_ALIASES:
            continue
        if source in headers:
            mapping[field] = source
        elif not source:
            mapping.pop(field, None)
    if not {"title", "views", "published_at"}.intersection(mapping):
        raise ValueError("至少需要确认标题、播放或发布日期中的一个字段。")
    # _tabular_rows already enforces MAX_TABULAR_ROWS.  Do not silently drop
    # the remaining rows here: a 50k-row upload must be analysed/imported as a
    # 50k-row upload.
    normalized = [_normalize_row(row, mapping) for row in rows]
    for row in normalized:
        row["platform"] = _platform_id(row.get("platform"))
        row["body"] = str(row.get("title") or "").strip()
    return normalized


def _tabular_rows(suffix: str, data: bytes) -> list[dict[str, Any]]:
    if suffix == ".csv":
        text = _decode_text(data)
        reader = csv.DictReader(io.StringIO(text))
        headers = reader.fieldnames or []
        if len(headers) > MAX_TABULAR_COLUMNS:
            raise ValueError(f"表格最多支持 {MAX_TABULAR_COLUMNS} 列。")
        rows: list[dict[str, Any]] = []
        for index, row in enumerate(reader, start=1):
            if index > MAX_TABULAR_ROWS:
                raise ValueError(f"表格最多支持 {MAX_TABULAR_ROWS:,} 行。")
            rows.append(dict(row))
        return rows
    if suffix == ".json":
        try:
            value = json.loads(_decode_text(data))
        except (json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("JSON 格式不正确或嵌套层级过深。") from exc
        if isinstance(value, dict):
            for key in ("items", "data", "records", "rows"):
                if isinstance(value.get(key), list):
                    value = value[key]
                    break
        if not isinstance(value, list):
            raise ValueError("JSON 顶层需要是记录数组，或包含 items/data/records/rows 数组。")
        if len(value) > MAX_TABULAR_ROWS:
            raise ValueError(f"表格最多支持 {MAX_TABULAR_ROWS:,} 行。")
        if any(isinstance(item, dict) and len(item) > MAX_TABULAR_COLUMNS for item in value):
            raise ValueError(f"表格最多支持 {MAX_TABULAR_COLUMNS} 列。")
        return [item for item in value if isinstance(item, dict)]
    _validate_office_archive(data, "XLSX")
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (BadZipFile, OSError, ValueError) as exc:
        raise ValueError("XLSX 文件无法安全解析。") from exc
    try:
        sheet = workbook.active
        if int(sheet.max_column or 0) > MAX_TABULAR_COLUMNS:
            raise ValueError(f"表格最多支持 {MAX_TABULAR_COLUMNS} 列。")
        if int(sheet.max_row or 0) > MAX_TABULAR_ROWS + 1:
            raise ValueError(f"表格最多支持 {MAX_TABULAR_ROWS:,} 行。")
        values: list[tuple[Any, ...]] = []
        for index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            if index > MAX_TABULAR_ROWS + 1:
                raise ValueError(f"表格最多支持 {MAX_TABULAR_ROWS:,} 行。")
            if len(row) > MAX_TABULAR_COLUMNS:
                raise ValueError(f"表格最多支持 {MAX_TABULAR_COLUMNS} 列。")
            values.append(tuple(row))
    finally:
        workbook.close()
    if not values:
        return []
    headers = [str(value or "").strip() or f"列{index + 1}" for index, value in enumerate(values[0])]
    return [dict(zip(headers, row)) for row in values[1:] if any(value not in (None, "") for value in row)]


def _analyze_rows(filename: str, rows: list[dict[str, Any]], field_overrides: dict[str, str]) -> dict:
    if not rows:
        raise ValueError("文件中没有可分析的数据记录。")
    headers = list(dict.fromkeys(str(key).strip() for row in rows for key in row.keys()))
    mapping, confidence = detect_fields(headers)
    for field, source in field_overrides.items():
        if field not in FIELD_ALIASES:
            continue
        if source in headers:
            mapping[field] = source
            confidence[field] = 1.0
        elif not source:
            mapping.pop(field, None)
            confidence.pop(field, None)
    normalized = [_normalize_row(row, mapping) for row in rows]
    for row in normalized:
        row["platform"] = _platform_id(row.get("platform"))
    totals: dict[str, float | None] = {}
    averages: dict[str, float | None] = {}
    observed_counts: dict[str, int] = {}
    for field in NUMERIC_FIELDS.intersection(mapping):
        observed = [_number(row.get(field)) for row in normalized if row.get(field) is not None]
        totals[field] = sum(observed) if observed else None
        averages[field] = round(mean(observed), 2) if observed else None
        observed_counts[field] = len(observed)
    best = _rank_content(normalized, reverse=True)
    worst = _rank_content(normalized, reverse=False)
    platforms = Counter(str(row.get("platform") or "unknown") for row in normalized)
    calculations: dict[str, Any] = {"totals": totals, "averages": averages}
    interaction_fields = [field for field in ("likes", "comments", "favorites", "shares") if field in mapping and totals.get(field) is not None]
    if interaction_fields:
        paired = [row for row in normalized if row.get("views") is not None and all(row.get(field) is not None for field in interaction_fields)]
        denominator = sum(_number(row.get("views")) for row in paired)
        if denominator:
            numerator = sum(sum(_number(row.get(field)) for field in interaction_fields) for row in paired)
            calculations["engagement_rate"] = round(100 * numerator / denominator, 3)
            calculations["engagement_rate_rows"] = len(paired)
    if "messages" in mapping:
        paired = [row for row in normalized if row.get("views") is not None and row.get("messages") is not None]
        denominator = sum(_number(row.get("views")) for row in paired)
        if denominator:
            calculations["message_rate"] = round(100 * sum(_number(row["messages"]) for row in paired) / denominator, 3)
            calculations["message_rate_rows"] = len(paired)
    for numerator, denominator, result_key in (
        ("wechat", "messages", "wechat_from_message_rate"),
        ("visits", "wechat", "visit_from_wechat_rate"),
        ("orders", "visits", "order_from_visit_rate"),
    ):
        if numerator not in mapping or denominator not in mapping:
            continue
        paired = [row for row in normalized if row.get(numerator) is not None and row.get(denominator) is not None]
        base = sum(_number(row[denominator]) for row in paired)
        if base:
            calculations[result_key] = round(100 * sum(_number(row[numerator]) for row in paired) / base, 2)
            calculations[f"{result_key}_rows"] = len(paired)
    # These breakdowns are deliberately descriptive.  They are not causal
    # attribution and are only emitted for fields present in the upload.
    available_fields = sorted(mapping)
    calculations["by_platform"] = _group_totals(normalized, "platform", available_fields=mapping)
    calculations["by_date"] = _group_totals(normalized, "published_at", date_only=True, available_fields=mapping)
    missing_fields = [field for field in FIELD_ALIASES if field not in mapping]
    uncertain = [field for field, score in confidence.items() if score < 1.0]
    return {
        "filename": Path(filename).name,
        "kind": "operations_data",
        "row_count": len(normalized),
        "data_quality": {
            "input_row_count": len(rows),
            "analyzed_row_count": len(normalized),
            "truncated": False,
            "available_fields": available_fields,
            "missing_fields": missing_fields,
            "observed_counts": observed_counts,
            "row_count_by_metric": {field: len(normalized) for field in mapping if field not in NUMERIC_FIELDS},
        },
        "source_headers": headers,
        "field_mapping": mapping,
        "field_confidence": confidence,
        "needs_confirmation": bool(uncertain or not {"title", "views", "published_at"}.intersection(mapping)),
        "uncertain_fields": uncertain,
        "sample": normalized[:5],
        "facts": {"platforms": dict(platforms), "best_content": best, "worst_content": worst},
        "calculations": calculations,
        "inferences": _inference_prompts(calculations, best, worst, missing_fields),
    }


def detect_fields(headers: list[str]) -> tuple[dict[str, str], dict[str, float]]:
    mapping: dict[str, str] = {}
    confidence: dict[str, float] = {}
    normalized_headers = {header: _normal(header) for header in headers}
    for field, aliases in FIELD_ALIASES.items():
        exact = next((header for header, value in normalized_headers.items() if value in {_normal(alias) for alias in aliases}), None)
        if exact:
            mapping[field] = exact
            confidence[field] = 1.0
            continue
        partial = next(
            (
                header
                for header, value in normalized_headers.items()
                if any(_normal(alias) in value or value in _normal(alias) for alias in aliases if len(_normal(alias)) >= 2)
            ),
            None,
        )
        if partial:
            mapping[field] = partial
            confidence[field] = 0.72
    return mapping, confidence


def _normalize_row(row: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field, source in mapping.items():
        value = row.get(source)
        if field in NUMERIC_FIELDS:
            result[field] = None if value in (None, "") else _number(value)
        else:
            result[field] = str(value or "").strip()
    return result


def _rank_content(rows: list[dict[str, Any]], reverse: bool) -> dict:
    candidates = [row for row in rows if any(_number(row.get(field)) for field in ("views", "likes", "comments", "favorites", "orders"))]
    if not candidates:
        return {}
    ranked = sorted(candidates, key=lambda row: (_number(row.get("views")), _number(row.get("orders")), _number(row.get("likes"))), reverse=reverse)
    winner = ranked[0]
    return {key: winner.get(key) for key in ("title", "published_at", "views", "likes", "comments", "favorites", "orders", "revenue") if key in winner}


def _group_totals(
    rows: list[dict[str, Any]],
    key: str,
    date_only: bool = False,
    available_fields: dict[str, str] | None = None,
) -> dict[str, dict[str, float]]:
    groups: dict[str, dict[str, float]] = {}
    metric_fields = NUMERIC_FIELDS.intersection(available_fields or {})
    for row in rows:
        value = str(row.get(key) or "").strip()
        if date_only:
            value = value[:10] if value else "unknown"
        value = value or "unknown"
        bucket = groups.setdefault(value, {})
        for field in metric_fields:
            if row.get(field) is None:
                continue
            bucket[field] = bucket.get(field, 0.0) + _number(row.get(field))
    return groups


def _inference_prompts(calculations: dict, best: dict, worst: dict, missing_fields: list[str] | None = None) -> list[str]:
    items = ["表现差异只能说明相关性，需结合选题、发布时间、素材和投流情况做下一轮验证。"]
    if best:
        items.append("优先复刻最佳内容的受众问题与证据结构，不复制原句。")
    if worst:
        items.append("最差内容应先检查开头留存、目标人群和转化动作，再决定是否停掉同类选题。")
    if "order_from_visit_rate" not in calculations:
        items.append("当前数据不足以判断到店后的成交转化，建议下一轮补录到店与成交字段。")
    if missing_fields:
        labels = {field: FIELD_ALIASES[field][0] for field in missing_fields}
        missing = "、".join(labels[field] for field in missing_fields[:6])
        suffix = "等" if len(missing_fields) > 6 else ""
        items.append(f"本次文件未提供{missing}{suffix}字段，相关指标没有被估算或补齐。")
    return items


def _reference_text(suffix: str, data: bytes) -> str:
    if suffix in {".md", ".txt"}:
        return _decode_text(data)
    if suffix == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            if len(reader.pages) > MAX_REFERENCE_PAGES:
                raise ValueError(f"PDF 最多支持 {MAX_REFERENCE_PAGES} 页。")
            parts: list[str] = []
            remaining = MAX_REFERENCE_TEXT_CHARS
            for page in reader.pages:
                if remaining <= 0:
                    break
                text = page.extract_text() or ""
                parts.append(text[:remaining])
                remaining -= len(text)
            return "\n\n".join(parts)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF 文件无法安全解析。") from exc
    _validate_office_archive(data, "DOCX")
    from docx import Document

    try:
        document = Document(io.BytesIO(data))
        parts: list[str] = []
        remaining = MAX_REFERENCE_TEXT_CHARS
        for paragraph in document.paragraphs:
            if remaining <= 0:
                break
            text = paragraph.text
            parts.append(text[:remaining])
            remaining -= len(text)
        return "\n".join(parts)
    except (BadZipFile, OSError, ValueError) as exc:
        raise ValueError("DOCX 文件无法安全解析。") from exc


def _validate_office_archive(data: bytes, label: str) -> None:
    """Reject compressed office archives that exceed bounded parser resources."""
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except (BadZipFile, OSError) as exc:
        raise ValueError(f"{label} 文件不是有效的 Office 文档。") from exc
    if len(entries) > MAX_ARCHIVE_MEMBERS:
        raise ValueError(f"{label} 文件包含过多内部条目。")
    total = 0
    for entry in entries:
        name = entry.filename.replace("\\", "/")
        if name.startswith("/") or "\x00" in name or any(part == ".." for part in name.split("/")):
            raise ValueError(f"{label} 文件包含不安全的内部路径。")
        if entry.is_dir():
            continue
        total += max(0, int(entry.file_size))
        compressed = int(entry.compress_size)
        if entry.file_size and (compressed <= 0 or entry.file_size > compressed * MAX_ARCHIVE_COMPRESSION_RATIO):
            raise ValueError(f"{label} 文件压缩比例异常。")
        if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ValueError(f"{label} 文件解压后内容过大。")


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _normal(value: Any) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", str(value or "").lower())


def _number(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip().replace(",", "").replace("￥", "").replace("¥", "")
    multiplier = 10_000 if text.endswith(("万", "w", "W")) else 1
    text = text.rstrip("万wW%")
    try:
        return float(text) * multiplier
    except ValueError:
        return 0.0


def _platform_id(value: Any) -> str:
    text = _normal(value)
    aliases = {
        "抖音": "douyin",
        "douyin": "douyin",
        "tiktokchina": "douyin",
        "小红书": "xiaohongshu",
        "xiaohongshu": "xiaohongshu",
        "rednote": "xiaohongshu",
        "视频号": "shipinhao",
        "微信视频号": "shipinhao",
        "shipinhao": "shipinhao",
        "快手": "kuaishou",
        "kuaishou": "kuaishou",
        "哔哩哔哩": "bilibili",
        "bilibili": "bilibili",
        "tiktok": "tiktok",
    }
    return aliases.get(text, "unknown")
