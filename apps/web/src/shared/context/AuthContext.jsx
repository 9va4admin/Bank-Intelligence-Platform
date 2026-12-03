/**
 * AuthContext — resolves the real ASTRA session and gates the app.
 *
 * On mount (and on demand via refresh) it calls GET /v1/auth/session with the
 * httpOnly cookie. 200 -> authenticated (+ user); anything else, or the backend
 * being down -> unauthenticated. RequireAuth uses `status` to gate every route.
 *
 * The session token lives in an httpOnly cookie, so this never sees it — it only
 * ever learns "am I signed in" and the non-secret identity fields.
 */
import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { msg } from '../messages'

const AuthContext = createContext(null)

// The server session lasts 15 minutes. While the user is working it is renewed at most this often; an idle screen is
// not renewed and still expires.
export const SESSION_RENEW_AFTER_MS = 60_000
const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'wheel']

export function AuthProvider({ children }) {
  const [status, setStatus] = useState('loading') // 'loading' | 'authenticated' | 'unauthenticated'
  const [user, setUser] = useState(null)

  const refresh = useCallback(async () => {
    try {
      const res = await fetch('/v1/auth/session', { credentials: 'include' })
      if (res.ok) {
        const u = await res.json()
        setUser(u)
        setStatus('authenticated')
        return 'authenticated'
      }
    } catch {
      /* backend unreachable — treat as signed out */
    }
    setUser(null)
    setStatus('unauthenticated')
    return 'unauthenticated'
  }, [])

  const logout = useCallback(async () => {
    try {
      await fetch('/v1/auth/logout', { method: 'POST', credentials: 'include' })
    } catch {
      /* ignore — we clear local state regardless */
    }
    sessionStorage.removeItem('astra-csrf')
    setUser(null)
    setStatus('unauthenticated')
  }, [])

  useEffect(() => {
    refresh()
  }, [refresh])

  useEffect(() => {
    if (status !== 'authenticated') return undefined
    let renewedAt = 0 // unknown age after a reload, so the first activity renews
    const renew = async () => {
      if (Date.now() - renewedAt < SESSION_RENEW_AFTER_MS) return
      renewedAt = Date.now()
      try {
        const res = await fetch('/v1/auth/refresh', {
          method: 'POST',
          credentials: 'include',
          headers: { 'X-CSRF-Token': sessionStorage.getItem('astra-csrf') || '' },
        })
        if (res.ok) {
          const body = await res.json()
          if (body.csrf_token) sessionStorage.setItem('astra-csrf', body.csrf_token)
        } else if (res.status === 401) {
          await refresh() // really signed out: let the route guard show the sign-in page
        }
      } catch {
        /* backend unreachable — try again on later activity */
      }
    }
    ACTIVITY_EVENTS.forEach((name) => window.addEventListener(name, renew, { passive: true }))
    return () => ACTIVITY_EVENTS.forEach((name) => window.removeEventListener(name, renew))
  }, [status, refresh])

  return (
    <AuthContext.Provider value={{ status, user, refresh, logout }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error(msg('UI_AUTHCONTEXT_USEAUTH_MUST_BE_USED_INSIDE'))
  return ctx
}

// Non-throwing variant for providers that may render outside AuthProvider
// (e.g. BankContext in standalone tests). Returns null when unavailable.
export function useAuthOptional() {
  return useContext(AuthContext)
}
