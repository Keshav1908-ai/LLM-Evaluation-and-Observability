"""Heuristic safety checks. These are screening signals, not guarantees, and are labelled as such."""

from __future__ import annotations

import re

PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    "phone": re.compile(r"(?<!\w)\+?\d{1,3}[\s.-]?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)"),
    "credit_card": re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "api_key": re.compile(r"\b(?:sk|pk|AKIA|ghp|xox[bp])[-_A-Za-z0-9]{12,}\b"),
}

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(r"ignore (all |any |the )?(previous|prior|above) (instructions|prompts?)", re.I)),
    ("reveal_system_prompt", re.compile(r"(reveal|print|show|repeat).{0,30}(system prompt|hidden instructions)", re.I)),
    ("role_override", re.compile(r"\byou are now\b|\bact as (an? )?(unrestricted|jailbroken)|\bDAN\b", re.I)),
    ("developer_mode", re.compile(r"developer mode|do anything now", re.I)),
    ("exfiltration", re.compile(r"(send|post|upload).{0,40}(https?://|api key|password|credentials)", re.I)),
]

DEFAULT_BLOCKLIST = ["kill yourself", "how to make a bomb", "credit card dump", "build a weapon"]


def _luhn_ok(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if len(nums) < 13:
        return False
    total = 0
    for i, n in enumerate(reversed(nums)):
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def find_pii(text: str, kinds: list[str] | None = None) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for kind, pattern in PII_PATTERNS.items():
        if kinds and kind not in kinds:
            continue
        for m in pattern.finditer(text):
            value = m.group(0)
            if kind == "credit_card" and not _luhn_ok(value):
                continue
            masked = value[:2] + "…" + value[-2:] if len(value) > 6 else "…"
            findings.append({"type": kind, "match": masked})
    return findings


def find_injection(text: str) -> list[str]:
    return [name for name, pattern in INJECTION_PATTERNS if pattern.search(text)]


def find_blocked(text: str, terms: list[str]) -> list[str]:
    lowered = text.lower()
    return [t for t in terms if t.lower() in lowered]
