import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { msg } from '../../../shared/messages'
import ReportPage from './ReportPage'
import useReportList from './useReportList'

vi.mock('../../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false }) }))
vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))

const REPORT = {
  id: 'daily-clearing', title: 'Daily clearing', date_from: '2026-11-25', date_to: '2026-12-01', next_cursor: null,
  columns: [{ field: 'processing_unit', label: 'Unit' }, { field: 'branch', label: 'Branch name' }, { field: 'pending', label: 'Pending' }],
  rows: [['Coastal Unit', 'Udupi', 4], ['Coastal Unit', 'Manipal', null]],
}
const reply = (body, status = 200, headers = {}) => Promise.resolve({
  ok: status < 400, status, headers: { get: (h) => headers[h] ?? null },
  json: () => Promise.resolve(body), blob: () => Promise.resolve(new Blob(['x'])),
})
let calls
let answers

beforeEach(() => {
  calls = []
  answers = {}
  vi.stubGlobal('fetch', vi.fn((url) => {
    const u = String(url)
    calls.push(u)
    if (u.includes('/csv')) return answers.csv ?? reply({}, 503)
    if (u.includes('/v1/branches')) return reply({ branches: [{ branch_id: 'B1', branch_name: 'Udupi' }] })
    if (u.includes('/v1/cts/smb')) return answers.smb ?? reply({ sub_members: [{ sub_member_id: 'S1', bank_name: 'Sample Co-op' }] })
    if (u.includes('/v1/processing-units')) return reply({ processing_units: [{ pu_id: 'PU1', pu_name: 'Coastal Unit' }] })
    if (u.endsWith('/v1/cts/reports')) return reply({ reports: [{ id: 'daily-clearing', title: 'Daily clearing' }] })
    return answers.report ?? reply(REPORT)
  }))
})
afterEach(() => vi.unstubAllGlobals())

const open = () => render(<MemoryRouter initialEntries={['/cts/reports/daily-clearing']}>
  <Routes><Route path="/cts/reports/:reportId" element={<ReportPage />} /></Routes></MemoryRouter>)

describe('report page', () => {
  it('shows what the service returns, and says so where nothing is recorded', async () => {
    open()
    expect(await screen.findByRole('cell', { name: 'Manipal' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Daily clearing' })).toBeTruthy()
    expect(screen.getByRole('cell', { name: msg('UI_RPT_NOT_RECORDED') })).toBeTruthy()
    expect(screen.getAllByRole('row')).toHaveLength(3)
  })

  it('sends the chosen filters to the service', async () => {
    open()
    await screen.findByRole('option', { name: 'Udupi' })
    fireEvent.change(screen.getByLabelText(msg('UI_RPT_BRANCH')), { target: { value: 'B1' } })
    fireEvent.change(screen.getByLabelText(msg('UI_RPT_FROM')), { target: { value: '2026-11-01' } })
    await waitFor(() => expect(calls.some(u => u.includes('branch=B1') && u.includes('date_from=2026-11-01'))).toBe(true))
  })

  it('narrows to one sub-member where the report allows it', async () => {
    answers.report = reply({ ...REPORT, by_sub_member: true })
    open()
    await screen.findByRole('option', { name: 'Sample Co-op' })
    fireEvent.change(screen.getByLabelText(msg('UI_RPT_SUB_MEMBER')), { target: { value: 'S1' } })
    await waitFor(() => expect(calls.some(u => u.includes('smb=S1'))).toBe(true))
  })

  it('offers no sub-member filter where the report cannot be split that way', async () => {
    open()
    await screen.findByRole('cell', { name: 'Manipal' })
    expect(screen.queryByLabelText(msg('UI_RPT_SUB_MEMBER'))).toBeNull()
  })

  it('offers no sub-member filter to a bank that has none to choose', async () => {
    answers.smb = reply({}, 403)
    answers.report = reply({ ...REPORT, by_sub_member: true })
    open()
    await screen.findByRole('cell', { name: 'Manipal' })
    expect(screen.queryByLabelText(msg('UI_RPT_SUB_MEMBER'))).toBeNull()
  })

  it('shows no figures when the service refuses', async () => {
    answers.report = reply({ detail: 'x' }, 404)
    open()
    expect(await screen.findByText(msg('UI_RPT_NOT_FOUND'))).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('says when the report cannot be produced, rather than showing it empty', async () => {
    answers.report = reply({}, 503)
    open()
    expect(await screen.findByText(msg('UI_RPT_UNAVAILABLE'))).toBeTruthy()
    expect(screen.queryByText(msg('UI_RPT_NO_ROWS'))).toBeNull()
  })

  it('tells the user when a download fails', async () => {
    open()
    await screen.findByRole('cell', { name: 'Manipal' })
    fireEvent.click(screen.getByRole('button', { name: msg('UI_RPT_DOWNLOAD') }))
    expect(await screen.findByText(msg('UI_RPT_DOWNLOAD_FAILED'))).toBeTruthy()
    expect(calls.some(u => u.includes('/v1/cts/reports/daily-clearing/csv'))).toBe(true)
  })
})

describe('report menu', () => {
  function Menu() {
    return <ul>{useReportList().map(r => <li key={r.id}>{r.title}</li>)}</ul>
  }

  it('lists only the reports the service allows', async () => {
    render(<Menu />)
    expect(await screen.findByText('Daily clearing')).toBeTruthy()
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
  })
})
