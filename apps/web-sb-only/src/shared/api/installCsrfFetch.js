// The server refuses a signed-in change request that carries no CSRF token. Rather than every screen remembering to send
// it, one wrapper around fetch adds it: only to changes, only when a token exists (never in demo mode), and only to this
// app's own server or the configured API server, so the token cannot leak elsewhere.
const READS = new Set(['GET', 'HEAD', 'OPTIONS'])

export function installCsrfFetch(win = window, apiBase = import.meta.env.VITE_API_BASE ?? '') {
  if (win.fetch.__csrf) return
  const send = win.fetch.bind(win)

  const wrapped = (input, init) => {
    const method = String(init?.method ?? input?.method ?? 'GET').toUpperCase()
    if (READS.has(method)) return send(input, init)
    let token = null
    try { token = sessionStorage.getItem('astra-csrf') } catch { /* storage blocked: nothing to add */ }
    if (!token) return send(input, init)
    const here = win.location.href
    const target = new URL(input?.url ?? String(input), here).origin
    if (target !== new URL(here).origin && !(apiBase && target === new URL(apiBase, here).origin)) return send(input, init)
    const headers = new Headers(init?.headers ?? input?.headers)
    if (!headers.get('X-CSRF-Token')) headers.set('X-CSRF-Token', token)
    return send(input, { ...init, headers })
  }

  wrapped.__csrf = true
  win.fetch = wrapped
}
