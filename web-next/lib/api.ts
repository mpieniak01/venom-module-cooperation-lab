import * as hostTransport from "@/lib/optional-modules/transport";

const API = "/api/v1/cooperation-lab";

export function apiUrl(path: string): string {
  return adminUrl(API + path);
}
function adminUrl(relativeUrl: string): string {
  // Older compatible hosts only expose the same-origin transport.
  const localAdminUrl: unknown = Reflect.get(hostTransport, "getLocalAdminApiUrl");
  return typeof localAdminUrl === "function" ? localAdminUrl(relativeUrl) : relativeUrl;
}
export class ApiError extends Error {
  constructor(readonly code: string, readonly status: number) { super(code); }
}
function timeoutFor(path:string,method?:string){
  if(/^\/language\/(?:comparisons|studies|validation|coding|routing|direct|search|probe|pool|order)\/start$/.test(path))return 3600000;
  if(path==="/language/campaigns/plan"||path==="/language/comparisons/plan"||path==="/language/studies/plan")return 60000;
  if(path==="/language/openrouter/plans")return 60000;
  if(method==="POST"&&/^\/language\/openrouter\/runs\/[a-zA-Z0-9_-]+$/.test(path))return 3600000;
  return 10000;
}
export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const timeout=timeoutFor(path,init?.method);
  return fetchJson<T>(apiUrl(path), init, timeout);
}
export function routerModels<T>(path: "connected" | "connect" | `search?offset=${number}&limit=100`, init?: RequestInit) {
  return fetchJson<T>(adminUrl("/api/v1/openrouter/models/" + path), init);
}
async function responseError(response: Response) {
  if (response.status === 408 || response.status === 504) return new ApiError("request_timeout", response.status);
  let code = [401, 403].includes(response.status) ? "permission_denied" : "request_failed";
  try {
    const body = await response.json();
    const detail = body.detail ?? body;
    const candidate = typeof detail === "string" ? detail : detail.reason_code ?? detail.code;
    if (typeof candidate === "string" && /^[a-z0-9_]{1,80}$/.test(candidate) &&
        (code !== "permission_denied" || ["environment_read_only", "origin_denied"].includes(candidate))) code = candidate;
  } catch (error) {
    if (failureCode(error) === "request_timeout") throw error;
  }
  return new ApiError(code, response.status);
}
async function fetchJson<T>(url: string, init?: RequestInit, timeoutMs=10000): Promise<T> {
  const timeout = AbortSignal.timeout(timeoutMs);
  const response = await fetch(url, { ...init, signal: init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout, cache: "no-store" });
  if (!response.ok) throw await responseError(response);
  if (response.status === 204) return undefined as T;
  const body: unknown = await response.json();
  if (!body || typeof body !== "object") throw new ApiError("invalid_response", response.status);
  return body as T;
}
export function failureCode(error: unknown) {
  if (error instanceof ApiError) return error.code;
  if (error instanceof Error || error instanceof DOMException) {
    if (error.name === "TimeoutError") return "request_timeout";
    if (error.name === "SyntaxError") return "invalid_response";
    if (error.name === "AbortError") return "request_cancelled";
  }
  return "connection_unavailable";
}
