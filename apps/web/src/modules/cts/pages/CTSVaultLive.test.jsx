import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))
vi.mock('../../../shared/context/BankContext', () => ({
  useBankContext: () => ({ isDemo: false, isSB: true, isSMB: false, bankType: 'SB', bankId: 'b' }),
}))
vi.mock('@tanstack/react-query', async (importOriginal) => ({ ...(await importOriginal()), useMutation: ({ mutationFn }) => ({ mutate: () => mutationFn().catch(() => {}) }) }))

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

  it('says no run history is kept, with no countdown or hit rates', () => {
    const { container } = render(<MemoryRouter><CTSVaultStatus /></MemoryRouter>)
    expect(screen.getByText(/No record of vault sync runs is kept yet/)).toBeInTheDocument()
    expect(container.textContent).not.toMatch(/Next Sync|06:00|Signature Hit Rate|PPS Hit Rate|Last 12|VaultSyncWorkflow Completed/i)
  })

  it('says when figures could not be loaded, on both screens', async () => {
    for (const Page of [CTSVaultStatus, CTSVaultSync]) {
      const { unmount } = render(<MemoryRouter><Page /></MemoryRouter>)
      await waitFor(() => expect(screen.getByText(/could not be loaded/)).toBeInTheDocument())
      unmount()
    }
  })

  it('does not promise a daily sync', () => {
    const { container } = render(<MemoryRouter><CTSVaultSync /></MemoryRouter>)
    expect(container.textContent).not.toMatch(/synced daily/i)
    fireEvent.click(screen.getByText('Sync History'))
    expect(screen.getByText(/No record of vault sync runs is kept yet/)).toBeInTheDocument()
  })

  it('Sync Now sends the request protection token', async () => {
    sessionStorage.setItem('astra-csrf', 'tok')
    render(<MemoryRouter><CTSVaultSync /></MemoryRouter>)
    fireEvent.click(screen.getByText('Sync Now'))
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining('/v1/cts/vault-sync/trigger'),
      expect.objectContaining({ method: 'POST', headers: { 'X-CSRF-Token': 'tok' } })))
  })
})
