"use client";

import { useQuery } from "@tanstack/react-query";
import { Database, Search, Upload } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader } from "@/components/common";
import { DataTable, type Column } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/form";
import { ImportDialog } from "@/components/import-dataset-dialog";
import { Badge, Panel, Skeleton } from "@/components/ui/primitives";
import { get } from "@/lib/api/client";
import type { Dataset } from "@/lib/api/types";
import { ago, num, pct } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

export default function DatasetsPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <Datasets />
    </React.Suspense>
  );
}

function Datasets() {
  const { can } = useWorkspace();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [q, setQ] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  React.useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 250);
    return () => clearTimeout(t);
  }, [q]);
  const datasets = useQuery({ queryKey: useProjectKey("datasets", debounced), queryFn: () => get<Dataset[]>("/datasets", { q: debounced || undefined }) });
  const importing = params.get("import") === "1";
  const setImporting = (v: boolean) => router.replace(v ? `${pathname}?import=1` : pathname, { scroll: false });

  const columns: Column<Dataset>[] = [
    {
      accessorKey: "name",
      header: "Dataset",
      cell: ({ row }) => (
        <span className="block min-w-0">
          <span className="block font-medium">{row.original.name}</span>
          {row.original.description && <span className="line-clamp-1 max-w-lg text-xs text-subtle">{row.original.description}</span>}
        </span>
      ),
    },
    { accessorKey: "latest_version_number", header: "Version", cell: ({ getValue }) => <Badge>v{getValue() as number}</Badge> },
    { accessorKey: "record_count", header: "Records", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{num(getValue() as number)}</Mono> },
    {
      accessorKey: "valid_count",
      header: "Valid",
      meta: { align: "right" },
      cell: ({ row }) => {
        const { valid_count: v, record_count: n } = row.original;
        return <Mono className={v < n ? "text-warn" : undefined}>{n ? pct(v / n, 0) : "—"}</Mono>;
      },
    },
    {
      accessorKey: "tags",
      header: "Tags",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="flex flex-wrap gap-1">
          {row.original.tags.map((t) => (
            <Badge key={t}>{t}</Badge>
          ))}
        </span>
      ),
    },
    { accessorKey: "updated_at", header: "Updated", meta: { align: "right" }, cell: ({ getValue }) => <span className="text-xs text-subtle">{ago(getValue() as string)}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Datasets"
        description="Test cases for evaluations: inputs, expected outputs and reference context. Every change creates a new immutable version."
        actions={
          can("datasets:write") && (
            <Button variant="primary" onClick={() => setImporting(true)}>
              <Upload /> Import dataset
            </Button>
          )
        }
      />
      <Panel>
        <div className="border-b border-line px-4 py-3">
          <div className="relative max-w-xs">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search datasets" className="pl-8" aria-label="Search datasets" />
          </div>
        </div>
        {datasets.isLoading ? (
          <LoadingRows rows={5} />
        ) : datasets.isError ? (
          <ErrorState error={datasets.error} onRetry={() => datasets.refetch()} />
        ) : !datasets.data?.length ? (
          <EmptyState
            icon={Database}
            title={debounced ? "No datasets match" : "No datasets yet"}
            description={debounced ? "Try another search." : "Import a CSV, JSON or JSONL file with an input column, plus expected_output or reference_context for reference-based metrics."}
            action={
              !debounced && can("datasets:write") ? (
                <Button variant="primary" onClick={() => setImporting(true)}>
                  <Upload /> Import dataset
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable columns={columns} data={datasets.data} getRowId={(d) => d.id} rowHref={(d) => `/datasets/${d.id}`} />
        )}
      </Panel>
      {importing && <ImportDialog datasets={datasets.data ?? []} onClose={() => setImporting(false)} />}
    </>
  );
}
