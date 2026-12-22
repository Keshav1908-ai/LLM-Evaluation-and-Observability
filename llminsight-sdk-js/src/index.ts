/**
 * LLMInsight TypeScript / Node.js SDK.
 *
 *   import * as llminsight from "llminsight";
 *   llminsight.init({ environment: "development" });           // LLMINSIGHT_API_KEY / LLMINSIGHT_HOST from env
 *   const answer = llminsight.observe(async (q: string) => …, { type: "llm" });
 *   await llminsight.flush();                                   // before a short-lived process exits
 */

import { getClient, makeObserved } from "./client.js";
import type { ObserveOptions, Span, SpanOptions, TraceFields } from "./client.js";

export { DEFAULT_HOST, LLMInsight, Span, currentSpan, getClient, init, newSpanId, newTraceId } from "./client.js";
export type { LLMInsightOptions, ObserveOptions, SpanOptions, TraceFields, Usage } from "./client.js";
export { HttpTransport, MemoryTransport } from "./transport.js";
export type { FetchLike, Logger, Transport, TransportStats } from "./transport.js";
export { SPAN_TYPES, toJsonable } from "./schemas.js";
export type { SpanStatus, SpanType, WireSpan, WireTrace } from "./schemas.js";
export { wrapOpenAI } from "./integrations/openai.js";
export { wrapAnthropic } from "./integrations/anthropic.js";
export type { WrapOptions } from "./integrations/common.js";
export { VERSION } from "./version.js";

/** Wrap a function so each call is recorded as a span on the default client (resolved per call). */
export function observe<A extends unknown[], R>(fn: (...args: A) => R, options: ObserveOptions = {}): (...args: A) => R {
  return makeObserved(getClient, fn, options);
}

/** Start a new trace on the default client and run `fn` inside its root span. */
export function trace<T>(name: string, fn: (span: Span) => T, options: SpanOptions & TraceFields = {}): T {
  return getClient().trace(name, fn, options);
}

/** Run `fn` in a child span of the active span (or a new trace) on the default client. */
export function span<T>(name: string, fn: (span: Span) => T, options: SpanOptions = {}): T {
  return getClient().span(name, fn, options);
}

/** Set fields (session, user, tags, metadata…) on the trace of the active span. */
export function updateCurrentTrace(fields: TraceFields): void {
  getClient().updateCurrentTrace(fields);
}

export function flush(timeoutMs?: number): Promise<boolean> {
  return getClient().flush(timeoutMs);
}

export function shutdown(timeoutMs?: number): Promise<void> {
  return getClient().shutdown(timeoutMs);
}
