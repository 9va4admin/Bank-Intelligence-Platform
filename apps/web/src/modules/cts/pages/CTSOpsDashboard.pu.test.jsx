import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CTSOpsDashboard from './CTSOpsDashboard'

vi.mock('../../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false, toggle: vi.fn() }) }))
vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))

describe('dashboard processing units', () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })

  it('lists the bank’s own units when the master data is live', async () => {
    vi.stubEnv('VITE_BRANCH_MASTER_LIVE', 'true')
    vi.stubGlobal('fetch', vi.fn((url) => Promise.resolve({ ok: String(url).includes('/v1/processing-units'),
      json: () => Promise.resolve({ processing_units: [{ pu_id: 'ONLY-PU', is_active: true }] }) })))
    render(<MemoryRouter><CTSOpsDashboard /></MemoryRouter>)
    expect(await screen.findByText('ONLY-PU')).toBeTruthy()
    expect(screen.queryByText('PU-4')).toBeNull()
  })
})
