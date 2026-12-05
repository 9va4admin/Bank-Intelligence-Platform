import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { BANK_CONFIG, sampleSmb } from '../../../shared/config/bank.config'
import useSMBList from '../hooks/useSMBList'
import { msg } from '../../../shared/messages'

const RISK_CYCLE = ['LOW', 'LOW', 'MEDIUM', 'LOW', 'LOW', 'MEDIUM', 'LOW', 'HIGH']
const ONBOARD_DATES = ['2026-01-15', '2026-01-22', '2026-02-01', '2026-02-10', '2026-02-20', '2026-03-05', '2026-03-15', '2026-04-01']

const BASE_MOCK_SUB_MEMBERS = [
  { id: 'SMB001', name: sampleSmb(0).name,  ifsc_prefix: sampleSmb(0).ifsc.slice(0, 4), sponsor_account: `${BANK_CONFIG.ifsc_prefix}00000001`, status: 'ACTIVE',    daily_limit: 5000, cheques_today: 312, risk_level: 'LOW',  onboarded: '2026-01-15', contact: 'ops@vasavi.coop' },
  { id: 'SMB002', name: 'Cosmos Co-operative Bank',  ifsc_prefix: 'COSB', sponsor_account: 'SRCB00000002', status: 'ACTIVE', daily_limit: 3000, cheques_today: 187, risk_level: 'LOW', onboarded: '2026-02-20', contact: 'clearing@cosmosbank.in' },
  { id: 'SMB003', name: sampleSmb(2).name,      ifsc_prefix: sampleSmb(2).ifsc.slice(0, 4), sponsor_account: `${BANK_CONFIG.ifsc_prefix}00000003`, status: 'SUSPENDED', daily_limit: 2000, cheques_today: 0,   risk_level: 'HIGH', onboarded: '2026-03-05', contact: 'mgmt@janatasahakari.co.in' },
]

const MOCK_SUB_MEMBERS = (BANK_CONFIG.smbs ?? []).length > 0
  ? BANK_CONFIG.smbs.map((smb, i) => ({
      id: smb.id,
      name: smb.name,
      ifsc_prefix: smb.ifsc.substring(0, 4),
      sponsor_account: `${BANK_CONFIG.ifsc_prefix}${String(i + 1).padStart(8, '0')}`,
      status: i === 13 ? 'SUSPENDED' : 'ACTIVE',
      daily_limit: (smb.daily_avg ?? 50) * 10,
      cheques_today: i === 13 ? 0 : Math.round((smb.daily_avg ?? 50) * 0.85),
      risk_level: RISK_CYCLE[i % RISK_CYCLE.length],
      onboarded: ONBOARD_DATES[i % ONBOARD_DATES.length],
      contact: `ops@${smb.shortName.toLowerCase().replace(/\s+/g, '').replace(/[^a-z0-9]/g, '')}.coop`,
    }))
  : BASE_MOCK_SUB_MEMBERS

function OnboardModal({ isDark, onClose, isDemo, onRegistered }) {
  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm',
    modal:   isDark ? 'bg-[#0f172a] border border-white/10 rounded-2xl w-full max-w-lg p-6 shadow-2xl' : 'bg-white border border-slate-200 rounded-2xl w-full max-w-lg p-6 shadow-2xl',
    heading: isDark ? 'text-white' : 'text-slate-900',
    label:   isDark ? 'text-slate-400' : 'text-slate-500',
    input:   isDark ? 'bg-white/5 border-white/10 text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none' : 'bg-white border-slate-300 text-slate-900 placeholder-slate-400 focus:border-cyan-500 focus:outline-none',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    btn:     isDark ? 'bg-cyan-600 hover:bg-cyan-500 text-white' : 'bg-cyan-600 hover:bg-cyan-700 text-white',
    cancel:  isDark ? 'bg-white/5 text-slate-300 hover:bg-white/10' : 'bg-slate-100 text-slate-700 hover:bg-slate-200',
  }

  const [form, setForm] = useState({
    name: '', ifsc_prefix: '', micr_prefix: '', sponsor_account: '', contact: '', daily_limit: '', risk_level: 'LOW',
  })
  const [submitted, setSubmitted] = useState(false)
  const [submitError, setSubmitError] = useState(null)
  const [newId, setNewId] = useState(null)

  const registerMutation = useMutation({
    mutationFn: async () => {
      const res = await fetch('/v1/cts/smb', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          bank_name: form.name,
          ifsc_prefix: form.ifsc_prefix,
          micr_prefix: isDemo ? form.ifsc_prefix : form.micr_prefix,
          sponsor_account_number: form.sponsor_account,
          contact_email: form.contact,
          daily_presentment_limit: parseInt(form.daily_limit) || 1000,
          risk_level: form.risk_level,
          return_rate_threshold: 0.15,
          soft_hold_threshold: 0.25,
        }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: msg('UI_SUBMEMBERBANKS_REGISTRATION_FAILED') }))
        throw new Error(err.detail || msg('UI_SUBMEMBERBANKS_REGISTRATION_FAILED'))
      }
      return res.json()
    },
    onSuccess: (data) => {
      setNewId(data.sub_member_id)
      setSubmitted(true)
      if (isDemo) setTimeout(onClose, 1500)
      else onRegistered()
    },
    onError: (err) => {
      setSubmitError(err.message)
    },
  })

  const handleSubmit = (e) => {
    e.preventDefault()
    setSubmitError(null)
    registerMutation.mutate()
  }

  return (
    <div className={th.overlay} onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className={th.modal}>
        <div className="flex items-center justify-between mb-5">
          <div>
            <h2 className={`text-base font-semibold ${th.heading}`}>{msg('UI_SUBMEMBERBANKS_ONBOARD_SUB_MEMBER_BANK')}</h2>
            <p className={`text-xs mt-0.5 ${th.muted}`}>{msg('UI_SUBMEMBERBANKS_REGISTER_A_NEW_BANK_FOR')}</p>
          </div>
          <button onClick={onClose} className={`text-xs ${th.muted} hover:${th.heading} px-2`}>✕</button>
        </div>

        {submitted ? (
          <div className="py-8 text-center">
            <div className="text-2xl mb-2">✓</div>
            <p className={`text-sm font-medium ${th.heading}`}>{isDemo ? msg('UI_SUBMEMBERBANKS_ONBOARDING_REQUEST_SUBMITTED') : msg('UI_SUBMEMBERBANKS_REGISTERED_TITLE')}</p>
            <p className={`text-xs mt-1 ${th.muted}`}>{isDemo ? msg('UI_SUBMEMBERBANKS_COMPLIANCE_REVIEW_WILL_BE_INITIATED') : msg('UI_SUBMEMBERBANKS_REGISTERED_ID', { sub_member_id: newId })}</p>
            {!isDemo && <button type="button" onClick={onClose} className={`mt-4 px-4 py-2 rounded-lg text-xs font-medium ${th.btn}`}>{msg('UI_SUBMEMBERBANKS_DONE')}</button>}
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4 text-xs">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="smb-name" className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_BANK_NAME')}</label>
                <input required className={`w-full rounded-lg border px-3 py-2 text-xs ${th.input}`}
                  placeholder={msg('UI_SUBMEMBERBANKS_E_G_JANATA_CO_OPERATIVE')}
                  id="smb-name" value={form.name} onChange={e => setForm(f => ({...f, name: e.target.value}))} />
              </div>
              <div>
                <label htmlFor="smb-ifsc" className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_IFSC_PREFIX')}</label>
                <input required maxLength={4} className={`w-full rounded-lg border px-3 py-2 text-xs font-mono uppercase ${th.input}`}
                  placeholder={msg('UI_SUBMEMBERBANKS_E_G_JNCB')}
                  id="smb-ifsc" value={form.ifsc_prefix} onChange={e => setForm(f => ({...f, ifsc_prefix: e.target.value.toUpperCase()}))} />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="smb-sponsor" className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_SPONSOR_ACCOUNT')}</label>
                <input required className={`w-full rounded-lg border px-3 py-2 text-xs font-mono ${th.input}`}
                  placeholder={msg('UI_SUBMEMBERBANKS_SVCB00000001')}
                  id="smb-sponsor" value={form.sponsor_account} onChange={e => setForm(f => ({...f, sponsor_account: e.target.value}))} />
              </div>
              <div>
                <label htmlFor="smb-limit" className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_DAILY_CHEQUE_LIMIT')}</label>
                <input required type="number" min={1} className={`w-full rounded-lg border px-3 py-2 text-xs ${th.input}`}
                  placeholder="5000"
                  id="smb-limit" value={form.daily_limit} onChange={e => setForm(f => ({...f, daily_limit: e.target.value}))} />
              </div>
            </div>
            <div>
              <label htmlFor="smb-email" className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_OPS_CONTACT_EMAIL')}</label>
              <input required type="email" className={`w-full rounded-lg border px-3 py-2 text-xs ${th.input}`}
                placeholder="ops@subbank.coop"
                id="smb-email" value={form.contact} onChange={e => setForm(f => ({...f, contact: e.target.value}))} />
            </div>
            <div>
              <label className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_INITIAL_RISK_ASSESSMENT')}</label>
              <div className="flex gap-2">
                {['LOW', msg('UI_SUBMEMBERBANKS_MEDIUM'), msg('UI_SUBMEMBERBANKS_HIGH')].map(r => (
                  <button type="button" key={r} onClick={() => setForm(f => ({...f, risk_level: r}))}
                    className={`px-3 py-1 rounded-lg border text-[10px] font-semibold transition-all ${
                      form.risk_level === r
                        ? (r === 'LOW' ? 'bg-emerald-600 border-emerald-600 text-white' : r === 'MEDIUM' ? 'bg-amber-500 border-amber-500 text-white' : 'bg-red-600 border-red-600 text-white')
                        : (isDark ? 'bg-white/5 border-white/10 text-slate-400' : 'bg-slate-100 border-slate-300 text-slate-500')
                    }`}>{r}</button>
                ))}
              </div>
            </div>
            {!isDemo && (
            <div>
              <label htmlFor="smb-micr" className={`block mb-1 ${th.label}`}>{msg('UI_SUBMEMBERBANKS_MICR_PREFIX')}</label>
              <input id="smb-micr" required inputMode="numeric" pattern="[0-9]{3,6}" maxLength={6} className={`w-full rounded-lg border px-3 py-2 text-xs font-mono ${th.input}`}
                placeholder="400123"
                value={form.micr_prefix} onChange={e => setForm(f => ({...f, micr_prefix: e.target.value.replace(/\D/g, '')}))} />
            </div>
            )}
            {submitError && (
              <div className="text-xs text-red-400 bg-red-900/20 border border-red-700/30 rounded-lg px-3 py-2">
                {submitError}
              </div>
            )}
            <div className={`pt-4 border-t ${th.divider} flex justify-end gap-2`}>
              <button type="button" onClick={onClose} className={`px-4 py-2 rounded-lg text-xs font-medium ${th.cancel}`}>{msg('UI_COMMON_CANCEL')}</button>
              <button type="submit" disabled={registerMutation.isPending}
                className={`px-4 py-2 rounded-lg text-xs font-medium disabled:opacity-40 ${th.btn}`}>
                {registerMutation.isPending ? msg('UI_COMMON_SUBMITTING') : isDemo ? msg('UI_SUBMEMBERBANKS_SUBMIT_FOR_COMPLIANCE_REVIEW') : msg('UI_SUBMEMBERBANKS_REGISTER_BUTTON')}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}

const RISK_COLORS_D = { LOW: 'bg-emerald-900/40 text-emerald-300 border-emerald-700/50', MEDIUM: 'bg-amber-900/40 text-amber-300 border-amber-700/50', HIGH: 'bg-red-900/40 text-red-300 border-red-700/50' }
const RISK_COLORS_L = { LOW: 'bg-emerald-100 text-emerald-700 border-emerald-300', MEDIUM: 'bg-amber-100 text-amber-700 border-amber-300', HIGH: 'bg-red-100 text-red-700 border-red-300' }

// Live actions on one sub-member. The server decides who may use them.
function LiveActions({ smb, isDark, th, onChanged }) {
  const [mode, setMode] = useState(null)   // null | 'suspend' | 'limits'
  const [warn, setWarn] = useState('')
  const [hold, setHold] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const plain = `px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-40 ${isDark ? 'bg-white/5 text-slate-300 hover:bg-white/10' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`
  const danger = `px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-40 ${isDark ? 'bg-red-900/40 text-red-300 hover:bg-red-900/60' : 'bg-red-100 text-red-700 hover:bg-red-200'}`
  const primary = `px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-40 ${th.btn}`
  const active = smb.status === 'ACTIVE'

  const save = async (changes) => {
    setBusy(true)
    setError('')
    try {
      const res = await fetch(`/v1/cts/smb/${encodeURIComponent(smb.id)}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, credentials: 'include', body: JSON.stringify(changes),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : msg('UI_SUBMEMBERBANKS_CHANGE_FAILED'))
      setMode(null)
      onChanged(data)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  const editLimits = () => {
    setWarn(String(+(smb.return_rate_threshold * 100).toFixed(2)))
    setHold(String(+(smb.soft_hold_threshold * 100).toFixed(2)))
    setError('')
    setMode('limits')
  }
  const percent = (label, value, set) => (
    <label className={`flex items-center gap-2 text-xs ${th.muted}`}>{label}
      <input aria-label={label} type="number" min={0} max={100} step="0.01" value={value} onChange={e => set(e.target.value)}
        className={`w-24 rounded-lg border px-2 py-1 text-xs ${th.input}`} />
    </label>
  )

  return (
    <div className={`mt-4 pt-4 border-t ${th.divider}`}>
      <div className="flex gap-3 items-center">
        {mode === 'suspend'
          ? <button disabled={busy} className={danger} onClick={() => save({ is_active: false })}>{msg('UI_SUBMEMBERBANKS_CONFIRM_SUSPEND')}</button>
          : <button disabled={busy} className={active ? danger : primary} onClick={() => active ? setMode('suspend') : save({ is_active: true })}>
              {active ? msg('UI_SMBREGISTRY_SUSPEND') : msg('UI_SMBREGISTRY_REACTIVATE')}
            </button>}
        <button className={plain} onClick={editLimits}>{msg('UI_SUBMEMBERBANKS_EDIT_LIMITS')}</button>
        <Link className={plain} to={`/cts/reports/smb-activity?smb=${encodeURIComponent(smb.id)}`}>{msg('UI_SUBMEMBERBANKS_VIEW_RISK_REPORT')}</Link>
        {mode && <button className={plain} onClick={() => setMode(null)}>{msg('UI_COMMON_CANCEL')}</button>}
      </div>
      {mode === 'suspend' && <p className="mt-2 text-xs text-amber-500">{msg('UI_SUBMEMBERBANKS_SUSPEND_NOTE')}</p>}
      {mode === 'limits' && (
        <div className="mt-3 flex flex-wrap items-center gap-4">
          {percent(msg('UI_SUBMEMBERBANKS_LIMIT_WARN'), warn, setWarn)}
          {percent(msg('UI_SUBMEMBERBANKS_LIMIT_HOLD'), hold, setHold)}
          <button disabled={busy || warn === '' || hold === ''} className={primary}
            onClick={() => save({ return_rate_threshold: Number(warn) / 100, soft_hold_threshold: Number(hold) / 100 })}>
            {msg('UI_SUBMEMBERBANKS_SAVE_LIMITS')}
          </button>
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-xs text-red-400">{error}</p>}
    </div>
  )
}

export default function CTSSubMemberBanks() {
  const { isDark } = useTheme()
  const { bankId, bankName, bankIfsc, isSB, isSMB, isDemo } = useBankContext()
  const [selected, setSelected] = useState(null)
  const [showAdd, setShowAdd] = useState(false)

  const { subMembers: liveSmbs, error: listError, refetch } = useSMBList({ activeOnly: false, pollEnabled: !isDemo && isSB })
  // Live shows only what the server holds; fields it does not keep show as a dash.
  const smbs = isDemo ? MOCK_SUB_MEMBERS : (liveSmbs ?? []).map(s => ({
    id: s.sub_member_id, name: s.bank_name, ifsc_prefix: s.ifsc_prefix, status: s.is_active ? 'ACTIVE' : 'SUSPENDED',
    return_rate_threshold: s.return_rate_threshold, soft_hold_threshold: s.soft_hold_threshold,
  }))

  const th = {
    page:    isDark ? 'bg-transparent' : 'bg-slate-50',
    card:    isDark ? 'bg-white/3 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    row:     isDark ? 'border-white/5 hover:bg-white/3' : 'border-slate-100 hover:bg-slate-50',
    badge:   isDark ? 'bg-white/5 text-slate-300' : 'bg-slate-100 text-slate-600',
    input:   isDark ? 'bg-white/5 border-white/10 text-white placeholder-slate-500 focus:border-cyan-500' : 'bg-white border-slate-300 text-slate-900 placeholder-slate-400 focus:border-cyan-500',
    btn:     isDark ? 'bg-cyan-600 hover:bg-cyan-500 text-white' : 'bg-cyan-600 hover:bg-cyan-700 text-white',
  }
  const RISK = isDark ? RISK_COLORS_D : RISK_COLORS_L

  if (isSMB) {
    return (
      <AppShell>
        <div className={`flex-1 flex items-center justify-center ${th.page}`}>
          <div className="text-center">
            <div className="text-4xl mb-4">🏦</div>
            <div className={`text-lg font-semibold mb-1 ${th.heading}`}>{msg('UI_COMMON_SB_ONLY_FEATURE')}</div>
            <div className={`text-sm ${th.muted}`}>{msg('UI_SUBMEMBERBANKS_SUB_MEMBER_ONBOARDING_IS_MANAGED')}</div>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      {showAdd && <OnboardModal isDark={isDark} isDemo={isDemo} onRegistered={refetch} onClose={() => setShowAdd(false)} />}
      <div className={`flex-1 overflow-y-auto ${th.page} px-6 py-5`}>
        {/* Header */}
        <div className="flex items-center justify-between mb-5">
          <div>
            <h1 className={`text-lg font-semibold ${th.heading}`}>{msg('UI_COMMON_SUB_MEMBER_BANKS')}</h1>
            <p className={`text-xs mt-0.5 ${th.muted}`}>{msg('UI_SUBMEMBERBANKS_BANKS_SPONSORED_BY_THIS_INSTITUTION')}</p>
          </div>
          <button
            onClick={() => setShowAdd(true)}
            className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium transition-all ${th.btn}`}
          >
            <span>{msg('UI_SUBMEMBERBANKS_ONBOARD_SUB_MEMBER')}</span>
          </button>
        </div>

        {/* Stats row */}
        <div className="grid grid-cols-4 gap-3 mb-5">
          {[
            { label: msg('UI_SUBMEMBERBANKS_TOTAL_SUB_MEMBERS'), value: smbs.length },
            { label: msg('UI_COMMON_ACTIVE'), value: smbs.filter(s => s.status === 'ACTIVE').length },
            { label: msg('UI_SMBREGISTRY_CHEQUES_TODAY'), value: isDemo ? smbs.reduce((a, s) => a + (s.cheques_today ?? 0), 0).toLocaleString() : '—' },
            { label: msg('UI_SUBMEMBERBANKS_SUSPENDED'), value: smbs.filter(s => s.status === 'SUSPENDED').length },
          ].map(({ label, value }) => (
            <div key={label} className={`rounded-xl border px-4 py-3 ${th.card}`}>
              <div className={`text-[11px] ${th.muted}`}>{label}</div>
              <div className={`text-xl font-bold mt-0.5 ${th.heading}`}>{value}</div>
            </div>
          ))}
        </div>

        {!isDemo && listError && <div className="mb-3 text-xs text-red-400">{msg('UI_SUBMEMBERBANKS_LIST_FAILED')}</div>}

        {/* Table */}
        <div className={`rounded-xl border overflow-hidden ${th.card}`}>
          <table className="w-full text-xs">
            <thead>
              <tr className={`border-b ${th.divider}`}>
                {[msg('UI_SUBMEMBERBANKS_BANK_NAME_2'), msg('UI_SUBMEMBERBANKS_IFSC_PREFIX_2'), msg('UI_SUBMEMBERBANKS_DAILY_LIMIT'), msg('UI_SMBREGISTRY_TODAY'), msg('UI_SUBMEMBERBANKS_RISK'), msg('UI_COMMON_STATUS'), ''].map(h => (
                  <th key={h} className={`px-4 py-3 text-left font-medium ${th.muted}`}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {smbs.map(sm => (
                <tr key={sm.id} className={`border-b cursor-pointer transition-colors ${th.row}`} onClick={() => setSelected(sm)}>
                  <td className={`px-4 py-3 font-medium ${th.heading}`}>{sm.name}</td>
                  <td className={`px-4 py-3 font-mono ${th.body}`}>{sm.ifsc_prefix}</td>
                  <td className={`px-4 py-3 ${th.body}`}>{sm.daily_limit == null ? '—' : msg('UI_SUBMEMBERBANKS_DAY', { daily_limit: sm.daily_limit.toLocaleString() })}</td>
                  <td className={`px-4 py-3 ${th.body}`}>{sm.cheques_today ?? '—'}</td>
                  <td className="px-4 py-3">
                    <span className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold ${RISK[sm.risk_level]}`}>{sm.risk_level ?? '—'}</span>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${sm.status === 'ACTIVE' ? (isDark ? 'bg-emerald-900/40 text-emerald-300' : 'bg-emerald-100 text-emerald-700') : (isDark ? 'bg-red-900/40 text-red-300' : 'bg-red-100 text-red-700')}`}>
                      {sm.status}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <button className={`text-[11px] ${isDark ? 'text-cyan-400 hover:text-cyan-300' : 'text-cyan-600 hover:text-cyan-700'}`}>{msg('UI_SUBMEMBERBANKS_VIEW')}</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Detail panel */}
        {selected && (
          <div className={`mt-5 rounded-xl border p-5 ${th.card}`}>
            <div className="flex items-center justify-between mb-4">
              <h2 className={`font-semibold ${th.heading}`}>{selected.name}</h2>
              <button onClick={() => setSelected(null)} className={`text-xs ${th.muted} hover:${th.body}`}>{msg('UI_COMMON_CLOSE')}</button>
            </div>
            <div className="grid grid-cols-3 gap-4 text-xs">
              {[
                ['Sub-Member ID', selected.id],
                ['IFSC Prefix', selected.ifsc_prefix],
                ['Sponsor Account', selected.sponsor_account],
                ['Onboarded', selected.onboarded],
                ['Contact', selected.contact],
                ['Risk Level', selected.risk_level],
              ].map(([label, val]) => (
                <div key={label}>
                  <div className={th.muted}>{label}</div>
                  <div className={`font-medium mt-0.5 ${th.heading}`}>{val ?? '—'}</div>
                </div>
              ))}
            </div>
            {!isDemo ? (
              <LiveActions key={selected.id} smb={selected} isDark={isDark} th={th}
                onChanged={data => {
                  setSelected(s => ({ ...s, status: data.is_active ? 'ACTIVE' : 'SUSPENDED',
                    return_rate_threshold: data.return_rate_threshold, soft_hold_threshold: data.soft_hold_threshold }))
                  refetch()
                }} />
            ) : (
            <div className={`mt-4 pt-4 border-t ${th.divider} flex gap-3`}>
              <button className={`px-3 py-1.5 rounded-lg text-xs font-medium ${selected.status === 'ACTIVE' ? (isDark ? 'bg-red-900/40 text-red-300 hover:bg-red-900/60' : 'bg-red-100 text-red-700 hover:bg-red-200') : th.btn}`}>
                {selected.status === 'ACTIVE' ? msg('UI_SMBREGISTRY_SUSPEND') : msg('UI_SMBREGISTRY_REACTIVATE')}
              </button>
              <button className={`px-3 py-1.5 rounded-lg text-xs font-medium ${isDark ? 'bg-white/5 text-slate-300 hover:bg-white/10' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}>
               {msg('UI_SUBMEMBERBANKS_EDIT_LIMITS')}
              </button>
              <button className={`px-3 py-1.5 rounded-lg text-xs font-medium ${isDark ? 'bg-white/5 text-slate-300 hover:bg-white/10' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}>
               {msg('UI_SUBMEMBERBANKS_VIEW_RISK_REPORT')}
              </button>
            </div>
            )}
          </div>
        )}
      </div>
    </AppShell>
  )
}
