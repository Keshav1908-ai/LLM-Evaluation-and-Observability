// k6 load test for trace ingestion + the trace list. Provided for teams that standardise on k6.
// NOTE: the numbers published in benchmarks/README.md were measured with bench_api.py, not with this script.
//
//   k6 run -e BASE_URL=http://127.0.0.1:8000 -e API_KEY=lli_... benchmarks/k6/ingest.js
import http from "k6/http";
import { check } from "k6";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8000";
const KEY = __ENV.API_KEY;

export const options = {
  scenarios: {
    ingest: { executor: "constant-vus", vus: 8, duration: "60s", exec: "ingest" },
    read: { executor: "constant-vus", vus: 4, duration: "60s", exec: "read", startTime: "5s" },
  },
  thresholds: {
    "http_req_failed": ["rate<0.01"],
    "http_req_duration{scenario:ingest}": ["p(95)<2000"],
    "http_req_duration{scenario:read}": ["p(95)<500"],
  },
};

const headers = { Authorization: `Bearer ${KEY}`, "Content-Type": "application/json" };

function trace(i) {
  const t0 = Date.now() - 2000;
  const iso = (ms) => new Date(t0 + ms).toISOString();
  return {
    trace_id: `k6-${__VU}-${__ITER}-${i}`,
    name: "support-agent",
    environment: "production",
    spans: [
      { span_id: "root", name: "agent", type: "agent", start_time: iso(0), end_time: iso(1500) },
      { span_id: "ret", parent_span_id: "root", name: "retrieve", type: "retrieval", start_time: iso(10), end_time: iso(300) },
      { span_id: "llm", parent_span_id: "root", name: "generate", type: "llm", provider: "openai", model: "gpt-4o-mini",
        start_time: iso(320), end_time: iso(1480), input_tokens: 800, output_tokens: 120 },
    ],
  };
}

export function ingest() {
  const batch = { traces: Array.from({ length: 50 }, (_, i) => trace(i)) };
  const r = http.post(`${BASE}/api/v1/traces/batch`, JSON.stringify(batch), { headers });
  check(r, { accepted: (res) => res.status === 202 });
}

export function read() {
  const r = http.get(`${BASE}/api/v1/traces?limit=50`, { headers });
  check(r, { ok: (res) => res.status === 200 });
}
