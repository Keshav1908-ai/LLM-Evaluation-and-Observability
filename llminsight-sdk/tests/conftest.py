from __future__ import annotations

import pytest

import llminsight
from llminsight.client import _set_default


@pytest.fixture
def mem() -> llminsight.MemoryTransport:
    return llminsight.MemoryTransport()


@pytest.fixture
def client(mem: llminsight.MemoryTransport):
    c = llminsight.LLMInsight(transport=mem, environment="test")
    _set_default(c)
    yield c
    _set_default(None)


def by_name(mem: llminsight.MemoryTransport) -> dict[str, dict]:
    return {s["name"]: s for s in mem.spans}
