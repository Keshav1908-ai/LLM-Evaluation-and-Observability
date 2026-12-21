"use client";

import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Command } from "cmdk";
import {
  Bell,
  BookOpen,
  Check,
  ChevronsUpDown,
  CornerDownLeft,
  FolderPlus,
  LogOut,
  Menu as MenuIcon,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  Sun,
  UserRound,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import * as React from "react";

import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/overlays";
import { Menu, MenuContent, MenuItem, MenuLabel, MenuRadioGroup, MenuRadioItem, MenuSeparator, MenuTrigger, Select } from "@/components/ui/overlays";
import { Kbd, Popover, PopoverContent, PopoverTrigger, Tip } from "@/components/ui/primitives";
import { get, post } from "@/lib/api/client";
import type { NotificationItem, SearchResults } from "@/lib/api/types";
import { ago } from "@/lib/format";
import { cn, envColor } from "@/lib/utils";
import { useLocalStorage } from "@/lib/use-local-storage";
import { RANGES, type RangeValue, useWorkspace } from "@/lib/workspace";

import { ALL_NAV, NAV, SETTINGS_ITEM, titleFor } from "./nav";

const CrumbContext = React.createContext<(c: React.ReactNode) => void>(() => {});

/** Pages call this to append their own label (e.g. a trace name) to the breadcrumb. */
export function useCrumb(node: React.ReactNode) {
  const set = React.useContext(CrumbContext);
  React.useEffect(() => {
    set(node);
    return () => set(null);
  }, [node, set]);
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [sidebar, setSidebar] = useLocalStorage("llminsight.sidebar", "open");
  const collapsed = sidebar === "collapsed";
  const [paletteOpen, setPaletteOpen] = React.useState(false);
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  const [crumb, setCrumb] = React.useState<React.ReactNode>(null);

  const toggleSidebar = React.useCallback(() => setSidebar(collapsed ? "open" : "collapsed"), [collapsed, setSidebar]);

  // Table rows dispatch navigation events so cells stay plain markup.
  React.useEffect(() => {
    const onNav = (e: Event) => router.push((e as CustomEvent<string>).detail);
    window.addEventListener("llminsight:navigate", onNav);
    return () => window.removeEventListener("llminsight:navigate", onNav);
  }, [router]);

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
      if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        toggleSidebar();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);

  return (
    <CrumbContext.Provider value={setCrumb}>
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded focus:bg-panel focus:px-3 focus:py-2">
        Skip to content
      </a>
      <div className="flex h-dvh overflow-hidden">
        <Sidebar collapsed={collapsed} pathname={pathname} className="hidden md:flex" />
        <DialogPrimitive.Root open={drawerOpen} onOpenChange={setDrawerOpen}>
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-black/50 md:hidden" />
            <DialogPrimitive.Content className="fixed inset-y-0 left-0 z-50 flex outline-none md:hidden" aria-describedby={undefined}>
              <DialogPrimitive.Title className="sr-only">Navigation</DialogPrimitive.Title>
              <Sidebar
                collapsed={false}
                pathname={pathname}
                className="flex shadow-[var(--shadow-pop)]"
                onNavigate={() => setDrawerOpen(false)}
              />
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line bg-bg px-3">
            <Button variant="ghost" size="icon-sm" className="md:hidden" onClick={() => setDrawerOpen(true)} aria-label="Open navigation">
              <MenuIcon />
            </Button>
            <Tip content={`${collapsed ? "Expand" : "Collapse"} sidebar (Ctrl+\\)`}>
              <Button variant="ghost" size="icon-sm" className="hidden md:inline-flex" onClick={toggleSidebar} aria-label="Toggle sidebar">
                {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
              </Button>
            </Tip>
            <Breadcrumb pathname={pathname} crumb={crumb} />
            <div className="ml-auto flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setPaletteOpen(true)}
                className="hidden h-8 w-56 cursor-pointer items-center gap-2 rounded-md border border-line bg-panel px-2.5 text-sm text-subtle hover:border-line-strong md:flex"
              >
                <Search className="size-3.5" />
                Search or jump to…
                <span className="ml-auto flex gap-0.5">
                  <Kbd>Ctrl</Kbd>
                  <Kbd>K</Kbd>
                </span>
              </button>
              <Button variant="ghost" size="icon-sm" className="md:hidden" onClick={() => setPaletteOpen(true)} aria-label="Search">
                <Search />
              </Button>
              <RangePicker />
              <Notifications />
              <Tip content="API reference">
                <Button variant="ghost" size="icon-sm" asChild>
                  <a href="/api-docs" target="_blank" rel="noreferrer" aria-label="API reference (opens in a new tab)">
                    <BookOpen />
                  </a>
                </Button>
              </Tip>
              <UserMenu />
            </div>
          </header>
          <main id="main" className="min-h-0 flex-1 overflow-y-auto">
            <div className="mx-auto w-full max-w-[1600px] px-5 py-5 lg:px-7">{children}</div>
          </main>
        </div>
      </div>
      {paletteOpen && <CommandPalette open onOpenChange={setPaletteOpen} />}
    </CrumbContext.Provider>
  );
}

function Breadcrumb({ pathname, crumb }: { pathname: string; crumb: React.ReactNode }) {
  const { project } = useWorkspace();
  const section = ALL_NAV.filter((n) => pathname === n.href || pathname.startsWith(`${n.href}/`)).sort((a, b) => b.href.length - a.href.length)[0];
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-sm">
      <span className="hidden truncate text-subtle sm:inline">{project.name}</span>
      <span className="hidden text-line-strong sm:inline">/</span>
      {section ? (
        <Link href={section.href} className={cn("truncate", crumb ? "text-subtle hover:text-fg" : "font-medium text-fg")}>
          {titleFor(pathname)}
        </Link>
      ) : (
        <span className="font-medium">{titleFor(pathname)}</span>
      )}
      {crumb && (
        <>
          <span className="text-line-strong">/</span>
          <span className="truncate font-medium text-fg">{crumb}</span>
        </>
      )}
    </nav>
  );
}

function Sidebar({ collapsed, pathname, className, onNavigate }: { collapsed: boolean; pathname: string; className?: string; onNavigate?: () => void }) {
  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);
  return (
    <aside
      className={cn("shrink-0 flex-col border-r border-line bg-panel transition-[width] duration-200", collapsed ? "w-[52px]" : "w-[232px]", className)}
      aria-label="Primary"
      onClick={onNavigate ? (e) => (e.target as HTMLElement).closest("a") && onNavigate() : undefined}
    >
      <div className="flex h-12 items-center gap-2 border-b border-line px-3">
        <Link href="/overview" className="flex items-center gap-2" aria-label="LLMInsight home">
          <Logo className="size-6 shrink-0" />
          {!collapsed && <span className="text-sm font-semibold tracking-tight">LLMInsight</span>}
        </Link>
      </div>
      {!collapsed && (
        <div className="space-y-2 border-b border-line p-2">
          <ProjectSwitcher />
          <EnvironmentSwitcher />
        </div>
      )}
      <nav className="flex-1 overflow-y-auto p-2">
        {NAV.map((group) => (
          <div key={group.group} className="mb-3">
            {!collapsed && <p className="px-2 pb-1 text-2xs font-medium text-subtle">{group.group}</p>}
            <ul className="space-y-px">
              {group.items.map((item) => (
                <li key={item.href}>
                  <NavLink item={item} active={isActive(item.href)} collapsed={collapsed} />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
      <div className="border-t border-line p-2">
        <NavLink item={SETTINGS_ITEM} active={isActive(SETTINGS_ITEM.href)} collapsed={collapsed} />
      </div>
    </aside>
  );
}

function NavLink({ item, active, collapsed }: { item: (typeof ALL_NAV)[number]; active: boolean; collapsed: boolean }) {
  const Icon = item.icon;
  const link = (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative flex h-8 items-center gap-2.5 rounded-md px-2 text-sm transition-colors",
        active ? "bg-accent-soft font-medium text-fg" : "text-muted hover:bg-panel-2 hover:text-fg",
        collapsed && "justify-center px-0",
      )}
    >
      {active && <span className="absolute top-1.5 bottom-1.5 left-0 w-0.5 rounded-full bg-accent" aria-hidden />}
      <Icon className={cn("size-4 shrink-0", active ? "text-accent" : "text-subtle")} />
      {!collapsed && item.label}
    </Link>
  );
  return collapsed ? (
    <Tip content={item.label} side="right">
      {link}
    </Tip>
  ) : (
    link
  );
}

function ProjectSwitcher() {
  const { project, projects, organizations, setProject } = useWorkspace();
  const router = useRouter();
  const byOrg = organizations.map((o) => ({ org: o, projects: projects.filter((p) => p.organization_id === o.id) }));
  return (
    <Menu>
      <MenuTrigger asChild>
        <button
          type="button"
          className="flex w-full cursor-pointer items-center gap-2 rounded-md border border-line bg-panel-2 px-2 py-1.5 text-left hover:border-line-strong"
          aria-label="Switch project"
        >
          <span className="flex size-6 shrink-0 items-center justify-center rounded bg-accent-soft text-2xs font-semibold text-accent">
            {project.name.slice(0, 2).toUpperCase()}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-2xs text-subtle">{project.organization_name}</span>
            <span className="block truncate text-sm font-medium">{project.name}</span>
          </span>
          <ChevronsUpDown className="size-3.5 text-subtle" />
        </button>
      </MenuTrigger>
      <MenuContent align="start" className="w-64">
        {byOrg.map(({ org, projects: ps }) => (
          <React.Fragment key={org.id}>
            <MenuLabel>{org.name}</MenuLabel>
            {ps.map((p) => (
              <MenuItem key={p.id} onSelect={() => setProject(p.id)}>
                <span className="flex-1 truncate">{p.name}</span>
                {p.is_demo && <span className="text-2xs text-subtle">demo</span>}
                {p.id === project.id && <Check className="!text-accent" />}
              </MenuItem>
            ))}
          </React.Fragment>
        ))}
        <MenuSeparator />
        <MenuItem onSelect={() => router.push("/settings?tab=project&new=1")}>
          <FolderPlus />
          New project
        </MenuItem>
      </MenuContent>
    </Menu>
  );
}

function EnvironmentSwitcher() {
  const { environments, environment, setEnvironment } = useWorkspace();
  return (
    <Select
      ariaLabel="Environment filter"
      value={environment ?? "__all"}
      onValueChange={(v) => setEnvironment(v === "__all" ? null : v)}
      className="w-full"
      options={[
        { value: "__all", label: "All environments" },
        ...environments.map((e) => ({
          value: e.name,
          label: (
            <span className="flex items-center gap-2">
              <span className="size-2 rounded-full" style={{ background: envColor(e.color) }} aria-hidden />
              {e.name}
            </span>
          ),
        })),
      ]}
    />
  );
}

function RangePicker() {
  const { range, setRange } = useWorkspace();
  return (
    <Select
      ariaLabel="Time range"
      value={range}
      onValueChange={(v) => setRange(v as RangeValue)}
      className="w-36"
      options={RANGES.map((r) => ({ value: r.value, label: r.label }))}
    />
  );
}

function Notifications() {
  const qc = useQueryClient();
  const router = useRouter();
  const q = useQuery({
    queryKey: ["notifications"],
    queryFn: () => get<{ items: NotificationItem[]; unread: number }>("/notifications", { limit: 30 }, { project: false }),
    refetchInterval: 30_000,
  });
  const markAll = useMutation({
    mutationFn: () => post("/notifications/read-all", undefined, { project: false }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const markOne = useMutation({
    mutationFn: (id: string) => post(`/notifications/${id}/read`, undefined, { project: false }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const unread = q.data?.unread ?? 0;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon-sm" className="relative" aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`}>
          <Bell />
          {unread > 0 && (
            <span className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-accent px-1 text-[10px] font-semibold text-accent-fg tabular-nums">
              {unread > 99 ? "99+" : unread}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-0">
        <div className="flex items-center justify-between border-b border-line px-3 py-2">
          <p className="text-sm font-semibold">Notifications</p>
          <Button variant="ghost" size="sm" disabled={!unread} loading={markAll.isPending} onClick={() => markAll.mutate()}>
            Mark all read
          </Button>
        </div>
        <div className="max-h-[60vh] overflow-y-auto">
          {q.isLoading ? (
            <p className="p-4 text-sm text-subtle">Loading…</p>
          ) : !q.data?.items.length ? (
            <p className="p-6 text-center text-sm text-subtle">You&apos;re all caught up. Alerts and finished evaluations show up here.</p>
          ) : (
            q.data.items.map((n) => (
              <button
                key={n.id}
                type="button"
                onClick={() => {
                  if (!n.read_at) markOne.mutate(n.id);
                  if (n.link) router.push(n.link);
                }}
                className="flex w-full cursor-pointer gap-3 border-b border-line px-3 py-2.5 text-left last:border-0 hover:bg-panel-2"
              >
                <span
                  className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", n.read_at ? "bg-transparent" : "bg-accent")}
                  aria-label={n.read_at ? undefined : "Unread"}
                />
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">{n.title}</span>
                  <span className="mt-0.5 line-clamp-2 block text-xs text-muted">{n.body}</span>
                  <span className="mt-1 block text-2xs text-subtle">{ago(n.created_at)}</span>
                </span>
              </button>
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function UserMenu() {
  const { me } = useWorkspace();
  const { theme, setTheme } = useTheme();
  const router = useRouter();
  const qc = useQueryClient();
  const logout = async () => {
    try {
      await post("/auth/logout", undefined, { project: false });
    } finally {
      qc.clear();
      router.replace("/login");
    }
  };
  const initials = (me.user.full_name || me.user.email).split(/\s|@/).filter(Boolean).slice(0, 2).map((s) => s[0]?.toUpperCase()).join("");
  return (
    <Menu>
      <MenuTrigger asChild>
        <button type="button" className="ml-1 flex size-7 cursor-pointer items-center justify-center rounded-full bg-accent-soft text-2xs font-semibold text-accent" aria-label="Account menu">
          {initials}
        </button>
      </MenuTrigger>
      <MenuContent className="w-60">
        <div className="px-2 py-1.5">
          <p className="truncate text-sm font-medium">{me.user.full_name || "Your account"}</p>
          <p className="truncate text-xs text-subtle">{me.user.email}</p>
        </div>
        <MenuSeparator />
        <MenuItem onSelect={() => router.push("/settings?tab=profile")}>
          <UserRound />
          Profile
        </MenuItem>
        <MenuSeparator />
        <MenuLabel>Theme</MenuLabel>
        <MenuRadioGroup value={theme} onValueChange={setTheme}>
          <MenuRadioItem value="dark">
            <Moon className="size-3.5 text-subtle" /> Dark
          </MenuRadioItem>
          <MenuRadioItem value="light">
            <Sun className="size-3.5 text-subtle" /> Light
          </MenuRadioItem>
          <MenuRadioItem value="system">
            <Monitor className="size-3.5 text-subtle" /> System
          </MenuRadioItem>
        </MenuRadioGroup>
        <MenuSeparator />
        <MenuItem onSelect={logout}>
          <LogOut />
          Sign out
        </MenuItem>
      </MenuContent>
    </Menu>
  );
}

function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const router = useRouter();
  const { project } = useWorkspace();
  const [query, setQuery] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  React.useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 180);
    return () => clearTimeout(t);
  }, [query]);
  const search = useQuery({
    queryKey: ["search", project.id, debounced],
    queryFn: () => get<SearchResults>("/search", { q: debounced, limit: 6 }),
    enabled: open && debounced.length >= 2,
  });
  const go = (href: string) => {
    onOpenChange(false);
    router.push(href);
  };
  const groups: [keyof SearchResults, string][] = [
    ["traces", "Traces"],
    ["prompts", "Prompts"],
    ["datasets", "Datasets"],
    ["experiments", "Experiments"],
    ["evaluations", "Evaluations"],
  ];
  const itemClass = "flex h-9 cursor-pointer items-center gap-2.5 rounded-md px-2 text-sm aria-selected:bg-panel-2 [&_svg]:size-4 [&_svg]:text-subtle";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Search" className="top-[14vh] max-w-xl [&>div:first-child]:hidden [&>div:last-child]:p-0">
        <Command shouldFilter={debounced.length < 2} label="Search LLMInsight">
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Search className="size-4 text-subtle" />
            <Command.Input
              value={query}
              onValueChange={setQuery}
              placeholder="Search traces, prompts, datasets… or jump to a page"
              className="h-12 flex-1 bg-transparent text-sm outline-none placeholder:text-subtle"
            />
            <Kbd>Esc</Kbd>
          </div>
          <Command.List className="max-h-[50vh] overflow-y-auto p-2">
            <Command.Empty className="p-6 text-center text-sm text-subtle">{search.isFetching ? "Searching…" : "No matches."}</Command.Empty>
            {debounced.length >= 2 &&
              groups.map(([key, label]) =>
                search.data?.[key]?.length ? (
                  <Command.Group key={key} heading={label} className="mb-1 [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-2xs [&_[cmdk-group-heading]]:text-subtle">
                    {search.data[key].map((hit) => (
                      <Command.Item key={hit.id} value={`${key}-${hit.id}`} onSelect={() => go(hit.href)} className={itemClass}>
                        <span className="truncate">{hit.title}</span>
                        <span className="ml-auto truncate text-xs text-subtle">{hit.subtitle}</span>
                      </Command.Item>
                    ))}
                  </Command.Group>
                ) : null,
              )}
            <Command.Group heading="Pages" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-2xs [&_[cmdk-group-heading]]:text-subtle">
              {ALL_NAV.map((item) => (
                <Command.Item key={item.href} value={`${item.label} ${item.keywords ?? ""}`} onSelect={() => go(item.href)} className={itemClass}>
                  <item.icon />
                  {item.label}
                  <CornerDownLeft className="ml-auto !size-3 opacity-0 [[aria-selected=true]_&]:opacity-100" />
                </Command.Item>
              ))}
            </Command.Group>
            <Command.Group heading="Actions" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-2xs [&_[cmdk-group-heading]]:text-subtle">
              <Command.Item value="new evaluation run" onSelect={() => go("/evaluations/new")} className={itemClass}>
                <Plus /> New evaluation run
              </Command.Item>
              <Command.Item value="new prompt" onSelect={() => go("/prompts?new=1")} className={itemClass}>
                <Plus /> New prompt
              </Command.Item>
              <Command.Item value="import dataset" onSelect={() => go("/datasets?import=1")} className={itemClass}>
                <Plus /> Import dataset
              </Command.Item>
              <Command.Item value="create api key" onSelect={() => go("/settings?tab=api-keys")} className={itemClass}>
                <Plus /> Create API key
              </Command.Item>
            </Command.Group>
          </Command.List>
        </Command>
      </DialogContent>
    </Dialog>
  );
}
