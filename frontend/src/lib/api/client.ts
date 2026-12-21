/**
 * Minimal typed fetch client for the LLMInsight API (proxied same-origin under /api).
 *
 * - Session auth uses the HttpOnly cookie set by the backend; this module never sees it.
 * - Mutating requests carry the double-submit CSRF token read from the readable csrf cookie.
 * - Project-scoped requests carry X-Project-ID from the workspace store.
 */

export const CSRF_COOKIE = "llminsight_csrf";
const PROJECT_KEY = "llminsight.project";

export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;
  requestId: string | null;

  constructor(status: number, code: string, message: string, details?: unknown, requestId?: string | null) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId ?? null;
  }

  /** Field-level validation messages, when the backend returned them. */
  get fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    if (Array.isArray(this.details)) {
      for (const d of this.details as { loc?: unknown[]; msg?: string }[]) {
        const field = (d.loc ?? []).filter((p) => p !== "body").join(".");
        if (field && d.msg) out[field] = d.msg.replace(/^Value error, /, "");
      }
    }
    return out;
  }
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.split("=")[1]) : null;
}

let currentProjectId: string | null = null;

export function setApiProject(id: string | null) {
  if (id === currentProjectId) return; // idempotent: called during render by the workspace provider
  currentProjectId = id;
  if (typeof window !== "undefined") {
    if (id) window.localStorage.setItem(PROJECT_KEY, id);
    else window.localStorage.removeItem(PROJECT_KEY);
  }
}

export function storedProjectId(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(PROJECT_KEY);
}

export function getApiProject(): string | null {
  return currentProjectId;
}

type Query = Record<string, string | number | boolean | null | undefined | string[]>;

export function buildQuery(query?: Query): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((item) => params.append(k, item));
    else params.set(k, String(v));
  }
  const s = params.toString();
  return s ? `?${s}` : "";
}

export interface RequestOptions {
  query?: Query;
  body?: unknown;
  form?: FormData;
  signal?: AbortSignal;
  /** Send X-Project-ID (default true). */
  project?: boolean;
  headers?: Record<string, string>;
}

let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn;
}

export async function apiFetch(method: string, path: string, opts: RequestOptions = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && method !== "HEAD") {
    const csrf = readCookie(CSRF_COOKIE);
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  if (opts.project !== false && currentProjectId) headers["X-Project-ID"] = currentProjectId;

  let response: Response;
  try {
    response = await fetch(`/api/v1${path}${buildQuery(opts.query)}`, {
      method,
      headers,
      body: opts.form ?? (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
      credentials: "same-origin",
      signal: opts.signal,
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError(0, "network_error", "Can't reach the LLMInsight API. Check that the backend is running.");
  }
  if (!response.ok) {
    let payload: { error?: { code?: string; message?: string; details?: unknown; request_id?: string } } = {};
    try {
      payload = await response.json();
    } catch {
      /* non-JSON error body */
    }
    const e = payload.error ?? {};
    const error = new ApiError(
      response.status,
      e.code ?? `http_${response.status}`,
      e.message ?? (response.status >= 500 ? "The server hit an unexpected error." : response.statusText || "Request failed"),
      e.details,
      e.request_id ?? response.headers.get("x-request-id"),
    );
    if (response.status === 401 && onUnauthorized) onUnauthorized();
    throw error;
  }
  return response;
}

export async function api<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
  const response = await apiFetch(method, path, opts);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const get = <T>(path: string, query?: Query, opts: Omit<RequestOptions, "query"> = {}) => api<T>("GET", path, { ...opts, query });
export const post = <T>(path: string, body?: unknown, opts: RequestOptions = {}) => api<T>("POST", path, { ...opts, body });
export const patch = <T>(path: string, body?: unknown, opts: RequestOptions = {}) => api<T>("PATCH", path, { ...opts, body });
export const put = <T>(path: string, body?: unknown, opts: RequestOptions = {}) => api<T>("PUT", path, { ...opts, body });
export const del = <T>(path: string, opts: RequestOptions = {}) => api<T>("DELETE", path, opts);

/** Download an export endpoint through fetch (so auth headers apply) and save it. */
export async function downloadFile(path: string, query: Query, fallbackName: string) {
  const response = await apiFetch("GET", path, { query });
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}
