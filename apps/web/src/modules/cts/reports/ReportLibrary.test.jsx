import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { msg } from '../../../shared/messages'
import ReportPage, { toCsv } from './ReportPage'
import { REPORTS } from './reportData'

vi.mock('../../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false }) }))
vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))

const open = (id) => render(<MemoryRouter initialEntries={[`/cts/reports/${id}`]}>
  <Routes><Route path="/cts/reports/:reportId" element={<ReportPage />} /></Routes></MemoryRouter>)

describe('report library', () => {
  it.each(REPORTS.map(r => r.id))('%s renders as sample data with consistent columns', (id) => {
    const report = REPORTS.find(r => r.id === id)
    open(id)
    expect(screen.getByText(msg('UI_RPT_SAMPLE_NOTICE'))).toBeTruthy()
    expect(screen.getByRole('heading', { name: msg(report.title) })).toBeTruthy()
    expect(screen.getAllByRole('row')).toHaveLength(report.rows.length + 1)
    report.rows.forEach(row => expect(row).toHaveLength(report.columns.length))
  })

  it('has thirteen reports', () => expect(REPORTS).toHaveLength(13))

  it('filters by branch', () => {
    open('daily-clearing')
    fireEvent.change(screen.getByLabelText(msg('UI_RPT_BRANCH')), { target: { value: 'B2' } })
    const report = REPORTS.find(r => r.id === 'daily-clearing')
    expect(screen.getAllByRole('row')).toHaveLength(report.rows.filter(r => r.includes('B2')).length + 1)
  })

  it('marks the download as sample data and quotes values', () => {
    const csv = toCsv(['A', 'B'], [['x,y', '=1+1']])
    expect(csv.split('\n')[0]).toContain(msg('UI_RPT_SAMPLE_NOTICE').slice(0, 10))
    expect(csv).toContain('"x,y"')
    expect(csv).toContain('"\'=1+1"')
  })
})
