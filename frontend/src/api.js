const _checkOk = r =>
  r.ok ? r.json() : r.json().catch(() => ({})).then(body => {
    throw new Error(body?.detail || body?.message || r.statusText || `HTTP ${r.status}`);
  });

// Optional shared-secret API auth (see main.py API_AUTH_TOKEN) — only attached
// when the build was configured with VITE_API_TOKEN; no-op otherwise, matching
// the backend's default (auth disabled unless explicitly turned on). Exported
// for the few call sites that use raw fetch() directly (FormData uploads,
// where api.js's JSON-only helpers don't apply).
export const authHeaders = () =>
  import.meta.env.VITE_API_TOKEN ? { Authorization: `Bearer ${import.meta.env.VITE_API_TOKEN}` } : {};
const _authHeaders = authHeaders;

export const api = {
  get:   url      => fetch(url, { headers: { ..._authHeaders() } }).then(r => { if (!r.ok) throw new Error(r.statusText); return r.json(); }),
  post:  (url, d) => fetch(url, { method: 'POST',  headers: { 'Content-Type': 'application/json', ..._authHeaders() }, body: JSON.stringify(d) }).then(_checkOk),
  put:   (url, d) => fetch(url, { method: 'PUT',   headers: { 'Content-Type': 'application/json', ..._authHeaders() }, body: JSON.stringify(d) }).then(_checkOk),
  patch: (url, d) => fetch(url, { method: 'PATCH', headers: { 'Content-Type': 'application/json', ..._authHeaders() }, body: JSON.stringify(d) }).then(_checkOk),
  del:   url      => fetch(url, { method: 'DELETE', headers: { ..._authHeaders() } }).then(_checkOk),
};

export function ownerUrl(url, owner) {
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}owner=${owner}`;
}
