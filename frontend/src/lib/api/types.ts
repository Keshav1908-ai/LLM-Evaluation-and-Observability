/** Friendly aliases over the generated OpenAPI types (`npm run gen:api` regenerates schema.d.ts). */
import type { components } from "./schema";

type S = components["schemas"];

export type Me = S["MeOut"];
export type User = Me["user"];
export type Organization = S["OrganizationOut"];
export type Project = S["ProjectOut"];
export type ProjectSettings = S["ProjectSettings"];
export type Environment = S["EnvironmentOut"];
export type ApiKey = S["ApiKeyOut"];
export type ApiKeyCreated = S["ApiKeyCreated"];
export type ApiKeyRotated = S["ApiKeyRotated"];
export type OrgMember = S["MemberOut"];
export type ProjectMember = S["ProjectMemberOut"];
export type Invitation = S["InvitationOut"];
export type AuditLog = S["AuditLogOut"];

export type Provider = S["ProviderOut"];
export type ProviderCreate = S["ProviderCreate"];
export type ProviderTest = S["ProviderTestOut"];
export type ProviderKind = ProviderCreate["provider"];
export type CatalogEntry = {
  key: ProviderKind;
  label: string;
  requires_api_key: boolean;
  requires_base_url: boolean;
  default_base_url: string | null;
  supports_model_discovery: boolean;
  supports_streaming: boolean;
};
export type ModelEntry = S["ModelOut"];
export type Pricing = S["PricingOut"];

export type TraceSummary = S["TraceSummary"];
export type TraceDetail = S["TraceDetail"];
export type SpanSummary = S["SpanSummary"];
export type SpanDetail = S["SpanDetail"];
export type TraceFacets = S["TraceFacets"];
export type TraceNote = S["NoteOut"];
export type CursorPage<T> = { items: T[]; next_cursor: string | null; total?: number | null };

export type Prompt = S["PromptOut"];
export type PromptDetail = S["PromptDetail"];
export type PromptVersion = S["app__modules__prompts__schemas__VersionOut"];
export type PromptMessage = S["Message"];
export type ModelConfiguration = S["ModelConfiguration"];
export type PromptDiff = S["DiffOut"];
export type ExecuteRequest = S["ExecuteRequest"];
export type ExecuteResponse = S["ExecuteResponse"];
export type ExecutionResult = S["ExecutionOut"];

export type Dataset = S["DatasetOut"];
export type DatasetDetail = S["DatasetDetail"];
export type DatasetVersion = S["app__modules__datasets__schemas__VersionOut"];
export type DatasetRecord = S["RecordOut"];
export type ImportReport = S["ImportReport"];

export type Evaluation = S["EvaluationOut"];
export type EvaluationDetail = S["EvaluationDetail"];
export type EvaluationCreate = S["EvaluationCreate"];
export type EvalResult = S["ResultOut"];
export type EvalProgress = S["ProgressOut"];
export type MetricIn = S["MetricIn"];
export type Experiment = S["ExperimentOut"];
export type ExperimentDetail = S["ExperimentDetail"];

export type AlertRule = S["RuleOut"];
export type AlertRuleIn = S["RuleIn"];
export type AlertEvent = S["EventOut"];
export type AlertTest = S["TestOut"];
export type Job = S["JobOut"];

export type Page<T> = { items: T[]; total: number; page: number; page_size: number };

export interface MetricInfo {
  name: string;
  family: string;
  version: string;
  description: string;
  requires: string[];
  default_params: Record<string, unknown>;
  default_threshold: number | null;
  needs_judge: boolean;
  custom: boolean;
}

export interface NotificationItem {
  id: string;
  project_id: string | null;
  kind: string;
  severity: "info" | "warning" | "critical" | string;
  title: string;
  body: string;
  link: string | null;
  read_at: string | null;
  created_at: string;
}

export interface SearchHit {
  id: string;
  title: string;
  subtitle: string;
  href: string;
}
export type SearchResults = Record<"traces" | "prompts" | "datasets" | "experiments" | "evaluations", SearchHit[]>;

// ── Analytics (the API returns plain JSON objects for these) ──────────────────
export interface Window {
  start: string;
  end: string;
  granularity?: string;
}
export interface Breakdown {
  key: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost: number;
  cost_share: number;
  request_share: number;
  error_rate: number;
  avg_latency_ms: number | null;
}
export interface RequestPoint {
  bucket: string;
  requests: number;
  errors: number;
  error_rate: number;
  avg_latency_ms: number | null;
  input_tokens: number;
  output_tokens: number;
  cost: number;
  rpm: number;
}
export interface LatencyPoint {
  bucket: string;
  p50: number | null;
  p90: number | null;
  p95: number | null;
  p99: number | null;
}
export interface Totals {
  requests: number;
  successful: number;
  failed: number;
  error_rate: number;
  avg_latency_ms: number | null;
  latency_p50_ms: number | null;
  latency_p90_ms: number | null;
  latency_p95_ms: number | null;
  latency_p99_ms: number | null;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_cost: number;
  sessions: number;
  eval_pass_rate: number | null;
  eval_checks: number;
  eval_runs: number;
  eval_includes_simulated: boolean;
  definition: string;
  open_alerts: number;
  demo_traces: number;
  deltas: Record<string, number | null>;
  cost_is_estimate: boolean;
}
export interface Overview {
  window: Window;
  totals: Totals;
  series: RequestPoint[];
  latency_series: LatencyPoint[];
  models: Breakdown[];
  providers: Breakdown[];
}
export interface LatencyAnalytics {
  window: Window;
  percentiles: Record<string, number | null>;
  series: LatencyPoint[];
  histogram: { bucket: string; count: number }[];
  slow_spans: { name: string; type: string; count: number; avg_ms: number; p95_ms: number; total_ms: number; total_cost: number; error_rate: number }[];
}
export interface CostAnalytics {
  window: Window;
  is_estimate: boolean;
  disclaimer: string;
  total: number;
  series: { bucket: string; cost: number }[];
  by_provider: Breakdown[];
  by_model: Breakdown[];
  by_environment: Breakdown[];
  by_prompt: Breakdown[];
  by_tag: Breakdown[];
}
export interface TokenAnalytics {
  window: Window;
  series: { bucket: string; input_tokens: number; output_tokens: number }[];
  totals: { input_tokens: number; output_tokens: number; total_tokens: number };
  by_model: Breakdown[];
}
export interface RequestAnalytics {
  window: Window;
  series: RequestPoint[];
  throughput: { requests_per_hour: number; requests_per_minute: number; peak_rpm: number };
  by_environment: Breakdown[];
}
export interface ErrorAnalytics {
  window: Window;
  series: { bucket: string; errors: number; error_rate: number }[];
  error_spans_without_details: number;
  by_category: { category: string; count: number }[];
  top_errors: { category: string; message: string; count: number; span: string; model: string | null }[];
}
export interface ModelRow {
  provider: string;
  model: string;
  requests: number;
  share: number;
  error_rate: number;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  ttft_p50_ms: number | null;
  input_tokens: number;
  output_tokens: number;
  tokens_per_second: number | null;
  cost: number;
  cost_per_request: number | null;
  health: "healthy" | "degraded" | "unhealthy" | string;
}
export interface QualityAnalytics {
  window: Window;
  metrics: string[];
  points: ({ run_id: string; run_name: string; completed_at: string; is_simulated: boolean } & Record<string, number | string | boolean | null>)[];
  regressions: { run_id: string; run_name: string; completed_at: string; metrics: string[]; baseline_run_id: string }[];
  eval_pass_rate: number | null;
  eval_checks: number;
  eval_runs: number;
  eval_includes_simulated: boolean;
  definition: string;
}
export interface AlertSummary {
  open: number;
  acknowledged: number;
  resolved: number;
  by_severity: Record<string, number>;
  rules: number;
}

// ── Evaluation summaries ──────────────────────────────────────────────────────
export interface MetricSummary {
  n: number;
  skipped: number;
  mean: number | null;
  median: number | null;
  p10: number | null;
  min: number | null;
  max: number | null;
  stdev: number | null;
  pass_rate: number | null;
  threshold: number | null;
  histogram: number[];
}
export interface VariantSummary {
  variant_key: string;
  label: string;
  model: string;
  provider: string;
  prompt_version_id: string | null;
  total: number;
  completed: number;
  failed: number;
  failure_rate: number;
  metrics: Record<string, MetricSummary>;
  weighted_score: number | null;
  latency_ms: { mean: number | null; p50: number | null; p90: number | null; p95: number | null };
  ttft_ms: { p50: number | null; p95: number | null };
  tokens: { input_total: number; output_total: number; mean_output: number | null; throughput_tokens_per_s: number | null };
  cost: { total: number | null; per_item: number | null; is_estimate: boolean };
}
export interface VariantInfo {
  key: string;
  label: string;
  provider: string;
  model: string;
  connection_name?: string;
  prompt_name?: string | null;
  prompt_version_number?: number | null;
  prompt_version_id?: string | null;
}
export interface RunMetricInfo {
  name: string;
  family: string;
  version: string;
  threshold: number | null;
  weight: number | null;
}
export interface RegressionReport {
  baseline_run_id: string;
  baseline_name: string;
  regressed: boolean;
  regressed_metrics: string[];
  thresholds: { absolute: number; percentage: number };
  comparisons: {
    variant_key: string;
    baseline_variant_key: string;
    metric: string;
    baseline: number | null;
    current: number | null;
    delta: number | null;
    pct_change: number | null;
    regressed: boolean;
  }[];
  record_regressions: Record<string, { record_key: string; model: string; baseline: number; current: number; delta: number }[]>;
}
export interface CompareRow {
  run_id: string;
  run_name: string;
  created_at: string;
  variant_key: string;
  label: string;
  model: string;
  provider: string;
  metrics: Record<string, number | null>;
  pass_rates: Record<string, number | null>;
  latency_p50: number | null;
  latency_p95: number | null;
  input_tokens: number;
  output_tokens: number;
  cost_total: number | null;
  failure_rate: number;
  weighted_score: number | null;
  is_simulated: boolean;
  regressed: boolean | null;
}
export interface RecordComparison {
  metric: string;
  variants: { key: string; label: string; model: string }[];
  total: number;
  page: number;
  page_size: number;
  items: {
    record_id: string;
    index: number;
    input: unknown;
    expected_output: string | null;
    outputs: Record<string, { output: string | null; status: string; score: number | null; passed: boolean | null; explanation: string | null; latency_ms: number | null; cost: number | null; error: unknown }>;
  }[];
}
