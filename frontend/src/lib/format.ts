/** Display formatting. Every function accepts null/undefined and renders an em dash for "no data". */

const NONE = "—";

export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  if (value === 0) return "0 ms";
  if (value < 1) return `${value.toFixed(2)} ms`;
  if (value < 1000) return `${Math.round(value)} ms`;
  if (value < 60_000) return `${(value / 1000).toFixed(value < 10_000 ? 2 : 1)} s`;
  const m = Math.floor(value / 60_000);
  const s = Math.round((value % 60_000) / 1000);
  return `${m}m ${s}s`;
}

export function num(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  return value.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function compact(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  return Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: value >= 1000 ? 1 : 0 }).format(value);
}

/** Costs are estimates; show enough precision for fractions of a cent. */
export function usd(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  if (value === 0) return "$0.00";
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 0 : abs >= 1 ? 2 : abs >= 0.01 ? 3 : abs >= 0.0001 ? 5 : 7;
  return `$${value.toLocaleString("en-US", { minimumFractionDigits: Math.min(digits, 2), maximumFractionDigits: digits })}`;
}

export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  return `${(value * 100).toFixed(digits)}%`;
}

export function score(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  return value.toFixed(3);
}

export function signed(value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || Number.isNaN(value)) return NONE;
  return `${value > 0 ? "+" : value < 0 ? "−" : "±"}${Math.abs(value).toFixed(digits)}`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return NONE;
  const d = new Date(iso);
  return d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

export function date(iso: string | null | undefined): string {
  if (!iso) return NONE;
  return new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return NONE;
  const diff = Math.max(0, now - new Date(iso).getTime());
  const s = Math.floor(diff / 1000);
  if (s < 45) return "just now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d}d ago`;
  return date(iso);
}

/** Axis label for a time bucket ("2026-12-14T00:00:00" or "2026-12-14T13:00:00"). */
export function bucketLabel(bucket: string, granularity?: string): string {
  const d = new Date(bucket.endsWith("Z") || bucket.includes("+") ? bucket : `${bucket}Z`);
  if (granularity === "hour" || granularity === "minute") {
    return d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "UTC" });
  }
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

export function shortId(id: string | null | undefined, n = 8): string {
  if (!id) return NONE;
  return id.length > n ? id.slice(0, n) : id;
}

export function metricLabel(name: string): string {
  const special: Record<string, string> = {
    llm_judge: "LLM judge",
    mrr: "MRR",
    ndcg_at_k: "NDCG@k",
    precision_at_k: "Precision@k",
    recall_at_k: "Recall@k",
    token_f1: "Token F1",
    json_valid: "Valid JSON",
    json_schema: "JSON schema",
    pii_exposure: "PII exposure",
  };
  if (special[name]) return special[name];
  const base = name.replace(/^custom:/, "");
  const label = base.replace(/_/g, " ");
  return (name.startsWith("custom:") ? "Custom: " : "") + label.charAt(0).toUpperCase() + label.slice(1);
}

/** One-line preview of a dataset record input: a question-like field if present, else compact JSON. */
export function inputPreview(v: unknown): string {
  if (typeof v === "string") return v;
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const o = v as Record<string, unknown>;
    for (const k of ["question", "query", "input", "prompt", "text", "message", "ticket"]) if (typeof o[k] === "string") return o[k] as string;
  }
  return JSON.stringify(v ?? null);
}
