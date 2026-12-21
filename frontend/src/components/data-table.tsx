"use client";

import {
  type ColumnDef,
  createSortedRowModel,
  FlexRender,
  rowSortingFeature,
  sortFn_alphanumeric,
  sortFn_basic,
  sortFn_datetime,
  sortFn_text,
  type SortingState,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

/** Feature set shared by every table in the app (TanStack Table v9 registers features explicitly). */
export const tableFeatureSet = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric, text: sortFn_text, datetime: sortFn_datetime, basic: sortFn_basic },
});

export type Column<T> = ColumnDef<typeof tableFeatureSet, T & object, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
export type { SortingState };

interface ColMeta {
  align?: "right";
  width?: number | string;
}

/**
 * Sorting is client-side unless `manualSorting` is set, in which case the parent owns `sorting`
 * and refetches server-sorted rows.
 */
export function DataTable<T extends object>({
  columns,
  data,
  onRowClick,
  rowHref,
  sorting: controlledSorting,
  onSortingChange,
  manualSorting,
  getRowId,
  className,
  dense,
  rowClassName,
  caption,
}: {
  columns: Column<T>[];
  data: T[];
  onRowClick?: (row: T) => void;
  rowHref?: (row: T) => string;
  sorting?: SortingState;
  onSortingChange?: (s: SortingState) => void;
  manualSorting?: boolean;
  getRowId?: (row: T) => string;
  className?: string;
  dense?: boolean;
  rowClassName?: (row: T) => string | undefined;
  caption?: string;
}) {
  const [localSorting, setLocalSorting] = React.useState<SortingState>([]);
  const sorting = controlledSorting ?? localSorting;
  const table = useTable({
    features: tableFeatureSet,
    columns,
    data,
    state: { sorting },
    onSortingChange: (updater) => {
      const next = typeof updater === "function" ? updater(sorting) : updater;
      if (onSortingChange) onSortingChange(next);
      else setLocalSorting(next);
    },
    manualSorting,
    getRowId: getRowId ? (row) => getRowId(row as T) : undefined,
  });

  const interactive = Boolean(onRowClick || rowHref);
  const activate = (row: T, newTab = false) => {
    const href = rowHref?.(row);
    if (href) {
      if (newTab) window.open(href, "_blank");
      else window.dispatchEvent(new CustomEvent("llminsight:navigate", { detail: href }));
    } else onRowClick?.(row);
  };

  return (
    <div className={cn("overflow-x-auto", className)}>
      <table className="w-full border-collapse text-sm">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          {table.getHeaderGroups().map((hg) => (
            <tr key={hg.id} className="border-b border-line">
              {hg.headers.map((header) => {
                const canSort = header.column.getCanSort();
                const dir = header.column.getIsSorted();
                const meta = (header.column.columnDef.meta ?? {}) as ColMeta;
                return (
                  <th
                    key={header.id}
                    scope="col"
                    aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : undefined}
                    className={cn("h-8 px-3 text-left text-xs font-medium whitespace-nowrap text-subtle", meta.align === "right" && "text-right")}
                    style={{ width: meta.width }}
                  >
                    {header.isPlaceholder ? null : canSort ? (
                      <button
                        type="button"
                        onClick={header.column.getToggleSortingHandler()}
                        className={cn("inline-flex cursor-pointer items-center gap-1 hover:text-fg", meta.align === "right" && "flex-row-reverse")}
                      >
                        <FlexRender header={header} />
                        {dir === "asc" ? <ArrowUp className="size-3" /> : dir === "desc" ? <ArrowDown className="size-3" /> : <span className="size-3" />}
                      </button>
                    ) : (
                      <FlexRender header={header} />
                    )}
                  </th>
                );
              })}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.map((row) => (
            <tr
              key={row.id}
              className={cn("border-b border-line last:border-0", interactive && "cursor-pointer hover:bg-panel-2 focus-visible:bg-panel-2", rowClassName?.(row.original as T))}
              onClick={(e) => {
                if ((e.target as HTMLElement).closest("button,a,input,[role=checkbox]")) return;
                if (interactive) activate(row.original as T, e.metaKey || e.ctrlKey);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && interactive && e.target === e.currentTarget) activate(row.original as T);
              }}
              tabIndex={interactive ? 0 : undefined}
            >
              {row.getAllCells().map((cell) => {
                const meta = (cell.column.columnDef.meta ?? {}) as ColMeta;
                return (
                  <td key={cell.id} className={cn("px-3 align-middle", dense ? "h-9" : "h-11", meta.align === "right" && "text-right tabular-nums")}>
                    <FlexRender cell={cell} />
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
