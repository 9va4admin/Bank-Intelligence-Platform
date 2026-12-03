import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { extractedToRow } from './extractedFields'

describe('extractedToRow', () => {
  it('maps stored values with no invented model or confidence', () => {
    const row = extractedToRow({ payee: 'P***', source: 'MANUAL' })
    expect(row.ocr_fields).toEqual({ payee: 'P***' })
    expect(row.fields_meta).toEqual({ payee: { extracted_value: 'P***', actual_value: 'P***', source: 'MANUAL',
      extracted_by: null, extracted_confidence: null } })
  })
  it('is empty when nothing was stored', () => {
    expect(extractedToRow(null)).toEqual({ ocr_fields: {}, fields_meta: {} })
  })
  it('is used by the outward queue, and the popover hides unknown model and confidence', () => {
    expect(readFileSync('src/modules/cts/pages/CTSOutwardQueue.jsx', 'utf8')).toContain('...extractedToRow(i.extracted_fields)')
    const panel = readFileSync('src/modules/cts/components/OutwardReviewPanel.jsx', 'utf8')
    expect(panel).toContain('meta?.extracted_by && (')
    expect(panel).toContain('meta?.extracted_confidence != null && (')
  })
})
