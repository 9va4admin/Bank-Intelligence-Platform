import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import EmailDomains from './EmailDomains'

let perms = []
vi.mock('../../shared/context/BankContext', () => ({
  useBankContext: () => ({ bankId: 'kbl', hasPermission: p => perms.includes(p) }),
}))
vi.mock('../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false }) }))
vi.mock('../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))

let calls
let changes
const reply = (status, body) => ({ ok: status < 300, status, json: async () => body })
beforeEach(() => {
  calls = []
  changes = []
  global.fetch = vi.fn(async (url, opts = {}) => {
    calls.push({ url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : undefined })
    if (url === '/v1/admin/config/thresholds' && !opts.method) {
      return reply(200, { thresholds: [{ config_key: 'allowed_email_domains', current_value: '["bank.co.in"]' }] })
    }
    if (url === '/v1/admin/config/thresholds/changes') return reply(200, { changes })
    return reply(202, {})
  })
})
const open = () => render(<MemoryRouter><EmailDomains /></MemoryRouter>)

describe('Allowed email domains', () => {
  it('shows the domains in force', async () => {
    perms = []
    open()
    expect(await screen.findByText('bank.co.in')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Send for approval' })).toBeFalsy()
  })

  it('lets a maker propose a new list', async () => {
    perms = ['config:layer3:submit']
    open()
    await screen.findByText('bank.co.in')
    fireEvent.change(screen.getByLabelText('New list of domains'), { target: { value: 'bank.co.in, @Sub.bank.co.in' } })
    fireEvent.change(screen.getByLabelText('Reason for the change'), { target: { value: 'adding the subsidiary' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send for approval' }))
    await waitFor(() => expect(calls.find(c => c.method === 'POST')?.body).toEqual({
      config_key: 'allowed_email_domains', new_value: '["bank.co.in","sub.bank.co.in"]', reason: 'adding the subsidiary' }))
  })

  it('lets a checker approve what is waiting', async () => {
    perms = ['user:manage']
    changes = [{ change_id: 'chg-1', config_key: 'allowed_email_domains', new_value: '["new.in"]',
      status: 'PENDING_APPROVAL', submitted_by: 'maker1', reason: 'new office' }]
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(calls.some(c => c.url === '/v1/admin/config/thresholds/chg-1/approve')).toBe(true))
  })
})
