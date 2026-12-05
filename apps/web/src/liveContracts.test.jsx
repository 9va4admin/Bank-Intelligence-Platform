// What live screens send and show must match the server.
import { render, screen, fireEvent, act } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi, describe, it, expect, afterEach } from 'vitest'
import { msg } from './shared/messages'

const bank = { isDemo: false }
vi.mock('./shared/context/BankContext', async original => {
  const real = await original()
  const value = () => ({ bankType: 'SB', bankId: 'kbl', bankName: 'Test Bank', bankShortName: 'TB', bankIfsc: 'TEST0000001', isSB: true, isSMB: false, isDemo: bank.isDemo,
    smbs: [], userRole: 'bank_it_admin', userPermissions: [], hasPermission: () => true })
  return { ...real, useBankContext: value, BankProvider: ({ children }) => children }
})

import CTSMCPConfig from './modules/cts/pages/CTSMCPConfig'
import CTSInwardReviewQueue from './modules/cts/pages/CTSInwardReviewQueue'
import SecurityViolations from './modules/admin/pages/SecurityViolations'

function server(replies = {}) {
  const calls = []
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method ?? 'GET', body: init.body, headers: init.headers ?? {}, credentials: init.credentials })
    const key = Object.keys(replies).find(k => String(url).startsWith(k))
    return key ? { ok: true, status: 200, json: async () => replies[key] } : { ok: false, status: 500, json: async () => ({}) }
  }))
  return calls
}
const settle = () => act(async () => { await new Promise(r => setTimeout(r, 20)) })
const open = async Page => { render(<MemoryRouter><Page /></MemoryRouter>); await settle() }
async function clickEverything() {
  for (let pass = 0; pass < 2; pass++) {
    for (const button of screen.queryAllByRole('button')) if (button.isConnected && !button.disabled) fireEvent.click(button)
    await settle()
  }
}

afterEach(() => { vi.unstubAllGlobals(); bank.isDemo = false })

describe('live screens', () => {
  it('editing a connection sends no blank fields', async () => {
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
  })

  it("the review queue shows the server's reason for review", async () => {
    server({ '/v1/cts/queue': { items: [{ instrument_id: 'CHQ-9', reason: 'VAULT_MISS', iet_deadline: Date.now() / 1000 + 600 }] } })
    await open(CTSInwardReviewQueue)
    expect((await screen.findAllByText(/VAULT_MISS/)).length).toBeGreaterThan(0)
  })

  it('security violations: session sign-in, and no invented incidents when the read fails', async () => {
    const calls = server()
    await open(SecurityViolations)
    await clickEverything()
    const reads = calls.filter(c => c.url.includes('security-violations'))
    expect(reads.length).toBeGreaterThan(0)
    expect(reads.every(c => c.credentials === 'include' && !c.headers.Authorization)).toBe(true)
    expect(document.body.textContent).not.toContain('smb-user-kjsb-07')
  })

  it('security violations in demo mode: sample incidents with the same warning, and no change sent', async () => {
    bank.isDemo = true
    const calls = server()
    await open(SecurityViolations)
    await clickEverything()
    expect(document.body.textContent).toContain('smb-user-kjsb-07')
    expect(document.body.textContent).toContain(msg('UI_SECURITYVIOLATIONS_API_UNAVAILABLE_SHOWING_DEMO_DATA'))
    expect(calls.filter(c => c.url.includes('security-violations') && c.method !== 'GET')).toEqual([])
  })
})
