import AppShell from '../../../shared/layout/AppShell'
import { usePageHeader } from '../../../shared/layout/PageHeaderContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { msg } from '../../../shared/messages'

const SB_VAULT_DATA = [
  { label: msg('UI_COMMON_SIGNATURE_VAULT_2'), keys: 18_432, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
  { label: msg('UI_VAULTSTATUS_PPS_VAULT_2'),       keys: 12_817, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
]

const SMB_VAULT_DATA = [
  { label: msg('UI_COMMON_SIGNATURE_VAULT_2'), keys: 2_841, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
  { label: msg('UI_VAULTSTATUS_PPS_VAULT_2'),       keys: 1_924, lastSync: '2026-06-19 06:00', status: 'HEALTHY', redis: 'redis-cts', missAction: 'HUMAN_REVIEW' },
]

const RECENT_MISSES = [
  { time: '10:42:31', instrument: 'CHQ-2026-001892', vault: 'Signature', account: '****7821', reason: msg('UI_VAULTSTATUS_NEW_ACCOUNT_NO_SPECIMEN_2'),       routed: 'HUMAN_REVIEW' },
  { time: '10:11:08', instrument: 'CHQ-2026-001871', vault: 'PPS',       account: '****5543', reason: msg('UI_VAULTSTATUS_PPS_LIMIT_EXHAUSTED_2'),             routed: 'HUMAN_REVIEW' },
  { time: '09:58:22', instrument: 'CHQ-2026-001855', vault: 'Signature', account: '****0014', reason: msg('UI_VAULTSTATUS_SPECIMEN_UPDATE_IN_PROGRESS_2'),     routed: 'HUMAN_REVIEW' },
  { time: '09:44:47', instrument: 'CHQ-2026-001843', vault: 'PPS',       account: '****2287', reason: msg('UI_VAULTSTATUS_PPS_NOT_REGISTERED_2'),              routed: 'HUMAN_REVIEW' },
  { time: '09:17:04', instrument: 'CHQ-2026-001744', vault: 'PPS',       account: '****3310', reason: msg('UI_VAULTSTATUS_PPS_NOT_REGISTERED_2'),              routed: 'HUMAN_REVIEW' },
  { time: '09:02:39', instrument: 'CHQ-2026-001722', vault: 'Signature', account: '****6641', reason: msg('UI_VAULTSTATUS_SPECIMEN_EXPIRED_2'),                routed: 'HUMAN_REVIEW' },
  { time: '08:55:12', instrument: 'CHQ-2026-001701', vault: 'Signature', account: '****9902', reason: msg('UI_VAULTSTATUS_SPECIMEN_EXPIRED_2'),                routed: 'HUMAN_REVIEW' },
  { time: '08:33:50', instrument: 'CHQ-2026-001689', vault: 'PPS',       account: '****1128', reason: msg('UI_VAULTSTATUS_CBS_SYNC_LAG_KEY_ABSENT_2'),       routed: 'HUMAN_REVIEW' },
  { time: '07:51:18', instrument: 'CHQ-2026-001654', vault: 'Signature', account: '****8876', reason: msg('UI_VAULTSTATUS_MULTI_SIGNATORY_PARTIAL_LOAD_2'),  routed: 'HUMAN_REVIEW' },
  { time: '07:22:03', instrument: 'CHQ-2026-001630', vault: 'PPS',       account: '****4499', reason: msg('UI_VAULTSTATUS_CHEQUE_SERIES_MISMATCH_2'),          routed: 'HUMAN_REVIEW' },
]

const STATUS_COLOR = { HEALTHY: 'text-emerald-500', DEGRADED: 'text-amber-500', DOWN: 'text-red-500' }

export default function CTSVaultStatus() {
  const { bankId, bankName, bankIfsc, bankType, isSB, isSMB } = useBankContext()
  const { isDark } = useTheme()

  const VAULT_DATA = isSMB ? SMB_VAULT_DATA : SB_VAULT_DATA

  const th = {
    page:      isDark ? 'bg-navy-950 text-white'                      : 'bg-slate-50 text-slate-900',
    card:      isDark ? 'bg-white/5 border-white/8'                   : 'bg-white border-slate-200',
    heading:   isDark ? 'text-white'                                   : 'text-slate-900',
    body:      isDark ? 'text-slate-300'                               : 'text-slate-700',
    muted:     isDark ? 'text-slate-400'                               : 'text-slate-500',
    faint:     isDark ? 'text-slate-500'                               : 'text-slate-400',
    divider:   isDark ? 'border-white/8'                               : 'border-slate-200',
    dividerSm: isDark ? 'border-white/5'                               : 'border-slate-100',
    row:       isDark ? 'border-white/5 hover:bg-white/3'              : 'border-slate-100 hover:bg-slate-50',
    redis:     isDark ? 'text-slate-500'                               : 'text-slate-400',
    statVal:   isDark ? 'text-slate-200'                               : 'text-slate-800',
    thCell:    isDark ? 'text-slate-500'                               : 'text-slate-400',
    bar:       isDark ? 'bg-white/8'                                   : 'bg-slate-100',
    kpi:       isDark ? 'bg-navy-900 border-white/8'                   : 'bg-white border-slate-200',
    lockBadge: isDark ? 'bg-amber-500/10 text-amber-400 border-amber-500/20' : 'bg-amber-50 text-amber-700 border-amber-200',
  }

  usePageHeader({ subtitle: msg('UI_VAULTSTATUS_SIGNATURE_VAULT_PPS_VAULT_VAULTSYNCW_2') })

  const totalKeys  = VAULT_DATA.reduce((s, v) => s + v.keys, 0)

  return (
    <AppShell>
      <div className={`${th.page} px-6 py-5`}>

        {/* KPI strip */}
        <div className="grid grid-cols-1 gap-3 mb-6">
          {[
            { label: msg('UI_VAULTSTATUS_TOTAL_VAULT_KEYS'),  value: totalKeys.toLocaleString(), color: th.heading },
          ].map(k => (
            <div key={k.label} className={`border rounded-xl px-4 py-3 ${th.kpi}`}>
              <div className={`text-[10px] ${th.faint} mb-1`}>{k.label}</div>
              <div className={`text-2xl font-bold ${k.color}`}>{k.value}</div>
            </div>
          ))}
        </div>

        {/* Vault health cards */}
        <div className="grid grid-cols-2 gap-4 mb-6">
          {VAULT_DATA.map(v => (
            <div key={v.label} className={`border rounded-xl p-5 ${th.card}`}>
              <div className="flex items-center justify-between mb-4">
                <span className={`text-sm font-semibold ${th.heading}`}>{v.label}</span>
                <span className={`text-xs font-semibold ${STATUS_COLOR[v.status]}`}>{v.status}</span>
              </div>

              <div className="grid grid-cols-2 gap-3 mb-4">
                <Stat label={msg('UI_VAULTSTATUS_KEYS_LOADED_2')}  value={v.keys.toLocaleString()} statVal={th.statVal} muted={th.muted} />
                <Stat label={msg('UI_VAULTSTATUS_LAST_SYNC')}    value={v.lastSync}              statVal={th.statVal} muted={th.muted} />
                <Stat label={msg('UI_VAULTSTATUS_REDIS_CLUSTER')} value={v.redis}                statVal={th.redis}   muted={th.muted} />
              </div>

              {/* Miss action locked badge */}
              <div className="flex items-center gap-1.5">
                <span className={`text-[10px] ${th.muted}`}>{msg('UI_VAULTSTATUS_MISS_ACTION')}</span>
                <span className={`inline-flex items-center gap-1 text-[10px] font-semibold border rounded px-1.5 py-0.5 ${th.lockBadge}`}>
                  🔒 {v.missAction}
                </span>
              </div>
            </div>
          ))}
        </div>

        {/* Recent vault misses */}
        <div className={`border rounded-xl mb-6 ${th.card}`}>
          <div className={`px-4 py-3 border-b ${th.divider} flex items-center justify-between`}>
            <span className={`text-sm font-medium ${th.heading}`}>{msg('UI_VAULTSTATUS_RECENT_VAULT_MISSES_2')}</span>
            <span className="text-[10px] text-amber-500 uppercase tracking-wide">{msg('UI_VAULTSTATUS_ALL_ROUTED_HUMAN_REVIEW')}</span>
          </div>
          <table className="w-full text-xs">
            <thead>
              <tr className={`${th.thCell} border-b ${th.dividerSm}`}>
                <th className="text-left px-4 py-2 font-normal">{msg('UI_COMMON_TIME_2')}</th>
                <th className="text-left px-4 py-2 font-normal">{msg('UI_COMMON_INSTRUMENT')}</th>
                <th className="text-left px-4 py-2 font-normal">{msg('UI_COMMON_VAULT_2')}</th>
                <th className="text-left px-4 py-2 font-normal">{msg('UI_COMMON_ACCOUNT')}</th>
                <th className="text-left px-4 py-2 font-normal">{msg('UI_COMMON_REASON_2')}</th>
                <th className="text-left px-4 py-2 font-normal">{msg('UI_VAULTSTATUS_ROUTED_TO_2')}</th>
              </tr>
            </thead>
            <tbody>
              {RECENT_MISSES.map((m, i) => (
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

        {/* ── Sync runs ── */}
        <div className={`border rounded-xl px-4 py-3 text-xs ${th.card} ${th.muted}`}>
          {msg('UI_VAULTSYNC_NO_RUN_HISTORY')}
        </div>

      </div>
    </AppShell>
  )
}

function Stat({ label, value, statVal, muted }) {
  return (
    <div>
      <div className={`text-[10px] ${muted} mb-0.5`}>{label}</div>
      <div className={`text-sm font-semibold ${statVal}`}>{value}</div>
    </div>
  )
}
