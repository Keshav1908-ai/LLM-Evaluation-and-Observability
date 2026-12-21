"""Manual instrumentation of a multi-step agent with explicit spans, errors and retries.

Use this pattern for code paths no integration covers (your own model server, a vector database client,
internal tools). Token counts here come from your provider's response; this example has no provider, so it
only records spans that actually happen (retrieval, a tool call that fails and is retried, a final step).

    python examples/custom_pipeline.py
"""

from __future__ import annotations

import asyncio
import random

import llminsight


class FlakyInventoryAPI:
    def __init__(self) -> None:
        self.calls = 0

    async def stock(self, sku: str) -> int:
        self.calls += 1
        await asyncio.sleep(0.01)
        if self.calls == 1:
            raise TimeoutError("inventory service timed out")
        return random.randint(0, 20)


async def handle(order_question: str, api: FlakyInventoryAPI) -> str:
    async with llminsight.trace("order-assistant", user_id="customer-17", tags=["example", "agent"]) as root:
        root.set_input({"question": order_question})

        async with llminsight.span("vector-search", type="retrieval") as s:
            await asyncio.sleep(0.015)
            hits = [{"sku": "SKU-123", "score": 0.82}, {"sku": "SKU-987", "score": 0.41}]
            s.set_input({"query": order_question, "top_k": 2}).set_output(hits)

        stock = None
        for attempt in range(1, 4):
            try:
                async with llminsight.span("inventory.stock", type="tool", metadata={"attempt": attempt}) as tool:
                    stock = await api.stock(hits[0]["sku"])
                    tool.set_output({"stock": stock})
                break
            except TimeoutError:
                continue  # the failed attempt is recorded as an error span; the retry gets its own span

        async with llminsight.span("compose-reply", type="custom") as s:
            reply = f"{hits[0]['sku']} has {stock} units in stock." if stock is not None else "Inventory is unavailable."
            s.set_output(reply)
        root.set_output(reply)
        return reply


if __name__ == "__main__":
    llminsight.init(environment="development")
    print(asyncio.run(handle("Is the blue kettle in stock?", FlakyInventoryAPI())))
    llminsight.flush()
