// A held cheque approved in review: the reviewer can type what was not read, and it is sent with the approval.
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi, describe, it, expect } from 'vitest'
import OutwardReviewPanel from './modules/cts/components/OutwardReviewPanel'

const ITEM = { instrument_id: 'CHQ-HELD-1', reason: 'DATE_INVALID', ocr_fields: {} }
const panel = props => {
  const onDecision = vi.fn()
  render(<MemoryRouter><OutwardReviewPanel item={ITEM} onDecision={onDecision} isDark {...props} /></MemoryRouter>)
  return onDecision
}
const approve = () => fireEvent.click(screen.getByRole('button', { name: /approve/i }))

describe('held cheque corrections', () => {
  it('sends only the values the reviewer typed', () => {
    const onDecision = panel({ canCorrect: true })
    fireEvent.change(screen.getByLabelText(/amount in figures/i), { target: { value: ' 750.50 ' } })
    fireEvent.change(screen.getByLabelText(/cheque date/i), { target: { value: '2026-12-02' } })
    approve()
    expect(onDecision).toHaveBeenCalledWith('CHQ-HELD-1', 'APPROVE_TO_VALIDATION', {}, { amount: '750.50', cheque_date: '2026-12-02' })
  })

  it('sends nothing extra when nothing was typed', () => {
    const onDecision = panel({ canCorrect: true })
    approve()
    expect(onDecision).toHaveBeenCalledWith('CHQ-HELD-1', 'APPROVE_TO_VALIDATION', {}, null)
  })

  it('shows no correction boxes unless asked (demo screens are unchanged)', () => {
    panel({})
    expect(screen.queryByLabelText(/amount in figures/i)).toBeNull()
  })
})
