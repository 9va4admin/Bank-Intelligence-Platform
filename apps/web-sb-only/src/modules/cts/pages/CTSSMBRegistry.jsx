import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { msg } from '../../../shared/messages'

// ── Mock data ────────────────────────────────────────────────────────────────

const MOCK_SMBS = [
  {
    sub_member_id: 'smb-mh-vasavi',
    bank_name: 'Vasavi Co-operative Bank',
    micr_prefix: '400053',
    cbs_connector: 'finacle',
    is_active: true,
    return_rate_today: 0.11,
    soft_hold_threshold: 0.25,
    hard_stop_threshold: 0.40,
    shield_status: 'CLEAR',
    signature_count: 4821,
    pps_entry_count: 1204,
    last_vault_sync_at: '2026-06-26T06:03:11Z',
    last_sync_status: 'SUCCESS',
    cheques_today: 312,
    forwarding_today: 309,
    iet_headroom_breaches: 0,
  },
  {
    sub_member_id: 'smb-mh-kjsb',
    bank_name: 'Kalyan Janata Sahakari Bank',
    micr_prefix: '421301',
    cbs_connector: 'bancs',
    is_active: true,
    return_rate_today: 0.21,
    soft_hold_threshold: 0.20,
    hard_stop_threshold: 0.35,
    shield_status: 'SOFT_HOLD',
    signature_count: 2018,
    pps_entry_count: 540,
    last_vault_sync_at: '2026-06-26T06:04:22Z',
    last_sync_status: 'SUCCESS',
    cheques_today: 87,
    forwarding_today: 85,
    iet_headroom_breaches: 0,
  },
  {
    sub_member_id: 'smb-gj-mucb',
    bank_name: 'Mehsana Urban Co-op Bank',
    micr_prefix: '384001',
    cbs_connector: 'flexcube',
    is_active: true,
    return_rate_today: 0.04,
    soft_hold_threshold: 0.22,
    hard_stop_threshold: 0.38,
    shield_status: 'CLEAR',
    signature_count: 9142,
    pps_entry_count: 2871,
    last_vault_sync_at: '2026-06-26T06:02:58Z',
    last_sync_status: 'SUCCESS',
    cheques_today: 211,
    forwarding_today: 211,
    iet_headroom_breaches: 0,
  },
  {
    sub_member_id: 'smb-mh-janata',
    bank_name: 'Janata Sahakari Bank (Pune)',
    micr_prefix: '411002',
    cbs_connector: 'manual_upload',
    is_active: false,
    return_rate_today: 0.0,
    soft_hold_threshold: 0.25,
    hard_stop_threshold: 0.40,
    shield_status: 'CLEAR',
    signature_count: 1120,
    pps_entry_count: 287,
    last_vault_sync_at: '2026-06-24T06:01:02Z',
    last_sync_status: 'SUCCESS',
    cheques_today: 0,
    forwarding_today: 0,
    iet_headroom_breaches: 0,
  },
]

const SHIELD_D = {
  CLEAR:     'bg-emerald-900/40 text-emerald-300 border-emerald-700/50',
  SOFT_HOLD: 'bg-amber-900/40 text-amber-300 border-amber-700/50',
  HARD_STOP: 'bg-red-900/40 text-red-300 border-red-700/50',
}
const SHIELD_L = {
  CLEAR:     'bg-emerald-100 text-emerald-700 border-emerald-300',
  SOFT_HOLD: 'bg-amber-100 text-amber-700 border-amber-300',
  HARD_STOP: 'bg-red-100 text-red-700 border-red-300',
}

const SYNC_D = { SUCCESS: 'text-emerald-400', FAILED: 'text-red-400', RUNNING: 'text-amber-400' }
const SYNC_L = { SUCCESS: 'text-emerald-600', FAILED: 'text-red-600', RUNNING: 'text-amber-600' }

// ── Registration Modal ───────────────────────────────────────────────────────

function RegisterSMBModal({ isDark, onClose }) {
  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm',
    panel:   isDark ? 'bg-navy-900 border border-white/10 rounded-2xl w-[520px] p-6' : 'bg-white border border-slate-200 rounded-2xl w-[520px] p-6 shadow-xl',
    heading: isDark ? 'text-white' : 'text-slate-900',
    label:   isDark ? 'text-slate-400' : 'text-slate-600',
    input:   isDark ? 'bg-white/5 border border-white/10 text-white placeholder-slate-500 focus:border-cyan-500 rounded-lg px-3 py-2 text-sm w-full outline-none' : 'bg-white border border-slate-300 text-slate-900 placeholder-slate-400 focus:border-cyan-500 rounded-lg px-3 py-2 text-sm w-full outline-none',
    select:  isDark ? 'bg-white/5 border border-white/10 text-white focus:border-cyan-500 rounded-lg px-3 py-2 text-sm w-full outline-none' : 'bg-white border border-slate-300 text-slate-900 focus:border-cyan-500 rounded-lg px-3 py-2 text-sm w-full outline-none',
    divider: isDark ? 'border-white/8' : 'border-slate-100',
    btnPrimary: 'bg-cyan-600 hover:bg-cyan-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors',
    btnSecondary: isDark ? 'bg-white/5 hover:bg-white/10 text-slate-300 px-4 py-2 rounded-lg text-sm font-medium transition-colors' : 'bg-slate-100 hover:bg-slate-200 text-slate-700 px-4 py-2 rounded-lg text-sm font-medium transition-colors',
  }

  const [form, setForm] = useState({
    bank_name: '',
    micr_prefix: '',
    cbs_connector: 'finacle',
    soft_hold_threshold: '25',
    hard_stop_threshold: '40',
  })

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }))

  return (
    <div className={th.overlay} onClick={onClose}>
      <div className={th.panel} onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-5">
          <h2 className={`text-base font-semibold ${th.heading}`}>{msg('UI_SMBREGISTRY_REGISTER_SUB_MEMBER_BANK')}</h2>
          <button onClick={onClose} className={`text-sm ${th.label}`}>✕</button>
        </div>

        <div className="space-y-4">
          <div>
            <label className={`block text-xs mb-1 ${th.label}`}>{msg('UI_SMBREGISTRY_BANK_NAME')}</label>
            <input className={th.input} placeholder={msg('UI_SMBREGISTRY_E_G_VASAVI_CO_OPERATIVE')} value={form.bank_name} onChange={set('bank_name')} />
          </div>
          <div>
            <label className={`block text-xs mb-1 ${th.label}`}>{msg('UI_MICRPREFIXES_MICR_PREFIX_2')} <span className={`font-mono ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{msg('UI_SMBREGISTRY_3_6_DIGITS')}</span></label>
            <input className={`${th.input} font-mono`} placeholder={msg('UI_SMBREGISTRY_E_G_400053')} value={form.micr_prefix} onChange={set('micr_prefix')} maxLength={6} />
          </div>
          <div>
            <label className={`block text-xs mb-1 ${th.label}`}>{msg('UI_CONFIG_CBS_CONNECTOR_2')}</label>
            <select className={th.select} value={form.cbs_connector} onChange={set('cbs_connector')}>
              <option value="finacle">{msg('UI_SMBREGISTRY_INFOSYS_FINACLE')}</option>
              <option value="bancs">{msg('UI_SMBREGISTRY_TCS_BANCS')}</option>
              <option value="flexcube">{msg('UI_SMBREGISTRY_ORACLE_FLEXCUBE')}</option>
              <option value="manual_upload">{msg('UI_SMBREGISTRY_MANUAL_UPLOAD')}</option>
            </select>
          </div>
          <div className={`pt-3 border-t ${th.divider}`}>
            <p className={`text-xs mb-3 ${th.label}`}>{msg('UI_SMBREGISTRY_RETURN_RATE_SHIELD_THRESHOLDS_TRIGGE')}</p>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={`block text-xs mb-1 ${th.label}`}>{msg('UI_SMBREGISTRY_SOFT_HOLD_2')} <span className={isDark ? 'text-amber-400' : 'text-amber-600'}>{msg('UI_SMBREGISTRY_WARN')}</span></label>
                <input className={th.input} type="number" min="5" max="50" value={form.soft_hold_threshold} onChange={set('soft_hold_threshold')} />
              </div>
              <div>
                <label className={`block text-xs mb-1 ${th.label}`}>{msg('UI_SMBREGISTRY_HARD_STOP_2')} <span className={isDark ? 'text-red-400' : 'text-red-600'}>{msg('UI_SMBREGISTRY_BLOCK')}</span></label>
                <input className={th.input} type="number" min="10" max="60" value={form.hard_stop_threshold} onChange={set('hard_stop_threshold')} />
              </div>
            </div>
          </div>
        </div>

        <div className={`flex justify-end gap-3 mt-5 pt-4 border-t ${th.divider}`}>
          <button className={th.btnSecondary} onClick={onClose}>{msg('UI_COMMON_CANCEL_2')}</button>
          <button className={th.btnPrimary} onClick={onClose}>{msg('UI_SMBREGISTRY_REGISTER_BANK')}</button>
        </div>
      </div>
    </div>
  )
}

// ── Detail Panel ─────────────────────────────────────────────────────────────

function SMBDetailPanel({ smb, isDark, onClose, onVaultSync }) {
  const th = {
    card:    isDark ? 'bg-white/3 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    kv:      isDark ? 'bg-white/2' : 'bg-slate-50',
  }
  const SHIELD = isDark ? SHIELD_D : SHIELD_L
  const SYNC   = isDark ? SYNC_D   : SYNC_L

  const returnPct = (smb.return_rate_today * 100).toFixed(1)
  const shieldOver = smb.return_rate_today * 100 >= smb.soft_hold_threshold * 100

  return (
    <div className={`mt-5 rounded-xl border p-5 ${th.card}`}>
      <div className="flex items-start justify-between mb-4">
        <div>
          <h2 className={`font-semibold ${th.heading}`}>{smb.bank_name}</h2>
          <span className={`font-mono text-xs ${th.muted}`}>{smb.sub_member_id}</span>
        </div>
        <button onClick={onClose} className={`text-xs ${th.muted}`}>✕</button>
      </div>

      {/* KPIs */}
      <div className="grid grid-cols-4 gap-3 mb-4">
        {[
          { label: msg('UI_SMBREGISTRY_CHEQUES_TODAY_2'), value: smb.cheques_today.toLocaleString() },
          { label: msg('UI_INWARDPIPELINE_FORWARDED_2'), value: smb.forwarding_today.toLocaleString() },
          { label: msg('UI_COMMON_RETURN_RATE_2'), value: `${returnPct}%`, warn: shieldOver },
          { label: msg('UI_SMBLEDGER_SHIELD_STATUS_2'), value: smb.shield_status, badge: SHIELD[smb.shield_status] },
        ].map(({ label, value, warn, badge }) => (
          <div key={label} className={`rounded-lg p-3 ${th.kv}`}>
            <div className={`text-[11px] ${th.muted}`}>{label}</div>
            {badge
              ? <span className={`inline-block mt-1 px-2 py-0.5 rounded-full border text-[11px] font-semibold ${badge}`}>{value}</span>
              : <div className={`text-sm font-bold mt-0.5 ${warn ? (isDark ? 'text-amber-300' : 'text-amber-600') : th.heading}`}>{value}</div>
            }
          </div>
        ))}
      </div>

      {/* Vault */}
      <div className={`rounded-lg p-3 ${th.kv} mb-4`}>
        <div className={`text-[11px] font-medium mb-2 ${th.muted}`}>{msg('UI_APPSHELL_VAULT_STATUS')}</div>
        <div className="flex gap-6 text-xs">
          <div>
            <span className={th.muted}>{msg('UI_SMBREGISTRY_SIGNATURES_2')} </span>
            <span className={`font-semibold ${th.heading}`}>{smb.signature_count.toLocaleString()}</span>
          </div>
          <div>
            <span className={th.muted}>{msg('UI_SMBREGISTRY_PPS_ENTRIES_2')} </span>
            <span className={`font-semibold ${th.heading}`}>{smb.pps_entry_count.toLocaleString()}</span>
          </div>
          <div>
            <span className={th.muted}>{msg('UI_SMBREGISTRY_LAST_SYNC_2')} </span>
            <span className={`font-semibold ${SYNC[smb.last_sync_status]}`}>{smb.last_sync_status}</span>
            <span className={`ml-1 ${th.muted}`}>{msg('UI_SMBREGISTRY_UTC_2', { last_vault_sync_at: smb.last_vault_sync_at.substring(11, 19) })}</span>
          </div>
          <div>
            <span className={th.muted}>{msg('UI_SMBREGISTRY_CBS_2')} </span>
            <span className={`font-mono font-semibold ${th.body}`}>{smb.cbs_connector}</span>
          </div>
        </div>
      </div>

      {/* Threshold bars */}
      <div className={`rounded-lg p-3 ${th.kv} mb-4`}>
        <div className={`text-[11px] font-medium mb-2 ${th.muted}`}>{msg('UI_SMBLEDGER_RETURN_RATE_SHIELD_2')}</div>
        <div className="space-y-2">
          {[
            { label: msg('UI_SMBREGISTRY_SOFT_HOLD_3', { soft_hold_threshold: smb.soft_hold_threshold }), threshold: smb.soft_hold_threshold, color: 'bg-amber-500' },
            { label: msg('UI_SMBREGISTRY_HARD_STOP_3', { hard_stop_threshold: smb.hard_stop_threshold }), threshold: smb.hard_stop_threshold, color: 'bg-red-500' },
          ].map(({ label, threshold, color }) => (
            <div key={label} className="flex items-center gap-3 text-xs">
              <span className={`w-28 ${th.muted}`}>{label}</span>
              <div className={`flex-1 h-1.5 rounded-full ${isDark ? 'bg-white/10' : 'bg-slate-200'} relative overflow-hidden`}>
                <div
                  className={`absolute inset-y-0 left-0 ${color} rounded-full`}
                  style={{ width: `${Math.min((smb.return_rate_today * 100) / threshold * 100, 100)}%` }}
                />
              </div>
              <span className={`w-10 text-right ${th.muted}`}>{(smb.return_rate_today * 100).toFixed(1)}%</span>
            </div>
          ))}
        </div>
      </div>

      <div className={`flex gap-3 pt-4 border-t ${th.divider}`}>
        <button
          onClick={() => onVaultSync(smb.sub_member_id)}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${isDark ? 'bg-violet-900/40 text-violet-300 hover:bg-violet-900/60 border border-violet-700/50' : 'bg-violet-100 text-violet-700 hover:bg-violet-200 border border-violet-300'}`}
        >
         {msg('UI_SMBREGISTRY_TRIGGER_VAULT_SYNC_2')}
        </button>
        <button
          className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${isDark ? 'bg-white/5 text-slate-300 hover:bg-white/10' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}
        >
         {msg('UI_SMBREGISTRY_VIEW_FORWARDING_LOG_2')}
        </button>
        <button
          className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${smb.is_active ? (isDark ? 'bg-red-900/30 text-red-300 hover:bg-red-900/50' : 'bg-red-50 text-red-600 hover:bg-red-100') : (isDark ? 'bg-emerald-900/30 text-emerald-300 hover:bg-emerald-900/50' : 'bg-emerald-50 text-emerald-600 hover:bg-emerald-100')}`}
        >
          {smb.is_active ? msg('UI_SMBREGISTRY_SUSPEND_2') : msg('UI_SMBREGISTRY_REACTIVATE_2')}
        </button>
      </div>
    </div>
  )
}

// ── Main Page ────────────────────────────────────────────────────────────────

// This screen lists built-in sample rows, so its actions send nothing. Set to false when it reads the server's list.
const SAMPLE_ROWS = true

export default function CTSSMBRegistry() {
  const { bankName, bankIfsc, isSB, isSMB } = useBankContext()
  const { isDark } = useTheme()
  const [selected, setSelected] = useState(null)
  const [showRegister, setShowRegister] = useState(false)
  const [syncingId, setSyncingId] = useState(null)

  const th = {
    page:    isDark ? 'bg-transparent' : 'bg-slate-50',
    card:    isDark ? 'bg-white/3 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    row:     isDark ? 'border-white/5 hover:bg-white/3 cursor-pointer transition-colors' : 'border-slate-100 hover:bg-slate-50 cursor-pointer transition-colors',
    btn:     'bg-cyan-600 hover:bg-cyan-500 text-white',
  }
  const SHIELD = isDark ? SHIELD_D : SHIELD_L
  const SYNC   = isDark ? SYNC_D   : SYNC_L

  const totalCheques = MOCK_SMBS.reduce((a, s) => a + s.cheques_today, 0)
  const activeCount  = MOCK_SMBS.filter(s => s.is_active).length
  const holdCount    = MOCK_SMBS.filter(s => s.shield_status !== 'CLEAR').length

  const syncMutation = useMutation({
    mutationFn: async (sub_member_id) => {
      if (SAMPLE_ROWS) throw new Error(msg('UI_MCPCONFIG_SYNC_TRIGGER_FAILED_2'))
      const res = await fetch(`/v1/cts/smb/${encodeURIComponent(sub_member_id)}/vault-sync`, {
        method: 'POST',
        credentials: 'include',
      })
      if (!res.ok) throw new Error(msg('UI_MCPCONFIG_SYNC_TRIGGER_FAILED_2'))
      return res.json()
    },
    onSuccess: () => setSyncingId(null),
    onError: () => setSyncingId(null),
  })

  function handleVaultSync(sub_member_id) {
    setSyncingId(sub_member_id)
    syncMutation.mutate(sub_member_id)
  }

  if (isSMB) {
    return (
      <AppShell>
        <div className={`flex-1 flex items-center justify-center ${th.page}`}>
          <div className="text-center">
            <div className="text-4xl mb-4">🏦</div>
            <div className={`text-lg font-semibold mb-1 ${th.heading}`}>{msg('UI_COMMON_SB_ONLY_FEATURE_2')}</div>
            <div className={`text-sm ${th.muted}`}>{msg('UI_SMBREGISTRY_THE_SMB_REGISTRY_IS_MANAGED_2')}</div>
          </div>
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      {showRegister && <RegisterSMBModal isDark={isDark} onClose={() => setShowRegister(false)} />}

      <div className={`flex-1 overflow-y-auto ${th.page} px-6 py-5`}>
        {/* Header */}
        <div className="flex items-center justify-between mb-5">
          <div>
            <h1 className={`text-lg font-semibold ${th.heading}`}>{msg('UI_SMBREGISTRY_SMB_REGISTRY')}</h1>
            <p className={`text-xs mt-0.5 ${th.muted}`}>{msg('UI_SMBREGISTRY_SUB_MEMBER_BANKS_SPONSORED_FOR_2')}</p>
          </div>
          <button
            onClick={() => setShowRegister(true)}
            className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${th.btn}`}
          >
           {msg('UI_SMBREGISTRY_REGISTER_SUB_MEMBER')}
          </button>
        </div>

        {/* KPI strip */}
        <div className="grid grid-cols-4 gap-3 mb-5">
          {[
            { label: msg('UI_SMBREGISTRY_SUB_MEMBERS_2'), value: MOCK_SMBS.length },
            { label: msg('UI_COMMON_ACTIVE_2'), value: activeCount },
            { label: msg('UI_SMBREGISTRY_CHEQUES_TODAY_2'), value: totalCheques.toLocaleString() },
            { label: msg('UI_SMBLEDGER_SHIELD_ALERTS_2'), value: holdCount, warn: holdCount > 0 },
          ].map(({ label, value, warn }) => (
            <div key={label} className={`rounded-xl border px-4 py-3 ${th.card}`}>
              <div className={`text-[11px] ${th.muted}`}>{label}</div>
              <div className={`text-xl font-bold mt-0.5 ${warn ? (isDark ? 'text-amber-300' : 'text-amber-600') : th.heading}`}>{value}</div>
            </div>
          ))}
        </div>

        {/* Table */}
        <div className={`rounded-xl border overflow-hidden ${th.card}`}>
          <table className="w-full text-xs">
            <thead>
              <tr className={`border-b ${th.divider}`}>
                {[msg('UI_COMMON_BANK_2'), msg('UI_MICRPREFIXES_MICR_PREFIX_2'), 'CBS', msg('UI_SMBREGISTRY_TODAY_2'), msg('UI_COMMON_RETURN_RATE_2'), msg('UI_COMMON_VAULT_2'), msg('UI_COMMON_LAST_SYNC_2'), msg('UI_SMBLEDGER_SHIELD_2'), ''].map(h => (
                  <th key={h} className={`px-4 py-3 text-left font-medium ${th.muted}`}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {MOCK_SMBS.map(smb => (
                <tr
                  key={smb.sub_member_id}
                  className={`border-b ${th.row}`}
                  onClick={() => setSelected(s => s?.sub_member_id === smb.sub_member_id ? null : smb)}
                >
                  <td className="px-4 py-3">
                    <div className={`font-medium ${th.heading}`}>{smb.bank_name}</div>
                    <div className={`text-[10px] font-mono ${th.muted}`}>{smb.sub_member_id}</div>
                  </td>
                  <td className={`px-4 py-3 font-mono font-medium ${th.body}`}>{smb.micr_prefix}</td>
                  <td className={`px-4 py-3 ${th.body}`}>{smb.cbs_connector}</td>
                  <td className={`px-4 py-3 font-medium ${th.heading}`}>{smb.cheques_today}</td>
                  <td className="px-4 py-3">
                    <span className={`font-semibold ${smb.return_rate_today * 100 >= smb.soft_hold_threshold ? (isDark ? 'text-amber-300' : 'text-amber-600') : (isDark ? 'text-emerald-400' : 'text-emerald-600')}`}>
                      {(smb.return_rate_today * 100).toFixed(1)}%
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <div className={`text-[11px] ${th.muted}`}>
                      <span className={isDark ? 'text-slate-300' : 'text-slate-700'}>{smb.signature_count.toLocaleString()}</span> {msg('UI_SMBREGISTRY_SIG_2')}
                      <span className={isDark ? 'text-slate-300' : 'text-slate-700'}>{smb.pps_entry_count.toLocaleString()}</span> {msg('UI_SMBREGISTRY_PPS_2')}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`font-medium ${SYNC[smb.last_sync_status]}`}>{smb.last_sync_status}</span>
                    <div className={`text-[10px] ${th.muted}`}>{smb.last_vault_sync_at.substring(0, 10)}</div>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold ${SHIELD[smb.shield_status]}`}>
                      {smb.shield_status.replace('_', ' ')}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <button
                      onClick={e => { e.stopPropagation(); handleVaultSync(smb.sub_member_id) }}
                      className={`text-[11px] transition-colors ${syncingId === smb.sub_member_id ? (isDark ? 'text-violet-300' : 'text-violet-600') : (isDark ? 'text-cyan-400 hover:text-cyan-300' : 'text-cyan-600 hover:text-cyan-700')}`}
                    >
                      {syncingId === smb.sub_member_id ? msg('UI_SMBREGISTRY_SYNCING_2') : msg('UI_SMBREGISTRY_SYNC_2')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {selected && (
          <SMBDetailPanel
            smb={selected}
            isDark={isDark}
            onClose={() => setSelected(null)}
            onVaultSync={handleVaultSync}
          />
        )}
      </div>
    </AppShell>
  )
}
