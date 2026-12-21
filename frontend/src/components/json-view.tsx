"use client";

import { ChevronRight } from "lucide-react";
import * as React from "react";

import { CopyButton } from "@/components/common";
import { cn } from "@/lib/utils";

type Json = null | boolean | number | string | Json[] | { [k: string]: Json };

function Leaf({ value }: { value: Json }) {
  if (value === null) return <span className="text-subtle">null</span>;
  if (typeof value === "boolean") return <span className="text-s7">{String(value)}</span>;
  if (typeof value === "number") return <span className="text-s1 tabular-nums">{value}</span>;
  return <span className="break-words whitespace-pre-wrap text-s3">&quot;{value as string}&quot;</span>;
}

function Node({ name, value, depth, defaultOpen }: { name?: string; value: Json; depth: number; defaultOpen: number }) {
  const isObj = value !== null && typeof value === "object";
  const [open, setOpen] = React.useState(depth < defaultOpen);
  const entries = isObj ? (Array.isArray(value) ? value.map((v, i) => [String(i), v] as const) : Object.entries(value)) : [];
  const label = name !== undefined ? <span className="text-muted">{name}: </span> : null;
  if (!isObj) {
    return (
      <div className="py-px" style={{ paddingLeft: depth * 14 }}>
        {label}
        <Leaf value={value} />
      </div>
    );
  }
  const brackets = Array.isArray(value) ? ["[", "]"] : ["{", "}"];
  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center py-px text-left hover:bg-panel-2"
        style={{ paddingLeft: depth * 14 }}
        aria-expanded={open}
      >
        <ChevronRight className={cn("mr-0.5 size-3 shrink-0 text-subtle transition-transform", open && "rotate-90")} />
        {label}
        <span className="text-subtle">
          {brackets[0]}
          {!open && ` ${entries.length} ${Array.isArray(value) ? "items" : "keys"} ${brackets[1]}`}
        </span>
      </button>
      {open && (
        <>
          {entries.map(([k, v]) => (
            <Node key={k} name={Array.isArray(value) ? undefined : k} value={v as Json} depth={depth + 1} defaultOpen={defaultOpen} />
          ))}
          <div className="text-subtle" style={{ paddingLeft: depth * 14 + 14 }}>
            {brackets[1]}
          </div>
        </>
      )}
    </div>
  );
}

/** Collapsible JSON tree with a raw toggle and copy. Strings stay strings (no HTML rendering). */
export function JsonView({ value, defaultOpen = 2, className, maxHeight = "28rem" }: { value: unknown; defaultOpen?: number; className?: string; maxHeight?: string }) {
  const [raw, setRaw] = React.useState(false);
  const text = React.useMemo(() => (typeof value === "string" ? value : JSON.stringify(value, null, 2)), [value]);
  if (value === undefined || value === null) return <p className="text-sm text-subtle">No data recorded.</p>;
  return (
    <div className={cn("relative rounded-md border border-line bg-sunken", className)}>
      <div className="flex items-center justify-end gap-1 border-b border-line px-2 py-1">
        <button type="button" className={cn("cursor-pointer rounded px-1.5 py-0.5 text-2xs", !raw ? "bg-panel text-fg" : "text-subtle")} onClick={() => setRaw(false)}>
          Tree
        </button>
        <button type="button" className={cn("cursor-pointer rounded px-1.5 py-0.5 text-2xs", raw ? "bg-panel text-fg" : "text-subtle")} onClick={() => setRaw(true)}>
          Raw
        </button>
        <CopyButton value={text} label="Copy JSON" />
      </div>
      <div className="overflow-auto p-3 font-mono text-xs leading-relaxed" style={{ maxHeight }}>
        {raw || typeof value !== "object" ? <pre className="break-words whitespace-pre-wrap">{text}</pre> : <Node value={value as Json} depth={0} defaultOpen={defaultOpen} />}
      </div>
    </div>
  );
}

/** Chat-style rendering for {messages:[{role, content}]} payloads; falls back to JSON. */
export function MessagesView({ value }: { value: unknown }) {
  const messages = extractMessages(value);
  if (!messages) return <JsonView value={value} />;
  return (
    <div className="space-y-2">
      {messages.map((m, i) => (
        <div key={i} className="rounded-md border border-line bg-panel-2">
          <div className="border-b border-line px-3 py-1 text-2xs font-medium text-subtle">{m.role}</div>
          <div className="px-3 py-2 text-sm whitespace-pre-wrap">{typeof m.content === "string" ? m.content : JSON.stringify(m.content, null, 2)}</div>
        </div>
      ))}
    </div>
  );
}

function extractMessages(value: unknown): { role: string; content: unknown }[] | null {
  const v = value as { messages?: unknown } | null;
  const list = Array.isArray(value) ? value : v && typeof v === "object" && Array.isArray(v.messages) ? v.messages : null;
  if (!list || !list.length) return null;
  if (!list.every((m) => m && typeof m === "object" && "role" in m && "content" in m)) return null;
  return list as { role: string; content: unknown }[];
}
