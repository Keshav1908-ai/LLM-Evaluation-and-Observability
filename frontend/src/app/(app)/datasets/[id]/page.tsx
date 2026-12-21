"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, Download, FlaskConical, Plus, Search, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingRows, Mono, toastError } from "@/components/common";
import { ImportDialog } from "@/components/import-dataset-dialog";
import { JsonView } from "@/components/json-view";
import { useCrumb } from "@/components/shell/app-shell";
import { StatStrip } from "@/components/stat-strip";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter, Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/overlays";
import { Badge, Panel, PanelHeader, Skeleton } from "@/components/ui/primitives";
import { ApiError, del, downloadFile, get, post } from "@/lib/api/client";
import type { DatasetDetail, DatasetRecord, DatasetVersion, Page } from "@/lib/api/types";
import { ago, inputPreview, num, pct } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

export default function DatasetPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <DatasetView />
    </React.Suspense>
  );
}

function DatasetView() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const { can } = useWorkspace();
  const ds = useQuery({ queryKey: useProjectKey("dataset", id), queryFn: () => get<DatasetDetail>(`/datasets/${id}`) });
  useCrumb(ds.data?.name ?? null);
  const [importing, setImporting] = React.useState(false);
  const [editing, setEditing] = React.useState<DatasetRecord | "new" | null>(null);

  const versionParam = params.get("v");
  const versions = ds.data?.versions ?? [];
  const version = versions.find((v) => String(v.version_number) === versionParam) ?? versions[0];
  const isLatest = version && version.version_number === ds.data?.latest_version_number;
  const setVersion = (v: number) => router.replace(`${pathname}?v=${v}`, { scroll: false });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["dataset"] });
    qc.invalidateQueries({ queryKey: ["datasets"] });
  };

  if (ds.isLoading) return <Skeleton className="h-[70vh]" />;
  if (ds.isError || !ds.data)
    return (
      <Panel>
        <ErrorState error={ds.error} onRetry={() => ds.refetch()} />
      </Panel>
    );
  const d = ds.data;
  const stats = (version?.stats ?? {}) as Record<string, number>;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link href="/datasets" className="mb-2 inline-flex items-center gap-1 text-xs text-subtle hover:text-fg">
            <ArrowLeft className="size-3" /> Datasets
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{d.name}</h1>
            {d.tags.map((t) => (
              <Badge key={t}>{t}</Badge>
            ))}
          </div>
          {d.description && <p className="mt-1 max-w-2xl text-sm text-muted">{d.description}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {can("evals:run") && version && (
            <Button variant="primary" asChild>
              <Link href={`/evaluations/new?dataset=${d.id}&version=${version.version_number}`}>
                <FlaskConical /> Evaluate
              </Link>
            </Button>
          )}
          {version && (
            <Menu>
              <MenuTrigger asChild>
                <Button variant="secondary">
                  <Download /> Export
                </Button>
              </MenuTrigger>
              <MenuContent>
                {(["jsonl", "csv"] as const).map((f) => (
                  <MenuItem key={f} onSelect={() => downloadFile(`/datasets/${d.id}/export`, { version: version.version_number, format: f }, `${d.name}-v${version.version_number}.${f}`).catch((e) => toastError(e))}>
                    v{version.version_number} as {f.toUpperCase()}
                  </MenuItem>
                ))}
              </MenuContent>
            </Menu>
          )}
          {can("datasets:write") && (
            <Button variant="secondary" onClick={() => setImporting(true)}>
              <Upload /> Import version
            </Button>
          )}
          {can("datasets:delete") && (
            <Confirm
              trigger={
                <Button variant="danger-ghost" size="icon" aria-label="Delete dataset">
                  <Trash2 />
                </Button>
              }
              title={`Delete “${d.name}”?`}
              description="All versions and records are deleted. Datasets used by evaluation runs can't be deleted; the API will refuse."
              confirmLabel="Delete dataset"
              onConfirm={async () => {
                try {
                  await del(`/datasets/${d.id}`);
                  toast.success("Dataset deleted");
                  qc.invalidateQueries({ queryKey: ["datasets"] });
                  router.push("/datasets");
                } catch (e) {
                  toastError(e);
                }
              }}
            />
          )}
        </div>
      </div>

      {!version ? (
        <Panel>
          <EmptyState title="This dataset has no records yet" description="Import a file or add records to create the first version." action={can("datasets:write") ? <Button variant="primary" onClick={() => setImporting(true)}>Import records</Button> : undefined} />
        </Panel>
      ) : (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_280px]">
          <div className="min-w-0 space-y-4">
            <StatStrip
              className="xl:grid-cols-5"
              stats={[
                { label: "Records", value: num(stats.total ?? version.record_count) },
                { label: "Valid", value: stats.total ? pct((stats.valid ?? 0) / stats.total, 0) : "—", hint: stats.invalid ? `${stats.invalid} invalid` : "all valid" },
                { label: "Expected output", value: stats.total ? pct(1 - (stats.missing_expected_output ?? 0) / stats.total, 0) : "—", tooltip: "Share of records with an expected output (needed for exact match, token F1, similarity)" },
                { label: "Reference context", value: stats.total ? pct(1 - (stats.missing_reference_context ?? 0) / stats.total, 0) : "—", tooltip: "Share of records with reference context (needed for faithfulness and retrieval metrics)" },
                { label: "Labelled", value: num(stats.with_labels) },
              ]}
            />
            <Records datasetId={d.id} version={version} editable={!!isLatest && can("datasets:write")} onEdit={setEditing} onChanged={invalidate} />
          </div>
          <Panel className="self-start">
            <PanelHeader title="Versions" description="Each import or edit creates a new version" />
            <ol>
              {versions.map((v) => (
                <li key={v.id}>
                  <button
                    type="button"
                    onClick={() => setVersion(v.version_number)}
                    aria-current={v.id === version.id}
                    className={cn("w-full cursor-pointer border-b border-line px-4 py-2.5 text-left last:border-0 hover:bg-panel-2", v.id === version.id && "bg-accent-soft")}
                  >
                    <span className="flex items-center gap-2">
                      <Badge tone={v.id === version.id ? "accent" : "neutral"}>v{v.version_number}</Badge>
                      <span className="text-xs text-muted tabular-nums">{num(v.record_count)} records</span>
                      {v.version_number === d.latest_version_number && <span className="ml-auto text-2xs text-subtle">latest</span>}
                    </span>
                    <span className="mt-1 block truncate text-xs text-subtle">{v.notes || v.source}</span>
                    <span className="block text-2xs text-subtle">
                      {v.created_by_email ?? "unknown"} · {ago(v.created_at)}
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </Panel>
        </div>
      )}

      {importing && <ImportDialog datasets={[d]} targetId={d.id} onClose={() => setImporting(false)} />}
      {editing && version && (
        <RecordDialog
          datasetId={d.id}
          version={version}
          record={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(v) => {
            invalidate();
            setVersion(v.version_number);
          }}
        />
      )}
    </>
  );
}

function Records({ datasetId, version, editable, onEdit, onChanged }: { datasetId: string; version: DatasetVersion; editable: boolean; onEdit: (r: DatasetRecord | "new") => void; onChanged: () => void }) {
  const [q, setQ] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  const [valid, setValid] = React.useState("all");
  const [page, setPage] = React.useState(1);
  const [open, setOpen] = React.useState<string | null>(null);
  React.useEffect(() => {
    const t = setTimeout(() => {
      setDebounced(q.trim());
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  const query = { version: version.version_number, q: debounced || undefined, valid: valid === "all" ? undefined : valid === "valid", page, page_size: 25 };
  const records = useQuery({
    queryKey: useProjectKey("dataset", datasetId, "records", query),
    queryFn: () => get<Page<DatasetRecord>>(`/datasets/${datasetId}/records`, query),
    placeholderData: keepPreviousData,
  });
  const remove = useMutation({
    mutationFn: (r: DatasetRecord) => post<DatasetVersion>(`/datasets/${datasetId}/versions`, { base_version: version.version_number, deletes: [r.id], notes: `Deleted record ${r.record_key}` }),
    onSuccess: (v) => {
      toast.success(`Record removed in v${v.version_number}`);
      onChanged();
    },
    onError: (e) => toastError(e),
  });
  const pages = records.data ? Math.max(1, Math.ceil(records.data.total / records.data.page_size)) : 1;

  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <div className="relative w-full max-w-xs">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search inputs and outputs" className="pl-8" aria-label="Search records" />
        </div>
        <NativeSelect
          aria-label="Validity"
          value={valid}
          onChange={(e) => {
            setValid(e.target.value);
            setPage(1);
          }}
          className="w-36"
        >
          <option value="all">All records</option>
          <option value="valid">Valid only</option>
          <option value="invalid">Invalid only</option>
        </NativeSelect>
        {records.data && <span className="text-xs text-subtle">{num(records.data.total)} records</span>}
        {editable && (
          <Button size="sm" variant="secondary" className="ml-auto" onClick={() => onEdit("new")}>
            <Plus /> Add record
          </Button>
        )}
        {!editable && <span className="ml-auto text-xs text-subtle">Viewing v{version.version_number}; edit the latest version to make changes</span>}
      </div>
      {records.isLoading ? (
        <LoadingRows rows={8} />
      ) : records.isError ? (
        <ErrorState error={records.error} onRetry={() => records.refetch()} />
      ) : !records.data?.items.length ? (
        <EmptyState title="No records match" description="Clear the search or validity filter." />
      ) : (
        <ul className={cn(records.isFetching && "opacity-70")}>
          {records.data.items.map((r) => (
            <li key={r.id} className="border-b border-line last:border-0">
              <button type="button" onClick={() => setOpen(open === r.id ? null : r.id)} aria-expanded={open === r.id} className="grid w-full cursor-pointer grid-cols-[56px_minmax(0,1fr)_minmax(0,1fr)] gap-4 px-4 py-2.5 text-left hover:bg-panel-2">
                <span className="font-mono text-xs text-subtle">
                  #{r.index + 1}
                  {!r.is_valid && <AlertCircle className="mt-1 size-3.5 text-crit" aria-label="Invalid record" />}
                </span>
                <span className="min-w-0">
                  <span className="block text-2xs text-subtle">Input</span>
                  <span className="line-clamp-2 text-sm">{inputPreview(r.input)}</span>
                </span>
                <span className="min-w-0">
                  <span className="block text-2xs text-subtle">Expected output</span>
                  <span className="line-clamp-2 text-sm text-muted">{r.expected_output ?? <span className="text-subtle">—</span>}</span>
                </span>
              </button>
              {open === r.id && (
                <div className="grid gap-4 border-t border-line bg-sunken/50 px-4 py-3 lg:grid-cols-2">
                  <div className="space-y-3">
                    <Section title="Input">
                      <JsonView value={r.input} />
                    </Section>
                    {r.validation_errors.length > 0 && (
                      <p className="rounded-md border border-crit/40 bg-crit-soft px-3 py-2 text-xs text-crit">{r.validation_errors.join("; ")}</p>
                    )}
                  </div>
                  <div className="space-y-3">
                    {r.expected_output && <Section title="Expected output"><p className="text-sm whitespace-pre-wrap">{r.expected_output}</p></Section>}
                    {r.reference_answer && <Section title="Reference answer"><p className="text-sm whitespace-pre-wrap">{r.reference_answer}</p></Section>}
                    {r.reference_context.length > 0 && (
                      <Section title={`Reference context (${r.reference_context.length})`}>
                        <ol className="space-y-1.5">
                          {r.reference_context.map((c, i) => (
                            <li key={i} className="rounded border border-line bg-panel px-2 py-1.5 text-xs">
                              {c}
                            </li>
                          ))}
                        </ol>
                      </Section>
                    )}
                    {(Object.keys(r.labels).length > 0 || Object.keys(r.metadata).length > 0) && (
                      <Section title="Labels and metadata">
                        <JsonView value={{ labels: r.labels, metadata: r.metadata }} />
                      </Section>
                    )}
                    <p className="text-2xs text-subtle">
                      Key <Mono>{r.record_key}</Mono>
                    </p>
                    {editable && (
                      <div className="flex gap-2">
                        <Button size="sm" variant="secondary" onClick={() => onEdit(r)}>
                          Edit
                        </Button>
                        <Confirm
                          trigger={
                            <Button size="sm" variant="danger-ghost">
                              Delete
                            </Button>
                          }
                          title="Delete this record?"
                          description={`A new version v${version.version_number + 1} is created without it. Earlier versions keep the record.`}
                          confirmLabel="Delete record"
                          onConfirm={() => remove.mutate(r)}
                        />
                      </div>
                    )}
                  </div>
                </div>
              )}
            </li>
          ))}
        </ul>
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
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-1 text-2xs font-medium text-subtle">{title}</h3>
      {children}
    </section>
  );
}

function RecordDialog({ datasetId, version, record, onClose, onSaved }: { datasetId: string; version: DatasetVersion; record: DatasetRecord | null; onClose: () => void; onSaved: (v: DatasetVersion) => void }) {
  const [input, setInput] = React.useState(record ? (typeof record.input === "string" ? record.input : JSON.stringify(record.input, null, 2)) : "");
  const [expected, setExpected] = React.useState(record?.expected_output ?? "");
  const [answer, setAnswer] = React.useState(record?.reference_answer ?? "");
  const [context, setContext] = React.useState((record?.reference_context ?? []).join("\n\n"));
  const [labels, setLabels] = React.useState(record && Object.keys(record.labels).length ? JSON.stringify(record.labels, null, 2) : "");
  const [notes, setNotes] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  const parseInput = (): unknown => {
    const t = input.trim();
    if (t.startsWith("{") || t.startsWith("[")) return JSON.parse(t);
    return input;
  };
  const save = useMutation({
    mutationFn: () => {
      const upsert = {
        record_id: record?.id ?? null,
        id: record?.record_key ?? null,
        input: parseInput(),
        expected_output: expected || null,
        reference_answer: answer || null,
        reference_context: context.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean),
        labels: labels.trim() ? JSON.parse(labels) : {},
        metadata: record?.metadata ?? {},
      };
      return post<DatasetVersion>(`/datasets/${datasetId}/versions`, { base_version: version.version_number, upserts: [upsert], notes: notes || (record ? `Edited record ${record.record_key}` : "Added a record") });
    },
    onSuccess: (v) => {
      toast.success(`Saved as v${v.version_number}`);
      onSaved(v);
      onClose();
    },
    onError: (e) => {
      if (e instanceof ApiError) setErrors(e.fieldErrors);
      toastError(e);
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!input.trim()) errs.input = "Input is required";
    else {
      try {
        parseInput();
      } catch {
        errs.input = "Looks like JSON but doesn't parse";
      }
    }
    if (labels.trim()) {
      try {
        const l = JSON.parse(labels);
        if (typeof l !== "object" || Array.isArray(l)) errs.labels = "Labels must be a JSON object";
      } catch {
        errs.labels = "Labels must be valid JSON";
      }
    }
    setErrors(errs);
    if (!Object.keys(errs).length) save.mutate();
  };

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={record ? `Edit record #${record.index + 1}` : "Add record"} description={`Saving creates v${version.version_number + 1}. Earlier versions are unchanged.`} wide>
        <form onSubmit={submit} noValidate className="grid gap-3">
          <Field label="Input" hint="Plain text, or a JSON object such as {&quot;question&quot;: &quot;…&quot;}" error={errors.input}>
            <Textarea value={input} onChange={(e) => setInput(e.target.value)} rows={4} className="font-mono text-xs" />
          </Field>
          <Field label="Expected output">
            <Textarea value={expected} onChange={(e) => setExpected(e.target.value)} rows={2} />
          </Field>
          <Field label="Reference context" hint="Separate passages with a blank line">
            <Textarea value={context} onChange={(e) => setContext(e.target.value)} rows={3} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Reference answer">
              <Textarea value={answer} onChange={(e) => setAnswer(e.target.value)} rows={2} />
            </Field>
            <Field label="Labels (JSON)" error={errors.labels}>
              <Textarea value={labels} onChange={(e) => setLabels(e.target.value)} rows={2} className="font-mono text-xs" placeholder='{"category": "billing"}' />
            </Field>
          </div>
          <Field label="Version note">
            <Input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Why this change" maxLength={2000} />
          </Field>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              Save as v{version.version_number + 1}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
