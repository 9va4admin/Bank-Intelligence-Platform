// The second app must call addresses the server really has.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi, describe, it, expect, afterEach } from 'vitest'
import CTSInwardReviewQueue from './modules/cts/pages/CTSInwardReviewQueue'
import CTSAllocationAdmin from './modules/cts/pages/CTSAllocationAdmin'

const SRC = resolve(process.cwd(), 'src')
const sources = dir => readdirSync(dir).flatMap(name => {
  const path = join(dir, name)
  if (statSync(path).isDirectory()) return sources(path)
  return /\.jsx?$/.test(name) && !name.includes('.test.') ? [path] : []
})

const ITEM = { instrument_id: 'CHQ-LIVE-1', assigned_to: 'me', assigned_to_me: true, amount_range: '₹[1L-5L]', iet_deadline: Date.now() / 1000 + 3600 }

function server(replies) {
  const calls = []
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method ?? 'GET', body: init.body })
    const key = Object.keys(replies).find(k => String(url).startsWith(k))
    return { ok: true, status: 200, json: async () => (key ? replies[key] : {}) }
  }))
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('API addresses', () => {
  it('no screen asks for an address under /api, which the server does not have', () => {
    const wrong = sources(SRC).filter(f => /['"`]\/api\/v1/.test(readFileSync(f, 'utf-8')))
    expect(wrong).toEqual([])
  })

  it('the inward review queue is read from /v1/cts/queue and a claimed item is confirmed through decide', async () => {
    const calls = server({ '/v1/cts/queue': { items: [ITEM] } })
    render(<MemoryRouter><CTSInwardReviewQueue /></MemoryRouter>)
    await screen.findByText('CHQ-LIVE-1')
    expect(screen.getByText('₹[1L-5L]')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /confirm/i }))
    await waitFor(() => expect(calls.some(c => c.method === 'POST')).toBe(true))
    const post = calls.find(c => c.method === 'POST')
    expect(post.url).toBe('/v1/cts/review/CHQ-LIVE-1/decide')
    const body = JSON.parse(post.body)
    expect(body.action).toBe('CONFIRM')
    expect(body.reason.length).toBeGreaterThan(0)
  })

  it('the allocation mode comes from the status call', async () => {
    const calls = server({ '/v1/cts/allocation/status': { allocation_mode: 'HYBRID', claims: [] } })
    render(<MemoryRouter><CTSAllocationAdmin /></MemoryRouter>)
    await waitFor(() => expect(document.body.textContent).toContain('HYBRID'))
    expect(calls.every(c => !c.url.includes('config/keys'))).toBe(true)
  })
})
