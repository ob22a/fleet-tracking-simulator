// Thin fetch wrapper: JSON in/out, X-Author header, problem+json errors.

export class ApiError extends Error {
  status: number;
  body: any;
  constructor(status: number, body: any) {
    super(body?.detail || body?.title || `HTTP ${status}`);
    this.status = status;
    this.body = body;
  }
}

let authorName = localStorage.getItem("vsim.author") || "";
let adminToken = localStorage.getItem("vsim.adminToken") || "";

export function setAuthor(name: string) {
  authorName = name;
  localStorage.setItem("vsim.author", name);
}
export function getAuthor() {
  return authorName;
}
export function setAdminToken(tok: string) {
  adminToken = tok;
  localStorage.setItem("vsim.adminToken", tok);
}

export async function api<T = any>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (authorName) headers["X-Author"] = authorName;
  if (adminToken) headers["X-Admin-Token"] = adminToken;
  const res = await fetch(`/api/v1${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const data = text ? JSON.parse(text) : undefined;
  if (res.status === 401 && !retried) {
    // the server was started with server.adminToken: ask once, remember it in this browser, retry
    const tok = window.prompt("This simulator needs an admin token for changes. Enter it:", "");
    if (tok) {
      setAdminToken(tok.trim());
      return api<T>(method, path, body, true);
    }
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const get = <T = any>(p: string) => api<T>("GET", p);
export const post = <T = any>(p: string, b?: unknown) => api<T>("POST", p, b ?? {});
export const patch = <T = any>(p: string, b: unknown) => api<T>("PATCH", p, b);
export const put = <T = any>(p: string, b: unknown) => api<T>("PUT", p, b);
export const del = (p: string) => api<void>("DELETE", p);

export function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    const v = e.body?.violations as { message: string }[] | undefined;
    return v && v.length ? `${e.message} ${v.map((x) => x.message).join(" · ")}` : e.message;
  }
  return e instanceof Error ? e.message : String(e);
}
