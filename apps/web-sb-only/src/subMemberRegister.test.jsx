// The second app's registration form sends a numeric MICR prefix and shows the generated ID.
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { vi, describe, it, expect, afterEach } from 'vitest'
import { ThemeProvider } from './shared/theme/ThemeContext'
import { PageHeaderProvider } from './shared/layout/PageHeaderContext'
import CTSSubMemberBanks from './modules/cts/pages/CTSSubMemberBanks'

afterEach(() => vi.unstubAllGlobals())

describe('sub-member registration', () => {
  it('registers without a typed ID and shows the generated one', async () => {
    const calls = []
    vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
      calls.push(init)
      return { ok: true, status: 201, json: async () => ({ sub_member_id: 'smpl-0badcafe' }) }
    }))
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><ThemeProvider><PageHeaderProvider>
      <CTSSubMemberBanks /></PageHeaderProvider></ThemeProvider></MemoryRouter></QueryClientProvider>)
    fireEvent.click(screen.getByText('+ Onboard Sub-Member'))
    fireEvent.change(screen.getByLabelText('MICR Prefix *'), { target: { value: '400123' } })
    fireEvent.submit(screen.getByLabelText('MICR Prefix *').closest('form'))
    expect(await screen.findByText(/smpl-0badcafe/)).toBeInTheDocument()
    const body = JSON.parse(calls.find(c => c.method === 'POST').body)
    expect(body.micr_prefix).toBe('400123')
    expect(body.sub_member_id).toBeUndefined()
  })
})
