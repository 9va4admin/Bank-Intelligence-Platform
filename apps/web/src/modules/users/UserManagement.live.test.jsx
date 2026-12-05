import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import UserManagement from './UserManagement'

vi.mock('../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false, toggle: vi.fn() }) }))
vi.mock('../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))
vi.mock('../../shared/config/bank.config', async (importOriginal) => {
  const real = await importOriginal()
  return { ...real, BANK_CONFIG: { ...real.BANK_CONFIG, deployment_mode: 'PRODUCTION' } }
})

const base = { bank_type: 'SB', role: 'ops_manager', permission_level: 'EDIT', pu_id: 'ALL', branch_ids: [],
  totp_enabled: true, must_change_password: false, is_locked: false, last_login_at: null }
const USERS = [
  { ...base, user_id: 'u1', display_name: 'Asha Rao', email: 'asha@bank.test', is_active: true },
  { ...base, user_id: 'u2', display_name: 'Bala Nair', email: 'bala@bank.test', is_active: false },
  { ...base, user_id: 'u3', display_name: 'Chitra Das', email: 'chitra@bank.test', is_active: true,
    must_change_password: true, is_locked: true },
]

let calls
let replies
const reply = (status, body) => ({ ok: status < 300, status, json: async () => body })

beforeEach(() => {
  calls = []
  replies = {}
  global.fetch = vi.fn(async (url, opts = {}) => {
    const method = opts.method || 'GET'
    calls.push({ url, method, body: opts.body ? JSON.parse(opts.body) : undefined })
    const key = `${method} ${url.split('?')[0]}`
    if (replies[key]) return replies[key]
    if (key === 'GET /v1/admin/users') return reply(200, { users: USERS, total: USERS.length })
    if (key.endsWith('/password-reset')) return reply(200, { invitation_sent: true })
    if (key.endsWith('/history')) return reply(200, { items: [{ at: '2026-12-05T10:00:00Z', what: 'DEACTIVATED', by: 'u1', ip_address: null }] })
    if (method === 'DELETE') return reply(204, null)
    return reply(200, USERS[1])
  })
})

async function open() {
  render(<MemoryRouter><UserManagement /></MemoryRouter>)
  await screen.findByText('Asha Rao')
}
const sent = (method, path) => calls.find(c => c.method === method && c.url.split('?')[0] === path)

describe('User management against the server', () => {
  it('lists inactive users too, so they can be activated', async () => {
    await open()
    expect(calls[0].url).toContain('active_only=false')
    fireEvent.click(screen.getByRole('button', { name: 'Activate' }))
    fireEvent.click(screen.getByRole('button', { name: 'Activate user' }))
    await waitFor(() => expect(sent('PUT', '/v1/admin/users/u2')?.body).toEqual({ is_active: true }))
  })

  it('emails a new temporary password and says so', async () => {
    await open()
    fireEvent.click(screen.getAllByRole('button', { name: 'Reset password' })[0])
    fireEvent.click(screen.getByRole('button', { name: 'Send new password' }))
    expect(await screen.findByText('A temporary password has been emailed to asha@bank.test.')).toBeTruthy()
    expect(sent('POST', '/v1/admin/users/u1/password-reset')).toBeTruthy()
  })

  it('warns when the email could not be sent', async () => {
    replies['POST /v1/admin/users/u1/password-reset'] = reply(200, { invitation_sent: false })
    await open()
    fireEvent.click(screen.getAllByRole('button', { name: 'Reset password' })[0])
    fireEvent.click(screen.getByRole('button', { name: 'Send new password' }))
    expect(await screen.findByText(/email to asha@bank\.test could not be sent/)).toBeTruthy()
  })

  it('keeps the form open and shows why the server refused', async () => {
    replies['POST /v1/admin/users'] = reply(422, { detail: 'This email domain is not allowed.' })
    await open()
    fireEvent.click(screen.getByText('+ New User'))
    fireEvent.click(screen.getAllByRole('button', { name: 'Create User' }).pop())
    expect(await screen.findByText('This email domain is not allowed.')).toBeTruthy()
    expect(screen.getAllByText('Create User').length).toBeGreaterThan(0)
  })

  it('shows who is locked or still on the temporary password', async () => {
    await open()
    expect(screen.getByText('Locked')).toBeTruthy()
    expect(screen.getByText('Temporary password')).toBeTruthy()
  })

  it('shows the history of a user and can sign them out everywhere', async () => {
    await open()
    fireEvent.click(screen.getAllByRole('button', { name: 'History' })[0])
    expect(await screen.findByText('DEACTIVATED')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }))
    await waitFor(() => expect(sent('DELETE', '/v1/admin/users/u1/sessions')).toBeTruthy())
  })
})
