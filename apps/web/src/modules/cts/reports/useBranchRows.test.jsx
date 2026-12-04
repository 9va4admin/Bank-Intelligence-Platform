import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReportPage from './ReportPage'

vi.mock('../../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false }) }))
vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))

describe('report branch names', () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })

  it('come from Branch Master and PU Master when they are live', async () => {
    vi.stubEnv('VITE_BRANCH_MASTER_LIVE', 'true')
    vi.stubGlobal('fetch', vi.fn((url) => Promise.resolve({ ok: true, json: () => Promise.resolve(String(url).includes('processing-units')
      ? { processing_units: [{ pu_id: 'PU1', pu_name: 'Coastal Unit' }] }
      : { branches: [{ branch_id: 'X', branch_name: 'Udupi Town', pu_id: 'PU1', smb_id: null },
          { branch_id: 'Y', branch_name: 'A sub-member branch', pu_id: 'PU1', smb_id: 'smb-1' }] }) })))
    render(<MemoryRouter initialEntries={['/cts/reports/daily-clearing']}>
      <Routes><Route path="/cts/reports/:reportId" element={<ReportPage />} /></Routes></MemoryRouter>)
    expect(await screen.findByRole('cell', { name: 'Udupi Town' })).toBeTruthy()
    expect(screen.getByRole('cell', { name: 'Coastal Unit' })).toBeTruthy()
    expect(screen.getAllByRole('row')).toHaveLength(2) // header + the bank's own branch only
  })
})
