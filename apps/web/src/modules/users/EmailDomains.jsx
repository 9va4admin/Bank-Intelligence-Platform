/**
 * Allowed email domains: a user can be registered only with an address on one of these.
 * A change is proposed by one person and takes effect only when a different person approves it.
 */
import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTheme } from '../../shared/theme/ThemeContext'
import { useBankContext } from '../../shared/context/BankContext'
import AppShell from '../../shared/layout/AppShell'
import { msg } from '../../shared/messages'

const KEY = 'allowed_email_domains'
const BASE = '/v1/admin/config/thresholds'

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': sessionStorage.getItem('astra-csrf') || '' },
    ...opts,
  })
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : body.message || `HTTP ${res.status}`)
  return body
}

function asList(value) {
  try {
    const found = JSON.parse(value ?? '[]')
    return Array.isArray(found) ? found : []
  } catch { return [] }
}

const typed = text => [...new Set(text.split(/[\s,;]+/).map(d => d.replace(/^@/, '').toLowerCase()).filter(Boolean))]

export default function EmailDomains() {
  const { isDark } = useTheme()
  const { bankId, hasPermission } = useBankContext()
  const qc = useQueryClient()
  const [text, setText] = useState('')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')

  const current = useQuery({ queryKey: ['email-domains', bankId], queryFn: () => api(BASE), retry: false })
  const log = useQuery({ queryKey: ['email-domain-changes', bankId], queryFn: () => api(`${BASE}/changes`), retry: false })
  const domains = asList(current.data?.thresholds?.find(t => t.config_key === KEY)?.current_value)
  const waiting = (log.data?.changes ?? []).filter(c => c.config_key === KEY && c.status === 'PENDING_APPROVAL')

  const act = useMutation({
    mutationFn: ({ path, body }) => api(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
    onSuccess: () => {
      setText(''); setReason(''); setError('')
      qc.invalidateQueries({ queryKey: ['email-domains', bankId] })
      qc.invalidateQueries({ queryKey: ['email-domain-changes', bankId] })
    },
    onError: err => setError(err.message),
  })

  const th = {
    page:    isDark ? 'bg-navy-950' : 'bg-slate-50',
    card:    isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    input:   isDark ? 'bg-navy-950 border-white/10 text-slate-200' : 'bg-white border-slate-300 text-slate-800',
  }
  const field = `w-full text-sm border rounded-lg px-3 py-2 ${th.input}`
  const ready = typed(text).length > 0 && reason.trim().length >= 10
  const failed = error || current.error?.message || log.error?.message

  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto ${th.page} px-6 py-5`}>
        <div className="max-w-2xl space-y-4">
          <div>
            <h1 className={`text-lg font-semibold ${th.heading}`}>{msg('UI_USERS_MENU_DOMAINS')}</h1>
            <p className={`text-[12px] ${th.muted}`}>{msg('UI_USERS_DOMAINS_ABOUT')}</p>
          </div>
          {failed && <p role="alert" className="text-[12px] text-red-500">{failed}</p>}

          <div className={`rounded-xl border p-4 ${th.card}`}>
            {current.data && domains.length === 0 && <p className="text-[12px] text-amber-500">{msg('UI_USERS_DOMAINS_NONE')}</p>}
            <ul className="flex flex-wrap gap-2">
              {domains.map(d => <li key={d} className={`px-3 py-1 rounded-full border text-[12px] font-mono ${th.input}`}>{d}</li>)}
            </ul>
          </div>

          {waiting.map(c => (
            <div key={c.change_id} className={`rounded-xl border p-4 space-y-2 ${th.card}`}>
              <p className={`text-[12px] ${th.body}`}>{msg('UI_USERS_DOMAINS_WAITING', { domains: asList(c.new_value).join(', '), who: c.submitted_by })}</p>
              <p className={`text-[11px] ${th.muted}`}>{c.reason}</p>
              {hasPermission('user:manage') && (
                <div className="flex gap-2">
                  <button onClick={() => act.mutate({ path: `${BASE}/${c.change_id}/approve` })}
                    className="px-3 py-1.5 rounded-lg text-[12px] font-medium bg-emerald-600 hover:bg-emerald-500 text-white">{msg('UI_USERS_DOMAINS_APPROVE')}</button>
                  <button onClick={() => act.mutate({ path: `${BASE}/${c.change_id}/reject`, body: { reason: msg('UI_USERS_DOMAINS_REJECTED') } })}
                    className="px-3 py-1.5 rounded-lg text-[12px] font-medium bg-red-600 hover:bg-red-500 text-white">{msg('UI_USERS_DOMAINS_REJECT')}</button>
                </div>
              )}
            </div>
          ))}

          {hasPermission('config:layer3:submit') && (
            <form className={`rounded-xl border p-4 space-y-3 ${th.card}`} onSubmit={e => {
              e.preventDefault()
              act.mutate({ path: BASE, body: { config_key: KEY, new_value: JSON.stringify(typed(text)), reason: reason.trim() } })
            }}>
              <div>
                <label htmlFor="domains" className={`block text-[11px] mb-1 ${th.muted}`}>{msg('UI_USERS_DOMAINS_NEW')}</label>
                <input id="domains" className={field} value={text} onChange={e => setText(e.target.value)} placeholder={domains.join(', ')} />
              </div>
              <div>
                <label htmlFor="reason" className={`block text-[11px] mb-1 ${th.muted}`}>{msg('UI_USERS_DOMAINS_REASON')}</label>
                <input id="reason" className={field} value={reason} onChange={e => setReason(e.target.value)} />
              </div>
              <button type="submit" disabled={!ready}
                className="px-3 py-1.5 rounded-lg text-[12px] font-medium bg-gold-400 hover:bg-gold-500 text-navy-950 disabled:opacity-40">{msg('UI_USERS_DOMAINS_SEND')}</button>
            </form>
          )}
        </div>
      </div>
    </AppShell>
  )
}
