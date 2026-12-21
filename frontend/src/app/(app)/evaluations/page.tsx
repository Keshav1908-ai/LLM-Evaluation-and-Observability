"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { FlaskConical, Plus, Search } from "lucide-react";
import Link from "next/link";
import * as React from "react";

import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader, SimulatedBadge, StatusBadge } from "@/components/common";
import { DataTable, type Column } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/form";
import { Select } from "@/components/ui/overlays";
import { Badge, Panel, Progress } from "@/components/ui/primitives";
import { get } from "@/lib/api/client";
import type { Evaluation, Page } from "@/lib/api/types";
import { ago, metricLabel, num, score } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

type Headline = Record<string, { label: string; metrics: Record<string, number | null>; latency_p50: number | null; cost_total: number | null; failure_rate: number }>;

export default function EvaluationsPage() {
  const { can } = useWorkspace();
  const [q, setQ] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  const [status, setStatus] = React.useState("all");
  const [page, setPage] = React.useState(1);
  React.useEffect(() => {
    const t = setTimeout(() => {
      setDebounced(q.trim());
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  const query = { q: debounced || undefined, status: status === "all" ? undefined : status, page, page_size: 25 };
  const runs = useQuery({
    queryKey: useProjectKey("evaluations", query),
    queryFn: () => get<Page<Evaluation>>("/evaluations", query),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "running" || r.status === "queued") ? 2000 : false),
  });
  const pages = runs.data ? Math.max(1, Math.ceil(runs.data.total / runs.data.page_size)) : 1;

  const columns: Column<Evaluation>[] = [
    {
      accessorKey: "status",
      header: "Status",
      meta: { width: 150 },
      cell: ({ row }) => {
        const r = row.original;
        if (r.status === "running" || r.status === "queued") {
          const done = r.completed_items + r.failed_items;
          return (
            <span className="block w-28">
              <StatusBadge status={r.status} />
              <Progress value={r.total_items ? (done / r.total_items) * 100 : 0} className="mt-1.5" />
              <span className="text-2xs text-subtle tabular-nums">
                {done}/{r.total_items}
              </span>
            </span>
          );
        }
        return <StatusBadge status={r.status} />;
      },
    },
    {
      accessorKey: "name",
      header: "Run",
      cell: ({ row }) => (
        <span className="block min-w-0">
          <span className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium">{row.original.name}</span>
            {row.original.is_simulated && <SimulatedBadge />}
            {row.original.regressed && <Badge tone="crit">regressed</Badge>}
          </span>
          <span className="text-xs text-subtle">
            {row.original.dataset_name ?? "deleted dataset"}
            {row.original.dataset_version ? ` v${row.original.dataset_version}` : ""} · {num(row.original.total_items)} executions
          </span>
        </span>
      ),
    },
    {
      id: "variants",
      header: "Variants",
      cell: ({ row }) => (
        <span className="block max-w-64 text-xs">
          {row.original.variants.slice(0, 3).map((v) => (
            <span key={String(v.key)} className="block truncate">
              {String(v.label)}
            </span>
          ))}
          {row.original.variants.length > 3 && <span className="text-subtle">+{row.original.variants.length - 3} more</span>}
        </span>
      ),
    },
    {
      id: "scores",
      header: "Best mean scores",
      cell: ({ row }) => {
        const h = (row.original.headline ?? {}) as Headline;
        const metrics = row.original.metrics.map((m) => String(m.name)).slice(0, 3);
        if (!Object.keys(h).length) return <span className="text-xs text-subtle">—</span>;
        return (
          <span className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs">
            {metrics.map((m) => {
              const best = Math.max(...Object.values(h).map((v) => v.metrics[m] ?? -1));
              return (
                <span key={m} className="whitespace-nowrap">
                  <span className="text-subtle">{metricLabel(m)}</span> <Mono>{best >= 0 ? score(best) : "—"}</Mono>
                </span>
              );
            })}
            {row.original.metrics.length > 3 && <span className="text-subtle">+{row.original.metrics.length - 3}</span>}
          </span>
        );
      },
    },
    { accessorKey: "created_at", header: "Created", meta: { align: "right" }, cell: ({ row }) => <span className="text-xs text-subtle">{ago(row.original.created_at)}<span className="block">{row.original.created_by_email}</span></span> },
  ];

  return (
    <>
      <PageHeader
        title="Evaluations"
        description="Run prompts and models over a dataset and score every output with deterministic metrics or an LLM judge."
        actions={
          can("evals:run") && (
            <Button variant="primary" asChild>
              <Link href="/evaluations/new">
                <Plus /> New evaluation
              </Link>
            </Button>
          )
        }
      />
      <Panel>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <div className="relative w-full max-w-xs">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search runs" className="pl-8" aria-label="Search runs" />
          </div>
          <Select
            ariaLabel="Status"
            value={status}
            onValueChange={(v) => {
              setStatus(v);
              setPage(1);
            }}
            className="w-36"
            options={[
              { value: "all", label: "Any status" },
              { value: "running", label: "Running" },
              { value: "queued", label: "Queued" },
              { value: "completed", label: "Completed" },
              { value: "failed", label: "Failed" },
              { value: "cancelled", label: "Cancelled" },
            ]}
          />
          {runs.data && <span className="ml-auto text-xs text-subtle">{num(runs.data.total)} runs</span>}
        </div>
        {runs.isLoading ? (
          <LoadingRows rows={6} />
        ) : runs.isError ? (
          <ErrorState error={runs.error} onRetry={() => runs.refetch()} />
        ) : !runs.data?.items.length ? (
          <EmptyState
            icon={FlaskConical}
            title={debounced || status !== "all" ? "No runs match" : "No evaluation runs yet"}
            description={debounced || status !== "all" ? "Try another search or status." : "Pick a dataset, the prompts and models to test, and the metrics to score them with."}
            action={
              can("evals:run") && !debounced && status === "all" ? (
                <Button variant="primary" asChild>
                  <Link href="/evaluations/new">
                    <Plus /> New evaluation
                  </Link>
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable columns={columns} data={runs.data.items} getRowId={(r) => r.id} rowHref={(r) => `/evaluations/${r.id}`} />
        )}
        {pages > 1 && (
          <div className="flex items-center justify-end gap-2 border-t border-line px-4 py-2 text-xs text-subtle">
            Page {page} of {pages}
            <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </Button>
            <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </div>
        )}
      </Panel>
    </>
  );
}
