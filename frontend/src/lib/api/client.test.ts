import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch, buildQuery, get, post, setApiProject, setUnauthorizedHandler } from "./client";

function mockFetch(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fn = vi.fn(async () => new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } }));
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("api client", () => {
  beforeEach(() => {
    document.cookie = "llminsight_csrf=csrf-abc";
    setApiProject("p-1");
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    setUnauthorizedHandler(null);
  });

  it("builds query strings, skipping empty values and repeating arrays", () => {
    expect(buildQuery({ a: 1, b: "", c: null, d: undefined, e: ["x", "y"], f: false })).toBe("?a=1&e=x&e=y&f=false");
    expect(buildQuery({})).toBe("");
  });

  it("sends the project header on reads but no CSRF token", async () => {
    const f = mockFetch(200, { ok: true });
    await get("/traces", { limit: 5 });
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/traces?limit=5");
    const h = init.headers as Record<string, string>;
    expect(h["X-Project-ID"]).toBe("p-1");
    expect(h["X-CSRF-Token"]).toBeUndefined();
  });

  it("sends the double-submit CSRF token on writes and can omit the project", async () => {
    const f = mockFetch(201, { id: 1 });
    await post("/organizations", { name: "x" }, { project: false });
    const init = (f.mock.calls[0] as unknown as [string, RequestInit])[1];
    const h = init.headers as Record<string, string>;
    expect(h["X-CSRF-Token"]).toBe("csrf-abc");
    expect(h["X-Project-ID"]).toBeUndefined();
    expect(init.body).toBe('{"name":"x"}');
  });

  it("turns error envelopes into ApiError with field errors", async () => {
    mockFetch(422, { error: { code: "validation_error", message: "Invalid", request_id: "r1", details: [{ loc: ["body", "notifications", "webhook_url"], msg: "Value error, Must be an http:// or https:// URL" }] } });
    const err = (await post("/x", {}).catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(422);
    expect(err.requestId).toBe("r1");
    expect(err.fieldErrors).toEqual({ "notifications.webhook_url": "Must be an http:// or https:// URL" });
  });

  it("calls the unauthorized handler on 401", async () => {
    mockFetch(401, { error: { code: "unauthenticated", message: "Sign in" } });
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    await expect(apiFetch("GET", "/auth/me")).rejects.toThrow("Sign in");
    expect(handler).toHaveBeenCalledOnce();
  });

  it("reports network failures with an actionable message", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    const err = (await get("/x").catch((e: unknown) => e)) as ApiError;
    expect(err.code).toBe("network_error");
    expect(err.message).toMatch(/backend is running/);
  });
});
