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
