import { useMemo } from 'react'
import AppShell from '../../../shared/layout/AppShell'
import { usePageHeader } from '../../../shared/layout/PageHeaderContext'
import { useBankContext } from '../../../shared/context/BankContext'
import useDemoData from '../../../shared/hooks/useDemoData'
import { useTheme } from '../../../shared/theme/ThemeContext'
import useVaultHealth from '../hooks/useVaultHealth'
import useVaultMisses from '../hooks/useVaultMisses'
import { msg } from '../../../shared/messages'

// ── Data ───────────────────────────────────────────────────────────────────

const SB_VAULT_DATA = [
  { label: msg('UI_COMMON_SIGNATURE_VAULT'), keys: 18_432, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
  { label: msg('UI_VAULTSTATUS_PPS_VAULT'),       keys: 12_817, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
]
const SMB_VAULT_DATA = [
  { label: msg('UI_COMMON_SIGNATURE_VAULT'), keys: 2_841, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
  { label: msg('UI_VAULTSTATUS_PPS_VAULT'),       keys: 1_924, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
]
const RECENT_MISSES = [
  { time: '10:42:31', instrument: 'CHQ-2026-001892', vault: 'Signature', account: '****7821', reason: msg('UI_VAULTSTATUS_NEW_ACCOUNT_NO_SPECIMEN'),      routed: 'HUMAN_REVIEW' },
  { time: '10:11:08', instrument: 'CHQ-2026-001871', vault: 'PPS',       account: '****5543', reason: msg('UI_VAULTSTATUS_PPS_LIMIT_EXHAUSTED'),            routed: 'HUMAN_REVIEW' },
  { time: '09:58:22', instrument: 'CHQ-2026-001855', vault: 'Signature', account: '****0014', reason: msg('UI_VAULTSTATUS_SPECIMEN_UPDATE_IN_PROGRESS'),    routed: 'HUMAN_REVIEW' },
  { time: '09:44:47', instrument: 'CHQ-2026-001843', vault: 'PPS',       account: '****2287', reason: msg('UI_VAULTSTATUS_PPS_NOT_REGISTERED'),             routed: 'HUMAN_REVIEW' },
  { time: '09:17:04', instrument: 'CHQ-2026-001744', vault: 'PPS',       account: '****3310', reason: msg('UI_VAULTSTATUS_PPS_NOT_REGISTERED'),             routed: 'HUMAN_REVIEW' },
  { time: '09:02:39', instrument: 'CHQ-2026-001722', vault: 'Signature', account: '****6641', reason: msg('UI_VAULTSTATUS_SPECIMEN_EXPIRED'),               routed: 'HUMAN_REVIEW' },
  { time: '08:55:12', instrument: 'CHQ-2026-001701', vault: 'Signature', account: '****9902', reason: msg('UI_VAULTSTATUS_SPECIMEN_EXPIRED'),               routed: 'HUMAN_REVIEW' },
  { time: '08:33:50', instrument: 'CHQ-2026-001689', vault: 'PPS',       account: '****1128', reason: msg('UI_VAULTSTATUS_CBS_SYNC_LAG_KEY_ABSENT'),      routed: 'HUMAN_REVIEW' },
  { time: '07:51:18', instrument: 'CHQ-2026-001654', vault: 'Signature', account: '****8876', reason: msg('UI_VAULTSTATUS_MULTI_SIGNATORY_PARTIAL_LOAD'), routed: 'HUMAN_REVIEW' },
  { time: '07:22:03', instrument: 'CHQ-2026-001630', vault: 'PPS',       account: '****4499', reason: msg('UI_VAULTSTATUS_CHEQUE_SERIES_MISMATCH'),         routed: 'HUMAN_REVIEW' },
]
// ── Helpers ────────────────────────────────────────────────────────────────


function nextSyncIn() {
  const now = new Date()
  const next = new Date()
  next.setHours(6, 0, 0, 0)
  if (next <= now) next.setDate(next.getDate() + 1)
  const diff = next - now
  const h = Math.floor(diff / 3600000)
  const m = Math.floor((diff % 3600000) / 60000)
  return `${h}h ${m}m`
}

// ── Sub-components ─────────────────────────────────────────────────────────

// ── Page ───────────────────────────────────────────────────────────────────

export default function CTSVaultStatus() {
  const { isSMB, isDemo } = useBankContext()
  const { isDark } = useTheme()
  const VAULT_DATA_MOCK = useDemoData(isSMB ? SMB_VAULT_DATA : SB_VAULT_DATA)
  const countdown       = useMemo(() => nextSyncIn(), [])

  const { health: liveHealth } = useVaultHealth({ pollEnabled: !isDemo })
  const { misses: liveMisses } = useVaultMisses({ pollEnabled: !isDemo })

  // Vault card data: live overrides mock when available
  const VAULT_DATA = useMemo(() => {
    if (isDemo) return VAULT_DATA_MOCK
    if (!liveHealth) return []
    return [
      {
        label: msg('UI_COMMON_SIGNATURE_VAULT'),
        keys: liveHealth.sig_key_count,
        lastSync: liveHealth.sig_last_sync || '—',
        status: liveHealth.sig_status,
        redis: 'redis-cts',
        missAction: liveHealth.miss_action,
      },
      {
        label: msg('UI_VAULTSTATUS_PPS_VAULT'),
        keys: liveHealth.pps_key_count,
        lastSync: liveHealth.pps_last_sync || '—',
        status: liveHealth.pps_status,
        redis: 'redis-cts',
        missAction: liveHealth.miss_action,
      },
    ]
  }, [isDemo, liveHealth, VAULT_DATA_MOCK])

  const DISPLAY_MISSES = useMemo(() => {
    if (isDemo) return RECENT_MISSES
    if (!liveMisses || liveMisses.length === 0) return []
    return liveMisses.map(m => ({
      time: m.event_time ? new Date(m.event_time).toLocaleTimeString('en-IN', { hour12: false }) : '—',
      instrument: m.instrument_id,
      vault: m.vault_type === 'SIGNATURE' ? 'Signature' : 'PPS',
      account: `****${m.account_last4}`,
      reason: m.miss_reason,
      routed: m.routed_to,
    }))
  }, [isDemo, liveMisses])

  usePageHeader({ subtitle: msg('UI_VAULTSTATUS_SIGNATURE_VAULT_PPS_VAULT_VAULTSYNCW') })

  const th = {
    page:      isDark ? 'bg-navy-950 text-white'                      : 'bg-slate-50 text-slate-900',
    card:      isDark ? 'bg-white/5 border-white/8'                   : 'bg-white border-slate-200',
    hero:      isDark ? 'bg-navy-900 border-white/10'                 : 'bg-white border-slate-200',
    heading:   isDark ? 'text-white'                                   : 'text-slate-900',
    body:      isDark ? 'text-slate-300'                               : 'text-slate-700',
    muted:     isDark ? 'text-slate-400'                               : 'text-slate-500',
    faint:     isDark ? 'text-slate-500'                               : 'text-slate-400',
    divider:   isDark ? 'border-white/8'                               : 'border-slate-200',
    divSm:     isDark ? 'border-white/5'                               : 'border-slate-100',
    divideX:   isDark ? 'divide-white/10'                              : 'divide-slate-200',
    row:       isDark ? 'border-white/5 hover:bg-white/3'              : 'border-slate-100 hover:bg-slate-50',
    thCell:    isDark ? 'text-slate-500'                               : 'text-slate-400',
    lockBadge: isDark ? 'bg-amber-500/10 text-amber-400 border-amber-500/20'
                      : 'bg-amber-50 text-amber-700 border-amber-200',
    alert:     isDark ? 'bg-amber-900/20 border-amber-700/40 text-amber-300'
                      : 'bg-amber-50 border-amber-200 text-amber-800',
  }

  const sig       = VAULT_DATA[0]
  const pps       = VAULT_DATA[1]
  const missCount = DISPLAY_MISSES.length

  return (
    <AppShell>
      <div className={`${th.page} px-6 py-5`}>

        {/* ── Hero: three-panel command strip ── */}
        <div className={`grid grid-cols-3 divide-x border rounded-xl overflow-hidden mb-5 ${th.hero} ${th.divideX}`}>

          {/* Signature vault */}
          <div className="flex flex-col items-center justify-center py-7 px-6 gap-2">
            <span className={`text-sm font-semibold ${th.body}`}>{msg('UI_COMMON_SIGNATURE_VAULT')}</span>
            <div className="text-center mt-1">
              <span className={`text-xl font-bold font-mono ${th.heading}`}>{sig?.keys?.toLocaleString() ?? '—'}</span>
              <span className={`text-xs ml-1.5 ${th.muted}`}>{msg('UI_VAULTSTATUS_KEYS_LOADED')}</span>
            </div>
            <span className="text-xs font-semibold text-emerald-500">{sig?.status}</span>
          </div>

          {/* PPS vault */}
          <div className="flex flex-col items-center justify-center py-7 px-6 gap-2">
            <span className={`text-sm font-semibold ${th.body}`}>{msg('UI_VAULTSTATUS_PPS_VAULT')}</span>
            <div className="text-center mt-1">
              <span className={`text-xl font-bold font-mono ${th.heading}`}>{pps?.keys?.toLocaleString() ?? '—'}</span>
              <span className={`text-xs ml-1.5 ${th.muted}`}>{msg('UI_VAULTSTATUS_KEYS_LOADED')}</span>
            </div>
            <span className="text-xs font-semibold text-emerald-500">{pps?.status}</span>
          </div>

          {/* Next sync countdown */}
          <div className="flex flex-col items-center justify-center py-7 px-6 gap-3">
            <div className={`text-[10px] uppercase tracking-widest font-semibold ${th.muted}`}>{msg('UI_VAULTSTATUS_NEXT_SYNC')}</div>
            <div className={`text-4xl font-bold font-mono tabular-nums ${th.heading}`}>{countdown}</div>
            <div className={`text-xs ${th.muted}`}>{msg('UI_VAULTSTATUS_DAILY_AT_06_00_AM')}</div>
            <div className={`flex items-center gap-1.5 text-[10px] font-semibold border rounded px-2 py-0.5 ${th.lockBadge}`}>
             {msg('UI_VAULTSTATUS_MISS_HUMAN_REVIEW')}
            </div>
          </div>
        </div>

        {/* ── Vault miss alert (surfaced above chart) ── */}
        {missCount > 0 && (
          <div className={`flex items-center gap-3 px-4 py-3 rounded-xl border mb-5 ${th.alert}`}>
            <svg viewBox="0 0 20 20" fill="currentColor" className="w-4 h-4 shrink-0">
              <path fillRule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clipRule="evenodd" />
            </svg>
            <span className="font-semibold">{msg('UI_VAULTSTATUS_VAULT_MISS_TODAY', { missCount, value: missCount !== 1 ? msg('UI_BRANCHMASTER_ES') : '' })}</span>
            <span className="text-xs opacity-75">{msg('UI_VAULTSTATUS_ALL_INSTRUMENTS_AUTOMATICALLY_ROUTED')}</span>
          </div>
        )}

        {/* ── Recent vault misses ── */}
        <div className={`border rounded-xl mb-5 ${th.card}`}>
          <div className={`px-4 py-3 border-b ${th.divider} flex items-center justify-between`}>
            <span className={`text-sm font-semibold ${th.heading}`}>{msg('UI_VAULTSTATUS_RECENT_VAULT_MISSES')}</span>
            <span className="text-[10px] text-amber-500 uppercase tracking-wide font-semibold">{msg('UI_VAULTSTATUS_ALL_HUMAN_REVIEW')}</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className={`${th.thCell} border-b ${th.divSm}`}>
                  {[msg('UI_COMMON_TIME'), msg('CTS_OUT_CUSTODY_COL_INSTRUMENT'), msg('UI_COMMON_VAULT'), msg('CTS_WF_BUCKETCFG_COL_ACCOUNT'), msg('UI_COMMON_REASON'), msg('UI_VAULTSTATUS_ROUTED_TO')].map(h => (
                    <th key={h} className="text-left px-4 py-2 font-normal">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {DISPLAY_MISSES.map((m, i) => (
                  <tr key={i} className={`border-b ${th.row} transition-colors`}>
                    <td className={`px-4 py-2.5 ${th.muted} font-mono`}>{m.time}</td>
                    <td className={`px-4 py-2.5 ${th.body}`}>{m.instrument}</td>
                    <td className={`px-4 py-2.5 ${m.vault === 'Signature' ? 'text-emerald-500' : 'text-violet-400'}`}>{m.vault}</td>
                    <td className={`px-4 py-2.5 ${th.muted} font-mono`}>{m.account}</td>
                    <td className={`px-4 py-2.5 ${th.faint}`}>{m.reason}</td>
                    <td className="px-4 py-2.5">
                      <span className={`inline-flex items-center gap-1 text-[10px] font-semibold border rounded px-1.5 py-0.5 ${th.lockBadge}`}>
                        🔒 {m.routed}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* ── Sync runs ── */}
        <div className={`border rounded-xl px-4 py-3 text-xs ${th.card} ${th.muted}`}>
          {msg('UI_VAULTSYNC_NO_RUN_HISTORY')}
        </div>

      </div>
    </AppShell>
  )
}
