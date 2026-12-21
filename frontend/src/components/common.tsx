"use client";

import { AlertTriangle, Check, CheckCircle2, CircleDashed, Clock, Copy, Loader2, OctagonAlert, XCircle } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Badge, Skeleton } from "@/components/ui/primitives";
import { ApiError } from "@/lib/api/client";
import { cn, copyText } from "@/lib/utils";

export function PageHeader({ title, description, actions, meta }: { title: React.ReactNode; description?: React.ReactNode; actions?: React.ReactNode; meta?: React.ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight text-fg">{title}</h1>
        {description && <p className="mt-1 max-w-[70ch] text-sm text-muted">{description}</p>}
        {meta && <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-subtle">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({ icon: Icon, title, description, action, className }: { icon?: React.ElementType; title: string; description?: React.ReactNode; action?: React.ReactNode; className?: string }) {
  return (
    <div className={cn("flex flex-col items-center justify-center px-6 py-14 text-center", className)}>
      {Icon && (
        <div className="mb-3 flex size-10 items-center justify-center rounded-lg border border-line bg-panel-2 text-subtle">
          <Icon className="size-5" />
        </div>
      )}
      <p className="text-sm font-medium text-fg">{title}</p>
      {description && <p className="mt-1 max-w-[52ch] text-sm text-muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry, className }: { error: unknown; onRetry?: () => void; className?: string }) {
  const e = error instanceof ApiError ? error : null;
  const message = e?.message ?? (error instanceof Error ? error.message : "Something went wrong.");
  const title = e?.status === 404 ? "Not found" : e?.status === 403 ? "You don't have access to this" : e?.status === 0 ? "API unreachable" : "Couldn't load this";
  return (
    <div role="alert" className={cn("flex flex-col items-center justify-center px-6 py-12 text-center", className)}>
      <div className="mb-3 flex size-10 items-center justify-center rounded-lg bg-crit-soft text-crit">
        <AlertTriangle className="size-5" />
      </div>
      <p className="text-sm font-medium">{title}</p>
      <p className="mt-1 max-w-[60ch] text-sm text-muted">{message}</p>
      {e?.requestId && <p className="mt-1 font-mono text-2xs text-subtle">request {e.requestId}</p>}
      {onRetry && (
        <Button className="mt-4" size="sm" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function LoadingRows({ rows = 6, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("space-y-2 p-4", className)} aria-label="Loading" role="status">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-7" />
      ))}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("size-4 animate-spin text-subtle", className)} aria-label="Loading" />;
}

/** Run/trace/item status: icon + label + tone, never color alone. */
export function StatusBadge({ status, className }: { status: string; className?: string }) {
  const map: Record<string, { tone: "good" | "crit" | "warn" | "neutral" | "accent"; icon: React.ElementType; label: string }> = {
    ok: { tone: "good", icon: CheckCircle2, label: "OK" },
    completed: { tone: "good", icon: CheckCircle2, label: "Completed" },
    succeeded: { tone: "good", icon: CheckCircle2, label: "Succeeded" },
    healthy: { tone: "good", icon: CheckCircle2, label: "Healthy" },
    resolved: { tone: "good", icon: CheckCircle2, label: "Resolved" },
    error: { tone: "crit", icon: XCircle, label: "Error" },
    failed: { tone: "crit", icon: XCircle, label: "Failed" },
    unhealthy: { tone: "crit", icon: XCircle, label: "Unhealthy" },
    open: { tone: "crit", icon: OctagonAlert, label: "Open" },
    running: { tone: "accent", icon: Loader2, label: "Running" },
    queued: { tone: "neutral", icon: Clock, label: "Queued" },
    pending: { tone: "neutral", icon: CircleDashed, label: "Pending" },
    cancelled: { tone: "neutral", icon: CircleDashed, label: "Cancelled" },
    acknowledged: { tone: "warn", icon: Clock, label: "Acknowledged" },
    degraded: { tone: "warn", icon: AlertTriangle, label: "Degraded" },
    unknown: { tone: "neutral", icon: CircleDashed, label: "Unknown" },
    skipped: { tone: "neutral", icon: CircleDashed, label: "Skipped" },
  };
  const s = map[status] ?? { tone: "neutral" as const, icon: CircleDashed, label: status };
  const Icon = s.icon;
  return (
    <Badge tone={s.tone} className={className}>
      <Icon className={status === "running" ? "animate-spin" : undefined} aria-hidden />
      {s.label}
    </Badge>
  );
}

export function SeverityBadge({ severity }: { severity: string }) {
  const tone = severity === "critical" ? "crit" : severity === "warning" ? "warn" : "neutral";
  const Icon = severity === "critical" ? OctagonAlert : severity === "warning" ? AlertTriangle : CircleDashed;
  return (
    <Badge tone={tone}>
      <Icon aria-hidden />
      {severity.charAt(0).toUpperCase() + severity.slice(1)}
    </Badge>
  );
}

export function SimulatedBadge() {
  return (
    <Badge tone="outline" title="Produced by the offline mock provider: real metric computations over simulated model outputs.">
      Simulated
    </Badge>
  );
}

export function CopyButton({ value, label = "Copy", className }: { value: string; label?: string; className?: string }) {
  const [done, setDone] = React.useState(false);
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      className={className}
      aria-label={label}
      onClick={async (e) => {
        e.stopPropagation();
        await copyText(value);
        setDone(true);
        toast.success("Copied to clipboard");
        setTimeout(() => setDone(false), 1500);
      }}
    >
      {done ? <Check /> : <Copy />}
    </Button>
  );
}

export function Mono({ children, className }: { children: React.ReactNode; className?: string }) {
  return <span className={cn("font-mono text-xs tabular-nums", className)}>{children}</span>;
}

/** Key-value grid used in detail side panels. */
export function KV({ items, className }: { items: [React.ReactNode, React.ReactNode][]; className?: string }) {
  return (
    <dl className={cn("grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-4 gap-y-2 text-sm", className)}>
      {items.map(([k, v], i) => (
        <React.Fragment key={i}>
          <dt className="text-subtle">{k}</dt>
          <dd className="min-w-0 truncate text-fg">{v}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

export function toastError(err: unknown, fallback = "Something went wrong") {
  const msg = err instanceof ApiError ? err.message : err instanceof Error ? err.message : fallback;
  toast.error(msg);
}
