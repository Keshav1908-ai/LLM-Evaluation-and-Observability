"""FastAPI service: one trace per request, nested spans from handlers.

    pip install -e ".[fastapi]" fastapi uvicorn
    uvicorn examples.fastapi_app:app --port 9000
    curl -H "x-user-id: u-1" "http://127.0.0.1:9000/answer?q=refund%20window"
"""

from __future__ import annotations

from fastapi import FastAPI

import llminsight
from llminsight.integrations.fastapi import LLMInsightMiddleware

llminsight.init(environment="development")

app = FastAPI(title="LLMInsight FastAPI example")
app.add_middleware(LLMInsightMiddleware, user_id_header="x-user-id")

POLICIES = {"refund": "Refunds are issued within 14 days.", "shipping": "Shipping takes 3-5 business days."}


@llminsight.observe(type="retrieval")
def lookup(q: str) -> list[str]:
    return [text for key, text in POLICIES.items() if key in q.lower()]


@app.get("/answer")
async def answer(q: str) -> dict:
    hits = lookup(q)
    with llminsight.span("format-answer") as s:
        result = hits[0] if hits else "No matching policy."
        s.set_output(result)
    return {"answer": result}


@app.on_event("shutdown")
def _flush() -> None:
    llminsight.flush()
