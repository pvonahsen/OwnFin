const _checkOk = r =>
  r.ok ? r.json() : r.json().catch(() => ({})).then(body => {
    throw new Error(body?.detail || body?.message || r.statusText || `HTTP ${r.status}`);
  });

// Note on API_AUTH_TOKEN (see main.py): when set, it's enforced via HTTP
// Basic Auth over every route, not just /api/*. Browsers handle that
// natively (login prompt, credentials cached and re-attached automatically
// to every same-origin request) — no token needs to be known to this file
// or baked into the built bundle.

export const api = {
  get:   url      => fetch(url).then(r => { if (!r.ok) throw new Error(r.statusText); return r.json(); }),
  post:  (url, d) => fetch(url, { method: 'POST',  headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) }).then(_checkOk),
  put:   (url, d) => fetch(url, { method: 'PUT',   headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) }).then(_checkOk),
  patch: (url, d) => fetch(url, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) }).then(_checkOk),
  del:   url      => fetch(url, { method: 'DELETE' }).then(_checkOk),
};

export function ownerUrl(url, owner) {
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}owner=${owner}`;
}
