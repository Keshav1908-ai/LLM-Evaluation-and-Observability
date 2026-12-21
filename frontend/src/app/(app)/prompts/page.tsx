"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FileText, Plus, Search } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader, toastError } from "@/components/common";
import { DataTable, type Column } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea } from "@/components/ui/form";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge, Panel, Skeleton } from "@/components/ui/primitives";
import { ApiError, get, post } from "@/lib/api/client";
import type { Prompt, PromptDetail } from "@/lib/api/types";
import { ago } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

export default function PromptsPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <Prompts />
    </React.Suspense>
  );
}

function Prompts() {
  const { can } = useWorkspace();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [q, setQ] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  const [tag, setTag] = React.useState<string | null>(null);
  React.useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 250);
    return () => clearTimeout(t);
  }, [q]);
  const prompts = useQuery({
    queryKey: useProjectKey("prompts", debounced, tag),
    queryFn: () => get<Prompt[]>("/prompts", { q: debounced || undefined, tag: tag ?? undefined }),
  });
  const creating = params.get("new") === "1";
  const setCreating = (v: boolean) => router.replace(v ? `${pathname}?new=1` : pathname, { scroll: false });
  const tags = React.useMemo(() => [...new Set((prompts.data ?? []).flatMap((p) => p.tags))].sort(), [prompts.data]);

  const columns: Column<Prompt>[] = [
    {
      accessorKey: "name",
      header: "Prompt",
      cell: ({ row }) => (
        <span className="block min-w-0">
          <span className="block font-medium">{row.original.name}</span>
          {row.original.description && <span className="line-clamp-1 max-w-md text-xs text-subtle">{row.original.description}</span>}
        </span>
      ),
    },
    {
      id: "version",
      header: "Active version",
      cell: ({ row }) =>
        row.original.active_version_number ? (
          <span className="flex items-center gap-1.5">
            <Badge tone="accent">v{row.original.active_version_number}</Badge>
            {row.original.latest_version_number > row.original.active_version_number && (
              <span className="text-xs text-subtle">v{row.original.latest_version_number} drafted</span>
            )}
          </span>
        ) : (
          <span className="text-xs text-subtle">none active</span>
        ),
    },
    { accessorKey: "model", header: "Model", cell: ({ getValue }) => <span className="text-sm">{(getValue() as string | null) ?? "—"}</span> },
    {
      accessorKey: "variables",
      header: "Variables",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="flex flex-wrap gap-1">
          {row.original.variables.slice(0, 4).map((v) => (
            <Mono key={v} className="rounded bg-sunken px-1 text-2xs">{`{{${v}}}`}</Mono>
          ))}
          {row.original.variables.length > 4 && <span className="text-xs text-subtle">+{row.original.variables.length - 4}</span>}
        </span>
      ),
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
    { accessorKey: "updated_at", header: "Updated", meta: { align: "right" }, sortFn: "datetime", cell: ({ getValue }) => <span className="text-xs text-subtle">{ago(getValue() as string)}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Prompts"
        description="Versioned prompt templates with {{variables}}. Activate a version to serve it to the SDK and evaluations."
        actions={
          can("prompts:write") && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Plus /> New prompt
            </Button>
          )
        }
      />
      <Panel>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <div className="relative w-full max-w-xs">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search prompts" className="pl-8" aria-label="Search prompts" />
          </div>
          {tags.length > 0 && (
            <div className="flex flex-wrap gap-1" role="group" aria-label="Filter by tag">
              {tags.map((t) => (
                <button
                  key={t}
                  type="button"
                  aria-pressed={tag === t}
                  onClick={() => setTag(tag === t ? null : t)}
                  className="h-6 cursor-pointer rounded border border-line px-2 text-xs text-muted hover:text-fg aria-pressed:border-accent aria-pressed:bg-accent-soft aria-pressed:text-accent"
                >
                  {t}
                </button>
              ))}
            </div>
          )}
        </div>
        {prompts.isLoading ? (
          <LoadingRows rows={5} />
        ) : prompts.isError ? (
          <ErrorState error={prompts.error} onRetry={() => prompts.refetch()} />
        ) : !prompts.data?.length ? (
          <EmptyState
            icon={FileText}
            title={debounced || tag ? "No prompts match" : "No prompts yet"}
            description={debounced || tag ? "Try another search or clear the tag filter." : "Create a prompt template, then test it in the playground and evaluate it on a dataset."}
            action={
              !debounced && !tag && can("prompts:write") ? (
                <Button variant="primary" onClick={() => setCreating(true)}>
                  <Plus /> New prompt
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable columns={columns} data={prompts.data} getRowId={(p) => p.id} rowHref={(p) => `/prompts/${p.id}`} />
        )}
      </Panel>
      {creating && <NewPromptDialog onClose={() => setCreating(false)} />}
    </>
  );
}

function NewPromptDialog({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const [name, setName] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [system, setSystem] = React.useState("You are a helpful assistant.");
  const [user, setUser] = React.useState("{{question}}");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const create = useMutation({
    mutationFn: () =>
      post<PromptDetail>("/prompts", {
        name: name.trim(),
        description,
        messages: [
          ...(system.trim() ? [{ role: "system", content: system }] : []),
          { role: "user", content: user },
        ],
      }),
    onSuccess: (p) => {
      toast.success("Prompt created");
      router.push(`/prompts/${p.id}`);
    },
    onError: (e) => {
      if (e instanceof ApiError) setErrors(e.fieldErrors);
      toastError(e);
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="New prompt" description="Start with a system and user message. You can add messages, choose a model and test it next." wide>
        <form
          noValidate
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            const errs: Record<string, string> = {};
            if (!/^[A-Za-z0-9_\-. /]+$/.test(name.trim())) errs.name = "Use letters, numbers, spaces and - _ . /";
            if (!user.trim()) errs["messages.1.content"] = "The user message can't be empty";
            setErrors(errs);
            if (!Object.keys(errs).length) create.mutate();
          }}
        >
          <Field label="Name" hint="Used by the SDK to fetch the prompt, e.g. support/answer" error={errors.name}>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="support/answer" maxLength={160} autoFocus />
          </Field>
          <Field label="Description">
            <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this prompt is for" />
          </Field>
          <Field label="System message">
            <Textarea value={system} onChange={(e) => setSystem(e.target.value)} rows={3} className="font-mono text-xs" />
          </Field>
          <Field label="User message" hint="Wrap inputs in double braces: {{question}}" error={errors["messages.1.content"] ?? errors["messages.0.content"]}>
            <Textarea value={user} onChange={(e) => setUser(e.target.value)} rows={3} className="font-mono text-xs" />
          </Field>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={create.isPending}>
              Create prompt
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
