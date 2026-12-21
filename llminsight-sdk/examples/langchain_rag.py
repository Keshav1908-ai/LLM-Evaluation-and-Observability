"""LangChain RAG chain traced with the callback handler.

Uses ``langchain_openai.ChatOpenAI`` when OPENAI_API_KEY is set; otherwise LangChain's own
``FakeListChatModel`` stands in (the trace structure is identical, the answer is canned and
token usage is absent — this is stated in the output).

    pip install -e ".[langchain]"  (and langchain-openai for a real model)
    python examples/langchain_rag.py
"""

from __future__ import annotations

import os

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda, RunnablePassthrough

import llminsight
from llminsight.integrations.langchain import LLMInsightCallbackHandler

KB = [
    "Refunds are issued within 14 days to the original payment method.",
    "Enterprise plans include SSO and a 99.9% uptime SLA.",
    "API rate limits are 600 requests per minute per project.",
]


def retrieve(question: str) -> str:
    words = set(question.lower().split())
    return "\n".join(sorted(KB, key=lambda d: -len(words & set(d.lower().split())))[:2])


if os.environ.get("OPENAI_API_KEY"):
    from langchain_openai import ChatOpenAI

    model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
else:
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    print("OPENAI_API_KEY not set: using FakeListChatModel (canned answer, no token usage).")
    model = FakeListChatModel(responses=["The API allows 600 requests per minute per project."])

prompt = ChatPromptTemplate.from_messages(
    [("system", "Answer only from this context:\n{context}"), ("human", "{question}")]
)
chain = {"context": RunnableLambda(retrieve), "question": RunnablePassthrough()} | prompt | model | StrOutputParser()

if __name__ == "__main__":
    llminsight.init(environment="development")
    handler = LLMInsightCallbackHandler(trace_name="langchain-rag", tags=["example", "langchain"])
    print(chain.invoke("What is the API rate limit?", config={"callbacks": [handler]}))
    llminsight.flush()
