"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Download, FilterX, ListTree, Search } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader, StatusBadge, toastError } from "@/components/common";
import { type Column, DataTable, type SortingState } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/form";
import { Menu, MenuContent, MenuItem, MenuTrigger, Select } from "@/components/ui/overlays";
import { Badge, Panel } from "@/components/ui/primitives";
import { downloadFile, get } from "@/lib/api/client";
import type { CursorPage, TraceFacets, TraceSummary } from "@/lib/api/types";
import { ago, compact, ms, num, usd } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

const SORTABLE: Record<string, string> = { start_time: "start_time", duration_ms: "duration_ms", total_tokens: "total_tokens", estimated_cost: "estimated_cost" };

const columns: Column<TraceSummary>[] = [
  { id: "status", header: "Status", enableSorting: false, cell: ({ row }) => <StatusBadge status={row.original.status} />, meta: { width: 96 } },
  {
    id: "name",
    header: "Trace",
    enableSorting: false,
    cell: ({ row }) => (
      <div className="min-w-0 max-w-[28rem]">
        <p className="truncate font-medium">{row.original.name}</p>
        <p className="truncate font-mono text-2xs text-subtle">
          {row.original.trace_identifier}
          {row.original.user_identifier ? ` · ${row.original.user_identifier}` : ""}
        </p>
      </div>
    ),
  },
  {
    id: "model",
    header: "Model",
    enableSorting: false,
    cell: ({ row }) =>
      row.original.primary_model ? (
        <span className="text-sm">
          {row.original.primary_model}
          <span className="block text-2xs text-subtle">{row.original.primary_provider}</span>
        </span>
      ) : (
        <span className="text-subtle">—</span>
      ),
  },
  {
    id: "environment",
    header: "Env",
    enableSorting: false,
    cell: ({ row }) => (
      <span className="flex flex-wrap items-center gap-1">
        <Badge tone="outline">{row.original.environment}</Badge>
        {row.original.is_demo && <Badge tone="neutral">demo</Badge>}
      </span>
    ),
  },
  { id: "duration_ms", accessorKey: "duration_ms", header: "Duration", cell: ({ row }) => <Mono>{ms(row.original.duration_ms)}</Mono>, meta: { align: "right" } },
  {
    id: "total_tokens",
    accessorKey: "total_tokens",
    header: "Tokens",
    cell: ({ row }) => <Mono>{compact(row.original.total_tokens)}</Mono>,
    meta: { align: "right" },
  },
  { id: "estimated_cost", accessorKey: "estimated_cost", header: "Est. cost", cell: ({ row }) => <Mono>{usd(row.original.estimated_cost)}</Mono>, meta: { align: "right" } },
  {
    id: "spans",
    header: "Spans",
    enableSorting: false,
    cell: ({ row }) => (
      <Mono>
        {row.original.span_count}
        {row.original.error_count > 0 && <span className="text-crit"> · {row.original.error_count} err</span>}
      </Mono>
    ),
    meta: { align: "right" },
  },
  {
    id: "start_time",
    accessorKey: "start_time",
    header: "Started",
    cell: ({ row }) => (
      <span className="text-xs whitespace-nowrap text-muted" title={new Date(row.original.start_time).toLocaleString()}>
        {ago(row.original.start_time)}
      </span>
    ),
    meta: { align: "right" },
  },
];

function TracesExplorer() {
  const { scope } = useWorkspace();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [search, setSearch] = React.useState(params.get("q") ?? "");

  const filters = {
    q: params.get("q") ?? undefined,
    status: params.get("status") ?? undefined,
    model: params.get("model") ?? undefined,
    provider: params.get("provider") ?? undefined,
    tag: params.get("tag") ?? undefined,
    session_id: params.get("session_id") ?? undefined,
    min_latency_ms: params.get("min_latency_ms") ?? undefined,
    min_cost: params.get("min_cost") ?? undefined,
    source: params.get("source") ?? undefined,
  };
  const sortField = SORTABLE[params.get("sort") ?? ""] ?? "start_time";
  const direction = params.get("direction") === "asc" ? "asc" : "desc";
  const active = Object.entries(filters).filter(([, v]) => v);

  const setParam = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    router.replace(`${pathname}${next.size ? `?${next}` : ""}`, { scroll: false });
  };

  React.useEffect(() => {
    const t = setTimeout(() => {
      if ((params.get("q") ?? "") !== search.trim()) setParam({ q: search.trim() || null });
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  const facets = useQuery({ queryKey: useProjectKey("facets"), queryFn: () => get<TraceFacets>("/traces/facets"), staleTime: 60_000 });
  const query = { ...scope, ...filters, sort: sortField, direction };
  const traces = useInfiniteQuery({
    queryKey: useProjectKey("traces", query),
    queryFn: ({ pageParam }) => get<CursorPage<TraceSummary>>("/traces", { ...query, limit: 50, cursor: pageParam ?? undefined }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  });
  const rows = React.useMemo(() => traces.data?.pages.flatMap((p) => p.items) ?? [], [traces.data]);
  const total = traces.data?.pages[0]?.total;
  const sorting: SortingState = [{ id: sortField, desc: direction === "desc" }];

  const facetSelect = (key: "model" | "provider" | "tag", label: string, options: string[] | undefined) => (
    <Select
      ariaLabel={label}
      value={filters[key] ?? "__any"}
      onValueChange={(v) => setParam({ [key]: v === "__any" ? null : v })}
      className="w-40"
      options={[{ value: "__any", label: `Any ${label.toLowerCase()}` }, ...(options ?? []).map((o) => ({ value: o, label: o }))]}
    />
  );

  return (
    <>
      <PageHeader
        title="Traces"
        description="Every request your applications sent, with nested spans, tokens, latency and estimated cost."
        actions={
          <Menu>
            <MenuTrigger asChild>
              <Button>
                <Download /> Export
              </Button>
            </MenuTrigger>
            <MenuContent>
              {(["csv", "jsonl"] as const).map((format) => (
                <MenuItem
                  key={format}
                  onSelect={() => downloadFile("/traces/export", { ...scope, ...filters, format }, `traces.${format}`).catch((e) => toastError(e, "Export failed"))}
                >
                  {format === "csv" ? "CSV (filtered rows)" : "JSON Lines (filtered rows)"}
                </MenuItem>
              ))}
            </MenuContent>
          </Menu>
        }
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-sm">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search trace id, name, user, session, span…"
            className="pl-8"
            aria-label="Search traces"
          />
        </div>
        <Select
          ariaLabel="Status"
          value={filters.status ?? "__any"}
          onValueChange={(v) => setParam({ status: v === "__any" ? null : v })}
          className="w-32"
          options={[
            { value: "__any", label: "Any status" },
            { value: "ok", label: "OK" },
            { value: "error", label: "Error" },
            { value: "running", label: "Running" },
          ]}
        />
        {facetSelect("model", "Model", facets.data?.models)}
        {facetSelect("provider", "Provider", facets.data?.providers)}
        {facetSelect("tag", "Tag", facets.data?.tags)}
        <Select
          ariaLabel="Minimum latency"
          value={filters.min_latency_ms ?? "__any"}
          onValueChange={(v) => setParam({ min_latency_ms: v === "__any" ? null : v })}
          className="w-36"
          options={[
            { value: "__any", label: "Any latency" },
            { value: "1000", label: "≥ 1 s" },
            { value: "3000", label: "≥ 3 s" },
            { value: "5000", label: "≥ 5 s" },
            { value: "10000", label: "≥ 10 s" },
          ]}
        />
        {active.length > 0 && (
          <Button
            variant="ghost"
            onClick={() => {
              setSearch("");
              router.replace(pathname);
            }}
          >
            <FilterX /> Clear filters
          </Button>
        )}
        <span className="ml-auto text-xs text-subtle tabular-nums" aria-live="polite">
          {total !== undefined && total !== null ? `${num(total)} trace${total === 1 ? "" : "s"}` : ""}
        </span>
      </div>

      <Panel>
        {traces.isLoading ? (
          <LoadingRows rows={10} />
        ) : traces.isError ? (
          <ErrorState error={traces.error} onRetry={() => traces.refetch()} />
        ) : !rows.length ? (
          active.length ? (
            <EmptyState icon={FilterX} title="No traces match these filters" description="Widen the time range in the top bar or clear filters." />
          ) : (
            <EmptyState
              icon={ListTree}
              title="No traces yet"
              description={
                <>
                  Send traces with the Python SDK (<code className="font-mono">pip install -e ./llminsight-sdk</code>), the REST API, or any OpenTelemetry exporter pointed at{" "}
                  <code className="font-mono">/api/v1/otel/v1/traces</code>.
                </>
              }
            />
          )
        ) : (
          <>
            <DataTable
              columns={columns}
              data={rows}
              getRowId={(r) => r.id}
              rowHref={(r) => `/traces/${r.id}`}
              manualSorting
              sorting={sorting}
              onSortingChange={(s) => {
                const first = s[0];
                setParam(first ? { sort: first.id, direction: first.desc ? "desc" : "asc" } : { sort: null, direction: null });
              }}
              caption="Traces"
            />
            {traces.hasNextPage && (
              <div className="flex justify-center border-t border-line p-3">
                <Button onClick={() => traces.fetchNextPage()} loading={traces.isFetchingNextPage}>
                  Load more
                </Button>
              </div>
            )}
          </>
        )}
      </Panel>
    </>
  );
}

export default function TracesPage() {
  return (
    <React.Suspense fallback={<LoadingRows rows={10} />}>
      <TracesExplorer />
    </React.Suspense>
  );
}
