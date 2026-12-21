"""Quick start — no LLM provider key needed.

Traces a tiny question-answering pipeline: keyword retrieval over local documents and an *extractive*
answer step (it picks the best matching sentence; no model is called). Open the trace in the LLMInsight
UI to see the span tree, timings and inputs/outputs.

    export LLMINSIGHT_API_KEY=lli_...            # Settings -> API keys (scope: ingest)
    export LLMINSIGHT_HOST=http://127.0.0.1:8000
    python examples/quickstart.py
"""

from __future__ import annotations

import re
import time

import llminsight
from llminsight import observe

DOCS = {
    "refunds": "Refunds are issued to the original payment method within 14 days. Digital items are refundable for 48 hours.",
    "shipping": "Standard shipping takes 3 to 5 business days. Express shipping arrives the next business day.",
    "accounts": "You can reset your password from the sign-in page. Two-factor authentication is available in settings.",
}


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}


@observe(type="retrieval")
def retrieve(question: str, k: int = 2) -> list[dict]:
    q = _terms(question)
    ranked = sorted(DOCS.items(), key=lambda kv: -len(q & _terms(kv[1])))
    llminsight.current_span().set_metadata(k=k, corpus_size=len(DOCS))
    return [{"id": doc_id, "text": text} for doc_id, text in ranked[:k]]


@observe(type="custom", name="extractive-answer")
def answer_from(question: str, docs: list[dict]) -> str:
    q = _terms(question)
    sentences = [s for d in docs for s in re.split(r"(?<=\.)\s+", d["text"])]
    return max(sentences, key=lambda s: len(q & _terms(s)))


@observe(type="agent", name="support-question")
def ask(question: str, user_id: str) -> str:
    llminsight.update_current_trace(user_id=user_id, session_id="quickstart-session", tags=["quickstart"])
    time.sleep(0.02)  # stand-in for request handling work
    return answer_from(question, retrieve(question))


if __name__ == "__main__":
    llminsight.init(environment="development")
    for q in ("How long do refunds take?", "When does express shipping arrive?", "How do I reset my password?"):
        print(f"Q: {q}\nA: {ask(q, user_id='demo-user')}\n")
    ok = llminsight.flush()
    print("flushed:", ok, llminsight.get_client().stats())
