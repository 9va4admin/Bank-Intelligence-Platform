import { useState, useCallback } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { BANK_CONFIG } from '../../../shared/config/bank.config'
import { msg as uiMsg } from '../../../shared/messages'

function getCsrf() { return sessionStorage.getItem('astra-csrf') || '' }

// ── Constants ────────────────────────────────────────────────────────────────

const CONNECTION_TYPES = [
  {
    type: 'SB_CBS',
    label: uiMsg('UI_MCPCONFIG_SPONSOR_BANK_CBS'),
    icon: '🏦',
    desc: uiMsg('UI_MCPCONFIG_CORE_BANKING_SYSTEM_FOR_THE'),
    sbOnly: true,
    requiresVendor: true,
  },
  {
    type: 'SMB_CBS',
    label: uiMsg('UI_MCPCONFIG_SUB_MEMBER_BANK_CBS'),
    icon: '🏛️',
    desc: uiMsg('UI_MCPCONFIG_CORE_BANKING_SYSTEM_FOR_A'),
    sbOnly: false,
    requiresVendor: true,
    requiresSmb: true,
  },
  {
    type: 'SIGNATURE_VAULT',
    label: uiMsg('UI_COMMON_SIGNATURE_VAULT'),
    icon: '✍️',
    desc: uiMsg('UI_MCPCONFIG_REDIS_CLUSTER_ENDPOINT_FOR_THE'),
    sbOnly: true,
    requiresVendor: false,
  },
  {
    type: 'PPS_VAULT',
    label: uiMsg('UI_MCPCONFIG_POSITIVE_PAY_VAULT'),
    icon: '🔒',
    desc: uiMsg('UI_MCPCONFIG_REDIS_CLUSTER_ENDPOINT_FOR_THE_2'),
    sbOnly: true,
    requiresVendor: false,
  },
  {
    type: 'CANCELLED_LEAF',
    label: uiMsg('UI_MCPCONFIG_CANCELLED_LEAF_FILTER'),
    icon: '🚫',
    desc: uiMsg('UI_MCPCONFIG_REDIS_BLOOM_FILTER_FED_BY'),
    sbOnly: true,
    requiresVendor: false,
  },
]

const CBS_VENDORS = ['finacle', 'bancs', 'flexcube']

const MOCK_CONNECTIONS = [
  {
    id: 'conn-001',
    connection_type: 'SB_CBS',
    smb_id: null,
    smb_name: null,
    cbs_vendor: 'finacle',
    endpoint_url_masked: `https://cbs.${BANK_CONFIG.bank_id}.internal/***`,
    vault_secret_ref: `secret/astra/${BANK_CONFIG.bank_id}/cbs/finacle`,
    status: 'ACTIVE',
    last_tested_at: '2026-07-01T08:15:00Z',
    last_test_latency_ms: 38,
    last_sync_at: '2026-07-01T06:00:00Z',
    vault_record_count: 94320,
    error_message: null,
    created_at: '2026-06-15T10:00:00Z',
    created_by: `itadmin@${BANK_CONFIG.bank_id}.internal`,
  },
  {
    id: 'conn-002',
    connection_type: 'SMB_CBS',
    smb_id: 'smb-ucb-001',
    smb_name: 'Citizen Urban Co-op Bank',
    cbs_vendor: 'bancs',
    endpoint_url_masked: 'https://cbs.citizen-ucb.internal/***',
    vault_secret_ref: `secret/astra/${BANK_CONFIG.bank_id}/smb/smb-ucb-001/cbs`,
    status: 'ACTIVE',
    last_tested_at: '2026-07-01T08:16:00Z',
    last_test_latency_ms: 52,
    last_sync_at: '2026-07-01T06:00:00Z',
    vault_record_count: 18240,
    error_message: null,
    created_at: '2026-06-16T11:00:00Z',
    created_by: `itadmin@${BANK_CONFIG.bank_id}.internal`,
  },
  {
    id: 'conn-003',
    connection_type: 'SMB_CBS',
    smb_id: 'smb-ucb-002',
    smb_name: 'Merchant Co-op Bank',
    cbs_vendor: 'finacle',
    endpoint_url_masked: 'https://cbs.merchant-ucb.internal/***',
    vault_secret_ref: `secret/astra/${BANK_CONFIG.bank_id}/smb/smb-ucb-002/cbs`,
    status: 'ERROR',
    last_tested_at: '2026-07-01T07:00:00Z',
    last_test_latency_ms: null,
    last_sync_at: null,
    vault_record_count: null,
    error_message: uiMsg('UI_MCPCONFIG_CONNECTION_REFUSED_CBS_UNREACHABLE_A'),
    created_at: '2026-06-17T09:00:00Z',
    created_by: `itadmin@${BANK_CONFIG.bank_id}.internal`,
  },
  {
    id: 'conn-004',
    connection_type: 'SIGNATURE_VAULT',
    smb_id: null,
    smb_name: null,
    cbs_vendor: null,
    endpoint_url_masked: `redis://redis-cts.astra-cts-${BANK_CONFIG.bank_id}/***`,
    vault_secret_ref: `secret/astra/${BANK_CONFIG.bank_id}/redis/cts/auth_token`,
    status: 'ACTIVE',
    last_tested_at: '2026-07-01T08:14:00Z',
    last_test_latency_ms: 3,
    last_sync_at: '2026-07-01T07:45:00Z',
    vault_record_count: 94320,
    error_message: null,
    created_at: '2026-06-15T10:05:00Z',
    created_by: `itadmin@${BANK_CONFIG.bank_id}.internal`,
  },
  {
    id: 'conn-005',
    connection_type: 'PPS_VAULT',
    smb_id: null,
    smb_name: null,
    cbs_vendor: null,
    endpoint_url_masked: `redis://redis-cts.astra-cts-${BANK_CONFIG.bank_id}/***`,
    vault_secret_ref: `secret/astra/${BANK_CONFIG.bank_id}/redis/cts/auth_token`,
    status: 'PENDING',
    last_tested_at: null,
    last_test_latency_ms: null,
    last_sync_at: null,
    vault_record_count: null,
    error_message: null,
    created_at: '2026-06-30T14:00:00Z',
    created_by: `itadmin@${BANK_CONFIG.bank_id}.internal`,
  },
  {
    id: 'conn-006',
    connection_type: 'CANCELLED_LEAF',
    smb_id: null,
    smb_name: null,
    cbs_vendor: null,
    endpoint_url_masked: `redis://redis-cts.astra-cts-${BANK_CONFIG.bank_id}/***`,
    vault_secret_ref: `secret/astra/${BANK_CONFIG.bank_id}/redis/cts/auth_token`,
    status: 'ACTIVE',
    last_tested_at: '2026-07-01T07:45:00Z',
    last_test_latency_ms: 2,
    last_sync_at: '2026-07-01T07:45:00Z',
    vault_record_count: 4821,
    error_message: null,
    created_at: '2026-06-15T10:10:00Z',
    created_by: `itadmin@${BANK_CONFIG.bank_id}.internal`,
  },
]

const MOCK_PREFLIGHT = {
  clearing_allowed: false,
  blocking_count: 2,
}

// ── Helpers ──────────────────────────────────────────────────────────────────

function fmtDate(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
}

function fmtLatency(ms) {
  if (ms == null) return '—'
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
}

function fmtCount(n) {
  if (n == null) return '—'
  return n.toLocaleString('en-IN')
}

function getTypeInfo(type) {
  return CONNECTION_TYPES.find(ct => ct.type === type) || { label: type, icon: '🔗', desc: '' }
}

// ── Status badge ─────────────────────────────────────────────────────────────

const STATUS_D = {
  ACTIVE:       'bg-emerald-900/50 text-emerald-300 border-emerald-700/40',
  PENDING:      'bg-amber-900/40   text-amber-300   border-amber-700/40',
  ERROR:        'bg-red-900/50     text-red-300     border-red-700/40',
  UNCONFIGURED: 'bg-slate-800      text-slate-400   border-slate-700',
}
const STATUS_L = {
  ACTIVE:       'bg-emerald-50 text-emerald-700 border-emerald-200',
  PENDING:      'bg-amber-50   text-amber-700   border-amber-200',
  ERROR:        'bg-red-50     text-red-700     border-red-200',
  UNCONFIGURED: 'bg-slate-100  text-slate-500   border-slate-200',
}

function StatusBadge({ status, isDark }) {
  const cls = isDark ? (STATUS_D[status] || STATUS_D.UNCONFIGURED) : (STATUS_L[status] || STATUS_L.UNCONFIGURED)
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium border ${cls}`}>
      {status === 'ACTIVE' && '● '}
      {status === 'ERROR' && '✕ '}
      {status === 'PENDING' && '○ '}
      {status}
    </span>
  )
}

// ── Form modal ────────────────────────────────────────────────────────────────

function ConnectionFormModal({ isDark, onClose, onSave, editRow, isSB, bankMode }) {
  const [form, setForm] = useState({
    connection_type: editRow?.connection_type || 'SB_CBS',
    smb_id: editRow?.smb_id || '',
    smb_name: editRow?.smb_name || '',
    cbs_vendor: editRow?.cbs_vendor || '',
    endpoint_url: '',
    vault_secret_ref: editRow?.vault_secret_ref || '',
  })
  const [saving, setSaving] = useState(false)

  const typeInfo = getTypeInfo(form.connection_type)
  const th = {
    bg:      isDark ? 'bg-navy-900'  : 'bg-white',
    overlay: 'bg-black/60',
    label:   isDark ? 'text-slate-300' : 'text-slate-700',
    input:   isDark
      ? 'bg-navy-950 border-white/10 text-white placeholder-slate-500 focus:border-violet-500'
      : 'bg-white border-slate-300 text-slate-900 placeholder-slate-400 focus:border-violet-500',
    card:    isDark ? 'bg-navy-800 border-white/8' : 'bg-slate-50 border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
  }

  function set(k, v) { setForm(f => ({ ...f, [k]: v })) }

  async function handleSave() {
    setSaving(true)
    await onSave(form)
    setSaving(false)
  }

  const baseTypes = bankMode === 'SB_ONLY'
    ? CONNECTION_TYPES.filter(ct => ct.type !== 'SMB_CBS')
    : CONNECTION_TYPES
  const availableTypes = isSB
    ? baseTypes
    : baseTypes.filter(ct => ct.type === 'SMB_CBS')

  return (
    <div className={`fixed inset-0 z-50 flex items-center justify-center ${th.overlay}`} onClick={onClose}>
      <div
        className={`${th.bg} border border-white/10 rounded-xl w-full max-w-lg mx-4 p-6 shadow-2xl`}
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-5">
          <h3 className={`text-base font-semibold ${th.heading}`}>
            {editRow ? uiMsg('UI_MCPCONFIG_EDIT_MCP_CONNECTION') : uiMsg('UI_MCPCONFIG_ADD_MCP_CONNECTION')}
          </h3>
          <button onClick={onClose} className={`${th.muted} hover:text-white text-xl leading-none`}>×</button>
        </div>

        <div className="space-y-4">
          {/* Connection Type */}
          {!editRow && (
            <div>
              <label className={`block text-xs font-medium mb-1 ${th.label}`}>{uiMsg('UI_MCPCONFIG_CONNECTION_TYPE')}</label>
              <select
                value={form.connection_type}
                onChange={e => set('connection_type', e.target.value)}
                className={`w-full rounded-lg border px-3 py-2 text-sm outline-none ${th.input}`}
              >
                {availableTypes.map(ct => (
                  <option key={ct.type} value={ct.type}>{ct.icon} {ct.label}</option>
                ))}
              </select>
              <p className={`mt-1 text-xs ${th.muted}`}>{typeInfo.desc}</p>
            </div>
          )}

          {/* SMB fields — only for SMB_CBS */}
          {form.connection_type === 'SMB_CBS' && (
            <>
              <div>
                <label className={`block text-xs font-medium mb-1 ${th.label}`}>{uiMsg('UI_MCPCONFIG_SMB_ID')} <span className="text-red-400">*</span></label>
                <input
                  type="text"
                  value={form.smb_id}
                  onChange={e => set('smb_id', e.target.value)}
                  placeholder="smb-ucb-001"
                  disabled={!!editRow}
                  className={`w-full rounded-lg border px-3 py-2 text-sm outline-none ${th.input} ${editRow ? 'opacity-50 cursor-not-allowed' : ''}`}
                />
              </div>
              <div>
                <label className={`block text-xs font-medium mb-1 ${th.label}`}>{uiMsg('UI_MCPCONFIG_SMB_DISPLAY_NAME')}</label>
                <input
                  type="text"
                  value={form.smb_name}
                  onChange={e => set('smb_name', e.target.value)}
                  placeholder={uiMsg('UI_MCPCONFIG_CITIZEN_URBAN_CO_OP_BANK')}
                  className={`w-full rounded-lg border px-3 py-2 text-sm outline-none ${th.input}`}
                />
              </div>
            </>
          )}

          {/* CBS Vendor — only for CBS types */}
          {(form.connection_type === 'SB_CBS' || form.connection_type === 'SMB_CBS') && (
            <div>
              <label className={`block text-xs font-medium mb-1 ${th.label}`}>{uiMsg('UI_MCPCONFIG_CBS_VENDOR')}</label>
              <select
                value={form.cbs_vendor}
                onChange={e => set('cbs_vendor', e.target.value)}
                className={`w-full rounded-lg border px-3 py-2 text-sm outline-none ${th.input}`}
              >
                <option value="">{uiMsg('UI_MCPCONFIG_SELECT_VENDOR')}</option>
                {CBS_VENDORS.map(v => <option key={v} value={v}>{v.charAt(0).toUpperCase() + v.slice(1)}</option>)}
              </select>
            </div>
          )}

          {/* Endpoint URL */}
          <div>
            <label className={`block text-xs font-medium mb-1 ${th.label}`}>{uiMsg('UI_MCPCONFIG_ENDPOINT_URL')}</label>
            <input
              type="text"
              value={form.endpoint_url}
              onChange={e => set('endpoint_url', e.target.value)}
              placeholder={
                form.connection_type.endsWith('CBS')
                  ? 'https://cbs.bank.internal/finacle/api'
                  : 'redis://redis-cts.astra-cts-bank-id:6379'
              }
              className={`w-full rounded-lg border px-3 py-2 text-sm outline-none font-mono ${th.input}`}
            />
            <p className={`mt-1 text-xs ${th.muted}`}>{uiMsg('UI_MCPCONFIG_STORED_ENCRYPTED_AES_256_NEVER')}</p>
          </div>

          {/* Vault Secret Ref */}
          <div>
            <label className={`block text-xs font-medium mb-1 ${th.label}`}>{uiMsg('UI_MCPCONFIG_VAULT_SECRET_PATH')}</label>
            <input
              type="text"
              value={form.vault_secret_ref}
              onChange={e => set('vault_secret_ref', e.target.value)}
              placeholder="secret/astra/bank-id/cbs/finacle"
              className={`w-full rounded-lg border px-3 py-2 text-sm outline-none font-mono ${th.input}`}
            />
            <p className={`mt-1 text-xs ${th.muted}`}>{uiMsg('UI_MCPCONFIG_HASHICORP_VAULT_PATH_TO_CREDENTIALS')}</p>
          </div>
        </div>

        <div className="flex gap-3 mt-6">
          <button
            onClick={onClose}
            className={`flex-1 py-2 rounded-lg text-sm font-medium border ${isDark ? 'border-white/10 text-slate-300 hover:bg-white/5' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}
          >
           {uiMsg('UI_COMMON_CANCEL')}
          </button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="flex-1 py-2 rounded-lg text-sm font-medium bg-violet-600 hover:bg-violet-700 text-white disabled:opacity-50"
          >
            {saving ? uiMsg('UI_COMMON_SAVING') : editRow ? uiMsg('UI_MCPCONFIG_UPDATE') : uiMsg('UI_MCPCONFIG_ADD_CONNECTION_2')}
          </button>
        </div>
      </div>
    </div>
  )
}

// ── Connection card ───────────────────────────────────────────────────────────

function ConnectionCard({ conn, isDark, onTest, onSync, onEdit, onDelete, testing, syncing }) {
  const [showDetails, setShowDetails] = useState(false)
  const typeInfo = getTypeInfo(conn.connection_type)
  const th = {
    card:    isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    detail:  isDark ? 'bg-navy-950 border-white/6' : 'bg-slate-50 border-slate-100',
    mono:    isDark ? 'text-slate-300 bg-white/4' : 'text-slate-700 bg-slate-100',
  }

  const canSync = (conn.connection_type === 'SB_CBS' || conn.connection_type === 'SMB_CBS')
    && conn.status === 'ACTIVE'

  return (
    <div className={`rounded-xl border p-4 ${th.card}`}>
      {/* Header row */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-start gap-3 min-w-0">
          <span className="text-2xl flex-shrink-0 mt-0.5">{typeInfo.icon}</span>
          <div className="min-w-0">
            <div className={`text-sm font-semibold ${th.heading} flex items-center gap-2 flex-wrap`}>
              {typeInfo.label}
              {conn.smb_name && (
                <span className={`text-xs font-normal px-1.5 py-0.5 rounded border ${isDark ? 'border-violet-700/40 text-violet-300 bg-violet-900/30' : 'border-violet-200 text-violet-700 bg-violet-50'}`}>
                  {conn.smb_name}
                </span>
              )}
            </div>
            {conn.cbs_vendor && (
              <div className={`text-xs mt-0.5 ${th.muted}`}>{uiMsg('UI_MCPCONFIG_CONNECTOR', { value: conn.cbs_vendor.charAt(0).toUpperCase() + conn.cbs_vendor.slice(1) })}</div>
            )}
          </div>
        </div>
        <StatusBadge status={conn.status} isDark={isDark} />
      </div>

      {/* Error banner */}
      {conn.error_message && (
        <div className={`mt-3 rounded-lg px-3 py-2 text-xs border ${isDark ? 'bg-red-900/20 border-red-700/30 text-red-300' : 'bg-red-50 border-red-200 text-red-700'}`}>
          <span className="font-medium">{uiMsg('UI_MCPCONFIG_ERROR')} </span>{conn.error_message}
        </div>
      )}

      {/* Metrics row */}
      <div className={`mt-3 grid grid-cols-3 gap-3 text-xs ${th.muted}`}>
        <div>
          <div className="font-medium mb-0.5">{uiMsg('UI_MCPCONFIG_LAST_TESTED')}</div>
          <div>{fmtDate(conn.last_tested_at)}</div>
          {conn.last_test_latency_ms != null && (
            <div className="mt-0.5 text-emerald-400">{fmtLatency(conn.last_test_latency_ms)}</div>
          )}
        </div>
        <div>
          <div className="font-medium mb-0.5">{uiMsg('UI_COMMON_LAST_SYNC')}</div>
          <div>{fmtDate(conn.last_sync_at)}</div>
        </div>
        <div>
          <div className="font-medium mb-0.5">{uiMsg('UI_AGENCYCC_RECORDS')}</div>
          <div>{fmtCount(conn.vault_record_count)}</div>
        </div>
      </div>

      {/* Details toggle */}
      {showDetails && (
        <div className={`mt-3 rounded-lg border p-3 text-xs space-y-1.5 ${th.detail}`}>
          <div className="flex gap-2">
            <span className={th.muted + ' w-28 flex-shrink-0'}>{uiMsg('UI_MCPCONFIG_ENDPOINT')}</span>
            <code className={`px-1 rounded text-xs break-all ${th.mono}`}>{conn.endpoint_url_masked || '—'}</code>
          </div>
          <div className="flex gap-2">
            <span className={th.muted + ' w-28 flex-shrink-0'}>{uiMsg('UI_MCPCONFIG_VAULT_PATH')}</span>
            <code className={`px-1 rounded text-xs break-all ${th.mono}`}>{conn.vault_secret_ref || '—'}</code>
          </div>
          {conn.smb_id && (
            <div className="flex gap-2">
              <span className={th.muted + ' w-28 flex-shrink-0'}>{uiMsg('UI_MCPCONFIG_SMB_ID')}</span>
              <code className={`px-1 rounded text-xs ${th.mono}`}>{conn.smb_id}</code>
            </div>
          )}
          <div className="flex gap-2">
            <span className={th.muted + ' w-28 flex-shrink-0'}>{uiMsg('UI_MCPCONFIG_CREATED')}</span>
            <span className={th.body}>{uiMsg('UI_MCPCONFIG_BY', { fmtDate: fmtDate(conn.created_at), created_by: conn.created_by })}</span>
          </div>
        </div>
      )}

      {/* Actions */}
      <div className="flex items-center gap-2 mt-3">
        <button
          onClick={() => onTest(conn.id)}
          disabled={testing}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${isDark ? 'border-white/10 text-slate-300 hover:bg-white/5 disabled:opacity-40' : 'border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-40'}`}
        >
          {testing ? uiMsg('UI_MCPCONFIG_TESTING') : uiMsg('UI_MCPCONFIG_TEST')}
        </button>
        {canSync && (
          <button
            onClick={() => onSync(conn.id)}
            disabled={syncing}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${isDark ? 'border-white/10 text-slate-300 hover:bg-white/5 disabled:opacity-40' : 'border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-40'}`}
          >
            {syncing ? uiMsg('UI_MCPCONFIG_SYNCING') : uiMsg('UI_MCPCONFIG_SYNC_VAULT')}
          </button>
        )}
        <button
          onClick={() => onEdit(conn)}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${isDark ? 'border-white/10 text-slate-300 hover:bg-white/5' : 'border-slate-200 text-slate-700 hover:bg-slate-50'}`}
        >
         {uiMsg('UI_MCPCONFIG_EDIT')}
        </button>
        <button
          onClick={() => setShowDetails(s => !s)}
          className={`ml-auto text-xs ${th.muted} hover:underline`}
        >
          {showDetails ? uiMsg('UI_MCPCONFIG_HIDE_DETAILS') : uiMsg('UI_MCPCONFIG_DETAILS')}
        </button>
        <button
          onClick={() => onDelete(conn.id)}
          className="text-xs text-red-400 hover:text-red-300"
        >
          ✕
        </button>
      </div>
    </div>
  )
}

// ── Preflight banner ──────────────────────────────────────────────────────────

function PreflightBanner({ connections, isDark }) {
  const nonActive = connections.filter(c => c.status !== 'ACTIVE')
  const allActive = nonActive.length === 0 && connections.length > 0
  const empty = connections.length === 0

  if (empty) return null

  return (
    <div className={`rounded-xl border p-4 flex items-start gap-3 ${
      allActive
        ? isDark ? 'bg-emerald-900/20 border-emerald-700/30' : 'bg-emerald-50 border-emerald-200'
        : isDark ? 'bg-amber-900/20 border-amber-700/30' : 'bg-amber-50 border-amber-200'
    }`}>
      <span className="text-xl flex-shrink-0">{allActive ? '✅' : '⚠️'}</span>
      <div>
        <div className={`text-sm font-semibold ${allActive
          ? isDark ? 'text-emerald-300' : 'text-emerald-700'
          : isDark ? 'text-amber-300' : 'text-amber-700'
        }`}>
          {allActive
            ? uiMsg('UI_MCPCONFIG_PRE_FLIGHT_CHECK_PASSED_CLEARING')
            : uiMsg('UI_MCPCONFIG_PRE_FLIGHT_CHECK_BLOCKED_CONNECTION', { count: nonActive.length, value: nonActive.length > 1 ? 's' : '' })
          }
        </div>
        {!allActive && (
          <div className={`mt-1 text-xs ${isDark ? 'text-amber-400' : 'text-amber-600'}`}>
            {nonActive.map(c => `${getTypeInfo(c.connection_type).label}${c.smb_name ? ` (${c.smb_name})` : ''}: ${c.status}`).join(' · ')}
          </div>
        )}
      </div>
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function CTSMCPConfig() {
  const { isDark } = useTheme()
  const { bankId, bankName, isSB, bankMode, isDemo } = useBankContext()
  const effectiveConnectionTypes = bankMode === 'SB_ONLY'
    ? CONNECTION_TYPES.filter(ct => ct.type !== 'SMB_CBS')
    : CONNECTION_TYPES
  const effectiveMockConns = bankMode === 'SB_ONLY'
    ? MOCK_CONNECTIONS.filter(c => c.connection_type !== 'SMB_CBS')
    : MOCK_CONNECTIONS
  const queryClient = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  const [editRow, setEditRow] = useState(null)
  const [testing, setTesting] = useState({})
  const [syncing, setSyncing] = useState({})
  const [toast, setToast] = useState(null)

  function showToast(msg, type = 'info') {
    setToast({ msg, type })
    setTimeout(() => setToast(null), 3500)
  }

  const th = {
    page:    isDark ? 'bg-navy-950' : 'bg-slate-50',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    card:    isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
  }

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['mcp-connections', bankId] })

  const { data: connData, isLoading: connLoading } = useQuery({
    queryKey: ['mcp-connections', bankId],
    queryFn: async () => {
      const res = await fetch('/v1/admin/mcp-connections/', { credentials: 'include' })
      if (!res.ok) throw new Error(uiMsg('UI_MCPCONFIG_FAILED_TO_LOAD_CONNECTIONS'))
      return res.json()
    },
    staleTime: 30_000,
    refetchInterval: isDemo ? false : 30_000,
    enabled: !isDemo,
  })
  const allConns = connData?.connections ?? (isSB ? effectiveMockConns : effectiveMockConns.filter(c => c.connection_type === 'SMB_CBS'))

  const saveMutation = useMutation({
    mutationFn: async (form) => {
      const url = editRow
        ? `/v1/admin/mcp-connections/${encodeURIComponent(editRow.id)}`
        : '/v1/admin/mcp-connections/'
      const res = await fetch(url, {
        method: editRow ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrf() },
        credentials: 'include',
        // A box left empty is not sent: on an edit the server would store the blank over what it has.
        body: JSON.stringify(Object.fromEntries(Object.entries(form).filter(([, value]) => value !== ''))),
      })
      if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || uiMsg('UI_MCPCONFIG_SAVE_FAILED')) }
      return res.json()
    },
    onSuccess: () => {
      invalidate()
      showToast(editRow ? 'Connection updated — status reset to PENDING. Run Test to activate.' : 'Connection added. Run Test to verify connectivity and activate.', 'info')
      setShowForm(false)
      setEditRow(null)
    },
    onError: (err) => showToast(err.message || uiMsg('UI_MCPCONFIG_SAVE_FAILED'), 'error'),
  })

  function handleSave(form) {
    return saveMutation.mutateAsync(form)
  }

  const testMutation = useMutation({
    mutationFn: async (id) => {
      const res = await fetch(`/v1/admin/mcp-connections/${encodeURIComponent(id)}/test`, {
        method: 'POST', credentials: 'include',
        headers: { 'X-CSRF-Token': getCsrf() },
      })
      if (!res.ok) throw new Error(uiMsg('UI_MCPCONFIG_TEST_REQUEST_FAILED'))
      return res.json()
    },
    onSuccess: (data) => {
      invalidate()
      setTesting(t => ({ ...t, [data.connection_id]: false }))
      showToast(
        data.success
          ? `Connection tested successfully (${data.latency_ms} ms)`
          : `Connection test failed — ${data.error || uiMsg('UI_MCPCONFIG_CHECK_ENDPOINT_AND_CREDENTIALS')}`,
        data.success ? 'success' : 'error',
      )
    },
    onError: (_, id) => {
      setTesting(t => ({ ...t, [id]: false }))
      showToast(uiMsg('UI_MCPCONFIG_CONNECTION_TEST_REQUEST_FAILED'), 'error')
    },
  })

  function handleTest(id) {
    setTesting(t => ({ ...t, [id]: true }))
    testMutation.mutate(id)
  }

  const syncMutation = useMutation({
    mutationFn: async (id) => {
      const res = await fetch(`/v1/admin/mcp-connections/${encodeURIComponent(id)}/sync`, {
        method: 'POST', credentials: 'include',
        headers: { 'X-CSRF-Token': getCsrf() },
      })
      if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || uiMsg('UI_MCPCONFIG_SYNC_TRIGGER_FAILED')) }
      return res.json()
    },
    onSuccess: (data) => {
      invalidate()
      setSyncing(s => ({ ...s, [data.connection_id]: false }))
      showToast(uiMsg('UI_MCPCONFIG_VAULT_SYNC_TRIGGERED_WORKFLOW', { workflow_id: data.workflow_id }), 'success')
    },
    onError: (err, id) => {
      setSyncing(s => ({ ...s, [id]: false }))
      showToast(err.message || uiMsg('UI_MCPCONFIG_SYNC_TRIGGER_FAILED'), 'error')
    },
  })

  function handleSync(id) {
    setSyncing(s => ({ ...s, [id]: true }))
    syncMutation.mutate(id)
  }

  const deleteMutation = useMutation({
    mutationFn: async (id) => {
      const res = await fetch(`/v1/admin/mcp-connections/${encodeURIComponent(id)}`, {
        method: 'DELETE', credentials: 'include',
        headers: { 'X-CSRF-Token': getCsrf() },
      })
      if (!res.ok) throw new Error(uiMsg('UI_MCPCONFIG_DELETE_FAILED'))
    },
    onSuccess: () => { invalidate(); showToast(uiMsg('UI_MCPCONFIG_CONNECTION_REMOVED'), 'info') },
    onError: () => showToast(uiMsg('UI_MCPCONFIG_FAILED_TO_REMOVE_CONNECTION'), 'error'),
  })

  function handleEdit(conn) {
    setEditRow(conn)
    setShowForm(true)
  }

  function handleDelete(id) { deleteMutation.mutate(id) }

  const connections = allConns
  // Group connections for display
  const cbsConns = connections.filter(c => c.connection_type.endsWith('CBS'))
  const vaultConns = connections.filter(c => !c.connection_type.endsWith('CBS'))

  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto ${th.page} px-6 py-5`}>
        {/* Page header */}
        <div className="flex items-start justify-between mb-5">
          <div>
            <h1 className={`text-lg font-semibold ${th.heading}`}>{uiMsg('UI_MCPCONFIG_MCP_CONNECTION_SETUP')}</h1>
            <p className={`text-sm mt-0.5 ${th.muted}`}>
             {uiMsg('UI_MCPCONFIG_CONFIGURE_CBS_AND_VAULT_MCP', { value: bankName || bankId })}
            </p>
          </div>
          {isSB && (
            <button
              onClick={() => { setEditRow(null); setShowForm(true) }}
              className="flex-shrink-0 px-4 py-2 rounded-lg text-sm font-medium bg-violet-600 hover:bg-violet-700 text-white"
            >
             {uiMsg('UI_MCPCONFIG_ADD_CONNECTION')}
            </button>
          )}
        </div>

        {/* Pre-flight banner */}
        <div className="mb-5">
          <PreflightBanner connections={connections} isDark={isDark} />
        </div>

        {/* CBS Connections section */}
        {cbsConns.length > 0 && (
          <div className="mb-6">
            <h2 className={`text-xs font-semibold uppercase tracking-wider mb-3 ${th.muted}`}>
             {uiMsg('UI_MCPCONFIG_CBS_CONNECTIONS_CORE_BANKING_SYSTEMS')}
            </h2>
            <div className="space-y-3">
              {cbsConns.map(conn => (
                <ConnectionCard
                  key={conn.id}
                  conn={conn}
                  isDark={isDark}
                  onTest={handleTest}
                  onSync={handleSync}
                  onEdit={handleEdit}
                  onDelete={handleDelete}
                  testing={!!testing[conn.id]}
                  syncing={!!syncing[conn.id]}
                />
              ))}
            </div>
          </div>
        )}

        {/* Vault / Micro-DB connections section */}
        {vaultConns.length > 0 && (
          <div className="mb-6">
            <h2 className={`text-xs font-semibold uppercase tracking-wider mb-3 ${th.muted}`}>
             {uiMsg('UI_MCPCONFIG_VAULT_MICRO_DB_CONNECTIONS_REDIS')}
            </h2>
            <div className="space-y-3">
              {vaultConns.map(conn => (
                <ConnectionCard
                  key={conn.id}
                  conn={conn}
                  isDark={isDark}
                  onTest={handleTest}
                  onSync={handleSync}
                  onEdit={handleEdit}
                  onDelete={handleDelete}
                  testing={!!testing[conn.id]}
                  syncing={!!syncing[conn.id]}
                />
              ))}
            </div>
          </div>
        )}

        {/* Empty state */}
        {connections.length === 0 && (
          <div className={`rounded-xl border p-10 text-center ${th.card}`}>
            <div className="text-4xl mb-3">🔗</div>
            <div className={`text-sm font-medium mb-1 ${th.heading}`}>{uiMsg('UI_MCPCONFIG_NO_MCP_CONNECTIONS_CONFIGURED')}</div>
            <div className={`text-xs mb-4 ${th.muted}`}>
             {uiMsg('UI_MCPCONFIG_ADD_CBS_AND_VAULT_CONNECTIONS')}
            </div>
            {isSB && (
              <button
                onClick={() => { setEditRow(null); setShowForm(true) }}
                className="px-4 py-2 rounded-lg text-sm font-medium bg-violet-600 hover:bg-violet-700 text-white"
              >
               {uiMsg('UI_MCPCONFIG_ADD_FIRST_CONNECTION')}
              </button>
            )}
          </div>
        )}

        {/* Quick-reference guide */}
        <div className={`mt-6 rounded-xl border p-4 ${th.card}`}>
          <h3 className={`text-xs font-semibold uppercase tracking-wider mb-3 ${th.muted}`}>{uiMsg('UI_MCPCONFIG_SETUP_GUIDE')}</h3>
          <div className="grid grid-cols-1 gap-2">
            {effectiveConnectionTypes.filter(ct => isSB || ct.type === 'SMB_CBS').map((ct, i) => (
              <div key={ct.type} className="flex items-start gap-2">
                <span className={`text-xs font-bold w-5 h-5 rounded-full flex items-center justify-center flex-shrink-0 mt-0.5 ${isDark ? 'bg-violet-900/50 text-violet-300' : 'bg-violet-100 text-violet-700'}`}>
                  {i + 1}
                </span>
                <div>
                  <div className={`text-xs font-medium ${th.body}`}>{ct.icon} {ct.label}</div>
                  <div className={`text-xs ${th.muted}`}>{ct.desc}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Form modal */}
      {showForm && (
        <ConnectionFormModal
          isDark={isDark}
          onClose={() => { setShowForm(false); setEditRow(null) }}
          onSave={handleSave}
          editRow={editRow}
          isSB={isSB}
              bankMode={bankMode}
        />
      )}

      {/* Toast */}
      {toast && (
        <div className={`fixed bottom-6 left-1/2 -translate-x-1/2 z-50 px-5 py-3 rounded-xl text-sm font-medium shadow-2xl ${
          toast.type === 'success' ? 'bg-emerald-600 text-white'
          : toast.type === 'error' ? 'bg-red-600 text-white'
          : isDark ? 'bg-navy-800 text-white border border-white/10' : 'bg-white text-slate-900 border border-slate-200'
        }`}>
          {toast.msg}
        </div>
      )}
    </AppShell>
  )
}
