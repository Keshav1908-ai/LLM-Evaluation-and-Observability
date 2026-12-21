import { describe, expect, it } from "vitest";

import { colorMap, envColor, SERIES, spanColor } from "./utils";

describe("colour assignment", () => {
  it("maps stored environment colour names to swatches with a fallback", () => {
    expect(envColor("emerald")).toBe("#10b981");
    expect(envColor("not-a-colour")).toBe(envColor("slate"));
    expect(envColor(null)).toBe(envColor("slate"));
  });

  it("gives each span type a fixed series slot", () => {
    expect(spanColor("agent")).toBe(SERIES[0]);
    expect(spanColor("llm")).toBe(SERIES[1]);
  });

  it("assigns categorical colours independent of input order", () => {
    const m = colorMap(["c", "a", "b"]);
    expect([m.a, m.b, m.c]).toEqual(SERIES.slice(0, 3));
    expect(colorMap(["b", "c", "a"])).toEqual(m);
  });
});
