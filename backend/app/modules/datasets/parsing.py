"""Dataset file parsing and per-row validation (CSV, JSON array, JSONL)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from typing import Any

KNOWN_FIELDS = {"id", "input", "expected_output", "reference_context", "reference_answer", "metadata", "labels"}
MAX_FIELD_CHARS = 100_000
MAX_ROWS = 50_000


@dataclass
class ParsedRecord:
    index: int
    record_key: str
    input: Any
    expected_output: str | None
    reference_context: list[str]
    reference_answer: str | None
    metadata: dict[str, Any]
    labels: dict[str, Any]
    errors: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.errors


class DatasetParseError(ValueError):
    pass


def _json_or_raw(value: Any, name: str, errors: list[str], expect: type | tuple[type, ...]) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, expect):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            errors.append(f"{name}: not valid JSON")
            return None
        if not isinstance(parsed, expect):
            errors.append(f"{name}: expected {expect if isinstance(expect, type) else 'object/array'}")
            return None
        return parsed
    errors.append(f"{name}: unsupported type {type(value).__name__}")
    return None


def _context(value: Any, errors: list[str]) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        out = [str(v) for v in value if v is not None and str(v).strip()]
    elif isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                return _context(parsed, errors)
            except ValueError:
                errors.append("reference_context: invalid JSON array")
                return []
        out = [p.strip() for p in stripped.split("||") if p.strip()]
    else:
        errors.append("reference_context: must be a list of strings or '||'-separated text")
        return []
    if any(len(c) > MAX_FIELD_CHARS for c in out):
        errors.append("reference_context: passage too long")
    return out


def normalize_record(raw: dict[str, Any], index: int) -> ParsedRecord:
    errors: list[str] = []
    if not isinstance(raw, dict):
        return ParsedRecord(index, f"row-{index}", None, None, [], None, {}, {}, ["Row is not an object"])

    inp = raw.get("input")
    if isinstance(inp, str) and inp.strip().startswith("{"):
        try:
            inp = json.loads(inp)
        except ValueError:
            pass
    if inp is None or (isinstance(inp, str) and not inp.strip()):
        errors.append("input: required")
    elif isinstance(inp, str) and len(inp) > MAX_FIELD_CHARS:
        errors.append("input: too long")

    expected = raw.get("expected_output")
    if expected is not None and not isinstance(expected, str):
        expected = json.dumps(expected) if isinstance(expected, (dict, list)) else str(expected)
    reference_answer = raw.get("reference_answer")
    if reference_answer is not None and not isinstance(reference_answer, str):
        reference_answer = str(reference_answer)

    metadata = _json_or_raw(raw.get("metadata"), "metadata", errors, dict) or {}
    labels = _json_or_raw(raw.get("labels"), "labels", errors, dict) or {}
    for k, v in raw.items():
        if k not in KNOWN_FIELDS and v not in (None, ""):
            metadata.setdefault(k, v)

    key_source = str(raw.get("id") or json.dumps(inp, sort_keys=True, default=str))
    record_key = str(raw.get("id")) if raw.get("id") else hashlib.sha1(key_source.encode()).hexdigest()[:16]
    return ParsedRecord(
        index=index, record_key=record_key, input=inp, expected_output=(expected or None),
        reference_context=_context(raw.get("reference_context"), errors), reference_answer=reference_answer or None,
        metadata=metadata, labels=labels, errors=errors,
    )


def parse_file(content: bytes, filename: str) -> list[ParsedRecord]:
    name = filename.lower()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DatasetParseError("File must be UTF-8 encoded") from exc
    rows: list[Any]
    if name.endswith(".csv"):
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or "input" not in reader.fieldnames:
            raise DatasetParseError("CSV must have a header row with at least an 'input' column")
        rows = list(reader)
    elif name.endswith(".jsonl") or name.endswith(".ndjson"):
        rows = []
        for i, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"__parse_error__": f"line {i}: invalid JSON"})
    elif name.endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise DatasetParseError(f"Invalid JSON: {exc}") from exc
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            data = data["records"]
        if not isinstance(data, list):
            raise DatasetParseError("JSON file must contain an array of records (or {'records': [...]})")
        rows = data
    else:
        raise DatasetParseError("Unsupported file type. Use .csv, .json or .jsonl")
    if len(rows) > MAX_ROWS:
        raise DatasetParseError(f"Too many rows (max {MAX_ROWS})")
    out = []
    for i, row in enumerate(rows):
        if isinstance(row, dict) and "__parse_error__" in row:
            out.append(ParsedRecord(i, f"row-{i}", None, None, [], None, {}, {}, [row["__parse_error__"]]))
        else:
            out.append(normalize_record(row, i))
    return out


def compute_stats(records: list[ParsedRecord] | list[Any]) -> dict[str, Any]:
    def get(r: Any, attr: str) -> Any:
        return getattr(r, attr)

    total = len(records)
    valid = sum(1 for r in records if get(r, "is_valid"))
    return {
        "total": total,
        "valid": valid,
        "invalid": total - valid,
        "missing_expected_output": sum(1 for r in records if not get(r, "expected_output")),
        "missing_reference_context": sum(1 for r in records if not get(r, "reference_context")),
        "missing_reference_answer": sum(1 for r in records if not get(r, "reference_answer")),
        "with_labels": sum(1 for r in records if get(r, "labels")),
    }
