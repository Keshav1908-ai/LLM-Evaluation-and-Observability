import { describe, expect, it } from "vitest";

import { ago, compact, inputPreview, metricLabel, ms, pct, signed, usd } from "./format";

describe("format", () => {
  it("renders missing values as an em dash", () => {
    for (const f of [ms, compact, usd, pct, signed]) expect(f(null)).toBe("—");
    expect(ms(Number.NaN)).toBe("—");
  });

  it("formats durations across units", () => {
    expect(ms(0)).toBe("0 ms");
    expect(ms(0.25)).toBe("0.25 ms");
    expect(ms(412.4)).toBe("412 ms");
    expect(ms(1840)).toBe("1.84 s");
    expect(ms(12_500)).toBe("12.5 s");
    expect(ms(125_000)).toBe("2m 5s");
  });

  it("keeps sub-cent precision for costs", () => {
    expect(usd(0)).toBe("$0.00");
    expect(usd(1.2345)).toBe("$1.23");
    expect(usd(0.0123)).toBe("$0.012");
    expect(usd(0.000_42)).toBe("$0.00042");
    expect(usd(1234)).toBe("$1,234");
  });

  it("formats signed deltas with a true minus sign", () => {
    expect(signed(0.0421)).toBe("+0.042");
    expect(signed(-0.5, 1)).toBe("−0.5");
    expect(signed(0)).toBe("±0.000");
  });

  it("formats relative times", () => {
    const now = Date.parse("2026-12-21T12:00:00Z");
    expect(ago("2026-12-21T11:59:30Z", now)).toBe("just now");
    expect(ago("2026-12-21T11:15:00Z", now)).toBe("45m ago");
    expect(ago("2026-12-21T02:00:00Z", now)).toBe("10h ago");
    expect(ago("2026-12-18T12:00:00Z", now)).toBe("3d ago");
  });

  it("labels metrics", () => {
    expect(metricLabel("ndcg_at_k")).toBe("NDCG@k");
    expect(metricLabel("semantic_similarity")).toBe("Semantic similarity");
    expect(metricLabel("custom:tone_check")).toBe("Custom: Tone check");
  });

  it("previews dataset inputs by their question-like field", () => {
    expect(inputPreview({ question: "How do I reset?", context: "…" })).toBe("How do I reset?");
    expect(inputPreview("plain")).toBe("plain");
    expect(inputPreview({ a: 1 })).toBe('{"a":1}');
  });

  it("formats percentages and compact numbers", () => {
    expect(pct(0.082)).toBe("8.2%");
    expect(compact(847_300)).toBe("847.3K");
  });
});
