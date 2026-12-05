// Buttons on rows that are built-in samples must send nothing; and what live screens send must be what the server accepts.
import { render, screen, fireEvent, act } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi, describe, it, expect, afterEach } from 'vitest'
import CTSEndorsement from './modules/cts/pages/CTSEndorsement'
import CTSImageQuality from './modules/cts/pages/CTSImageQuality'
import CTSSubmissionQueue from './modules/cts/pages/CTSSubmissionQueue'
import CTSSMBRegistry from './modules/cts/pages/CTSSMBRegistry'
import CTSPresentmentFile from './modules/cts/pages/CTSPresentmentFile'
import CTSOutwardQueue from './modules/cts/pages/CTSOutwardQueue'
import CTSSchedules from './modules/cts/pages/CTSSchedules'
import CTSMCPConfig from './modules/cts/pages/CTSMCPConfig'
import CTSInwardReviewQueue from './modules/cts/pages/CTSInwardReviewQueue'
import SecurityViolations from './modules/admin/pages/SecurityViolations'

function server(replies = {}) {
  const calls = []
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method ?? 'GET', body: init.body, headers: init.headers ?? {}, credentials: init.credentials })
    const key = Object.keys(replies).find(k => String(url).startsWith(k))
    return key ? { ok: true, status: 200, json: async () => replies[key] } : { ok: false, status: 401, json: async () => ({}) }
  }))
  return calls
}
const settle = () => act(async () => { await new Promise(r => setTimeout(r, 20)) })
const open = async Page => { const view = render(<MemoryRouter><Page /></MemoryRouter>); await settle(); return view }
async function clickEverything() {
  for (let pass = 0; pass < 3; pass++) {
    for (const row of document.querySelectorAll('.cursor-pointer')) if (row.isConnected) fireEvent.click(row)
    for (const box of document.querySelectorAll('textarea, input[type="text"]')) if (box.isConnected) fireEvent.change(box, { target: { value: 'checked' } })
    for (const button of screen.queryAllByRole('button')) {
      if (button.isConnected && !button.disabled) fireEvent.click(button)
    }
    await settle()
  }
}

vi.spyOn(window, 'confirm').mockReturnValue(true)
afterEach(() => { vi.unstubAllGlobals(); sessionStorage.clear() })

describe('screens that list sample rows', () => {
  for (const [name, Page] of Object.entries({ CTSEndorsement, CTSImageQuality, CTSSubmissionQueue, CTSSMBRegistry, CTSPresentmentFile, CTSOutwardQueue })) {
    it(`${name}: no button sends anything about a sample row`, async () => {
      const calls = server()
      await open(Page)
      await clickEverything()
      expect(calls.filter(c => c.url.includes('/v1/') && (c.method !== 'GET' || c.url.includes('download')))).toEqual([])
    }, 30000)
  }

  for (const [name, Page] of Object.entries({ CTSSchedules, CTSMCPConfig })) {
    it(`${name}: when the server's list cannot be read, the sample rows shown instead send nothing`, async () => {
      const calls = server()
      await open(Page)
      await clickEverything()
      // adding a brand-new connection is the user's own entry, not a sample row
      expect(calls.filter(c => c.method !== 'GET' && !(c.method === 'POST' && c.url === '/v1/admin/mcp-connections/'))).toEqual([])
    }, 30000)
  }
})

describe('outward queue', () => {
  it('approving a sample cheque records nothing on the server', async () => {
    const calls = server()
    await open(CTSOutwardQueue)
    fireEvent.click(screen.getAllByRole('button').find(b => b.className.includes('w-full text-left')))
    for (const button of screen.getAllByRole('button').reverse()) if (button.isConnected && !button.disabled) fireEvent.click(button)
    await settle()
    expect(calls.filter(c => c.method !== 'GET')).toEqual([])
  })
})

describe('what live screens send', () => {
  it('editing a connection sends no blank fields, so the stored address is not erased', async () => {
    const conn = { id: 'c1', connection_type: 'SIGNATURE_VAULT', cbs_vendor: '', vault_secret_ref: 'secret/a', status: 'ACTIVE', endpoint_url_masked: 'https://****', smb_name: '' }
    const calls = server({ '/v1/admin/mcp-connections/': { connections: [conn] } })
    await open(CTSMCPConfig)
    for (let i = 0; !screen.queryByRole('button', { name: /^update$/i }) && i < screen.getAllByRole('button').length; i++) {
      fireEvent.click(screen.getAllByRole('button')[i])
    }
    fireEvent.click(screen.getByRole('button', { name: /^update$/i }))
    await settle()
    const put = calls.find(c => c.method === 'PUT')
    expect(Object.values(JSON.parse(put.body))).not.toContain('')
    expect(JSON.parse(put.body).vault_secret_ref).toBe('secret/a')
  })

  it("the review queue shows the server's reason for review", async () => {
    server({ '/v1/cts/queue': { items: [{ instrument_id: 'CHQ-9', reason: 'VAULT_MISS', iet_deadline: Date.now() / 1000 + 600 }] } })
    await open(CTSInwardReviewQueue)
    expect(await screen.findByText('VAULT_MISS')).toBeTruthy()
  })
})

describe('security violations', () => {
  const load = async () => { await open(SecurityViolations); await clickEverything() }

  it('signs in with the session, not a made-up token', async () => {
    const calls = server()
    await load()
    const reads = calls.filter(c => c.url.includes('security-violations'))
    expect(reads.length).toBeGreaterThan(0)
    expect(reads.every(c => c.credentials === 'include' && !c.headers.Authorization)).toBe(true)
  })

  it('shows the sample incidents when nobody is signed in', async () => {
    server()
    await load()
    expect(document.body.textContent).toContain('smb-user-kjsb-07')
  })

  it('shows no invented incidents to a signed-in user when the read fails', async () => {
    sessionStorage.setItem('astra-csrf', 't')
    server()
    await load()
    expect(document.body.textContent).not.toContain('smb-user-kjsb-07')
  })
})
