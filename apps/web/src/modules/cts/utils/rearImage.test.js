import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const read = (name) => readFileSync(`src/modules/cts/pages/${name}.jsx`, 'utf8')

describe('Back B/W tab on outward screens', () => {
  it.each(['CTSOutwardQueue', 'CTSPresentment', 'CTSSubmissionQueue', 'CTSValidationQueue'])(
    '%s asks the server for the rear image', (name) => {
      expect(read(name)).toMatch(/back_bw_url:.*'rear_bw'|back_bw_url:.*view=rear_bw/)
    })

  it.each(['CTSPresentment', 'CTSSubmissionQueue'])('%s shows it on the back tab', (name) => {
    expect(read(name)).toMatch(/key: 'BBB'.*url: item\.back_bw_url/)
  })
})
