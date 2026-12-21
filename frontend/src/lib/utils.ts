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

/** Assign colors to keys by first appearance and keep them stable across filters. */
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
