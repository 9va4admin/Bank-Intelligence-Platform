import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import LoginPage from './LoginPage'

// useTheme mock kept for compat in case it is re-imported
vi.mock('../../../shared/theme/ThemeContext', () => ({
  useTheme: () => ({ isDark: true, toggle: vi.fn() }),
}))
vi.mock('../../../shared/context/AuthContext', () => ({
  useAuth: () => ({ refresh: vi.fn().mockResolvedValue('authenticated') }),
}))

function renderPage() {
  return render(<MemoryRouter><LoginPage /></MemoryRouter>)
}

function fillCredentials() {
  fireEvent.change(screen.getByPlaceholderText('operator.name'), { target: { value: 'ops1' } })
  fireEvent.change(screen.getByPlaceholderText('••••••••'), { target: { value: 'pw' } })
}

describe('LoginPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
  })

  it('renders the sign-in step', () => {
    renderPage()
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeTruthy()
    expect(screen.getByText(/Use your ASTRA credentials/)).toBeTruthy()
    expect(screen.getByText('ASTRA')).toBeTruthy()
  })

  it('advances to the MFA verify step on MFA_REQUIRED and stores the CSRF token', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true, status: 200,
      json: async () => ({ outcome: 'MFA_REQUIRED', requires: 'mfa_code', csrf_token: 'csrf-1' }),
    })
    renderPage()
    fillCredentials()
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Enter your code' })).toBeTruthy())
    expect(global.fetch).toHaveBeenCalledWith(
      '/v1/auth/login',
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    )
    expect(sessionStorage.getItem('astra-csrf')).toBe('csrf-1')
  })

  it('shows a uniform error on invalid credentials (401)', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({}) })
    renderPage()
    fillCredentials()
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await waitFor(() => expect(screen.getByText('Invalid username or password.')).toBeTruthy())
  })

  it('shows a lockout message on 423', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 423, json: async () => ({}) })
    renderPage()
    fillCredentials()
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await waitFor(() => expect(screen.getByText(/Account locked/)).toBeTruthy())
  })

  it('enters the enrolment step and shows the setup key on first login', async () => {
    global.fetch = vi.fn()
      .mockResolvedValueOnce({
        ok: true, status: 200,
        json: async () => ({ outcome: 'MFA_ENROLLMENT_REQUIRED', requires: 'mfa_enrollment', csrf_token: 'c' }),
      })
      .mockResolvedValueOnce({
        ok: true, status: 200,
        json: async () => ({ secret: 'JBSWY3DPEHPK3PXP', otpauth_uri: 'otpauth://totp/ASTRA:ops1?secret=JBSWY3DPEHPK3PXP' }),
      })
    renderPage()
    fillCredentials()
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Set up authenticator' })).toBeTruthy())
    expect(screen.getByText(/JBSW Y3DP EHPK 3PXP/)).toBeTruthy()
  })
})

describe('first sign-in with the emailed password', () => {
  beforeEach(() => { vi.restoreAllMocks(); sessionStorage.clear() })

  const answer = (status, body) => ({ ok: status < 300, status, json: async () => body })
  async function signIn(replies) {
    global.fetch = vi.fn()
    for (const r of replies) global.fetch.mockResolvedValueOnce(r)
    render(<MemoryRouter><LoginPage /></MemoryRouter>)
    fireEvent.change(screen.getByPlaceholderText('operator.name'), { target: { value: 'ops1' } })
    fireEvent.change(screen.getByPlaceholderText('••••••••'), { target: { value: 'temp-pw' } })
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await screen.findByLabelText('New password')
  }
  const forced = answer(200, { outcome: 'PASSWORD_CHANGE_REQUIRED', requires: 'password_change', csrf_token: 'csrf-9' })
  const choose = (first, second) => {
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: first } })
    fireEvent.change(screen.getByLabelText('New password again'), { target: { value: second } })
    fireEvent.click(screen.getByRole('button', { name: 'Save new password' }))
  }

  it('must choose a new password before the authenticator', async () => {
    await signIn([forced, answer(200, { requires: 'mfa_code' })])
    choose('a-long-new-password', 'a-long-new-password')
    await waitFor(() => expect(screen.queryByLabelText('New password')).toBeFalsy())
    const [url, options] = global.fetch.mock.calls[1]
    expect(url).toBe('/v1/auth/password/change')
    expect(JSON.parse(options.body)).toEqual({ current_password: 'temp-pw', new_password: 'a-long-new-password' })
    expect(options.headers['X-CSRF-Token']).toBe('csrf-9')
  })

  it('does not send two entries that differ', async () => {
    await signIn([forced])
    choose('a-long-new-password', 'a-long-new-passwerd')
    expect(await screen.findByText('The two passwords are not the same.')).toBeTruthy()
    expect(global.fetch).toHaveBeenCalledTimes(1)
  })

  it('shows why the server refused the new password', async () => {
    await signIn([forced, answer(422, { detail: 'Use at least 12 characters.' })])
    choose('short', 'short')
    expect(await screen.findByText('Use at least 12 characters.')).toBeTruthy()
  })
})
