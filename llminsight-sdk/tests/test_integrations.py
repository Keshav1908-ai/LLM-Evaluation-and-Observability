"""Provider integrations against fake clients shaped like the official SDKs (no network, no keys)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest
from conftest import by_name

import llminsight
from llminsight.integrations.anthropic import instrument_anthropic
from llminsight.integrations.openai import instrument_openai

# ── OpenAI-shaped fakes ─────────────────────────────────────────────────────


def _oa_response(text: str) -> NS:
    return NS(
        id="chatcmpl-1",
        model="gpt-4o-mini-2024-07-18",
        choices=[NS(message=NS(content=text, tool_calls=None), finish_reason="stop")],
        usage=NS(prompt_tokens=42, completion_tokens=7),
    )


def _oa_stream(parts: list[str]):
    for p in parts:
        yield NS(model="gpt-4o-mini", choices=[NS(delta=NS(content=p), finish_reason=None)], usage=None)
    yield NS(model="gpt-4o-mini", choices=[NS(delta=NS(content=None), finish_reason="stop")], usage=None)
    yield NS(model="gpt-4o-mini", choices=[], usage=NS(prompt_tokens=11, completion_tokens=3))


class FakeCompletions:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("model") == "broken":
            raise RuntimeError("APIConnectionError: upstream down")
        if kwargs.get("stream"):
            return _oa_stream(["Hel", "lo", "!"])
        return _oa_response("Hi there")


class FakeAsyncCompletions:
    async def create(self, **kwargs):
        if kwargs.get("stream"):

            async def gen():
                for chunk in _oa_stream(["a", "b"]):
                    yield chunk

            return gen()
        return _oa_response("async hi")


def _openai(async_: bool = False) -> NS:
    return NS(chat=NS(completions=FakeAsyncCompletions() if async_ else FakeCompletions()))


def test_openai_non_streaming(client, mem):
    oa = instrument_openai(_openai())
    instrument_openai(oa)  # idempotent
    res = oa.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "hi"}], temperature=0.2)
    assert res.choices[0].message.content == "Hi there"
    s = mem.spans[0]
    assert s["type"] == "llm" and s["provider"] == "openai"
    assert s["model"] == "gpt-4o-mini-2024-07-18"  # the served model, as reported by the API
    assert s["input_tokens"] == 42 and s["output_tokens"] == 7
    assert s["output"] == "Hi there"
    assert s["input"]["messages"][0]["content"] == "hi"
    assert s["metadata"]["params"] == {"temperature": 0.2}
    assert s["metadata"]["finish_reason"] == "stop"


def test_openai_streaming_records_ttft_and_usage(client, mem):
    oa = instrument_openai(_openai())
    stream = oa.chat.completions.create(model="gpt-4o-mini", messages=[], stream=True)
    text = "".join(c.choices[0].delta.content or "" for c in stream if c.choices)
    assert text == "Hello!"
    assert oa.chat.completions.__dict__["create"].__llminsight__
    s = mem.spans[0]
    assert s["output"] == "Hello!" and s["input_tokens"] == 11 and s["output_tokens"] == 3
    assert s["time_to_first_token_ms"] is not None
    assert s["metadata"]["streaming"] is True


def test_openai_stream_requests_usage_unless_caller_set_options(client, mem):
    oa = instrument_openai(_openai())
    fake = oa.chat.completions
    list(oa.chat.completions.create(model="m", messages=[], stream=True))
    list(oa.chat.completions.create(model="m", messages=[], stream=True, stream_options={"include_usage": False}))
    # The original (unwrapped) create recorded what was actually sent.
    inner = fake.create.__wrapped__.__self__
    assert inner.calls[0]["stream_options"] == {"include_usage": True}
    assert inner.calls[1]["stream_options"] == {"include_usage": False}


def test_openai_error_is_recorded_and_reraised(client, mem):
    oa = instrument_openai(_openai())
    with pytest.raises(RuntimeError):
        oa.chat.completions.create(model="broken", messages=[])
    s = mem.spans[0]
    assert s["status"] == "error" and "upstream down" in s["error"]["message"]


async def test_openai_async_and_nesting(client, mem):
    oa = instrument_openai(_openai(async_=True))
    async with llminsight.trace("agent"):
        res = await oa.chat.completions.create(model="gpt-4o-mini", messages=[])
        stream = await oa.chat.completions.create(model="gpt-4o-mini", messages=[], stream=True)
        chunks = [c async for c in stream]
    assert res.choices[0].message.content == "async hi" and len(chunks) == 4
    spans = mem.payloads[0]["spans"]
    root = next(s for s in spans if s["name"] == "agent")
    llm = [s for s in spans if s["type"] == "llm"]
    assert len(llm) == 2 and all(s["parent_span_id"] == root["span_id"] for s in llm)
    assert {s.get("output") for s in llm} == {"async hi", "ab"}


def test_openai_compatible_provider_label(client, mem):
    oa = instrument_openai(_openai(), provider="ollama")
    oa.chat.completions.create(model="llama3.1:8b", messages=[])
    assert mem.spans[0]["provider"] == "ollama"


# ── Anthropic-shaped fakes ──────────────────────────────────────────────────


class FakeMessages:
    def create(self, **kwargs):
        if kwargs.get("stream"):
            return iter(
                [
                    NS(type="message_start", message=NS(model="claude-haiku-4-5", usage=NS(input_tokens=25, output_tokens=1))),
                    NS(type="content_block_start", index=0),
                    NS(type="content_block_delta", delta=NS(type="text_delta", text="Bon")),
                    NS(type="content_block_delta", delta=NS(type="text_delta", text="jour")),
                    NS(type="message_delta", delta=NS(stop_reason="end_turn"), usage=NS(output_tokens=4)),
                    NS(type="message_stop"),
                ]
            )
        return NS(
            id="msg_1",
            model="claude-haiku-4-5",
            content=[NS(type="text", text="Hello from Claude")],
            usage=NS(input_tokens=30, output_tokens=5, cache_read_input_tokens=0),
            stop_reason="end_turn",
        )


def test_anthropic_non_streaming(client, mem):
    an = instrument_anthropic(NS(messages=FakeMessages()))
    an.messages.create(model="claude-haiku-4-5", max_tokens=100, system="Be brief.", messages=[{"role": "user", "content": "hi"}])
    s = mem.spans[0]
    assert s["provider"] == "anthropic" and s["model"] == "claude-haiku-4-5"
    assert s["input"]["system"] == "Be brief."
    assert s["output"] == "Hello from Claude"
    assert (s["input_tokens"], s["output_tokens"]) == (30, 5)
    assert s["metadata"]["stop_reason"] == "end_turn" and s["metadata"]["params"] == {"max_tokens": 100}


def test_anthropic_streaming(client, mem):
    an = instrument_anthropic(NS(messages=FakeMessages()))
    with an.messages.create(model="claude-haiku-4-5", max_tokens=100, messages=[], stream=True) as stream:
        events = list(stream)
    assert len(events) == 6
    s = mem.spans[0]
    assert s["output"] == "Bonjour" and (s["input_tokens"], s["output_tokens"]) == (25, 4)
    assert s["metadata"]["stop_reason"] == "end_turn" and s["time_to_first_token_ms"] is not None


# ── LangChain (real callback machinery, fake model) ─────────────────────────


def test_langchain_chain_nesting(client, mem):
    pytest.importorskip("langchain_core")
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_core.runnables import RunnableLambda

    from llminsight.integrations.langchain import LLMInsightCallbackHandler

    def retrieve(question: str) -> dict:
        return {"question": question, "context": "Refunds are issued within 14 days."}

    prompt = ChatPromptTemplate.from_messages([("system", "Answer from context: {context}"), ("human", "{question}")])
    chain = RunnableLambda(retrieve) | prompt | FakeListChatModel(responses=["Within 14 days."]) | StrOutputParser()
    handler = LLMInsightCallbackHandler(trace_name="refund-question", user_id="u-9")
    out = chain.invoke("How long do refunds take?", config={"callbacks": [handler]})
    assert out == "Within 14 days."

    assert len(mem.payloads) == 1
    p = mem.payloads[0]
    assert p["user_id"] == "u-9" and p["name"] == "refund-question"
    spans = p["spans"]
    roots = [s for s in spans if s["parent_span_id"] is None]
    assert len(roots) == 1 and roots[0]["type"] == "agent"
    llm = next(s for s in spans if s["type"] == "llm")
    assert llm["output"] == "Within 14 days."
    assert llm["input"]["messages"][0]["role"] == "system"
    assert llm["input"]["messages"][1] == {"role": "user", "content": "How long do refunds take?"}
    ids = {s["span_id"] for s in spans}
    assert all(s["parent_span_id"] in ids for s in spans if s["parent_span_id"])
    assert handler._runs == {}  # every run was closed


def test_langchain_nests_under_active_span_and_records_errors(client, mem):
    pytest.importorskip("langchain_core")
    from langchain_core.runnables import RunnableLambda

    from llminsight.integrations.langchain import LLMInsightCallbackHandler

    def fail(_: str) -> str:
        raise KeyError("missing")

    handler = LLMInsightCallbackHandler()
    with llminsight.trace("outer"):
        with pytest.raises(KeyError):
            RunnableLambda(fail).invoke("x", config={"callbacks": [handler]})
    spans = by_name(mem)
    assert spans["fail"]["parent_span_id"] == spans["outer"]["span_id"]
    assert spans["fail"]["status"] == "error"
