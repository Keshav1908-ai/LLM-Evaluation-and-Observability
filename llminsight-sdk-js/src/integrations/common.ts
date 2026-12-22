import type { LLMInsight, Span } from "../client.js";
import { getClient } from "../client.js";

/** Request parameters recorded alongside the messages (never credentials or headers). */
export const RECORDED_PARAMS = [
  "temperature", "top_p", "max_tokens", "max_completion_tokens", "stop", "seed", "presence_penalty",
  "frequency_penalty", "response_format", "tool_choice", "top_k",
] as const;

export function paramsOf(body: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const k of RECORDED_PARAMS) if (body[k] !== undefined && body[k] !== null) out[k] = body[k];
  return out;
}

export interface WrapOptions {
  /** Client to record with. Defaults to the module-level client (resolved per call). */
  client?: LLMInsight;
  /** Span name. Defaults to "<provider>.<operation>". */
  name?: string;
  /** Extra metadata on every span. */
  metadata?: Record<string, unknown>;
}

export const resolveClient = (o: WrapOptions) => o.client ?? getClient();

/**
 * Wrap a provider stream object: forward every chunk unchanged, observe it, end the span when iteration ends.
 * The stream object is proxied (not replaced), so provider helpers like `controller` or `tee` stay available.
 */
export function proxyStream<S extends object>(
  stream: S,
  span: Span,
  onChunk: (span: Span, chunk: unknown) => void,
  onDone: (span: Span) => void,
): S {
  const original = (stream as unknown as AsyncIterable<unknown>)[Symbol.asyncIterator];
  if (typeof original !== "function") {
    span.end();
    return stream;
  }
  let finished = false;
  const finish = (err?: unknown) => {
    if (finished) return;
    finished = true;
    try {
      if (err !== undefined) span.recordException(err);
      onDone(span);
    } catch {
      /* never throw */
    }
    span.end();
  };
  return new Proxy(stream, {
    get(target, prop, receiver) {
      if (prop !== Symbol.asyncIterator) {
        const v = Reflect.get(target, prop, receiver);
        return typeof v === "function" ? v.bind(target) : v;
      }
      return function () {
        const it = original.call(target) as AsyncIterator<unknown>;
        let first = true;
        return {
          async next() {
            try {
              const step = await it.next();
              if (step.done) finish();
              else {
                if (first) {
                  first = false;
                  span.markFirstToken();
                }
                try {
                  onChunk(span, step.value);
                } catch {
                  /* observation must never break the stream */
                }
              }
              return step;
            } catch (err) {
              finish(err);
              throw err;
            }
          },
          async return(value?: unknown) {
            finish();
            return (await it.return?.(value)) ?? { done: true, value };
          },
          async throw(err?: unknown) {
            finish(err);
            if (it.throw) return it.throw(err);
            throw err;
          },
          [Symbol.asyncIterator]() {
            return this;
          },
        };
      };
    },
  });
}
