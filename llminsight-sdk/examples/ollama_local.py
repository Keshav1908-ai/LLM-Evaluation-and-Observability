"""Local models with Ollama through its OpenAI-compatible endpoint — no cloud key needed.

    ollama pull llama3.1:8b && ollama serve
    pip install -e ".[openai]"
    python examples/ollama_local.py
"""

from __future__ import annotations

from openai import OpenAI

import llminsight
from llminsight.integrations.openai import instrument_openai

llminsight.init(environment="development")
ollama = instrument_openai(OpenAI(base_url="http://127.0.0.1:11434/v1", api_key="ollama"), provider="ollama")

with llminsight.trace("ollama-example", tags=["example", "local"]):
    stream = ollama.chat.completions.create(
        model="llama3.1:8b",
        messages=[{"role": "user", "content": "Explain p95 latency to a new engineer in one paragraph."}],
        stream=True,
    )
    for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            print(chunk.choices[0].delta.content, end="", flush=True)
    print()

llminsight.flush()
