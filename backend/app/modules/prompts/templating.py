"""Prompt templates use {{variable_name}} placeholders (whitespace inside braces allowed)."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from typing import Any

VAR_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_\.]*)\s*\}\}")


class MissingVariablesError(ValueError):
    def __init__(self, missing: list[str]) -> None:
        super().__init__(f"Missing variables: {', '.join(missing)}")
        self.missing = missing


def extract_variables(messages: list[dict[str, str]]) -> list[str]:
    seen: dict[str, None] = {}
    for m in messages:
        for name in VAR_PATTERN.findall(m.get("content", "")):
            seen.setdefault(name, None)
    return list(seen)


def _lookup(values: dict[str, Any], dotted: str) -> Any:
    cur: Any = values
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(dotted)
    return cur


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return "\n".join(value)
    return json.dumps(value, ensure_ascii=False)


def render_messages(messages: list[dict[str, str]], values: dict[str, Any], *, strict: bool = True) -> list[dict[str, str]]:
    missing: list[str] = []

    def sub(match: re.Match[str]) -> str:
        name = match.group(1)
        try:
            return _stringify(_lookup(values, name))
        except KeyError:
            missing.append(name)
            return match.group(0)

    rendered = [{"role": m["role"], "content": VAR_PATTERN.sub(sub, m.get("content", ""))} for m in messages]
    if strict and missing:
        raise MissingVariablesError(sorted(set(missing)))
    return rendered


def content_hash(messages: list[dict[str, str]], model_configuration: dict[str, Any]) -> str:
    blob = json.dumps({"m": messages, "c": model_configuration}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def diff_versions(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Line diff per message plus a model-configuration diff."""

    def as_text(messages: list[dict[str, str]]) -> list[str]:
        lines: list[str] = []
        for m in messages:
            lines.append(f"### {m['role']}")
            lines.extend(m.get("content", "").splitlines() or [""])
        return lines

    left, right = as_text(a["messages"]), as_text(b["messages"])
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=left, b=right, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.extend({"op": "equal", "left": left[i1 + k], "right": right[j1 + k]} for k in range(i2 - i1))
        else:
            ops.extend({"op": "removed", "left": line, "right": None} for line in left[i1:i2])
            ops.extend({"op": "added", "left": None, "right": line} for line in right[j1:j2])
    ca, cb = a.get("model_configuration") or {}, b.get("model_configuration") or {}
    config_changes = [
        {"key": k, "from": ca.get(k), "to": cb.get(k)} for k in sorted(set(ca) | set(cb)) if ca.get(k) != cb.get(k)
    ]
    added = sum(1 for o in ops if o["op"] == "added")
    removed = sum(1 for o in ops if o["op"] == "removed")
    return {"lines": ops, "config_changes": config_changes, "stats": {"added": added, "removed": removed}}
