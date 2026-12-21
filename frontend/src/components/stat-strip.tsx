import { ArrowDownRight, ArrowUpRight } from "lucide-react";
import * as React from "react";

import { Skeleton, Tip } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

export interface Stat {
  label: string;
  value: React.ReactNode;
  hint?: React.ReactNode;
  /** Fractional change vs the previous window. */
  delta?: number | null;
  /** Whether an increase is good (requests) or bad (latency, errors, cost). */
  higherIsBetter?: boolean;
  tooltip?: string;
  tag?: React.ReactNode;
}

/** A single hairline-divided strip of figures, not a row of cards. */
export function StatStrip({ stats, loading, className }: { stats: Stat[]; loading?: boolean; className?: string }) {
  return (
    <div className={cn("grid grid-cols-2 overflow-hidden rounded-lg border border-line bg-panel sm:grid-cols-4 xl:grid-cols-8", className)}>
      {stats.map((s, i) => (
        <div key={s.label} className={cn("border-line px-4 py-3", i > 0 && "border-l", "max-sm:[&:nth-child(odd)]:border-l-0 max-sm:border-t sm:max-xl:[&:nth-child(4n+1)]:border-l-0 sm:max-xl:[&:nth-child(n+5)]:border-t")}>
          <div className="flex items-center gap-1.5">
            {s.tooltip ? (
              <Tip content={s.tooltip}>
                <p className="cursor-help text-xs text-subtle underline decoration-line-strong decoration-dotted underline-offset-4">{s.label}</p>
              </Tip>
            ) : (
              <p className="text-xs text-subtle">{s.label}</p>
            )}
          </div>
          {loading ? (
            <Skeleton className="mt-2 h-6 w-20" />
          ) : (
            <p className="mt-1 text-xl font-semibold tracking-tight tabular-nums">{s.value}</p>
          )}
          <div className="mt-0.5 flex h-5 items-center gap-1.5 text-2xs text-subtle">
            {s.delta !== undefined && s.delta !== null && !loading && <Delta value={s.delta} higherIsBetter={s.higherIsBetter} />}
            <span className="truncate">{s.hint}</span>
            {s.tag}
          </div>
        </div>
      ))}
    </div>
  );
}

function Delta({ value, higherIsBetter }: { value: number; higherIsBetter?: boolean }) {
  if (!Number.isFinite(value) || Math.abs(value) < 0.0005) return <span>no change</span>;
  const up = value > 0;
  const good = higherIsBetter ? up : !up;
  const Icon = up ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={cn("inline-flex items-center gap-0.5 font-medium", good ? "text-good" : "text-crit")} aria-label={`${up ? "up" : "down"} ${Math.abs(value * 100).toFixed(1)} percent vs previous period`}>
      <Icon className="size-3" aria-hidden />
      {Math.abs(value * 100).toFixed(1)}%
    </span>
  );
}
