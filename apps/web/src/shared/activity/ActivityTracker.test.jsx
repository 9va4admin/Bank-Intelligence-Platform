import { render, act, cleanup } from '@testing-library/react'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ActivityTracker from './ActivityTracker'

let sent
let go
function Nav() { go = useNavigate(); return null }

beforeEach(() => {
  sent = []
  vi.stubGlobal('fetch', vi.fn((url, options) => { sent.push(JSON.parse(options.body)); return Promise.resolve({ ok: true }) }))
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('ActivityTracker', () => {
  it('records each page entered and left, pairing them, and files the browser saves', () => {
    const view = render(<MemoryRouter initialEntries={['/cts']}><ActivityTracker /><Nav /></MemoryRouter>)
    act(() => go('/cts/vault'))
    const a = document.createElement('a')
    a.href = 'blob:made-up'
    a.download = 'export.csv'
    a.click()
    view.unmount()
    expect(sent.map(s => [s.event, s.page])).toEqual([
      ['ENTER', '/cts'], ['LEAVE', '/cts'], ['ENTER', '/cts/vault'], ['FILE', '/cts/vault'], ['LEAVE', '/cts/vault']])
    expect(sent[0].visit_id).toBe(sent[1].visit_id)
    expect(sent[0].visit_id).not.toBe(sent[2].visit_id)
    expect(sent[3].file_name).toBe('export.csv')
  })
})
