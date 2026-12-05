import { useEffect, useRef } from 'react'
import { useLocation } from 'react-router-dom'
import { csrfHeader } from '../api/csrf'

const API = import.meta.env.VITE_API_BASE || ''

// keepalive lets the last "leave" go out while the tab is closing. A failure never disturbs the user's work.
function send(event, visit, extra = {}) {
  try {
    fetch(`${API}/v1/activity/page`, {
      method: 'POST', credentials: 'include', keepalive: true,
      headers: { 'Content-Type': 'application/json', ...csrfHeader() },
      body: JSON.stringify({ event, visit_id: visit.id, page: visit.page, ...extra }),
    })?.catch?.(() => {})
  } catch { /* recording only */ }
}

const newId = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`

/** Records the pages a signed-in user enters and leaves, and the files the browser saves for them. Renders nothing. */
export default function ActivityTracker() {
  const { pathname } = useLocation()
  const current = useRef(null)

  useEffect(() => {
    const visit = { id: newId(), page: pathname }
    current.current = visit
    send('ENTER', visit)
    const leave = () => send('LEAVE', visit)
    window.addEventListener('pagehide', leave)
    return () => { window.removeEventListener('pagehide', leave); leave() }
  }, [pathname])

  useEffect(() => {
    const saved = (a) => {
      if (a.download !== undefined && a.hasAttribute('download') && current.current) {
        send('FILE', current.current, { file_name: String(a.download).slice(0, 200) })
      }
    }
    // links on the page are seen by the listener; links built in code and never attached only by wrapping click()
    const onClick = (e) => { const a = e.target.closest?.('a[download]'); if (a) saved(a) }
    const original = HTMLAnchorElement.prototype.click
    HTMLAnchorElement.prototype.click = function click() {
      if (!this.isConnected) saved(this)
      return original.call(this)
    }
    document.addEventListener('click', onClick, true)
    return () => { document.removeEventListener('click', onClick, true); HTMLAnchorElement.prototype.click = original }
  }, [])

  return null
}
