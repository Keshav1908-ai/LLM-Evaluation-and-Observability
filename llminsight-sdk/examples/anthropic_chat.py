"""Anthropic Messages API (plain and streaming), traced.

    pip install -e ".[anthropic]"
    export ANTHROPIC_API_KEY=...  LLMINSIGHT_API_KEY=lli_...
    python examples/anthropic_chat.py
"""

from __future__ import annotations

from anthropic import Anthropic

import llminsight
from llminsight.integrations.anthropic import instrument_anthropic

llminsight.init(environment="development")
client = instrument_anthropic(Anthropic())

with llminsight.trace("anthropic-example", tags=["example"]):
    message = client.messages.create(
        model="claude-haiku-4-5",
        max_tokens=300,
        system="You are concise.",
        messages=[{"role": "user", "content": "What is retrieval-augmented generation, in two sentences?"}],
    )
    print(message.content[0].text)

    with client.messages.create(
        model="claude-haiku-4-5",
        max_tokens=200,
        messages=[{"role": "user", "content": "Name three evaluation metrics for RAG."}],
        stream=True,
    ) as stream:
        for event in stream:
            if event.type == "content_block_delta" and event.delta.type == "text_delta":
                print(event.delta.text, end="", flush=True)
    print()

llminsight.flush()
