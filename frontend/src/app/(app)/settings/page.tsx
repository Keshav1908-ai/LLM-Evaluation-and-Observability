"use client";

import { Bell, Building2, Coins, FolderKanban, KeyRound, Layers, Plug, ShieldCheck, User } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import * as React from "react";

import { LoadingRows, PageHeader } from "@/components/common";
import { ApiKeySettings } from "@/components/settings/api-keys";
import { DataSettings, NotificationSettingsPanel } from "@/components/settings/data";
import { OrganizationSettings } from "@/components/settings/organization";
import { PricingSettings } from "@/components/settings/pricing";
import { ProfileSettings } from "@/components/settings/profile";
import { EnvironmentSettings, ProjectSettingsPanel } from "@/components/settings/project";
import { ProviderSettings } from "@/components/settings/providers";
import { useCrumb } from "@/components/shell/app-shell";
import { cn } from "@/lib/utils";
import { useWorkspace } from "@/lib/workspace";

interface Item {
  key: string;
  label: string;
  icon: React.ElementType;
  render: () => React.ReactNode;
}

const GROUPS: { label: string; items: Item[] }[] = [
  { label: "Account", items: [{ key: "profile", label: "Profile", icon: User, render: () => <ProfileSettings /> }] },
  { label: "Organization", items: [{ key: "organization", label: "Members & audit", icon: Building2, render: () => <OrganizationSettings /> }] },
  {
    label: "Project",
    items: [
      { key: "project", label: "General & members", icon: FolderKanban, render: () => <ProjectSettingsPanel /> },
      { key: "environments", label: "Environments", icon: Layers, render: () => <EnvironmentSettings /> },
      { key: "providers", label: "Model providers", icon: Plug, render: () => <ProviderSettings /> },
      { key: "api-keys", label: "API keys", icon: KeyRound, render: () => <ApiKeySettings /> },
      { key: "pricing", label: "Model pricing", icon: Coins, render: () => <PricingSettings /> },
      { key: "data", label: "Data & privacy", icon: ShieldCheck, render: () => <DataSettings /> },
      { key: "notifications", label: "Notifications", icon: Bell, render: () => <NotificationSettingsPanel /> },
    ],
  },
];

const ALL = GROUPS.flatMap((g) => g.items);

function SettingsInner() {
  const params = useSearchParams();
  const { project, organization } = useWorkspace();
  const active = ALL.find((i) => i.key === params.get("tab")) ?? ALL.find((i) => i.key === "project")!;
  useCrumb(active.label);
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="Settings" description={`${organization?.name ?? project.organization_name} / ${project.name}`} />
      <div className="grid gap-6 md:grid-cols-[13rem_1fr]">
        <nav aria-label="Settings sections" className="md:sticky md:top-4 md:self-start">
          <ul className="flex gap-1 overflow-x-auto pb-1 md:flex-col md:overflow-visible md:pb-0">
            {GROUPS.map((g) => (
              <li key={g.label} className="contents md:block">
                <div className="hidden px-2 pt-3 pb-1 text-xs font-medium text-subtle first:pt-0 md:block">{g.label}</div>
                <ul className="contents md:block md:space-y-0.5">
                  {g.items.map((i) => {
                    const Icon = i.icon;
                    const on = i.key === active.key;
                    return (
                      <li key={i.key} className="shrink-0">
                        <Link
                          href={`/settings?tab=${i.key}`}
                          aria-current={on ? "page" : undefined}
                          className={cn(
                            "flex h-8 items-center gap-2 rounded-md px-2 text-sm whitespace-nowrap text-muted hover:bg-panel-2 hover:text-fg",
                            on && "bg-panel-2 font-medium text-fg",
                          )}
                        >
                          <Icon className={cn("size-4 text-subtle", on && "text-accent")} />
                          {i.label}
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </li>
            ))}
          </ul>
        </nav>
        <div className="min-w-0">{active.render()}</div>
      </div>
    </div>
  );
}

export default function SettingsPage() {
  return (
    <React.Suspense fallback={<LoadingRows rows={8} />}>
      <SettingsInner />
    </React.Suspense>
  );
}
