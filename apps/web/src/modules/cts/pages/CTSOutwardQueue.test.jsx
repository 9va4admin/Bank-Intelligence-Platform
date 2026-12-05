import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import CTSOutwardQueue from './CTSOutwardQueue'
import { getReturnReasons, getReasonByLabel } from '../data/returnReasons'
import { msg } from '../../../shared/messages'

vi.mock('../../../shared/theme/ThemeContext', () => ({ useTheme: () => ({ isDark: false, toggle: vi.fn() }) }))
vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))
vi.mock('../../../shared/layout/PageHeaderContext', () => ({ usePageHeader: () => ({}) }))
vi.mock('../../../shared/context/BankContext', () => ({
  useBankContext: () => ({ bankId: 'kbl', bankName: 'Central Bank of India', isSMB: false, isDemo: false }),
}))
vi.mock('../components/ChequeImageViewer', () => ({ default: () => null }))

const item = (id, over = {}) => ({ instrument_id: id, cheque_number: id, payee_display: 'P***', amount_range: '₹[<1L]', outcome: 'HUMAN_REVIEW',
  received_at: '2026-10-29T10:00:00Z', branch_id: 'b1', instrument_category: 'CHEQUE', assigned_to: null, assigned_to_me: false, ...over })

beforeEach(() => {
  sessionStorage.setItem('astra-csrf', 'tok-o')
  globalThis.fetch = vi.fn(async (url) => {
    if (String(url).includes('/outward/human-review-queue')) {
      return { ok: true, json: async () => ({ items: [item('O-FREE'), item('O-MINE', { assigned_to: 'usr-me', assigned_to_me: true }),
                                                      item('O-THEIRS', { assigned_to: 'usr-other' })] }) }
    }
    return { ok: true, json: async () => ({}) }
  })
})

describe('CTSOutwardQueue (live)', () => {
  it('shows who holds each held cheque: yours, held by someone else, or free', async () => {
    render(<MemoryRouter><CTSOutwardQueue /></MemoryRouter>)
    expect(await screen.findByText(/· yours/)).toBeTruthy()
    expect(screen.getByText(/held by usr-other/)).toBeTruthy()
  })
})

describe('CTSOutwardQueue tab choice (live)', () => {
  it('opens on the Rejected tab when every held item is a rejection, so the reviewer is not shown an empty queue', async () => {
    globalThis.fetch = vi.fn(async () => ({ ok: true, json: async () => ({ items: [item('R-1', { outcome: 'CTS_REJECTED' }), item('R-2', { outcome: 'MISMATCH_HELD' })] }) }))
    render(<MemoryRouter><CTSOutwardQueue /></MemoryRouter>)
    expect(await screen.findByText(/CTS compliance failure/)).toBeTruthy()
    expect(screen.queryByText('No items awaiting review')).toBeNull()
  })
})

// The server accepts only CONFIRMED or REJECTED with a text reason; the panel's own words for its buttons were being sent as they were.
describe('CTSOutwardQueue decisions (live)', () => {
  const sent = () => globalThis.fetch.mock.calls.filter(([url]) => String(url).includes('/decide')).map(([url, init]) => ({ url: String(url), body: JSON.parse(init.body) }))
  const openMine = async () => {
    render(<MemoryRouter><CTSOutwardQueue /></MemoryRouter>)
    fireEvent.click((await screen.findByText(/· yours/)).closest('button'))
  }

  it('approving sends CONFIRMED with a text reason, and the history says confirmed', async () => {
    await openMine()
    fireEvent.click(screen.getByRole('button', { name: msg('UI_OUTWARDREVIEWPANEL_APPROVE_VALIDATION_OQ') }))
    await waitFor(() => expect(sent().length).toBe(1))
    expect(sent()[0].url).toBe('/v1/cts/outward/review/O-MINE/decide')
    expect(sent()[0].body).toMatchObject({ action: 'CONFIRMED', reason_category: 'confirm' })
    expect(typeof sent()[0].body.reason).toBe('string')
    expect(sent()[0].body.reason.length).toBeGreaterThan(0)
    expect(screen.getByText(msg('UI_COMMON_CONFIRMED_2'))).toBeTruthy()
  })

  it('returning sends REJECTED with the chosen reason and its code as text', async () => {
    const label = Object.values(getReturnReasons())[0][0]
    await openMine()
    fireEvent.click(screen.getByRole('button', { name: new RegExp(msg('UI_OUTWARDREVIEWPANEL_SELECT_RETURN_REASON')) }))
    fireEvent.mouseDown(screen.getByText(label).closest('button'))
    fireEvent.click(screen.getByRole('button', { name: msg('UI_OUTWARDREVIEWPANEL_RETURN') }))
    await waitFor(() => expect(sent().length).toBe(1))
    expect(sent()[0].body).toMatchObject({ action: 'REJECTED', reason_category: 'reject' })
    expect(sent()[0].body.reason).toContain(label)
    expect(sent()[0].body.reason).toContain(String(getReasonByLabel(label).code))
  })
})

describe('CTSOutwardQueue approval that releases nothing (live)', () => {
  it('tells the reviewer the cheque is not in a lot', async () => {
    const listed = globalThis.fetch
    globalThis.fetch = vi.fn(async (url, init) => (String(url).includes('/decide')
      ? { ok: true, json: async () => ({ released_to_lot: false, message: 'not added to a lot' }) }
      : listed(url, init)))
    render(<MemoryRouter><CTSOutwardQueue /></MemoryRouter>)
    fireEvent.click((await screen.findByText(/· yours/)).closest('button'))
    fireEvent.click(screen.getByRole('button', { name: msg('UI_OUTWARDREVIEWPANEL_APPROVE_VALIDATION_OQ') }))
    expect((await screen.findByRole('alert')).textContent).toContain('not added to a lot')
  })
})
