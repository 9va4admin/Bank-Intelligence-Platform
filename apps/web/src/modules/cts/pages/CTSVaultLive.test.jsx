import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))
vi.mock('../../../shared/context/BankContext', () => ({
  useBankContext: () => ({ isDemo: false, isSB: true, isSMB: false, bankType: 'SB', bankId: 'b' }),
}))
vi.mock('@tanstack/react-query', async (importOriginal) => ({ ...(await importOriginal()), useMutation: () => ({ mutate: vi.fn() }) }))

import CTSVaultStatus from './CTSVaultStatus'
import CTSVaultSync from './CTSVaultSync'

// Live mode with nothing answering must show no figures, never the demo sample ones.
describe('vault screens in live mode with no data', () => {
  beforeEach(() => { global.fetch = vi.fn(() => Promise.reject(new Error('down'))) })

  it('Vault Status renders without sample figures', () => {
    const { container } = render(<MemoryRouter><CTSVaultStatus /></MemoryRouter>)
    expect(screen.getAllByText('Signature Vault')[0]).toBeInTheDocument()
    expect(container.textContent).not.toMatch(/18,432|12,817|99\.2|2026-06-19|HEALTHY/)
  })

  it('Positive Pay & Stop Cheque renders without sample figures', () => {
    const { container } = render(<MemoryRouter><CTSVaultSync /></MemoryRouter>)
    expect(screen.getByText('Last Sync')).toBeInTheDocument()
    expect(container.textContent).not.toMatch(/18,240|412|Finacle|2026|SUCCESS|07:00/)
  })
})
