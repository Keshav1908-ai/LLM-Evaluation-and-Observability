"use client";

import { Table2, LineChart as LineIcon } from "lucide-react";
import * as React from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { cn } from "@/lib/utils";

export interface SeriesDef {
  key: string;
  label: string;
  color: string;
  /** Dashed reference series (e.g. a threshold). */
  dashed?: boolean;
}

const AXIS = { stroke: "var(--chart-axis)", fontSize: 11, tickLine: false, axisLine: false } as const;

function TooltipBox({
  active,
  payload,
  label,
  series,
  format,
  labelFormat,
}: {
  active?: boolean;
  payload?: { dataKey?: string | number; value?: number | null }[];
  label?: string;
  series: SeriesDef[];
  format: (v: number | null | undefined) => string;
  labelFormat?: (l: string) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="min-w-40 rounded-md border border-line bg-panel-2 px-3 py-2 text-xs shadow-[var(--shadow-pop)]">
      <p className="mb-1.5 font-medium text-fg">{labelFormat ? labelFormat(String(label)) : label}</p>
      {series.map((s) => {
        const p = payload.find((x) => x.dataKey === s.key);
        return (
          <div key={s.key} className="flex items-center gap-2 py-0.5">
            <span className="h-0.5 w-3 rounded-full" style={{ background: s.color }} aria-hidden />
            <span className="text-muted">{s.label}</span>
            <span className="ml-auto pl-4 font-medium text-fg tabular-nums">{format(p?.value ?? null)}</span>
          </div>
        );
      })}
    </div>
  );
}

export function Legend({ series, className }: { series: SeriesDef[]; className?: string }) {
  if (series.length < 2) return null;
  return (
    <ul className={cn("flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted", className)}>
      {series.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className={cn("h-0.5 w-3.5 rounded-full", s.dashed && "border-t-2 border-dashed bg-transparent")} style={s.dashed ? { borderColor: s.color } : { background: s.color }} aria-hidden />
          {s.label}
        </li>
      ))}
    </ul>
  );
}

/** A chart with a chart/table toggle so values are never available by color or hover alone. */
export function ChartFrame({
  title,
  description,
  series,
  data,
  xKey,
  xFormat,
  format,
  height = 220,
  children,
  actions,
  className,
}: {
  title: string;
  description?: React.ReactNode;
  series: SeriesDef[];
  data: Record<string, unknown>[];
  xKey: string;
  xFormat: (v: string) => string;
  format: (v: number | null | undefined) => string;
  height?: number;
  children: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  const [table, setTable] = React.useState(false);
  return (
    <section className={cn("rounded-lg border border-line bg-panel", className)} aria-label={title}>
      <header className="flex items-start justify-between gap-3 px-4 pt-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">{title}</h3>
          {description && <p className="mt-0.5 text-xs text-subtle">{description}</p>}
        </div>
        <div className="flex items-center gap-1">
          {actions}
          <button
            type="button"
            onClick={() => setTable((t) => !t)}
            className="flex size-7 cursor-pointer items-center justify-center rounded-md text-subtle hover:bg-panel-2 hover:text-fg"
            aria-label={table ? "Show chart" : "Show data table"}
            aria-pressed={table}
          >
            {table ? <LineIcon className="size-3.5" /> : <Table2 className="size-3.5" />}
          </button>
        </div>
      </header>
      <div className="px-4 pt-2">
        <Legend series={series} />
      </div>
      <div className="px-2 pt-2 pb-3" style={{ height: table ? undefined : height }}>
        {table ? (
          <div className="max-h-72 overflow-auto px-2">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-panel">
                <tr className="border-b border-line text-subtle">
                  <th className="py-1.5 text-left font-medium">Time</th>
                  {series.map((s) => (
                    <th key={s.key} className="py-1.5 text-right font-medium">
                      {s.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.map((row, i) => (
                  <tr key={i} className="border-b border-line last:border-0">
                    <td className="py-1 text-muted">{xFormat(String(row[xKey]))}</td>
                    {series.map((s) => (
                      <td key={s.key} className="py-1 text-right tabular-nums">
                        {format(row[s.key] as number | null)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}

export function TimeLines({
  data,
  xKey,
  series,
  format,
  xFormat,
  yDomain,
  area,
  dots,
}: {
  data: Record<string, unknown>[];
  xKey: string;
  series: SeriesDef[];
  format: (v: number | null | undefined) => string;
  xFormat: (v: string) => string;
  yDomain?: [number | "auto", number | "auto"];
  area?: boolean;
  /** Draw a marker on every point (for sparse, discrete x values such as evaluation runs). */
  dots?: boolean;
}) {
  const Chart = area ? AreaChart : LineChart;
  return (
    <ResponsiveContainer width="100%" height="100%">
      <Chart data={data} margin={{ top: 6, right: 12, bottom: 0, left: 4 }}>
        <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
        <XAxis dataKey={xKey} tickFormatter={xFormat} {...AXIS} minTickGap={28} dy={6} />
        <YAxis tickFormatter={(v) => format(v)} {...AXIS} width={56} domain={yDomain} />
        <Tooltip
          cursor={{ stroke: "var(--line-strong)", strokeWidth: 1 }}
          content={(p) => <TooltipBox {...(p as object)} series={series} format={format} labelFormat={xFormat} />}
          isAnimationActive={false}
        />
        {series.map((s) =>
          area ? (
            <Area
              key={s.key}
              type="monotone"
              dataKey={s.key}
              stroke={s.color}
              strokeWidth={2}
              fill={s.color}
              fillOpacity={0.12}
              dot={false}
              activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--panel)" }}
              connectNulls
              isAnimationActive={false}
            />
          ) : (
            <Line
              key={s.key}
              type="monotone"
              dataKey={s.key}
              stroke={s.color}
              strokeWidth={2}
              strokeDasharray={s.dashed ? "4 4" : undefined}
              dot={dots ? { r: 4, strokeWidth: 2, stroke: "var(--panel)", fill: s.color } : false}
              activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--panel)" }}
              connectNulls
              isAnimationActive={false}
            />
          ),
        )}
      </Chart>
    </ResponsiveContainer>
  );
}

/** Stacked or grouped bars over time (2px surface gap between stacked segments). */
export function TimeBars({
  data,
  xKey,
  series,
  format,
  xFormat,
  stacked = true,
}: {
  data: Record<string, unknown>[];
  xKey: string;
  series: SeriesDef[];
  format: (v: number | null | undefined) => string;
  xFormat: (v: string) => string;
  stacked?: boolean;
}) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={data} margin={{ top: 6, right: 12, bottom: 0, left: 4 }} barCategoryGap="22%">
        <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
        <XAxis dataKey={xKey} tickFormatter={xFormat} {...AXIS} minTickGap={28} dy={6} />
        <YAxis tickFormatter={(v) => format(v)} {...AXIS} width={56} />
        <Tooltip cursor={{ fill: "var(--panel-2)" }} content={(p) => <TooltipBox {...(p as object)} series={series} format={format} labelFormat={xFormat} />} isAnimationActive={false} />
        {series.map((s, i) => (
          <Bar
            key={s.key}
            dataKey={s.key}
            stackId={stacked ? "a" : undefined}
            fill={s.color}
            stroke="var(--panel)"
            strokeWidth={stacked ? 1 : 0}
            radius={!stacked || i === series.length - 1 ? [3, 3, 0, 0] : 0}
            maxBarSize={28}
            isAnimationActive={false}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

/**
 * Ranked horizontal bars as HTML (crisper than SVG for labels): label left, value right, bar between.
 * One series, so one color; values are always printed.
 */
export function BarList({
  rows,
  format,
  color = "var(--s1)",
  secondary,
  empty = "No data in this window.",
  onSelect,
  stacked,
}: {
  rows: { key: string; value: number; label?: React.ReactNode; hint?: string }[];
  format: (v: number) => string;
  color?: string;
  secondary?: (key: string) => React.ReactNode;
  empty?: string;
  onSelect?: (key: string) => void;
  /** Label and value on one line with the bar underneath: for narrow columns. */
  stacked?: boolean;
}) {
  const max = Math.max(...rows.map((r) => r.value), 0);
  if (!rows.length) return <p className="py-6 text-center text-sm text-subtle">{empty}</p>;
  return (
    <ul className="space-y-1.5">
      {rows.map((r) => {
        const Comp = onSelect ? "button" : "div";
        return (
          <li key={r.key}>
            <Comp
              type={onSelect ? "button" : undefined}
              onClick={onSelect ? () => onSelect(r.key) : undefined}
              title={r.hint}
              className={cn(
                "group grid w-full items-center rounded text-left text-sm",
                stacked ? "grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1" : "grid-cols-[minmax(0,10rem)_minmax(3rem,1fr)_auto] gap-3",
                onSelect && "cursor-pointer hover:bg-panel-2",
              )}
            >
              <span className="truncate text-muted">{r.label ?? r.key}</span>
              <span className={cn("h-2 rounded-full bg-sunken", stacked && "order-last col-span-2")}>
                <span className="block h-2 rounded-full" style={{ width: `${max ? Math.max(1.5, (r.value / max) * 100) : 0}%`, background: color }} />
              </span>
              <span className="min-w-16 text-right tabular-nums">
                {format(r.value)}
                {secondary && <span className="ml-2 text-xs text-subtle">{secondary(r.key)}</span>}
              </span>
            </Comp>
          </li>
        );
      })}
    </ul>
  );
}

/** "1000-2000 ms" → "1–2 s": shorter bucket labels so the axis stays readable. */
function shortBucket(label: string): string {
  const m = /^([<>≥≤]?)\s*(\d+)(?:\s*-\s*(\d+))?\s*ms$/.exec(label.trim());
  if (!m) return label;
  const [, op, a, b] = m;
  const big = Number(b ?? a) >= 1000;
  const f = (n: string) => (big ? String(Number(n) / 1000) : n);
  return `${op}${f(a)}${b ? `–${f(b)}` : ""} ${big ? "s" : "ms"}`;
}

/** Histogram as columns (single series). */
export function Histogram({
  data,
  format = (v) => String(v),
  height = 180,
  color = "var(--s1)",
  unit = "traces",
}: {
  data: { bucket: string; count: number }[];
  format?: (v: number) => string;
  height?: number;
  color?: string;
  unit?: string;
}) {
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }} barCategoryGap={2}>
          <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
          <XAxis dataKey="bucket" {...AXIS} interval={0} tickFormatter={shortBucket} fontSize={10} dy={4} />
          <YAxis {...AXIS} width={36} allowDecimals={false} />
          <Tooltip
            cursor={{ fill: "var(--panel-2)" }}
            isAnimationActive={false}
            content={(p) =>
              p.active && p.payload?.length ? (
                <div className="rounded-md border border-line bg-panel-2 px-3 py-2 text-xs shadow-[var(--shadow-pop)]">
                  <p className="font-medium">{shortBucket(String(p.label))}</p>
                  <p className="text-muted tabular-nums">
                    {format(Number(p.payload[0].value))} {unit}
                  </p>
                </div>
              ) : null
            }
          />
          <Bar dataKey="count" fill={color} radius={[3, 3, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
