import {
  Activity,
  BarChart3,
  Bell,
  Boxes,
  Database,
  FlaskConical,
  GitCompareArrows,
  LayoutDashboard,
  ListTree,
  type LucideIcon,
  MessageSquareCode,
  Settings,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  keywords?: string;
}

export const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Observe",
    items: [
      { href: "/overview", label: "Overview", icon: LayoutDashboard, keywords: "dashboard home" },
      { href: "/traces", label: "Traces", icon: ListTree, keywords: "spans requests logs" },
      { href: "/analytics", label: "Analytics", icon: BarChart3, keywords: "latency cost tokens errors" },
      { href: "/alerts", label: "Alerts", icon: Bell, keywords: "incidents rules" },
    ],
  },
  {
    group: "Build",
    items: [
      { href: "/prompts", label: "Prompts", icon: MessageSquareCode, keywords: "templates versions playground" },
      { href: "/datasets", label: "Datasets", icon: Database, keywords: "records import" },
    ],
  },
  {
    group: "Evaluate",
    items: [
      { href: "/evaluations", label: "Evaluations", icon: FlaskConical, keywords: "runs metrics" },
      { href: "/experiments", label: "Experiments", icon: Boxes, keywords: "baseline regression" },
      { href: "/compare", label: "Model comparison", icon: GitCompareArrows, keywords: "models providers" },
    ],
  },
];

export const SETTINGS_ITEM: NavItem = { href: "/settings", label: "Settings", icon: Settings, keywords: "providers api keys members" };
export const HEALTH_ITEM: NavItem = { href: "/analytics?tab=models", label: "Provider health", icon: Activity };

export const ALL_NAV: NavItem[] = [...NAV.flatMap((g) => g.items), SETTINGS_ITEM];

export function titleFor(pathname: string): string {
  const match = ALL_NAV.filter((n) => pathname === n.href || pathname.startsWith(`${n.href}/`)).sort((a, b) => b.href.length - a.href.length)[0];
  return match?.label ?? "LLMInsight";
}
