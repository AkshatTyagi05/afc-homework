export class ApiError extends Error {
  details: Record<string, unknown>;
  constructor(message: string, details: Record<string, unknown> = {}) { super(message); this.details = details; }
}
export async function request<T>(url: string, body?: unknown): Promise<T> {
  let response: Response;
  try { response = await fetch(url, body === undefined ? undefined : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); }
  catch { throw new ApiError('Cannot reach the API. Start the backend on localhost:8000 and try again.'); }
  let data: any;
  try { data = await response.json(); } catch { throw new ApiError(`The API returned an unreadable response (HTTP ${response.status}).`); }
  if (!response.ok) {
    const message = data?.error?.message || (Array.isArray(data?.detail) ? data.detail.map((d: any) => `${d.loc?.slice(1).join('.') || 'Input'}: ${d.msg}`).join('; ') : data?.detail) || `Request failed (HTTP ${response.status}).`;
    throw new ApiError(typeof message === 'string' ? message : JSON.stringify(message), data?.error?.details || {});
  }
  return data as T;
}
export const errorText = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong.';

/** crypto.randomUUID only exists on https/localhost pages; this falls back so the app never crashes on a LAN IP. */
export const uuid = (): string =>
  typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
