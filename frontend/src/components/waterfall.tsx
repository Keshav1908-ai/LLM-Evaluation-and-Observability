"use client";

import { ChevronRight, XCircle } from "lucide-react";
import * as React from "react";

import type { SpanSummary } from "@/lib/api/types";
import { ms } from "@/lib/format";
import { cn, SPAN_TYPES, spanColor } from "@/lib/utils";

export interface SpanNode {
  span: SpanSummary;
  children: SpanNode[];
  depth: number;
}

export function buildTree(spans: SpanSummary[]): SpanNode[] {
  const byId = new Map<string, SpanNode>();
  spans.forEach((s) => byId.set(s.id, { span: s, children: [], depth: 0 }));
  const roots: SpanNode[] = [];
  for (const node of byId.values()) {
    const parent = node.span.parent_span_id ? byId.get(node.span.parent_span_id) : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  const order = (a: SpanNode, b: SpanNode) => new Date(a.span.start_time).getTime() - new Date(b.span.start_time).getTime();
  const assign = (nodes: SpanNode[], depth: number) => {
    nodes.sort(order);
    nodes.forEach((n) => {
      n.depth = depth;
      assign(n.children, depth + 1);
    });
  };
  assign(roots, 0);
  return roots;
}

function flatten(nodes: SpanNode[], collapsed: Set<string>, out: SpanNode[] = []): SpanNode[] {
  for (const n of nodes) {
    out.push(n);
    if (!collapsed.has(n.span.id)) flatten(n.children, collapsed, out);
  }
  return out;
}

function niceTicks(totalMs: number): number[] {
  if (totalMs <= 0) return [0];
  const raw = totalMs / 5;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? raw;
  const ticks: number[] = [];
  for (let t = 0; t <= totalMs + 1e-9; t += step) ticks.push(t);
  return ticks;
}

/**
 * Span tree + waterfall in aligned rows. Bars are positioned on a shared time axis that starts at the
 * earliest span; colour encodes span type (legend below), failed spans also get an icon and outline.
 */
export function Waterfall({ spans, selectedId, onSelect }: { spans: SpanSummary[]; selectedId: string | null; onSelect: (id: string) => void }) {
  const tree = React.useMemo(() => buildTree(spans), [spans]);
  const [collapsed, setCollapsed] = React.useState<Set<string>>(new Set());
  const rows = React.useMemo(() => flatten(tree, collapsed), [tree, collapsed]);
  const listRef = React.useRef<HTMLDivElement>(null);

  const t0 = Math.min(...spans.map((s) => new Date(s.start_time).getTime()));
  const t1 = Math.max(...spans.map((s) => (s.end_time ? new Date(s.end_time).getTime() : new Date(s.start_time).getTime() + (s.duration_ms ?? 0))));
  const total = Math.max(1, t1 - t0);
  const ticks = niceTicks(total);
  const types = SPAN_TYPES.filter((t) => spans.some((s) => s.type === t));

  const toggle = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const onKeyDown = (e: React.KeyboardEvent) => {
    const i = rows.findIndex((r) => r.span.id === selectedId);
    if (e.key === "ArrowDown" || e.key === "j") {
      e.preventDefault();
      const next = rows[Math.min(rows.length - 1, i + 1)];
      if (next) onSelect(next.span.id);
    } else if (e.key === "ArrowUp" || e.key === "k") {
      e.preventDefault();
      const prev = rows[Math.max(0, i - 1)];
      if (prev) onSelect(prev.span.id);
    } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && selectedId) {
      const node = rows[i];
      if (node?.children.length && (e.key === "ArrowLeft") !== collapsed.has(selectedId)) toggle(selectedId);
    }
  };

  React.useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-span="${selectedId}"]`)?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);

  return (
    <div className="flex min-h-0 flex-col">
      <div className="grid grid-cols-[minmax(220px,38%)_1fr] border-b border-line text-2xs text-subtle">
        <div className="flex h-8 items-center px-3">Span</div>
        <div className="relative h-8 border-l border-line" aria-hidden>
          {ticks.map((t) => (
            <span key={t} className="absolute top-2 -translate-x-1/2 font-mono tabular-nums first:translate-x-0" style={{ left: `calc(${(t / total) * 100}% * 0.96 + 2%)` }}>
              {ms(t)}
            </span>
          ))}
        </div>
      </div>
      <div
        ref={listRef}
        role="tree"
        aria-label="Span tree"
        tabIndex={0}
        onKeyDown={onKeyDown}
        className="min-h-0 shrink overflow-y-auto focus-visible:outline-offset-[-2px]"
      >
        {rows.map((node) => {
          const s = node.span;
          const start = new Date(s.start_time).getTime() - t0;
          const dur = s.duration_ms ?? (s.end_time ? new Date(s.end_time).getTime() - new Date(s.start_time).getTime() : 0);
          const left = (start / total) * 96 + 2;
          const width = Math.max(0.35, (dur / total) * 96);
          const selected = s.id === selectedId;
          const failed = s.status === "error" || s.has_error;
          const color = spanColor(s.type);
          return (
            <div
              key={s.id}
              data-span={s.id}
              role="treeitem"
              aria-selected={selected}
              aria-expanded={node.children.length ? !collapsed.has(s.id) : undefined}
              aria-level={node.depth + 1}
              onClick={() => onSelect(s.id)}
              className={cn("grid h-8 cursor-pointer grid-cols-[minmax(220px,38%)_1fr] text-sm", selected ? "bg-accent-soft" : "hover:bg-panel-2")}
            >
              <div className="flex min-w-0 items-center gap-1.5 pr-2" style={{ paddingLeft: 8 + node.depth * 16 }}>
                {node.children.length ? (
                  <button
                    type="button"
                    tabIndex={-1}
                    aria-label={collapsed.has(s.id) ? "Expand" : "Collapse"}
                    onClick={(e) => {
                      e.stopPropagation();
                      toggle(s.id);
                    }}
                    className="flex size-4 shrink-0 cursor-pointer items-center justify-center rounded text-subtle hover:bg-line"
                  >
                    <ChevronRight className={cn("size-3 transition-transform", !collapsed.has(s.id) && "rotate-90")} />
                  </button>
                ) : (
                  <span className="size-4 shrink-0" />
                )}
                <span className="size-2 shrink-0 rounded-sm" style={{ background: color }} aria-hidden />
                <span className={cn("truncate", failed && "text-crit")}>{s.name}</span>
                {failed && <XCircle className="size-3.5 shrink-0 text-crit" aria-label="Failed" />}
                <span className="ml-auto pl-2 font-mono text-2xs text-subtle tabular-nums">{ms(dur)}</span>
              </div>
              <div className="relative border-l border-line">
                {ticks.slice(1).map((t) => (
                  <span key={t} className="absolute inset-y-0 w-px bg-line/60" style={{ left: `${(t / total) * 96 + 2}%` }} aria-hidden />
                ))}
                <span
                  className={cn("waterfall-bar absolute top-2 h-4 rounded-[3px]", failed && "ring-2 ring-crit ring-offset-1 ring-offset-panel")}
                  style={{ left: `${left}%`, width: `${width}%`, background: color, color, opacity: selected ? 1 : 0.85 }}
                  title={`${s.name}: ${ms(dur)} starting at +${ms(start)}`}
                />
                {s.time_to_first_token_ms != null && dur > 0 && (
                  <span
                    className="absolute top-1.5 h-5 w-0.5 rounded bg-fg"
                    style={{ left: `${left + Math.min(width, (s.time_to_first_token_ms / total) * 96)}%` }}
                    title={`First token after ${ms(s.time_to_first_token_ms)}`}
                    aria-hidden
                  />
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line px-3 py-2 text-2xs text-muted">
        {types.map((t) => (
          <span key={t} className="flex items-center gap-1.5">
            <span className="size-2 rounded-sm" style={{ background: spanColor(t) }} aria-hidden />
            {t}
          </span>
        ))}
        <span className="flex items-center gap-1.5">
          <span className="h-3 w-0.5 rounded bg-fg" aria-hidden /> first token
        </span>
        <span className="ml-auto hidden text-subtle sm:inline">↑↓ select · ←→ collapse</span>
      </div>
    </div>
  );
}
