import { fireEvent, render, screen } from "@testing-library/react";
import * as React from "react";
import { describe, expect, it } from "vitest";

import type { SpanSummary } from "@/lib/api/types";

import { buildTree, Waterfall } from "./waterfall";

const T0 = Date.parse("2026-06-01T12:00:00Z");
function span(id: string, parent: string | null, start: number, end: number, extra: Partial<SpanSummary> = {}): SpanSummary {
  return {
    id,
    span_identifier: id,
    parent_span_identifier: parent,
    parent_span_id: parent,
    name: id,
    type: "custom",
    start_time: new Date(T0 + start).toISOString(),
    end_time: new Date(T0 + end).toISOString(),
    duration_ms: end - start,
    status: "ok",
    ...extra,
  } as SpanSummary;
}

const SPANS = [
  span("answer", "root", 400, 900, { type: "llm" }),
  span("root", null, 0, 1000, { type: "agent" }),
  span("retrieve", "root", 10, 300, { type: "retrieval" }),
  span("embed", "retrieve", 20, 60, { type: "embedding" }),
  span("tool", "root", 310, 390, { type: "tool", status: "error", has_error: true }),
];

describe("buildTree", () => {
  it("nests children under parents and orders siblings by start time", () => {
    const [root, ...rest] = buildTree(SPANS);
    expect(rest).toHaveLength(0);
    expect(root.span.id).toBe("root");
    expect(root.children.map((c) => c.span.id)).toEqual(["retrieve", "tool", "answer"]);
    expect(root.children[0].children[0]).toMatchObject({ depth: 2, span: { id: "embed" } });
  });

  it("treats spans with a missing parent as roots instead of dropping them", () => {
    const roots = buildTree([span("orphan", "gone", 0, 10), span("r", null, 5, 20)]);
    expect(roots.map((r) => r.span.id)).toEqual(["orphan", "r"]);
  });
});

function Harness() {
  const [sel, setSel] = React.useState<string | null>("root");
  return <Waterfall spans={SPANS} selectedId={sel} onSelect={setSel} />;
}

describe("<Waterfall>", () => {
  it("renders an accessible tree and marks the failed span", () => {
    render(<Harness />);
    const items = screen.getAllByRole("treeitem");
    expect(items.map((i) => i.getAttribute("data-span"))).toEqual(["root", "retrieve", "embed", "tool", "answer"]);
    expect(items[0]).toHaveAttribute("aria-level", "1");
    expect(items[2]).toHaveAttribute("aria-level", "3");
    expect(items[0]).toHaveAttribute("aria-selected", "true");
  });

  it("moves selection with arrow keys and j/k, and collapses with ←", () => {
    render(<Harness />);
    const tree = screen.getByRole("tree");
    fireEvent.keyDown(tree, { key: "ArrowDown" });
    fireEvent.keyDown(tree, { key: "j" });
    expect(screen.getAllByRole("treeitem")[2]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(tree, { key: "k" });
    fireEvent.keyDown(tree, { key: "ArrowLeft" }); // collapse "retrieve"
    expect(screen.queryByText("embed")).not.toBeInTheDocument();
    fireEvent.keyDown(tree, { key: "ArrowRight" });
    expect(screen.getAllByText("embed").length).toBeGreaterThan(0);
  });

  it("selects a span on click", () => {
    render(<Harness />);
    fireEvent.click(screen.getAllByRole("treeitem")[4]);
    expect(screen.getAllByRole("treeitem")[4]).toHaveAttribute("aria-selected", "true");
  });
});
