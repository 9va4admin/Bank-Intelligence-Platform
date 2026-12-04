import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import CTSOutwardQueue from './CTSOutwardQueue'

vi.mock('../../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false, toggle: vi.fn() }) }))
vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))
vi.mock('../../../shared/layout/PageHeaderContext', () => ({ usePageHeader: () => ({}) }))
vi.mock('../../../shared/context/BankContext', () => ({ useBankContext: () => ({ bankId: 'kbl', isSMB: false, isDemo: false }) }))
vi.mock('../components/ChequeImageViewer', () => ({ default: () => null }))

describe('outward queue branch names', () => {
  it('shows the names from Branch Master and PU Master, not the codes', async () => {
    globalThis.fetch = vi.fn(async (url) => {
      const u = String(url)
      const body = u.includes('human-review-queue')
        ? { items: [{ instrument_id: 'O-1', outcome: 'HUMAN_REVIEW', received_at: '2026-10-29T10:00:00Z', branch_id: 'b1' }] }
        : u.includes('/v1/branches') ? { branches: [{ branch_id: 'b1', branch_name: 'Udupi Town', pu_id: 'PU1' }] }
        : u.includes('processing-units') ? { processing_units: [{ pu_id: 'PU1', pu_name: 'Coastal Unit' }] } : {}
      return { ok: true, json: async () => body }
    })
    render(<MemoryRouter><CTSOutwardQueue /></MemoryRouter>)
    expect((await screen.findAllByText(/Udupi Town · Coastal Unit/)).length).toBeGreaterThan(0)
  })
})
