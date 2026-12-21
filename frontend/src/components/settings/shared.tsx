"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as React from "react";
import { toast } from "sonner";

import { toastError } from "@/components/common";
import { Panel, PanelHeader } from "@/components/ui/primitives";
import { get, put } from "@/lib/api/client";
import type { ProjectSettings } from "@/lib/api/types";
import { useWorkspace } from "@/lib/workspace";

export function Section({ title, description, actions, children, className }: { title: string; description?: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <Panel className={className}>
      <PanelHeader title={title} description={description} actions={actions} />
      {children}
    </Panel>
  );
}

export function ReadOnlyNote({ children }: { children: React.ReactNode }) {
  return <p className="rounded-md border border-line bg-panel-2 px-3 py-2 text-xs text-muted">{children}</p>;
}

/** GET/PUT of the project's settings document (redaction, retention, payload storage, notifications). */
export function useProjectSettings() {
  const { project } = useWorkspace();
  const qc = useQueryClient();
  const key = ["project-settings", project.id];
  const query = useQuery({ queryKey: key, queryFn: () => get<ProjectSettings>(`/projects/${project.id}/settings`) });
  const save = useMutation({
    mutationFn: (next: ProjectSettings) => put<ProjectSettings>(`/projects/${project.id}/settings`, next),
    onSuccess: (data) => {
      qc.setQueryData(key, data);
      toast.success("Settings saved");
    },
    onError: (e) => toastError(e, "Couldn't save settings"),
  });
  return { query, save };
}

/** Compact table used throughout settings (small lists that don't need sorting/virtualisation). */
export function SettingsTable({ head, children, empty }: { head: React.ReactNode[]; children: React.ReactNode; empty?: React.ReactNode }) {
  const rows = React.Children.toArray(children).filter(Boolean);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line">
            {head.map((h, i) => (
              <th key={i} scope="col" className="px-4 py-2 text-left text-xs font-medium whitespace-nowrap text-subtle last:text-right">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.length ? (
            rows
          ) : (
            <tr>
              <td colSpan={head.length} className="px-4 py-8 text-center text-sm text-subtle">
                {empty ?? "Nothing here yet."}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

export function Td({ children, className, title }: { children?: React.ReactNode; className?: string; title?: string }) {
  return (
    <td title={title} className={["px-4 py-2.5 align-middle last:text-right", className].filter(Boolean).join(" ")}>
      {children}
    </td>
  );
}
