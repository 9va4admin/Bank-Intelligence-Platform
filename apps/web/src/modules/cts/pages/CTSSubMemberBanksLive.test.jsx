// Live mode: only real sub-members are shown, and registering sends what the server needs.
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { vi, describe, it, expect, afterEach } from 'vitest'
import { ThemeProvider } from '../../../shared/theme/ThemeContext'
import { PageHeaderProvider } from '../../../shared/layout/PageHeaderContext'
import CTSSubMemberBanks from './CTSSubMemberBanks'

vi.hoisted(() => {
  vi.stubEnv('VITE_BANK_ID', 'central-bank-of-india')
  vi.stubEnv('VITE_DEPLOYMENT_MODE', 'PROD')
})

const LIVE = { sub_member_id: 'live-1a2b', bank_name: 'Live Co-op Bank', micr_prefix: '400123', ifsc_prefix: 'LIVE', is_active: true, return_rate_threshold: 0.15, soft_hold_threshold: 0.25 }

function server(list) {
  const calls = []
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method ?? 'GET', body: init.body })
    if (init.method === 'POST') return { ok: true, status: 201, json: async () => ({ sub_member_id: 'smpl-0badcafe', status: 'REGISTERED' }) }
    if (String(url).startsWith('/v1/cts/smb')) return { ok: true, status: 200, json: async () => ({ sub_members: list, total: list.length }) }
    return { ok: true, status: 200, json: async () => ({}) }
  }))
  return calls
}

const page = () => render(
  <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter><ThemeProvider><PageHeaderProvider><CTSSubMemberBanks /></PageHeaderProvider></ThemeProvider></MemoryRouter>
  </QueryClientProvider>
)

afterEach(() => vi.unstubAllGlobals())

describe('sub-member banks, live', () => {
  it('shows the server rows, opens one, and never shows sample banks', async () => {
    server([LIVE])
    page()
    expect(await screen.findByText('Live Co-op Bank')).toBeInTheDocument()
    expect(screen.queryByText(/Cosmos/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByText('View →'))
    expect(screen.getByText('live-1a2b')).toBeInTheDocument()
  })

  it('registers with a numeric MICR prefix and shows the generated ID', async () => {
    const calls = server([])
    page()
    fireEvent.click(screen.getByText('+ Onboard Sub-Member'))
    const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
    type('Bank Name *', 'Sample Co-op Bank')
    type('IFSC Prefix *', 'smpl')
    type('MICR Prefix *', '400123')
    type('Sponsor Account *', 'X1')
    type('Daily Cheque Limit *', '10')
    type('Ops Contact Email *', 'a@b.test')
    fireEvent.submit(screen.getByLabelText('MICR Prefix *').closest('form'))
    expect(await screen.findByText(/smpl-0badcafe/)).toBeInTheDocument()
    const body = JSON.parse(calls.find(c => c.method === 'POST').body)
    expect(body).toMatchObject({ bank_name: 'Sample Co-op Bank', ifsc_prefix: 'SMPL', micr_prefix: '400123' })
    expect(body.sub_member_id).toBeUndefined()
    await waitFor(() => expect(calls.filter(c => c.method === 'GET' && c.url.startsWith('/v1/cts/smb')).length).toBeGreaterThan(1))
  })
})

describe('sub-member actions, live', () => {
  const open = async () => {
    const calls = server([LIVE])
    page()
    fireEvent.click(await screen.findByText('View →'))
    return calls
  }
  const patches = calls => calls.filter(c => c.method === 'PATCH')

  it('suspends only after a second confirmation', async () => {
    const calls = await open()
    fireEvent.click(screen.getByRole('button', { name: 'Suspend' }))
    expect(patches(calls)).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Confirm suspension' }))
    await waitFor(() => expect(patches(calls)).toHaveLength(1))
    expect(patches(calls)[0].url).toBe('/v1/cts/smb/live-1a2b')
    expect(JSON.parse(patches(calls)[0].body)).toEqual({ is_active: false })
  })

  it('edits the two return-rate limits as percentages', async () => {
    const calls = await open()
    fireEvent.click(screen.getByRole('button', { name: /Edit Limits/ }))
    expect(screen.getByLabelText('Return rate warning (%)').value).toBe('15')
    fireEvent.change(screen.getByLabelText('Return rate warning (%)'), { target: { value: '10' } })
    fireEvent.change(screen.getByLabelText('Soft hold (%)'), { target: { value: '20' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save limits' }))
    await waitFor(() => expect(patches(calls)).toHaveLength(1))
    expect(JSON.parse(patches(calls)[0].body)).toEqual({ return_rate_threshold: 0.1, soft_hold_threshold: 0.2 })
  })

  it('links the risk report to this sub-member', async () => {
    await open()
    expect(screen.getByRole('link', { name: /View Risk Report/ }).getAttribute('href'))
      .toBe('/cts/reports/smb-activity?smb=live-1a2b')
  })
})
