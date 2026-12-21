"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileUp } from "lucide-react";
import { useRouter } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Switch } from "@/components/ui/primitives";
import { api } from "@/lib/api/client";
import type { Dataset, ImportReport } from "@/lib/api/types";
import { num } from "@/lib/format";
import { cn } from "@/lib/utils";

const EXAMPLE = `{"input": "How do I reset my password?", "expected_output": "Use Settings > Security > Reset password.", "reference_context": ["Passwords are reset from Settings > Security."]}`;

export function ImportDialog({ datasets, onClose, targetId }: { datasets: Dataset[]; onClose: () => void; targetId?: string }) {
  const router = useRouter();
  const qc = useQueryClient();
  const [file, setFile] = React.useState<File | null>(null);
  const [mode, setMode] = React.useState<"new" | "version">(targetId ? "version" : "new");
  const [datasetId, setDatasetId] = React.useState(targetId ?? datasets[0]?.id ?? "");
  const [name, setName] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [skipInvalid, setSkipInvalid] = React.useState(true);
  const [report, setReport] = React.useState<ImportReport | null>(null);
  const [drag, setDrag] = React.useState(false);
  const inputRef = React.useRef<HTMLInputElement>(null);

  const send = (dry: boolean) => {
    const form = new FormData();
    form.append("file", file!);
    if (mode === "version") form.append("dataset_id", datasetId);
    else {
      form.append("name", name.trim() || file!.name.replace(/\.(csv|jsonl?|json)$/i, ""));
      form.append("description", description);
    }
    form.append("skip_invalid", String(skipInvalid));
    form.append("dry_run", String(dry));
    return api<ImportReport>("POST", "/datasets/import", { form });
  };
  const validate = useMutation({ mutationFn: () => send(true), onSuccess: setReport, onError: (e) => toastError(e, "Couldn't read the file") });
  const commit = useMutation({
    mutationFn: () => send(false),
    onSuccess: (r) => {
      toast.success(`Imported ${num(r.version?.record_count)} records as v${r.version?.version_number}`);
      qc.invalidateQueries({ queryKey: ["datasets"] });
      qc.invalidateQueries({ queryKey: ["dataset"] });
      onClose();
      if (r.dataset_id && !targetId) router.push(`/datasets/${r.dataset_id}`);
    },
    onError: (e) => toastError(e, "Import failed"),
  });

  const pick = (f: File | undefined) => {
    if (!f) return;
    if (!/\.(csv|json|jsonl)$/i.test(f.name)) {
      toast.error("Choose a .csv, .json or .jsonl file");
      return;
    }
    setFile(f);
    setReport(null);
  };

  const canImport = report && (report.invalid_rows === 0 || skipInvalid) && report.valid_rows > 0;

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Import dataset" description="Upload a file, check the validation report, then import it as a new version." wide>
        <div className="grid gap-4">
          <div
            role="button"
            tabIndex={0}
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && inputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              pick(e.dataTransfer.files[0]);
            }}
            className={cn("flex cursor-pointer flex-col items-center gap-1 rounded-lg border border-dashed px-4 py-6 text-center transition-colors", drag ? "border-accent bg-accent-soft" : "border-line-strong hover:bg-panel-2")}
          >
            <FileUp className="size-5 text-subtle" />
            {file ? (
              <p className="text-sm">
                <span className="font-medium">{file.name}</span> <span className="text-subtle">({num(file.size / 1024, 1)} KB)</span>
              </p>
            ) : (
              <p className="text-sm">Drop a .csv, .json or .jsonl file, or click to choose</p>
            )}
            <p className="text-xs text-subtle">Columns: input (required), expected_output, reference_context, reference_answer, metadata, labels, id</p>
            <input ref={inputRef} type="file" accept=".csv,.json,.jsonl" className="hidden" onChange={(e) => pick(e.target.files?.[0])} />
          </div>
          <details className="text-xs text-subtle">
            <summary className="cursor-pointer">Example JSONL row</summary>
            <pre className="mt-2 overflow-x-auto rounded-md bg-sunken p-2 font-mono">{EXAMPLE}</pre>
          </details>

          {!targetId && (
            <div className="flex gap-4 text-sm" role="radiogroup" aria-label="Import target">
              <label className="flex items-center gap-2">
                <input type="radio" checked={mode === "new"} onChange={() => setMode("new")} className="accent-[var(--accent)]" /> New dataset
              </label>
              <label className={cn("flex items-center gap-2", !datasets.length && "opacity-50")}>
                <input type="radio" checked={mode === "version"} disabled={!datasets.length} onChange={() => setMode("version")} className="accent-[var(--accent)]" /> New version of an existing dataset
              </label>
            </div>
          )}
          {mode === "new" ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Name" hint="Defaults to the file name">
                <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={160} placeholder={file?.name.replace(/\.(csv|jsonl?|json)$/i, "") ?? "support-faq"} />
              </Field>
              <Field label="Description">
                <Input value={description} onChange={(e) => setDescription(e.target.value)} />
              </Field>
            </div>
          ) : (
            !targetId && (
              <Field label="Dataset">
                <NativeSelect value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
                  {datasets.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name} (v{d.latest_version_number})
                    </option>
                  ))}
                </NativeSelect>
              </Field>
            )
          )}
          <label className="flex items-center gap-2 text-sm">
            <Switch checked={skipInvalid} onCheckedChange={setSkipInvalid} /> Skip invalid rows
            <span className="text-xs text-subtle">(otherwise they are imported and flagged)</span>
          </label>

          {report && (
            <div className="rounded-lg border border-line" aria-live="polite">
              <div className="grid grid-cols-3 border-b border-line text-center">
                {[
                  ["Rows", report.total_rows, ""],
                  ["Valid", report.valid_rows, "text-good"],
                  ["Invalid", report.invalid_rows, report.invalid_rows ? "text-crit" : ""],
                ].map(([k, v, c], i) => (
                  <div key={k as string} className={cn("py-2", i && "border-l border-line")}>
                    <p className="text-2xs text-subtle">{k}</p>
                    <p className={cn("text-lg font-semibold tabular-nums", c as string)}>{num(v as number)}</p>
                  </div>
                ))}
              </div>
              <div className="flex flex-wrap gap-x-4 gap-y-1 px-3 py-2 text-xs text-muted">
                <span>{num(report.stats.missing_expected_output as number)} without expected output</span>
                <span>{num(report.stats.missing_reference_context as number)} without reference context</span>
                <span>{num(report.stats.with_labels as number)} labelled</span>
              </div>
              {report.row_errors.length > 0 && (
                <ul className="max-h-40 overflow-y-auto border-t border-line px-3 py-2 text-xs">
                  {report.row_errors.slice(0, 100).map((r) => (
                    <li key={r.row} className="py-0.5">
                      <span className="font-mono text-subtle">row {r.row}</span> <span className="text-crit">{r.errors.join("; ")}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <DialogFooter>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant={report ? "secondary" : "primary"} disabled={!file || (mode === "version" && !datasetId)} loading={validate.isPending} onClick={() => validate.mutate()}>
              {report ? "Validate again" : "Validate"}
            </Button>
            {report && (
              <Button variant="primary" disabled={!canImport} loading={commit.isPending} onClick={() => commit.mutate()}>
                Import {num(skipInvalid ? report.valid_rows : report.total_rows)} rows
              </Button>
            )}
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  );
}
