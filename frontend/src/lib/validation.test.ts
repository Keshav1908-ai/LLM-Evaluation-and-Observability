import { describe, expect, it } from "vitest";

import { passwordSchema, registerSchema } from "./validation";

describe("password policy (mirrors the backend)", () => {
  it.each([
    ["short1!A", false],
    ["alllowercaseletters", false],
    ["lowercase123", false],
    ["Lowercase123", true],
    ["lowercase-123", true],
    ["Correct-Horse-Battery", true],
  ])("%s → %s", (pw, ok) => {
    expect(passwordSchema.safeParse(pw).success).toBe(ok);
  });

  it("requires matching confirmation", () => {
    const r = registerSchema.safeParse({ email: "a@b.co", password: "Lowercase123", confirm: "Lowercase124" });
    expect(r.success).toBe(false);
    expect(r.error?.issues[0].path).toEqual(["confirm"]);
  });
});
