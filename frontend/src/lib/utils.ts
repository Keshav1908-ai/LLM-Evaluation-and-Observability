import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** Fixed categorical slot order (CVD-validated). Color follows the entity, never its rank. */
export const SERIES = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)", "var(--s7)", "var(--s8)"];

/** Stable color per span type, in the fixed slot order of the span-type enum. */
export const SPAN_TYPES = ["agent", "llm", "retrieval", "tool", "embedding", "database", "custom"] as const;
export function spanColor(type: string): string {
  const i = SPAN_TYPES.indexOf(type as (typeof SPAN_TYPES)[number]);
  return SERIES[i >= 0 ? i : 6];
}

/** Assign colors to keys in sorted order, so the same key gets the same color whatever order the data arrives in. */
export function colorMap(keys: string[]): Record<string, string> {
  const out: Record<string, string> = {};
  [...keys].sort().forEach((k, i) => {
    out[k] = i < SERIES.length ? SERIES[i] : "var(--fg-subtle)";
  });
  return out;
}

export function copyText(text: string): Promise<void> {
  return navigator.clipboard.writeText(text);
}

/** Environment colours are stored as names (e.g. "emerald"); map them to concrete swatches. */
export const ENV_COLORS: Record<string, string> = {
  emerald: "#10b981",
  sky: "#0ea5e9",
  amber: "#f59e0b",
  violet: "#8b5cf6",
  rose: "#f43f5e",
  slate: "#64748b",
};
export function envColor(name: string | null | undefined): string {
  return (name && ENV_COLORS[name]) || ENV_COLORS.slate;
}
