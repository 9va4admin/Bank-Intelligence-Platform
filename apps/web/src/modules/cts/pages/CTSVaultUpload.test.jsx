import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, it, expect, vi } from 'vitest'

vi.mock('../../../shared/layout/AppShell', () => ({ default: ({ children }) => <div>{children}</div> }))

import CTSVaultUpload from './CTSVaultUpload'

describe('CTSVaultUpload', () => {
  it('sends the request protection token with the file', async () => {
    sessionStorage.setItem('astra-csrf', 'tok')
    global.fetch = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ items: [], errors: [] }) }))
    const { container } = render(<MemoryRouter><CTSVaultUpload /></MemoryRouter>)
    fireEvent.change(container.querySelector('input[type="file"]'),
      { target: { files: [new File(['a,b'], 'x.csv', { type: 'text/csv' })] } })
    const buttons = screen.getAllByRole('button').filter(b => /upload/i.test(b.textContent))
    fireEvent.click(buttons[buttons.length - 1])
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith('/v1/cts/vault/upload/CHEQUE_BOOK',
      expect.objectContaining({ method: 'POST', headers: { 'X-CSRF-Token': 'tok' } })))
  })
})
