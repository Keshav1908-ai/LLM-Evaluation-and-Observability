"""Payload redaction applied before trace data is stored.

Policy shape (stored in project.settings["redaction"]):
    {"enabled": true, "rules": ["email", "api_key", "credit_card", "phone", "ip_address"],
     "custom_patterns": [{"name": "employee_id", "pattern": "EMP-\\d{6}"}],
     "redact_keys": ["password", "authorization"]}
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

BUILTIN_PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    "api_key": re.compile(r"\b(?:sk|pk|rk|lli|AKIA|ghp|xox[bp])[-_A-Za-z0-9]{12,}\b"),
    "credit_card": re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "phone": re.compile(r"(?<!\w)\+?\d{1,3}[\s.-]?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)"),
    "ip_address": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
}

DEFAULT_POLICY: dict[str, Any] = {
    "enabled": True,
    "rules": ["api_key", "credit_card"],
    "custom_patterns": [],
    "redact_keys": ["password", "authorization", "api_key", "secret"],
}

MAX_DEPTH = 32


@dataclass
class Redactor:
    patterns: list[tuple[str, re.Pattern[str]]] = field(default_factory=list)
    redact_keys: set[str] = field(default_factory=set)
    count: int = 0

    @classmethod
    def from_policy(cls, policy: dict[str, Any] | None) -> Redactor | None:
        policy = {**DEFAULT_POLICY, **(policy or {})}
        if not policy.get("enabled", True):
            return None
        patterns = [(name, BUILTIN_PATTERNS[name]) for name in policy.get("rules", []) if name in BUILTIN_PATTERNS]
        for custom in policy.get("custom_patterns", []) or []:
            try:
                patterns.append((custom["name"], re.compile(custom["pattern"])))
            except (KeyError, re.error):
                continue
        return cls(patterns=patterns, redact_keys={k.lower() for k in policy.get("redact_keys", [])})

    def _text(self, text: str) -> str:
        for name, pattern in self.patterns:
            text, n = pattern.subn(f"[REDACTED:{name}]", text)
            self.count += n
        return text

    def apply(self, value: Any, depth: int = 0) -> Any:
        if depth > MAX_DEPTH:
            return value
        if isinstance(value, str):
            return self._text(value)
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for k, v in value.items():
                if isinstance(k, str) and k.lower() in self.redact_keys:
                    out[k] = "[REDACTED]"
                    self.count += 1
                else:
                    out[k] = self.apply(v, depth + 1)
            return out
        if isinstance(value, list):
            return [self.apply(v, depth + 1) for v in value]
        return value


def validate_policy(policy: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for name in policy.get("rules", []):
        if name not in BUILTIN_PATTERNS:
            errors.append(f"Unknown rule '{name}'")
    for custom in policy.get("custom_patterns", []) or []:
        try:
            re.compile(custom.get("pattern", ""))
        except re.error as exc:
            errors.append(f"Invalid pattern '{custom.get('name')}': {exc}")
    return errors
