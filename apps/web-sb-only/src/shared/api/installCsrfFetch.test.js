import { describe, it, expect, vi, beforeEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { installCsrfFetch } from './installCsrfFetch'

// Every screen's change requests need the token; one wrapper at app start adds it so no screen can forget.
function wrapped(apiBase = '') {
  const inner = vi.fn(() => Promise.resolve({ ok: true }))
  const win = { fetch: inner, location: new URL('http://localhost:4000/app/') }
  installCsrfFetch(win, apiBase)
  const sent = (i = 0) => new Headers(inner.mock.calls[i][1]?.headers).get('X-CSRF-Token')
  return { win, inner, sent }
}

describe('installCsrfFetch', () => {
  beforeEach(() => { sessionStorage.clear(); sessionStorage.setItem('astra-csrf', 'tok') })

  it.each(['POST', 'PUT', 'PATCH', 'DELETE', 'post'])('adds the token to %s', async (method) => {
    const { win, sent } = wrapped()
    await win.fetch('/v1/x', { method, headers: { 'Content-Type': 'application/json' } })
    expect(sent()).toBe('tok')
  })

  it('keeps the other settings and headers', async () => {
    const { win, inner } = wrapped()
    await win.fetch('/v1/x', { method: 'POST', credentials: 'include', body: 'b', headers: { 'Content-Type': 'text/plain' } })
    const init = inner.mock.calls[0][1]
    expect([init.credentials, init.body, new Headers(init.headers).get('Content-Type')]).toEqual(['include', 'b', 'text/plain'])
  })

  it('fills an empty token but keeps one the screen set', async () => {
    const { win, sent } = wrapped()
    await win.fetch('/v1/x', { method: 'POST', headers: { 'X-CSRF-Token': '' } })
    await win.fetch('/v1/x', { method: 'POST', headers: { 'X-CSRF-Token': 'own' } })
    expect([sent(0), sent(1)]).toEqual(['tok', 'own'])
  })

  it('leaves reads alone', async () => {
    const { win, inner } = wrapped()
    await win.fetch('/v1/x')
    await win.fetch('/v1/x', { method: 'GET' })
    expect(inner.mock.calls.map(c => c[1])).toEqual([undefined, { method: 'GET' }])
  })

  it('never sends the token to another server, but does to the configured API server', async () => {
    const { win, sent } = wrapped('https://api.bank.test')
    await win.fetch('http://localhost:9201/v1/x', { method: 'POST' })
    await win.fetch('//elsewhere.example/v1/x', { method: 'POST' })
    await win.fetch('https://api.bank.test/v1/x', { method: 'POST' })
    expect([sent(0), sent(1), sent(2)]).toEqual([null, null, 'tok'])
  })

  it('changes nothing when nobody is signed in (demo mode)', async () => {
    sessionStorage.clear()
    const { win, inner } = wrapped()
    const init = { method: 'POST', body: 'b' }
    await win.fetch('/v1/x', init)
    expect(inner.mock.calls[0][1]).toBe(init)
  })

  it('is installed when the app starts, once', async () => {
    expect(readFileSync('src/main.jsx', 'utf-8')).toContain('installCsrfFetch()')
    const { win, inner, sent } = wrapped()
    installCsrfFetch(win)
    await win.fetch('/v1/x', { method: 'POST' })
    expect(inner).toHaveBeenCalledTimes(1)
    expect(sent()).toBe('tok')
  })
})
