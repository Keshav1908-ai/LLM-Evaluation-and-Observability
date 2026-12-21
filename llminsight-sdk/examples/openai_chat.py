"""OpenAI chat completions (plain and streaming), traced.

    pip install -e ".[openai]"
    export OPENAI_API_KEY=sk-...  LLMINSIGHT_API_KEY=lli_...
    python examples/openai_chat.py
"""

from __future__ import annotations

from openai import OpenAI

import llminsight
from llminsight.integrations.openai import instrument_openai

llminsight.init(environment="development")
client = instrument_openai(OpenAI())

with llminsight.trace("openai-example", tags=["example"]):
    reply = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Give me one tip for writing evaluation datasets."}],
        temperature=0.3,
    )
    print(reply.choices[0].message.content)

    stream = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Count from 1 to 5."}],
        stream=True,
    )
    for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            print(chunk.choices[0].delta.content, end="", flush=True)
    print()

llminsight.flush()
