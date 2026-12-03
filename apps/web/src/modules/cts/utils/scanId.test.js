import { describe, it, expect } from 'vitest'
import { scanIdFromInstrumentId } from './scanId'

describe('scanIdFromInstrumentId', () => {
  it('maps both instrument id prefixes to the id the images are stored under', () => {
    expect(scanIdFromInstrumentId('INST-SCAN-F9E2B0A4')).toBe('SCAN-F9E2B0A4')
    expect(scanIdFromInstrumentId('INS-SCAN-F9E2B0A4')).toBe('SCAN-F9E2B0A4')
  })
  it('leaves a scan id, or nothing, as it is', () => {
    expect(scanIdFromInstrumentId('SCAN-TAG3689')).toBe('SCAN-TAG3689')
    expect(scanIdFromInstrumentId(undefined)).toBe('')
  })
})
