/**
 * User Management — Admin console for bank IT admin.
 * Supports SB (Sponsor Bank) and SMB (Sub-Member Bank) users on separate tabs.
 * Permission levels: ADMIN | EDIT | READ_ONLY within each tenant.
 * bank_type is immutable after creation — shown as read-only in edit mode.
 */
import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTheme } from '../../shared/theme/ThemeContext'
import { useBankContext } from '../../shared/context/BankContext'
import AppShell from '../../shared/layout/AppShell'
import { BANK_CONFIG } from '../../shared/config/bank.config'
import { msg } from '../../shared/messages'

const USE_MOCK = BANK_CONFIG.deployment_mode === 'DEMO'

function getCsrf() { return sessionStorage.getItem('astra-csrf') || '' }

async function apiFetch(path, opts = {}) {
  const res = await fetch(path, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrf(), ...opts.headers },
    ...opts,
  })
  if (!res.ok) {
    const b = await res.json().catch(() => ({}))
    throw new Error(typeof b.detail === 'string' ? b.detail : b.detail ? JSON.stringify(b.detail) : `HTTP ${res.status}`)
  }
  if (res.status === 204) return null
  return res.json()
}

// Every account, active or not: an inactive one must be visible to be activated again. The server returns 100 a page.
async function allUsers() {
  const users = []
  for (let page = 1; ; page += 1) {
    const body = await apiFetch(`/v1/admin/users?active_only=false&limit=100&page=${page}`)
    users.push(...(body.users ?? []))
    if (!body.users?.length || users.length >= (body.total ?? 0)) return { users, total: users.length }
  }
}

// ─── Constants ────────────────────────────────────────────────────────────────

const SB_ROLES = ['ops_reviewer', 'fraud_analyst', 'ops_manager', 'bank_it_admin', 'compliance_officer', 'rbi_examiner', 'ml_engineer', 'smb_it_admin', 'branch_manager']
const SMB_ROLES = ['smb_admin', 'smb_editor', 'smb_viewer']
const PERMISSION_LEVELS = ['ADMIN', 'EDIT', 'READ_ONLY']

// A reviewer is scoped to a processing unit (or ALL). The real list comes from the PU master; these are only the
// fallback choices when it cannot be read (demo builds).
const PUS_BY_BANK = {
  'federal-bank':   ['SOUTH-MAIN', 'WEST-MAIN', 'NORTH-MAIN', 'EAST-MAIN'],
  'saraswat-coop':  ['PU-MUM-01', 'PU-MUM-02', 'PU-PUN-01'],
  'karnataka-bank': ['PU-SOUTH', 'PU-NORTH'],
  'union-bank':     ['UBIN-PU-WEST', 'UBIN-PU-SOUTH'],
}
const FALLBACK_PUS = PUS_BY_BANK[BANK_CONFIG.bank_id] ?? []

function usePUChoices() {
  const { data } = useQuery({
    queryKey: ['processing-units-choices'],
    queryFn: async () => {
      const res = await fetch('/v1/processing-units', { credentials: 'include' })
      if (!res.ok) throw new Error(msg('UI_USERMANAGEMENT_NO_PU_LIST'))
      const json = await res.json()
      return (json.processing_units ?? []).filter(p => p.is_active).map(p => p.pu_id)
    },
    retry: false,
    staleTime: 60_000,
  })
  return data && data.length ? data : FALLBACK_PUS
}

const ROLE_LABELS = {
  ops_reviewer:       'Ops Reviewer',
  fraud_analyst:      'Fraud Analyst',
  ops_manager:        'Ops Manager',
  bank_it_admin:      'IT Admin',
  compliance_officer: 'Compliance',
  rbi_examiner:       'RBI Examiner',
  ml_engineer:        'ML Engineer',
  smb_it_admin:       'SMB IT Admin',
  branch_manager:     'Branch Manager',
  smb_admin:          'SMB Admin',
  smb_editor:         'SMB Editor',
  smb_viewer:         'SMB Viewer',
}

const PERM_LABELS = { ADMIN: 'Admin', EDIT: 'Edit', READ_ONLY: 'Read Only' }

const PERM_COLORS_D = {
  ADMIN:     'bg-violet-900/50 text-violet-300 border-violet-700/30',
  EDIT:      'bg-blue-900/50 text-blue-300 border-blue-700/30',
  READ_ONLY: 'bg-slate-800 text-slate-400 border-white/10',
}
const PERM_COLORS_L = {
  ADMIN:     'bg-violet-100 text-violet-700 border-violet-300',
  EDIT:      'bg-blue-100 text-blue-700 border-blue-300',
  READ_ONLY: 'bg-slate-100 text-slate-500 border-slate-200',
}

const ROLE_COLORS_D = {
  ops_reviewer:       'bg-blue-900/50 text-blue-300 border-blue-700/30',
  fraud_analyst:      'bg-orange-900/50 text-orange-300 border-orange-700/30',
  ops_manager:        'bg-violet-900/50 text-violet-300 border-violet-700/30',
  bank_it_admin:      'bg-emerald-900/50 text-emerald-300 border-emerald-700/30',
  compliance_officer: 'bg-amber-900/50 text-amber-300 border-amber-700/30',
  rbi_examiner:       'bg-red-900/50 text-red-300 border-red-700/30',
  ml_engineer:        'bg-cyan-900/50 text-cyan-300 border-cyan-700/30',
  smb_it_admin:       'bg-teal-900/50 text-teal-300 border-teal-700/30',
  branch_manager:     'bg-indigo-900/50 text-indigo-300 border-indigo-700/30',
  smb_admin:          'bg-emerald-900/50 text-emerald-300 border-emerald-700/30',
  smb_editor:         'bg-blue-900/50 text-blue-300 border-blue-700/30',
  smb_viewer:         'bg-slate-800 text-slate-400 border-white/10',
}
const ROLE_COLORS_L = {
  ops_reviewer:       'bg-blue-100 text-blue-700 border-blue-300',
  fraud_analyst:      'bg-orange-100 text-orange-700 border-orange-300',
  ops_manager:        'bg-violet-100 text-violet-700 border-violet-300',
  bank_it_admin:      'bg-emerald-100 text-emerald-700 border-emerald-300',
  compliance_officer: 'bg-amber-100 text-amber-700 border-amber-300',
  rbi_examiner:       'bg-red-100 text-red-700 border-red-300',
  ml_engineer:        'bg-cyan-100 text-cyan-700 border-cyan-300',
  smb_it_admin:       'bg-teal-100 text-teal-700 border-teal-300',
  branch_manager:     'bg-indigo-100 text-indigo-700 border-indigo-300',
  smb_admin:          'bg-emerald-100 text-emerald-700 border-emerald-300',
  smb_editor:         'bg-blue-100 text-blue-700 border-blue-300',
  smb_viewer:         'bg-slate-100 text-slate-500 border-slate-200',
}

// ─── Mock data ────────────────────────────────────────────────────────────────

const MOCK_USERS_BY_BANK = {
  'federal-bank': [
    { user_id: 'usr-001', email: 'ops.south@federalbank.co.in',       display_name: 'Ananya Krishnan',    bank_type: 'SB',  role: 'ops_reviewer',       permission_level: 'EDIT',      pu_id: 'SOUTH', is_active: true,  totp_enabled: true,  last_login: '2026-08-11T09:14:00Z' },
    { user_id: 'usr-002', email: 'fraud@federalbank.co.in',            display_name: 'Rahul Menon',        bank_type: 'SB',  role: 'fraud_analyst',      permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-11T08:52:00Z' },
    { user_id: 'usr-003', email: 'ops.mgr@federalbank.co.in',          display_name: 'Sunitha Pillai',     bank_type: 'SB',  role: 'ops_manager',        permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-10T17:30:00Z' },
    { user_id: 'usr-004', email: 'it.admin@federalbank.co.in',         display_name: 'Vinod Nair',         bank_type: 'SB',  role: 'bank_it_admin',      permission_level: 'ADMIN',     pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-11T07:00:00Z' },
    { user_id: 'usr-005', email: 'compliance@federalbank.co.in',       display_name: 'Meenakshi Iyer',     bank_type: 'SB',  role: 'compliance_officer', permission_level: 'READ_ONLY', pu_id: null,    is_active: true,  totp_enabled: false, last_login: '2026-08-09T11:00:00Z' },
    { user_id: 'usr-006', email: 'rbi.exam@federalbank.co.in',         display_name: 'P.K. Sharma',        bank_type: 'SB',  role: 'rbi_examiner',       permission_level: 'READ_ONLY', pu_id: null,    is_active: false, totp_enabled: false, last_login: '2026-07-20T11:00:00Z' },
    { user_id: 'usr-007', email: 'ml@federalbank.co.in',               display_name: 'Deepa Thomas',       bank_type: 'SB',  role: 'ml_engineer',        permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-10T14:22:00Z' },
    { user_id: 'usr-008', email: 'admin@thrissurucb.coop',             display_name: 'Rajan Varghese',     bank_type: 'SMB', role: 'smb_admin',          permission_level: 'ADMIN',     pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-11T10:05:00Z' },
    { user_id: 'usr-009', email: 'ops@ernakulamucb.coop',              display_name: 'Suja Mathew',        bank_type: 'SMB', role: 'smb_editor',         permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: false, last_login: '2026-08-10T15:30:00Z' },
    { user_id: 'usr-010', email: 'view@malabarcoopbank.coop',          display_name: 'Hamid Kutty',        bank_type: 'SMB', role: 'smb_viewer',         permission_level: 'READ_ONLY', pu_id: null,    is_active: true,  totp_enabled: false, last_login: '2026-08-09T09:00:00Z' },
    { user_id: 'usr-011', email: 'admin@coimbatoreucb.coop',           display_name: 'Saravanan Murugan',  bank_type: 'SMB', role: 'smb_admin',          permission_level: 'ADMIN',     pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-11T08:30:00Z' },
    { user_id: 'usr-012', email: 'admin@mangaluruucb.coop',            display_name: 'Suresh Kamath',      bank_type: 'SMB', role: 'smb_admin',          permission_level: 'ADMIN',     pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-10T09:45:00Z' },
  ],
  'saraswat-coop': [
    { user_id: 'usr-001', email: 'ops1@saraswat.coop',        display_name: 'Priya Mehta',       bank_type: 'SB',  role: 'ops_reviewer',       permission_level: 'EDIT',      pu_id: 'PU-MUM-01', is_active: true,  totp_enabled: true,  last_login: '2026-06-25T09:14:00Z' },
    { user_id: 'usr-002', email: 'fraud1@saraswat.coop',      display_name: 'Rahul Singh',        bank_type: 'SB',  role: 'fraud_analyst',      permission_level: 'EDIT',      pu_id: 'PU-PUN-01',  is_active: true,  totp_enabled: false, last_login: '2026-06-25T08:52:00Z' },
    { user_id: 'usr-003', email: 'mgr1@saraswat.coop',        display_name: 'Sunita Iyer',        bank_type: 'SB',  role: 'ops_manager',        permission_level: 'EDIT',      pu_id: null,     is_active: true,  totp_enabled: true,  last_login: '2026-06-24T17:30:00Z' },
    { user_id: 'usr-004', email: 'admin@saraswat.coop',       display_name: 'Vikram Kapoor',      bank_type: 'SB',  role: 'bank_it_admin',      permission_level: 'ADMIN',     pu_id: null,     is_active: true,  totp_enabled: true,  last_login: '2026-06-25T07:00:00Z' },
    { user_id: 'usr-005', email: 'compliance@saraswat.coop',  display_name: 'Meena Nair',         bank_type: 'SB',  role: 'compliance_officer', permission_level: 'READ_ONLY', pu_id: null,     is_active: false, totp_enabled: false, last_login: '2026-06-20T11:00:00Z' },
    { user_id: 'usr-006', email: 'admin@vasavi.coop',         display_name: 'Ravi Kulkarni',      bank_type: 'SMB', role: 'smb_admin',          permission_level: 'ADMIN',     pu_id: null,     is_active: true,  totp_enabled: true,  last_login: '2026-06-25T10:05:00Z' },
    { user_id: 'usr-007', email: 'ops@cosmos.coop',           display_name: 'Anita Desai',        bank_type: 'SMB', role: 'smb_editor',         permission_level: 'EDIT',      pu_id: null,     is_active: true,  totp_enabled: false, last_login: '2026-06-24T15:30:00Z' },
    { user_id: 'usr-008', email: 'view@janatasahakari.co.in', display_name: 'Suresh Patil',       bank_type: 'SMB', role: 'smb_viewer',         permission_level: 'READ_ONLY', pu_id: null,     is_active: true,  totp_enabled: false, last_login: '2026-06-23T09:00:00Z' },
  ],
  'union-bank': [
    { user_id: 'usr-001', email: 'ubi-ops@unionbankofindia.com',        display_name: 'Amitabh Pandey',     bank_type: 'SB',  role: 'ops_reviewer',       permission_level: 'EDIT',      pu_id: 'WEST',  is_active: true,  totp_enabled: true,  last_login: '2026-08-12T09:14:00Z' },
    { user_id: 'usr-002', email: 'fraud@unionbankofindia.com',           display_name: 'Sunita Rao',          bank_type: 'SB',  role: 'fraud_analyst',      permission_level: 'EDIT',      pu_id: 'SOUTH', is_active: true,  totp_enabled: true,  last_login: '2026-08-12T08:52:00Z' },
    { user_id: 'usr-003', email: 'ubi-admin@unionbankofindia.com',       display_name: 'Rajesh Kumar',        bank_type: 'SB',  role: 'ops_manager',        permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-11T17:30:00Z' },
    { user_id: 'usr-004', email: 'it.admin@unionbankofindia.com',        display_name: 'Priya Sharma',        bank_type: 'SB',  role: 'bank_it_admin',      permission_level: 'ADMIN',     pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-12T07:00:00Z' },
    { user_id: 'usr-005', email: 'compliance@unionbankofindia.com',      display_name: 'Arvind Gupta',        bank_type: 'SB',  role: 'compliance_officer', permission_level: 'READ_ONLY', pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-10T11:00:00Z' },
    { user_id: 'usr-006', email: 'ml@unionbankofindia.com',              display_name: 'Deepika Venkat',      bank_type: 'SB',  role: 'ml_engineer',        permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-11T14:22:00Z' },
    { user_id: 'usr-007', email: 'admin@navimumbaicoop.com',             display_name: 'Sanjay Patil',        bank_type: 'SMB', role: 'smb_admin',          permission_level: 'ADMIN',     pu_id: null,    is_active: true,  totp_enabled: true,  last_login: '2026-08-12T10:05:00Z' },
    { user_id: 'usr-008', email: 'ops@navimumbaicoop.com',               display_name: 'Kavita Kadam',        bank_type: 'SMB', role: 'smb_editor',         permission_level: 'EDIT',      pu_id: null,    is_active: true,  totp_enabled: false, last_login: '2026-08-11T15:30:00Z' },
  ],
}

// A bank without its own sample list gets the default list, with emails on its own domain (never another bank's).
const _EMAIL_DOMAIN = BANK_CONFIG.bank_id === 'central-bank-of-india' ? 'centralbank.co.in' : `${BANK_CONFIG.bank_id}.example`
const MOCK_USERS = MOCK_USERS_BY_BANK[BANK_CONFIG.bank_id]
  ?? MOCK_USERS_BY_BANK['saraswat-coop'].map(u => ({ ...u, email: u.email.replace(/@[^@]+$/, '@' + _EMAIL_DOMAIN) }))

function fmt(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

// ─── Shared UI helpers ────────────────────────────────────────────────────────

function Modal({ title, onClose, isDark, children }) {
  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm',
    box:     isDark ? 'bg-navy-900 border border-white/10 rounded-xl shadow-2xl w-full max-w-lg mx-4' : 'bg-white border border-slate-200 rounded-xl shadow-2xl w-full max-w-lg mx-4',
    header:  isDark ? 'flex items-center justify-between px-6 py-4 border-b border-white/10' : 'flex items-center justify-between px-6 py-4 border-b border-slate-200',
    title:   isDark ? 'text-sm font-semibold text-white' : 'text-sm font-semibold text-slate-900',
    close:   isDark ? 'text-slate-400 hover:text-white text-lg leading-none' : 'text-slate-400 hover:text-slate-700 text-lg leading-none',
  }
  return (
    <div className={th.overlay} onClick={e => e.target === e.currentTarget && onClose()}>
      <div className={th.box}>
        <div className={th.header}>
          <span className={th.title}>{title}</span>
          <button onClick={onClose} className={th.close}>✕</button>
        </div>
        {children}
      </div>
    </div>
  )
}

function Field({ label, isDark, children, hint }) {
  const muted = isDark ? 'text-slate-400' : 'text-slate-500'
  return (
    <div>
      <label className={`block text-[11px] uppercase tracking-wide ${muted} mb-1`}>{label}</label>
      {children}
      {hint && <p className={`text-[10px] mt-1 ${muted}`}>{hint}</p>}
    </div>
  )
}

function inputCls(isDark) {
  return isDark
    ? 'w-full text-sm bg-navy-950 border border-white/10 rounded-lg px-3 py-2 text-slate-200 focus:outline-none focus:border-blue-500'
    : 'w-full text-sm bg-white border border-slate-300 rounded-lg px-3 py-2 text-slate-800 focus:outline-none focus:border-blue-500'
}

// ─── Create / Edit Modal ──────────────────────────────────────────────────────

// Assign a user to branches (a branch maker). No branches = central staff. Search by branch name or IFSC.
function BranchPicker({ value, onChange, isDark }) {
  const [q, setQ] = useState('')
  const { data } = useQuery({
    queryKey: ['branch-picker', q],
    enabled: q.trim().length >= 2,
    queryFn: async () => {
      const res = await fetch(`/v1/branches?q=${encodeURIComponent(q.trim())}&limit=8`, { credentials: 'include' })
      if (!res.ok) throw new Error(msg('UI_USERMANAGEMENT_BRANCH_SEARCH_FAILED'))
      return (await res.json()).branches ?? []
    },
    retry: false,
  })
  const picked = value ?? []
  return (
    <div>
      <div className="flex flex-wrap gap-1 mb-1.5">
        {picked.length === 0 && <span className="text-[11px] opacity-60">{msg('AUTH_USER_CENTRAL_STAFF')}</span>}
        {picked.map(id => (
          <button key={id} type="button" onClick={() => onChange(picked.filter(x => x !== id))}
            className="px-2 py-0.5 rounded-full text-[10px] bg-cyan-600/20 text-cyan-300 border border-cyan-600/40" title={msg('AUTH_USER_REMOVE')}>
            {id} ✕
          </button>
        ))}
      </div>
      <input className={inputCls(isDark)} placeholder={msg('AUTH_USER_BRANCH_SEARCH')} value={q} onChange={e => setQ(e.target.value)} />
      {(data ?? []).length > 0 && (
        <div className="mt-1 max-h-32 overflow-y-auto rounded-lg border border-white/10">
          {data.filter(b => !picked.includes(b.branch_id)).map(b => (
            <button key={b.branch_id} type="button" onClick={() => { onChange([...picked, b.branch_id]); setQ('') }}
              className="block w-full text-left px-2 py-1 text-xs hover:bg-white/5">
              {b.branch_name} <span className="opacity-60">· {b.branch_ifsc}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

const ENGAGEMENT_FIELDS = [
  ['engagement_from', 'UI_USERMANAGEMENT_EXAM_FROM'],
  ['engagement_to', 'UI_USERMANAGEMENT_EXAM_TO'],
  ['engagement_ends_on', 'UI_USERMANAGEMENT_EXAM_ENDS'],
]

function CreateEditModal({ user, isDark, onClose, onSave, error, defaultBankType, bankMode }) {
  const isEdit = !!user
  const [form, setForm] = useState(user ? {
    display_name:     user.display_name,
    email:            user.email,
    role:             user.role,
    bank_type:        user.bank_type,
    permission_level: user.permission_level,
    pu_id:            user.pu_id || '',
    branch_ids:       user.branch_ids || [],
    is_active:        user.is_active,
    engagement_from:    user.engagement_from || '',
    engagement_to:      user.engagement_to || '',
    engagement_ends_on: user.engagement_ends_on || '',
  } : {
    display_name: '', email: '',
    bank_type:        defaultBankType || 'SB',
    role:             defaultBankType === 'SMB' ? 'smb_editor' : 'ops_reviewer',
    permission_level: 'EDIT',
    pu_id: '', branch_ids: [], is_active: true,
    engagement_from: '', engagement_to: '', engagement_ends_on: '',
  })

  const save = () => {
    const out = { ...form }
    // only a reviewer is limited by processing unit; an empty value is refused by the server
    if (out.role !== 'ops_reviewer' && !out.pu_id) out.pu_id = 'ALL'
    for (const [key] of ENGAGEMENT_FIELDS) if (form.role !== 'rbi_examiner' || !out[key]) delete out[key]
    onSave(out)
  }

  const set = (k, v) => setForm(f => ({ ...f, [k]: v }))

  const handleBankTypeChange = (bt) => {
    set('bank_type', bt)
    set('role', bt === 'SMB' ? 'smb_editor' : 'ops_reviewer')
  }

  const rolesForType = form.bank_type === 'SMB' ? SMB_ROLES : SB_ROLES
  const showPU = form.role === 'ops_reviewer'
  const showBranches = showPU || form.role === 'branch_manager'
  const puChoices = usePUChoices()

  const body = isDark ? 'text-slate-300' : 'text-slate-700'
  const muted = isDark ? 'text-slate-400' : 'text-slate-500'
  const btnPri = 'px-4 py-1.5 rounded-lg text-[12px] font-medium bg-gold-400 hover:bg-gold-500 text-navy-950 transition-colors'
  const btnSec = isDark
    ? 'px-4 py-1.5 rounded-lg text-[12px] border border-white/10 text-slate-300 hover:text-white transition-colors'
    : 'px-4 py-1.5 rounded-lg text-[12px] border border-slate-200 text-slate-600 hover:text-slate-900 transition-colors'

  return (
    <Modal title={isEdit ? msg('UI_USERMANAGEMENT_EDIT_USER') : msg('UI_USERMANAGEMENT_CREATE_USER')} onClose={onClose} isDark={isDark}>
      <div className="px-6 py-5 space-y-4">

        {/* Bank Type — hidden in SB_ONLY deployments (always SB); immutable after creation */}
        {bankMode !== 'SB_ONLY' && (
          <Field label={msg('UI_USERMANAGEMENT_BANK_TYPE')} isDark={isDark} hint={isEdit ? msg('UI_USERMANAGEMENT_BANK_TYPE_CANNOT_BE_CHANGED') : msg('UI_USERMANAGEMENT_SB_SPONSOR_BANK_STAFF_SMB')}>
            {isEdit ? (
              <div className={`flex items-center gap-2 text-sm font-medium ${body}`}>
                <span className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border ${
                  form.bank_type === 'SB'
                    ? (isDark ? 'bg-indigo-900/50 text-indigo-300 border-indigo-700/30' : 'bg-indigo-100 text-indigo-700 border-indigo-300')
                    : (isDark ? 'bg-teal-900/50 text-teal-300 border-teal-700/30' : 'bg-teal-100 text-teal-700 border-teal-300')
                }`}>{form.bank_type}</span>
                <span className={`text-[10px] ${muted}`}>{msg('UI_USERMANAGEMENT_IMMUTABLE')}</span>
              </div>
            ) : (
              <div className="flex gap-2">
                {['SB', 'SMB'].map(bt => (
                  <button
                    key={bt}
                    onClick={() => handleBankTypeChange(bt)}
                    className={`flex-1 py-2 rounded-lg text-[12px] font-semibold border transition-all ${
                      form.bank_type === bt
                        ? 'bg-blue-600 border-blue-500 text-white'
                        : (isDark ? 'bg-navy-950 border-white/10 text-slate-400 hover:border-white/20' : 'bg-white border-slate-200 text-slate-500 hover:border-slate-300')
                    }`}
                  >{bt === 'SB' ? msg('UI_USERMANAGEMENT_SB_SPONSOR_BANK') : msg('UI_USERMANAGEMENT_SMB_SUB_MEMBER')}</button>
                ))}
              </div>
            )}
          </Field>
        )}

        <Field label={msg('UI_USERMANAGEMENT_DISPLAY_NAME')} isDark={isDark}>
          <input className={inputCls(isDark)} value={form.display_name} onChange={e => set('display_name', e.target.value)} />
        </Field>

        <Field label={msg('UI_USERMANAGEMENT_EMAIL')} isDark={isDark} hint={isEdit ? msg('UI_USERMANAGEMENT_EMAIL_CANNOT_BE_CHANGED_AFTER') : undefined}>
          <input className={inputCls(isDark)} type="email" value={form.email} onChange={e => set('email', e.target.value)} disabled={isEdit} />
        </Field>

        <div className="grid grid-cols-2 gap-3">
          <Field label={msg('UI_USERMANAGEMENT_ROLE')} isDark={isDark}>
            <select className={inputCls(isDark)} value={form.role} onChange={e => set('role', e.target.value)}>
              {rolesForType.map(r => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
            </select>
          </Field>
          <Field label={msg('UI_USERMANAGEMENT_PERMISSION_LEVEL')} isDark={isDark} hint={msg('UI_USERMANAGEMENT_ADMIN_INCLUDES_ALL_EDIT_RIGHTS')}>
            <select className={inputCls(isDark)} value={form.permission_level} onChange={e => set('permission_level', e.target.value)}>
              {PERMISSION_LEVELS.map(p => <option key={p} value={p}>{PERM_LABELS[p]}</option>)}
            </select>
          </Field>
        </div>

        {showPU && (
          <Field label={msg('AUTH_USER_PU_LABEL')} isDark={isDark} hint={msg('AUTH_USER_PU_HINT')}>
            <select className={inputCls(isDark)} value={form.pu_id} onChange={e => set('pu_id', e.target.value)}>
              <option value="">{msg('UI_USERMANAGEMENT_SELECT_PU')}</option>
              <option value="ALL">{msg('UI_USERMANAGEMENT_ALL')}</option>
              {puChoices.map(z => <option key={z} value={z}>{z}</option>)}
            </select>
          </Field>
        )}

        {showBranches && (
          <Field label={msg('AUTH_USER_BRANCHES_LABEL')} isDark={isDark} hint={msg('AUTH_USER_BRANCHES_HINT')}>
            <BranchPicker value={form.branch_ids} onChange={v => set('branch_ids', v)} isDark={isDark} />
          </Field>
        )}

        {form.role === 'rbi_examiner' && (
          <div className="grid grid-cols-3 gap-3">
            {ENGAGEMENT_FIELDS.map(([key, label]) => (
              <Field key={key} label={msg(label)} isDark={isDark}>
                <input type="date" aria-label={msg(label)} className={inputCls(isDark)} value={form[key]} onChange={e => set(key, e.target.value)} />
              </Field>
            ))}
          </div>
        )}

        {error && <p role="alert" className="text-[12px] text-red-500">{error}</p>}

        {isEdit && (
          <Field label={msg('UI_COMMON_STATUS')} isDark={isDark}>
            <label className={`flex items-center gap-2 text-sm ${body} cursor-pointer`}>
              <input type="checkbox" checked={form.is_active} onChange={e => set('is_active', e.target.checked)} className="w-4 h-4 rounded" />
             {msg('UI_COMMON_ACTIVE')}
            </label>
          </Field>
        )}
      </div>

      <div className={`flex justify-end gap-2 px-6 py-4 border-t ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
        <button onClick={onClose} className={btnSec}>{msg('UI_COMMON_CANCEL')}</button>
        <button onClick={save} className={btnPri}>{isEdit ? msg('UI_COMMON_SAVE_CHANGES') : msg('UI_USERMANAGEMENT_CREATE_USER')}</button>
      </div>
    </Modal>
  )
}

// ─── History ────────────────────────────────────────────────────────────────

function HistoryModal({ user, isDark, onClose, onSignOut }) {
  const { data, error } = useQuery({
    queryKey: ['admin-user-history', user.user_id],
    queryFn: () => USE_MOCK ? Promise.resolve({ items: [] }) : apiFetch(`/v1/admin/users/${user.user_id}/history`),
    retry: false,
  })
  const items = data?.items ?? []
  const body = isDark ? 'text-slate-300' : 'text-slate-700'
  const muted = isDark ? 'text-slate-400' : 'text-slate-500'
  return (
    <Modal title={msg('UI_USERS_HISTORY_TITLE', { display_name: user.display_name })} onClose={onClose} isDark={isDark}>
      <div className="px-6 py-5 max-h-80 overflow-y-auto space-y-1.5">
        {error && <p className="text-[12px] text-red-500">{error.message}</p>}
        {data && items.length === 0 && <p className={`text-[12px] ${muted}`}>{msg('UI_USERS_HISTORY_EMPTY')}</p>}
        {items.map((item, i) => (
          <div key={i} className="flex gap-3 text-[11px]">
            <span className={`font-mono ${muted}`}>{fmt(item.at)}</span>
            <span className={`flex-1 break-all ${body}`}>{item.what}</span>
            <span className={`font-mono ${muted}`}>{item.by ?? item.ip_address ?? ''}</span>
          </div>
        ))}
      </div>
      <div className={`flex justify-end px-6 py-4 border-t ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
        <button onClick={onSignOut} className="px-4 py-1.5 rounded-lg text-[12px] font-medium bg-red-600 hover:bg-red-500 text-white">{msg('UI_USERS_SIGN_OUT_EVERYWHERE')}</button>
      </div>
    </Modal>
  )
}

function ConfirmModal({ title, message, confirmLabel, danger, isDark, onClose, onConfirm }) {
  const btnDanger = 'px-4 py-1.5 rounded-lg text-[12px] font-medium bg-red-600 hover:bg-red-500 text-white transition-colors'
  const btnPri = 'px-4 py-1.5 rounded-lg text-[12px] font-medium bg-gold-400 hover:bg-gold-500 text-navy-950 transition-colors'
  const btnSec = isDark ? 'px-4 py-1.5 rounded-lg text-[12px] border border-white/10 text-slate-300 hover:text-white transition-colors' : 'px-4 py-1.5 rounded-lg text-[12px] border border-slate-200 text-slate-600 hover:text-slate-900 transition-colors'
  const body = isDark ? 'text-slate-300' : 'text-slate-600'
  return (
    <Modal title={title} onClose={onClose} isDark={isDark}>
      <div className="px-6 py-5"><p className={`text-[13px] ${body}`}>{message}</p></div>
      <div className={`flex justify-end gap-2 px-6 py-4 border-t ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
        <button onClick={onClose} className={btnSec}>{msg('UI_COMMON_CANCEL')}</button>
        <button onClick={onConfirm} className={danger ? btnDanger : btnPri}>{confirmLabel}</button>
      </div>
    </Modal>
  )
}

// ─── Page ─────────────────────────────────────────────────────────────────────

export default function UserManagement() {
  const { isDark } = useTheme()
  const { bankMode, bankId } = useBankContext()
  const qc = useQueryClient()
  const [bankTypeTab, setBankTypeTab] = useState('SB')
  const [search, setSearch] = useState('')
  const [modal, setModal] = useState(null)

  const [notice, setNotice] = useState(null)      // { ok, text }
  const [formError, setFormError] = useState('')

  const { data: usersData, error: loadError } = useQuery({
    queryKey: ['admin-users', bankId],
    queryFn: () => USE_MOCK ? Promise.resolve({ users: MOCK_USERS, total: MOCK_USERS.length }) : allUsers(),
    staleTime: 30_000,
    retry: false,
  })
  const users = usersData?.users ?? (USE_MOCK ? MOCK_USERS : [])

  const closeModal = () => { setModal(null); setFormError('') }

  // One path for every change: say what happened, or why the server refused.
  const act = useMutation({
    mutationFn: ({ path, method, body }) => USE_MOCK
      ? Promise.resolve(null)
      : apiFetch(path, { method, body: body ? JSON.stringify(body) : undefined }),
    onSuccess: (data, { done }) => {
      qc.invalidateQueries({ queryKey: ['admin-users', bankId] })
      setNotice(done(data))
      closeModal()
    },
    onError: (err, { inForm }) => {
      if (inForm) setFormError(err.message)
      else { setNotice({ ok: false, text: err.message }); closeModal() }
    },
  })

  const emailed = (data, email, otherwise) => {
    if (data?.invitation_sent === false) return { ok: false, text: msg('UI_USERS_PASSWORD_NOT_SENT', { email }) }
    if (data?.invitation_sent) return { ok: true, text: msg('UI_USERS_PASSWORD_SENT', { email }) }
    return { ok: true, text: otherwise }
  }
  const saved = () => ({ ok: true, text: msg('UI_USERS_SAVED') })

  const handleSave = (form) => {
    setFormError('')
    if (modal?.user) {
      act.mutate({ path: `/v1/admin/users/${modal.user.user_id}`, method: 'PUT', body: form, done: saved, inForm: true })
    } else {
      act.mutate({ path: '/v1/admin/users', method: 'POST', body: form, inForm: true,
        done: data => emailed(data, form.email, msg('UI_USERS_CREATED')) })
    }
  }

  const handleDeactivate = (user) => act.mutate({ path: `/v1/admin/users/${user.user_id}`, method: 'DELETE', done: saved })
  const handleActivate = (user) => act.mutate({ path: `/v1/admin/users/${user.user_id}`, method: 'PUT', body: { is_active: true }, done: saved })
  const handleResetTOTP = (user) => act.mutate({ path: `/v1/admin/users/${user.user_id}/totp`, method: 'DELETE', done: saved })
  const handleResetPassword = (user) => act.mutate({ path: `/v1/admin/users/${user.user_id}/password-reset`, method: 'POST',
    done: data => emailed(data, user.email, msg('UI_USERS_SAVED')) })
  const handleSignOut = (user) => act.mutate({ path: `/v1/admin/users/${user.user_id}/sessions`, method: 'DELETE',
    done: () => ({ ok: true, text: msg('UI_USERS_SIGNED_OUT', { display_name: user.display_name }) }) })

  const th = {
    page:    isDark ? 'bg-navy-950' : 'bg-slate-50',
    card:    isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    row:     isDark ? 'border-white/4 hover:bg-white/2' : 'border-slate-100 hover:bg-slate-50',
    input:   isDark ? 'bg-navy-900 border-white/10 text-slate-300 placeholder:text-slate-500' : 'bg-white border-slate-200 text-slate-700 placeholder:text-slate-400',
  }

  const ROLE_COLORS = isDark ? ROLE_COLORS_D : ROLE_COLORS_L
  const PERM_COLORS = isDark ? PERM_COLORS_D : PERM_COLORS_L

  const tabUsers = users.filter(u => u.bank_type === bankTypeTab)
  const filtered = tabUsers.filter(u => {
    const q = search.toLowerCase()
    return !q || u.display_name?.toLowerCase().includes(q) || u.email?.toLowerCase().includes(q)
  })

  const sbCount  = users.filter(u => u.bank_type === 'SB').length
  const smbCount = users.filter(u => u.bank_type === 'SMB').length
  const activeCount = tabUsers.filter(u => u.is_active).length
  const totpCount   = tabUsers.filter(u => u.totp_enabled).length

  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto ${th.page}`}>

        {/* Header */}
        <div className={`sticky top-0 z-10 ${isDark ? 'bg-navy-950/95' : 'bg-slate-50/95'} backdrop-blur border-b ${th.divider} px-6 py-3`}>
          <div className="flex items-center justify-between">
            <div>
              <h1 className={`text-base font-semibold ${th.heading}`}>{msg('UI_USERMANAGEMENT_USER_MANAGEMENT')}</h1>
              <p className={`text-[11px] ${th.muted}`}>{msg('UI_USERMANAGEMENT_ACTIVE_WITH_TOTP_IN_THIS', { activeCount, totpCount, count: tabUsers.length })}</p>
            </div>
            <button
              onClick={() => setModal({ type: 'create' })}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[12px] font-medium bg-gold-400 hover:bg-gold-500 text-navy-950 transition-colors"
            >{msg('UI_USERMANAGEMENT_NEW_USER')}</button>
          </div>
        </div>

        <div className="px-6 py-5 max-w-7xl space-y-5">

          {/* SB / SMB tab selector — hidden in SB_ONLY deployments */}
          {bankMode !== 'SB_ONLY' && (
            <div className={`inline-flex rounded-xl border p-1 gap-1 ${th.card}`}>
              {[
                { key: 'SB',  label: msg('UI_USERMANAGEMENT_SPONSOR_BANK_SB'),       count: sbCount  },
                { key: 'SMB', label: msg('UI_USERMANAGEMENT_SUB_MEMBER_BANKS_SMB'),   count: smbCount },
              ].map(tab => (
                <button
                  key={tab.key}
                  onClick={() => { setBankTypeTab(tab.key); setSearch('') }}
                  className={`flex items-center gap-2 px-4 py-2 rounded-lg text-[12px] font-medium transition-all ${
                    bankTypeTab === tab.key
                      ? 'bg-gold-400 text-navy-950'
                      : (isDark ? 'text-slate-400 hover:text-slate-200' : 'text-slate-500 hover:text-slate-700')
                  }`}
                >
                  {tab.label}
                  <span className={`text-[10px] px-1.5 py-0.5 rounded-full font-semibold ${
                    bankTypeTab === tab.key
                      ? 'bg-navy-950/20 text-navy-950'
                      : (isDark ? 'bg-white/8 text-slate-400' : 'bg-slate-200 text-slate-500')
                  }`}>{tab.count}</span>
                </button>
              ))}
            </div>
          )}

          {/* SMB context note */}
          {bankMode !== 'SB_ONLY' && bankTypeTab === 'SMB' && (
            <div className={`rounded-xl border px-4 py-3 text-[11px] ${isDark ? 'bg-teal-900/20 border-teal-700/30 text-teal-300' : 'bg-teal-50 border-teal-200 text-teal-700'}`}>
              <strong>{msg('UI_USERMANAGEMENT_SMB_USERS')}</strong> {msg('UI_USERMANAGEMENT_THESE_ACCOUNTS_BELONG_TO_SUB')}
            </div>
          )}

          {loadError && <p role="alert" className="text-[12px] text-red-500">{msg('UI_USERS_LOAD_FAILED', { reason: loadError.message })}</p>}
          {notice && (
            <div role="status" className={`rounded-xl border px-4 py-2.5 text-[12px] ${notice.ok
              ? (isDark ? 'bg-emerald-900/20 border-emerald-700/30 text-emerald-300' : 'bg-emerald-50 border-emerald-200 text-emerald-700')
              : (isDark ? 'bg-amber-900/20 border-amber-700/30 text-amber-300' : 'bg-amber-50 border-amber-200 text-amber-700')}`}>
              {notice.text}
            </div>
          )}

          {/* Search + inline stats */}
          <div className="flex gap-3 items-center">
            <input
              type="text" placeholder={msg('UI_USERMANAGEMENT_SEARCH_NAME_OR_EMAIL')}
              value={search} onChange={e => setSearch(e.target.value)}
              className={`text-[12px] border rounded-lg px-3 py-1.5 flex-1 max-w-xs focus:outline-none focus:border-gold-400/40 transition-colors ${th.input}`}
            />
            <span className={`text-[11px] ${th.muted}`}>{msg('UI_USERMANAGEMENT_SHOWN', { count: filtered.length })}</span>
            <div className={`h-4 w-px ${th.divider}`} />
            <span className={`text-[11px] ${th.muted}`}>
              <span className={th.heading}>{activeCount}</span> {msg('UI_USERMANAGEMENT_ACTIVE')}
              <span className="mx-1.5 opacity-40">·</span>
              <span className={th.heading}>{totpCount}</span> {msg('UI_USERMANAGEMENT_WITH_TOTP')}
              {tabUsers.length > 0 && <span className="opacity-60"> ({Math.round(totpCount / tabUsers.length * 100)}%)</span>}
            </span>
          </div>

          {/* User table */}
          <div className={`border rounded-xl overflow-hidden ${th.card}`}>
            <div className="overflow-x-auto">
              <table className="w-full text-[12px]">
                <thead>
                  <tr className={`border-b ${th.divider}`}>
                    {['User', 'Role', 'Permission', bankTypeTab === 'SB' ? 'PU' : 'Bank', 'TOTP', 'Status', 'Last Login', 'Actions'].map(h => (
                      <th key={h} className={`px-4 py-2.5 text-left text-[10px] uppercase tracking-wide ${th.muted}`}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filtered.map(u => (
                    <tr key={u.user_id} className={`border-b ${th.row} transition-colors`}>
                      <td className="px-4 py-3">
                        <div className={`font-medium ${th.body}`}>{u.display_name}</div>
                        <div className={`text-[10px] ${th.muted}`}>{u.email}</div>
                      </td>
                      <td className="px-4 py-3">
                        <span className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${ROLE_COLORS[u.role] || ''}`}>
                          {ROLE_LABELS[u.role] || u.role}
                        </span>
                      </td>
                      <td className="px-4 py-3">
                        <span className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${PERM_COLORS[u.permission_level] || ''}`}>
                          {PERM_LABELS[u.permission_level] || u.permission_level}
                        </span>
                      </td>
                      <td className={`px-4 py-3 ${th.muted} font-mono text-[11px]`}>
                        {bankTypeTab === 'SB' ? (u.pu_id || '—') : u.email.split('@')[1]}
                      </td>
                      <td className="px-4 py-3">
                        {u.totp_enabled
                          ? <span className="text-[10px] text-emerald-400 font-medium">{msg('UI_USERMANAGEMENT_ON')}</span>
                          : <span className={`text-[10px] ${th.muted}`}>{msg('UI_USERMANAGEMENT_OFF')}</span>}
                      </td>
                      <td className="px-4 py-3">
                        <span className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${
                          u.is_active
                            ? (isDark ? 'bg-emerald-900/30 text-emerald-300 border-emerald-700/30' : 'bg-emerald-100 text-emerald-700 border-emerald-300')
                            : (isDark ? 'bg-slate-800 text-slate-500 border-white/5' : 'bg-slate-100 text-slate-400 border-slate-200')
                        }`}>{u.is_active ? msg('UI_USERMANAGEMENT_ACTIVE_2') : msg('UI_USERMANAGEMENT_INACTIVE')}</span>
                        {u.is_locked && <div className="text-[10px] text-red-500 mt-1">{msg('UI_USERS_LOCKED')}</div>}
                        {u.must_change_password && <div className="text-[10px] text-amber-500 mt-1">{msg('UI_USERS_TEMPORARY_PASSWORD')}</div>}
                      </td>
                      <td className={`px-4 py-3 text-[11px] ${th.muted} font-mono`}>{fmt(u.last_login_at ?? u.last_login)}</td>
                      <td className="px-4 py-3">
                        <div className="flex gap-2 justify-end">
                          <button onClick={() => setModal({ type: 'edit', user: u })} className={`text-[10px] px-2.5 py-1 rounded border transition-colors ${isDark ? 'border-white/10 text-slate-400 hover:text-white' : 'border-slate-200 text-slate-500 hover:text-slate-800'}`}>{msg('UI_COMMON_EDIT')}</button>
                          {u.totp_enabled && (
                            <button onClick={() => setModal({ type: 'totp_reset', user: u })} className={`text-[10px] px-2.5 py-1 rounded border transition-colors ${isDark ? 'border-amber-700/40 text-amber-400 hover:text-amber-300' : 'border-amber-300 text-amber-600 hover:text-amber-700'}`}>{msg('UI_USERMANAGEMENT_RESET_TOTP')}</button>
                          )}
                          {u.is_active && (
                            <button onClick={() => setModal({ type: 'password_reset', user: u })} className={`text-[10px] px-2.5 py-1 rounded border transition-colors ${isDark ? 'border-white/10 text-slate-400 hover:text-white' : 'border-slate-200 text-slate-500 hover:text-slate-800'}`}>{msg('UI_USERS_RESET_PASSWORD')}</button>
                          )}
                          <button onClick={() => setModal({ type: 'history', user: u })} className={`text-[10px] px-2.5 py-1 rounded border transition-colors ${isDark ? 'border-white/10 text-slate-400 hover:text-white' : 'border-slate-200 text-slate-500 hover:text-slate-800'}`}>{msg('UI_USERS_HISTORY')}</button>
                          {!u.is_active && (
                            <button onClick={() => setModal({ type: 'activate', user: u })} className="text-[10px] px-2.5 py-1 rounded border border-emerald-600/40 text-emerald-500">{msg('UI_USERS_ACTIVATE')}</button>
                          )}
                          {u.is_active && (
                            <button onClick={() => setModal({ type: 'deactivate', user: u })} className={`text-[10px] px-2.5 py-1 rounded border transition-colors ${isDark ? 'border-red-700/40 text-red-400 hover:text-red-300' : 'border-red-300 text-red-600 hover:text-red-700'}`}>{msg('UI_COMMON_DEACTIVATE')}</button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                  {filtered.length === 0 && (
                    <tr>
                      <td colSpan={8} className={`px-4 py-12 text-center ${th.muted}`}>
                        <div className="text-2xl mb-2 opacity-30">👤</div>
                        <div className={`text-[12px] font-medium ${th.body} mb-1`}>
                          {search ? msg('UI_USERMANAGEMENT_NO_USERS_MATCH', { search }) : msg('UI_USERMANAGEMENT_NO_USERS_YET', { bankTypeTab })}
                        </div>
                        <div className={`text-[11px] ${th.muted}`}>
                          {search ? msg('UI_USERMANAGEMENT_TRY_A_DIFFERENT_NAME_OR') : msg('UI_USERMANAGEMENT_CREATE_THE_FIRST_USER_WITH')}
                        </div>
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

        </div>
      </div>

      {/* Modals */}
      {(modal?.type === 'create' || modal?.type === 'edit') && (
        <CreateEditModal
          user={modal.user || null}
          isDark={isDark}
          onClose={closeModal}
          onSave={handleSave}
          error={formError}
          defaultBankType={bankTypeTab}
          bankMode={bankMode}
        />
      )}
      {modal?.type === 'history' && <HistoryModal user={modal.user} isDark={isDark} onClose={closeModal} onSignOut={() => handleSignOut(modal.user)} />}
      {modal?.type === 'password_reset' && (
        <ConfirmModal title={msg('UI_USERS_RESET_PASSWORD')} message={msg('UI_USERS_RESET_PASSWORD_CONFIRM', { display_name: modal.user.display_name })} confirmLabel={msg('UI_USERS_SEND_NEW_PASSWORD')} isDark={isDark} onClose={closeModal} onConfirm={() => handleResetPassword(modal.user)} />
      )}
      {modal?.type === 'activate' && (
        <ConfirmModal title={msg('UI_USERS_ACTIVATE_TITLE')} message={msg('UI_USERS_ACTIVATE_CONFIRM', { display_name: modal.user.display_name })} confirmLabel={msg('UI_USERS_ACTIVATE_TITLE')} isDark={isDark} onClose={closeModal} onConfirm={() => handleActivate(modal.user)} />
      )}
      {modal?.type === 'totp_reset' && (
        <ConfirmModal title={msg('UI_USERMANAGEMENT_RESET_TOTP')} message={msg('UI_USERMANAGEMENT_THIS_WILL_DISABLE_TOTP_FOR', { display_name: modal.user.display_name })} confirmLabel={msg('UI_USERMANAGEMENT_RESET_TOTP')} danger isDark={isDark} onClose={closeModal} onConfirm={() => handleResetTOTP(modal.user)} />
      )}
      {modal?.type === 'deactivate' && (
        <ConfirmModal title={msg('UI_USERMANAGEMENT_DEACTIVATE_USER')} message={msg('UI_USERMANAGEMENT_WILL_NO_LONGER_BE_ABLE', { display_name: modal.user.display_name, email: modal.user.email })} confirmLabel={msg('UI_COMMON_DEACTIVATE')} danger isDark={isDark} onClose={closeModal} onConfirm={() => handleDeactivate(modal.user)} />
      )}
    </AppShell>
  )
}
