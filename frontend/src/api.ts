let csrfToken = "";

export async function bootstrapAuth() {
  const result = await request<Record<string, any>>("/api/auth/status", {}, false);
  csrfToken = String(result.csrf_token || "");
  return result;
}

export async function bootstrapWorkbench() {
  const result = await request<{
    version: number;
    auth: Record<string, any>;
    preferences: Record<string, any>;
    accounts: { items?: Record<string, any>[]; active_account_id?: string };
  }>("/api/workbench-bootstrap", {}, false);
  csrfToken = String(result.auth?.csrf_token || "");
  return result;
}

export async function request<T>(url: string, options: RequestInit = {}, includeCsrf = true): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (includeCsrf && csrfToken && !["GET", "HEAD"].includes(String(options.method || "GET").toUpperCase())) {
    headers.set("X-Yunyu-CSRF", csrfToken);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(url, { credentials: "include", ...options, headers });
  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  const payload = isJson ? await response.json() : await response.text();
  if (!response.ok) {
    if (response.status === 401) {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.assign(`/login?next=${next}`);
    }
    const detail = typeof payload === "object" && payload ? payload.detail : payload;
    const error = new Error(String(detail || `请求失败（${response.status}）`));
    (error as any).status = response.status;
    (error as any).code = typeof payload === "object" && payload ? (payload as any).code : "";
    throw error;
  }
  return payload as T;
}

export const get = <T,>(url: string) => request<T>(url);
export const post = <T,>(url: string, payload: unknown) =>
  request<T>(url, { method: "POST", body: payload instanceof FormData ? payload : JSON.stringify(payload ?? {}) });
export const patch = <T,>(url: string, payload: unknown) =>
  request<T>(url, { method: "PATCH", body: payload instanceof FormData ? payload : JSON.stringify(payload ?? {}) });
export const del = <T,>(url: string) => request<T>(url, { method: "DELETE" });

export function eventStream(runId: string, after = 0, accountId = "") {
  const suffix = accountId ? `&account_id=${encodeURIComponent(accountId)}` : "";
  return new EventSource(`/api/agent/runs/${encodeURIComponent(runId)}/events?after=${after}${suffix}`, { withCredentials: true });
}

export function productionEventStream(runId: string, after = 0, accountId = "") {
  const suffix = accountId ? `&account_id=${encodeURIComponent(accountId)}` : "";
  return new EventSource(`/api/production/runs/${encodeURIComponent(runId)}/events?after=${after}${suffix}`, { withCredentials: true });
}

export function shortVideoEventStream(jobId: string, after = 0, accountId = "") {
  const suffix = accountId ? `&account_id=${encodeURIComponent(accountId)}` : "";
  return new EventSource(`/api/shortvideo/jobs/${encodeURIComponent(jobId)}/events?after=${after}${suffix}`, { withCredentials: true });
}
