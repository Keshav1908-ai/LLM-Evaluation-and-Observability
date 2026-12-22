/** Wire format sent to `POST /api/v1/traces/batch`, plus bounded JSON-safe serialization. */

export const SPAN_TYPES = ["llm", "retrieval", "tool", "agent", "embedding", "database", "custom"] as const;
export type SpanType = (typeof SPAN_TYPES)[number];
export type SpanStatus = "ok" | "error";

export const MAX_STRING = 32_000;
export const MAX_ITEMS = 500;
export const MAX_DEPTH = 12;

export interface WireError {
  type?: string;
  message: string;
  category?: string;
  stack?: string;
}

export interface WireSpan {
  span_id: string;
  parent_span_id: string | null;
  name: string;
  type: SpanType;
  start_time: string;
  end_time: string | null;
  status: SpanStatus;
  metadata: Record<string, unknown>;
  provider?: string;
  model?: string;
  input?: unknown;
  output?: unknown;
  time_to_first_token_ms?: number;
  input_tokens?: number;
  output_tokens?: number;
  error?: WireError;
}

export interface WireTrace {
  trace_id: string;
  name: string;
  environment: string;
  tags: string[];
  metadata: Record<string, unknown>;
  spans: WireSpan[];
  status?: SpanStatus;
  session_id?: string;
  user_id?: string;
  request_id?: string;
  input?: unknown;
  output?: unknown;
  prompt_version_id?: string;
  start_time?: string;
}

/** Convert arbitrary values into bounded JSON-compatible data. Never throws. */
export function toJsonable(value: unknown, depth = 0, seen: WeakSet<object> = new WeakSet()): unknown {
  try {
    if (value === null || value === undefined) return null;
    switch (typeof value) {
      case "boolean":
        return value;
      case "number":
        return Number.isFinite(value) ? value : String(value);
      case "bigint":
        return value.toString();
      case "string":
        return value.length <= MAX_STRING ? value : `${value.slice(0, MAX_STRING)}…[truncated ${value.length - MAX_STRING} chars]`;
      case "symbol":
        return value.toString();
      case "function":
        return `<function ${(value as { name?: string }).name || "anonymous"}>`;
    }
    const obj = value as object;
    if (depth >= MAX_DEPTH) return `<${obj.constructor?.name ?? "object"}: max depth>`;
    if (seen.has(obj)) return "<circular>";
    if (obj instanceof Date) return Number.isNaN(obj.getTime()) ? null : obj.toISOString();
    if (obj instanceof Error) return { type: obj.name, message: obj.message };
    if (obj instanceof Uint8Array || obj instanceof ArrayBuffer) return `<${obj.byteLength} bytes>`;
    if (obj instanceof URL) return obj.toString();
    seen.add(obj);
    try {
      if (obj instanceof Map) {
        const out: Record<string, unknown> = {};
        let n = 0;
        for (const [k, v] of obj) {
          if (n++ >= MAX_ITEMS) break;
          out[String(k)] = toJsonable(v, depth + 1, seen);
        }
        return out;
      }
      if (Array.isArray(obj) || obj instanceof Set) {
        return Array.from(obj as Iterable<unknown>)
          .slice(0, MAX_ITEMS)
          .map((v) => toJsonable(v, depth + 1, seen));
      }
      const toJSON = (obj as { toJSON?: () => unknown }).toJSON;
      if (typeof toJSON === "function") return toJsonable(toJSON.call(obj), depth + 1, seen);
      const out: Record<string, unknown> = {};
      for (const k of Object.keys(obj).slice(0, MAX_ITEMS)) {
        out[k] = toJsonable((obj as Record<string, unknown>)[k], depth + 1, seen);
      }
      return out;
    } finally {
      seen.delete(obj);
    }
  } catch {
    return "<unserializable>";
  }
}

export function errorToWire(err: unknown, category?: string): WireError {
  if (err instanceof Error) {
    const out: WireError = { type: err.name || err.constructor?.name || "Error", message: (err.message || String(err)).slice(0, 10_000) };
    if (err.stack) out.stack = err.stack.slice(0, 50_000);
    const status = (err as { status?: unknown }).status;
    out.category = category ?? (typeof status === "number" ? categoryForStatus(status) : undefined);
    if (!out.category) delete out.category;
    return out;
  }
  return { type: typeof err, message: String(err).slice(0, 10_000), ...(category ? { category } : {}) };
}

function categoryForStatus(status: number): string | undefined {
  if (status === 429) return "rate_limit";
  if (status === 401 || status === 403) return "auth";
  if (status === 408) return "timeout";
  if (status >= 500) return "provider_error";
  if (status >= 400) return "bad_request";
  return undefined;
}
