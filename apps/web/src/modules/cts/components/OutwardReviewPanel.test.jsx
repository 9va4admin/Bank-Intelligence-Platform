import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { msg } from '../../../shared/messages'
import OutwardReviewPanel from './OutwardReviewPanel'

const openFields = (ocr_fields) => {
  render(<OutwardReviewPanel item={{ instrument_id: 'INST-1', ocr_fields }} onDecision={() => {}} isDark={false} />)
  fireEvent.click(screen.getByRole('button', { name: /ocr fields/i }))
}

describe('OutwardReviewPanel OCR fields', () => {
  it('claims no source or extraction detail for fields that were never extracted', () => {
    openFields({})
    expect(screen.queryByText(msg('UI_COMMON_STP'))).toBeNull()
    expect(screen.queryByTitle(msg('UI_OUTWARDREVIEWPANEL_AI_EXTRACTION_DETAIL_2'))).toBeNull()
  })

  it('still marks a field that has a value', () => {
    openFields({ payee: 'Premier Trading Company' })
    expect(screen.getAllByText(msg('UI_COMMON_STP'))).toHaveLength(1)
  })
})

describe('OutwardReviewPanel when nothing was checked', () => {
  const open = (tab) => {
    render(<OutwardReviewPanel item={{ instrument_id: 'INST-1', ocr_fields: { date: '03-12-2026' }, fields_meta: {}, ocr_confidence: null }}
      onDecision={() => {}} isDark={false} />)
    fireEvent.click(screen.getByRole('button', { name: tab }))
  }

  it('reports no scores, verdicts or models on AI analysis', () => {
    open(/ai analysis/i)
    expect(screen.queryByText('0%')).toBeNull()
    expect(screen.queryByText(/⚠|✓/)).toBeNull()
    expect(screen.queryByText('GOT-OCR2.0')).toBeNull()
    expect(screen.queryByText(msg('UI_OUTWARDREVIEWPANEL_FIELD_CONFIDENCE'))).toBeNull()
  })

  it('passes or fails nothing on CTS-2010 beyond what is known', () => {
    open(/cts-2010/i)
    expect(screen.queryByText('✗')).toBeNull()
    expect(screen.getAllByText('✓')).toHaveLength(1) // the date that was read
  })
})
