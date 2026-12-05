import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { msg } from '../messages'
import AppShell from './AppShell'
import { ThemeProvider } from '../theme/ThemeContext'
import { PageHeaderProvider } from './PageHeaderContext'

vi.mock('../../modules/cts/reports/useReportList', () => ({ default: () => [{ id: 'custody', title: 'A made-up report' }] }))

describe('report page header', () => {
  it('names the report, not the screen the shell falls back to', () => {
    render(<MemoryRouter initialEntries={['/cts/reports/custody']}><ThemeProvider><PageHeaderProvider>
      <AppShell><div /></AppShell></PageHeaderProvider></ThemeProvider></MemoryRouter>)
    const header = screen.getByRole('banner')
    expect(header.textContent).toContain('A made-up report')
    expect(header.textContent).toContain(msg('UI_APPSHELL_REPORTS'))
  })
})
