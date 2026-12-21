"use client";

import { AppShell } from "@/components/shell/app-shell";
import { Logo } from "@/components/logo";
import { WorkspaceProvider } from "@/lib/workspace";

function Booting() {
  return (
    <div className="flex h-dvh items-center justify-center" role="status" aria-label="Loading workspace">
      <Logo className="size-8 animate-pulse" />
    </div>
  );
}

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <WorkspaceProvider fallback={<Booting />}>
      <AppShell>{children}</AppShell>
    </WorkspaceProvider>
  );
}
