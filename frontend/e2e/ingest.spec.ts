import { expect, test } from "@playwright/test";

import { API, registerFreshUser } from "./helpers";

test("create an ingest key, send a trace with it, inspect the waterfall", async ({ page, request }) => {
  await registerFreshUser(page);

  // Create a key through the UI; the full key is shown exactly once.
  await page.goto("/settings?tab=api-keys");
  await page.getByRole("button", { name: "Create key" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill("e2e ingest");
  await page.getByRole("dialog").getByRole("button", { name: "Create key" }).click();
  await expect(page.getByRole("heading", { name: "Copy your new key" })).toBeVisible();
  const key = ((await page.getByTestId("new-api-key").textContent()) ?? "").trim();
  expect(key).toMatch(/^lli_/);
  await page.getByRole("button", { name: "I've stored it" }).click();

  // Ingest through the public API exactly as the SDK does.
  const start = Date.now() - 2_000;
  const iso = (ms: number) => new Date(start + ms).toISOString();
  const res = await request.post(`${API}/api/v1/traces`, {
    headers: { Authorization: `Bearer ${key}` },
    data: {
      trace_id: `e2e-${start}`,
      name: "e2e-support-agent",
      environment: "production",
      input: { question: "Where is my order? card 4111 1111 1111 1111" },
      spans: [
        { span_id: "root", name: "agent", type: "agent", start_time: iso(0), end_time: iso(1200) },
        { span_id: "ret", parent_span_id: "root", name: "retrieve", type: "retrieval", start_time: iso(10), end_time: iso(300) },
        {
          span_id: "llm", parent_span_id: "root", name: "generate", type: "llm", provider: "openai", model: "gpt-4o-mini",
          start_time: iso(320), end_time: iso(1180), input_tokens: 420, output_tokens: 80, status: "error",
          error: { type: "RateLimitError", message: "429", category: "rate_limit" },
        },
      ],
    },
  });
  expect(res.status()).toBeLessThan(300);

  await page.goto("/traces");
  await page.getByText("e2e-support-agent").first().click();
  await expect(page).toHaveURL(/\/traces\/[0-9a-f-]{36}/);
  const tree = page.getByRole("tree", { name: "Span tree" });
  await expect(tree.getByRole("treeitem")).toHaveCount(3);
  // The failed span is selected by default and its error is shown.
  await expect(tree.locator('[aria-selected="true"]')).toContainText("generate");
  // Credit-card numbers are redacted before storage by the default policy.
  await page.getByRole("tab", { name: "Input" }).first().click();
  await expect(page.getByText("[REDACTED:credit_card]").first()).toBeVisible();
});

test("an invalid API key is rejected", async ({ request }) => {
  const res = await request.get(`${API}/api/v1/traces`, { headers: { Authorization: "Bearer lli_invalid_key_for_test" } });
  expect(res.status()).toBe(401);
});
