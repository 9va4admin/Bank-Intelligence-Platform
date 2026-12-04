import { existsSync } from 'node:fs'
import { afterEach, describe, expect, it, vi } from 'vitest'

describe('neutral demo bank preset', () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.resetModules() })

  it('carries no real bank name and has its logo file', async () => {
    vi.stubEnv('VITE_BANK_ID', 'astra-demo')
    vi.resetModules()
    const { BANK_CONFIG } = await import('./bank.config')
    expect(BANK_CONFIG.bank_name).toBe('ASTRA Demo Bank')
    expect(existsSync(`public/logos/${BANK_CONFIG.bank_logo.split('/').pop()}`)).toBe(true)
  })
})
