"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { CopyButton, ErrorState, KV, LoadingRows, Mono, StatusBadge, toastError } from "@/components/common";
import { JsonView, MessagesView } from "@/components/json-view";
import { useCrumb } from "@/components/shell/app-shell";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/form";
import { Confirm } from "@/components/ui/overlays";
import { Badge, Panel, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { Waterfall } from "@/components/waterfall";
import { del, get, post } from "@/lib/api/client";
import type { SpanDetail, TraceDetail, TraceNote } from "@/lib/api/types";
import { ago, compact, dateTime, ms, num, usd } from "@/lib/format";
import { spanColor } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

export default function TraceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useWorkspace();
  const router = useRouter();
  const qc = useQueryClient();
  const trace = useQuery({ queryKey: useProjectKey("trace", id), queryFn: () => get<TraceDetail>(`/traces/${id}`) });
  const [picked, setSelected] = React.useState<string | null>(null);
  const spans = React.useMemo(() => trace.data?.spans ?? [], [trace.data]);
  // Until the user picks a span, open the deepest failing span (the likely root cause), else the root.
  const selected = React.useMemo(() => {
    if (picked && spans.some((s) => s.id === picked)) return picked;
    if (!spans.length) return null;
    const firstError = spans.find((s) => s.status === "error" && !spans.some((c) => c.parent_span_id === s.id && c.status === "error"));
    return (firstError ?? spans.find((s) => !s.parent_span_id) ?? spans[0]).id;
  }, [picked, spans]);

  useCrumb(trace.data?.name ?? null);

  if (trace.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-16" />
        <Skeleton className="h-[60vh]" />
      </div>
    );
  }
  if (trace.isError || !trace.data) {
    return (
      <Panel>
        <ErrorState error={trace.error} onRetry={() => trace.refetch()} />
      </Panel>
    );
  }
  const t = trace.data;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link href="/traces" className="mb-2 inline-flex items-center gap-1 text-xs text-subtle hover:text-fg">
            <ArrowLeft className="size-3" /> Traces
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="truncate text-xl font-semibold tracking-tight">{t.name}</h1>
            <StatusBadge status={t.status} />
            <Badge tone="outline">{t.environment}</Badge>
            {t.is_demo && <Badge>synthetic demo</Badge>}
            {t.tags.map((tag) => (
              <Badge key={tag} tone="accent">
                {tag}
              </Badge>
            ))}
          </div>
          <div className="mt-1 flex items-center gap-1 font-mono text-xs text-subtle">
            {t.trace_identifier}
            <CopyButton value={t.trace_identifier} label="Copy trace id" />
            <span className="font-sans">· {dateTime(t.start_time)} · source {t.source}</span>
          </div>
        </div>
        {can("traces:delete") && (
          <Confirm
            trigger={
              <Button variant="danger-ghost">
                <Trash2 /> Delete
              </Button>
            }
            title="Delete this trace?"
            description="The trace, its spans and notes are permanently removed. This is recorded in the audit log."
            confirmLabel="Delete trace"
            onConfirm={async () => {
              try {
                await del(`/traces/${t.id}`);
                toast.success("Trace deleted");
                qc.invalidateQueries({ queryKey: ["traces"] });
                router.push("/traces");
              } catch (e) {
                toastError(e);
              }
            }}
          />
        )}
      </div>

      <div className="mb-4 grid grid-cols-2 overflow-hidden rounded-lg border border-line bg-panel sm:grid-cols-3 lg:grid-cols-6">
        {[
          ["Duration", ms(t.duration_ms)],
          ["Spans", `${t.span_count}${t.error_count ? ` · ${t.error_count} failed` : ""}`],
          ["Tokens", `${compact(t.input_tokens)} in · ${compact(t.output_tokens)} out`],
          ["Est. cost", usd(t.estimated_cost)],
          ["Model", t.primary_model ?? "—"],
          ["User / session", [t.user_identifier, t.session_id].filter(Boolean).join(" · ") || "—"],
        ].map(([k, v], i) => (
          <div key={k} className={`px-4 py-2.5 ${i ? "border-l border-line" : ""} max-lg:[&:nth-child(n+4)]:border-t`}>
            <p className="text-2xs text-subtle">{k}</p>
            <p className="truncate text-sm font-medium tabular-nums" title={String(v)}>
              {v}
            </p>
          </div>
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(360px,30%)]">
        <Panel className="flex max-h-[min(68vh,720px)] min-h-[360px] flex-col overflow-hidden">
          {spans.length ? (
            <Waterfall spans={spans} selectedId={selected} onSelect={setSelected} />
          ) : (
            <p className="p-6 text-sm text-subtle">This trace has no spans.</p>
          )}
        </Panel>
        <Panel className="flex max-h-[min(68vh,720px)] min-h-[360px] flex-col overflow-hidden">
          {selected ? <SpanPanel spanId={selected} /> : <p className="p-6 text-sm text-subtle">Select a span.</p>}
        </Panel>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Panel>
          <Tabs defaultValue="input" className="px-4 pb-4">
            <TabsList>
              <TabsTrigger value="input">Trace input</TabsTrigger>
              <TabsTrigger value="output">Trace output</TabsTrigger>
              <TabsTrigger value="metadata">Metadata</TabsTrigger>
            </TabsList>
            <TabsContent value="input">
              <MessagesView value={t.input} />
            </TabsContent>
            <TabsContent value="output">
              <MessagesView value={t.output} />
            </TabsContent>
            <TabsContent value="metadata">
              <JsonView value={t.metadata} />
            </TabsContent>
          </Tabs>
        </Panel>
        <Notes traceId={t.id} />
      </div>
    </>
  );
}

function SpanPanel({ spanId }: { spanId: string }) {
  const span = useQuery({ queryKey: useProjectKey("span", spanId), queryFn: () => get<SpanDetail>(`/spans/${spanId}`) });
  if (span.isLoading) return <LoadingRows rows={8} />;
  if (span.isError || !span.data) return <ErrorState error={span.error} onRetry={() => span.refetch()} />;
  const s = span.data;
  const pricing = s.pricing as { input_price_per_million?: number; output_price_per_million?: number; version?: number; source?: string; currency?: string } | null | undefined;
  return (
    <>
      <div className="border-b border-line px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="size-2.5 rounded-sm" style={{ background: spanColor(s.type) }} aria-hidden />
          <span className="text-2xs text-subtle">{s.type}</span>
          <StatusBadge status={s.status} className="ml-auto" />
        </div>
        <h2 className="mt-1 truncate text-base font-semibold" title={s.name}>
          {s.name}
        </h2>
      </div>
      <Tabs defaultValue={s.error ? "error" : "overview"} className="flex min-h-0 flex-1 flex-col px-4">
        <TabsList className="shrink-0">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="input">Input</TabsTrigger>
          <TabsTrigger value="output">Output</TabsTrigger>
          {s.error && <TabsTrigger value="error">Error</TabsTrigger>}
          <TabsTrigger value="metadata">Metadata</TabsTrigger>
        </TabsList>
        <div className="min-h-0 flex-1 overflow-y-auto pb-4">
          <TabsContent value="overview">
            <KV
              items={[
                ["Duration", <Mono key="d">{ms(s.duration_ms)}</Mono>],
                ["Self time", <Mono key="st">{ms(s.self_time_ms)}</Mono>],
                ["First token", <Mono key="t">{ms(s.time_to_first_token_ms)}</Mono>],
                ["Started", dateTime(s.start_time)],
                ["Provider", s.provider ?? "—"],
                ["Model", s.model_identifier ?? "—"],
                ["Input tokens", <Mono key="i">{num(s.input_tokens)}</Mono>],
                ["Output tokens", <Mono key="o">{num(s.output_tokens)}</Mono>],
                ["Est. cost", <Mono key="c">{usd(s.estimated_cost)}</Mono>],
                ["Span id", <Mono key="id">{s.span_identifier}</Mono>],
              ]}
            />
            {pricing && (
              <p className="mt-4 rounded-md border border-line bg-panel-2 px-3 py-2 text-xs text-muted">
                Priced with v{pricing.version} of the {s.model_identifier} price list ({pricing.source}): ${pricing.input_price_per_million}/M input, $
                {pricing.output_price_per_million}/M output tokens. Cost is an estimate, not provider billing.
              </p>
            )}
            {!pricing && s.input_tokens != null && (
              <p className="mt-4 text-xs text-subtle">No price is configured for this model, so no cost was estimated. Add one in Settings → Pricing.</p>
            )}
          </TabsContent>
          <TabsContent value="input">
            <MessagesView value={s.input} />
          </TabsContent>
          <TabsContent value="output">
            <MessagesView value={s.output} />
          </TabsContent>
          {s.error && (
            <TabsContent value="error">
              <div className="rounded-md border border-crit/40 bg-crit-soft px-3 py-2 text-sm">
                <p className="font-medium text-crit">{String((s.error as { type?: string }).type ?? "Error")}</p>
                <p className="mt-1 break-words">{String((s.error as { message?: string }).message ?? "")}</p>
                {(s.error as { category?: string }).category && <p className="mt-1 text-xs text-muted">Category: {String((s.error as { category?: string }).category)}</p>}
              </div>
              {(s.error as { stack?: string }).stack && (
                <pre className="mt-3 max-h-80 overflow-auto rounded-md border border-line bg-sunken p-3 font-mono text-2xs leading-relaxed whitespace-pre-wrap">
                  {String((s.error as { stack?: string }).stack)}
                </pre>
              )}
            </TabsContent>
          )}
          <TabsContent value="metadata">
            <JsonView value={s.metadata} />
          </TabsContent>
        </div>
      </Tabs>
    </>
  );
}

function Notes({ traceId }: { traceId: string }) {
  const { can } = useWorkspace();
  const qc = useQueryClient();
  const key = useProjectKey("trace-notes", traceId);
  const notes = useQuery({ queryKey: key, queryFn: () => get<TraceNote[]>(`/traces/${traceId}/notes`) });
  const [body, setBody] = React.useState("");
  const add = useMutation({
    mutationFn: () => post<TraceNote>(`/traces/${traceId}/notes`, { body }),
    onSuccess: () => {
      setBody("");
      qc.invalidateQueries({ queryKey: key });
      toast.success("Note added");
    },
    onError: (e) => toastError(e),
  });
  return (
    <Panel className="flex flex-col">
      <div className="border-b border-line px-4 py-3">
        <h2 className="text-sm font-semibold">Notes</h2>
        <p className="text-xs text-subtle">Context for teammates investigating this trace.</p>
      </div>
      <div className="max-h-64 flex-1 overflow-y-auto">
        {notes.isLoading ? (
          <LoadingRows rows={2} />
        ) : notes.data?.length ? (
          notes.data.map((n) => (
            <div key={n.id} className="border-b border-line px-4 py-2.5 last:border-0">
              <p className="text-sm whitespace-pre-wrap">{n.body}</p>
              <p className="mt-1 text-2xs text-subtle">
                {n.author_email ?? "unknown"} · {ago(n.created_at)}
              </p>
            </div>
          ))
        ) : (
          <p className="px-4 py-6 text-center text-sm text-subtle">No notes yet.</p>
        )}
      </div>
      {can("traces:write") && (
        <form
          className="flex items-end gap-2 border-t border-line p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (body.trim()) add.mutate();
          }}
        >
          <Textarea value={body} onChange={(e) => setBody(e.target.value)} placeholder="Add a note…" className="min-h-9" rows={1} aria-label="New note" maxLength={5000} />
          <Button type="submit" variant="primary" loading={add.isPending} disabled={!body.trim()}>
            Add note
          </Button>
        </form>
      )}
    </Panel>
  );
}
