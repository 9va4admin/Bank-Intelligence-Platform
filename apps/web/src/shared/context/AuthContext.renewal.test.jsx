import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, act, fireEvent } from '@testing-library/react'
import { AuthProvider, useAuth, SESSION_RENEW_AFTER_MS } from './AuthContext'

function Status() { return <div>{useAuth().status}</div> }

let refreshStatus
const refreshCalls = () => fetch.mock.calls.filter(([url]) => url === '/v1/auth/refresh')
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
const wait = (ms) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const press = async () => { fireEvent.keyDown(window, { key: 'a' }); await flush() }

beforeEach(() => {
  vi.useFakeTimers()
  sessionStorage.setItem('astra-csrf', 'tok-1')
  refreshStatus = 200
  let signedOut = false
  vi.stubGlobal('fetch', vi.fn(async (url) => {
    if (url === '/v1/auth/refresh') {
      if (refreshStatus === 401) signedOut = true
      return { ok: refreshStatus === 200, status: refreshStatus, json: async () => ({ status: 'OK', csrf_token: 'tok-1' }) }
    }
    return { ok: !signedOut, status: signedOut ? 401 : 200, json: async () => ({ username: 'ops' }) }
  }))
})
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); sessionStorage.clear() })

async function renderSignedIn() {
  render(<AuthProvider><Status /></AuthProvider>)
  await flush()
  expect(screen.getByText('authenticated')).toBeTruthy()
}

describe('session renewal while the user is active', () => {
  it('renews on activity, with the CSRF token, and not again straight away', async () => {
    await renderSignedIn()
    await press()
    await press()
    expect(refreshCalls()).toHaveLength(1)
    expect(refreshCalls()[0][1]).toMatchObject({ method: 'POST', headers: { 'X-CSRF-Token': 'tok-1' } })
    await wait(SESSION_RENEW_AFTER_MS)
    await press()
    expect(refreshCalls()).toHaveLength(2)
  })

  it('does not renew an idle screen', async () => {
    await renderSignedIn()
    await wait(SESSION_RENEW_AFTER_MS * 10)
    expect(refreshCalls()).toHaveLength(0)
  })

  it('signs the screen out when the session can no longer be renewed', async () => {
    await renderSignedIn()
    refreshStatus = 401
    await press()
    await flush()
    expect(screen.getByText('unauthenticated')).toBeTruthy()
  })
})
