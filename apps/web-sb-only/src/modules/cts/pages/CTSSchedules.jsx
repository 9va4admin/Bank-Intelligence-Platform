import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { msg } from '../../../shared/messages'

// ── Mock schedule data ──────────────────────────────────────────────────────
// In production these come from GET /v1/cts/schedules

// CTS-only schedules — EJ schedules are managed separately in the EJ module
const MOCK_SCHEDULES = [
  {
    schedule_id: 'cts-vaultsync-schedule-bank001',
    label: msg('UI_SCHEDULES_PPS_STOP_CHEQUE_VAULT_SYNC_2'),
    description: msg('UI_SCHEDULES_PULLS_POSITIVE_PAY_AND_STOP_2'),
    workflow: 'VaultSyncWorkflow',
    module: 'CTS',
    cron: '0 7 * * *',
    cron_human: 'Daily at 07:00 AM',
    task_queue: 'cts-processing-bank001',
    status: 'RUNNING',         // RUNNING | PAUSED
    last_run_at: '2026-06-25T07:00:14Z',
    last_run_status: 'SUCCESS',
    last_run_duration_s: 43,
    next_run_at: '2026-06-26T07:00:00Z',
    created_at: '2026-06-01T00:00:00Z',
    triggered_by_default: 'SCHEDULED',
    editable_fields: ['cron'],
  },
]

// ── Common cron presets ─────────────────────────────────────────────────────

const CRON_PRESETS = [
  { label: msg('UI_SCHEDULES_EVERY_15_MINUTES_2'),  value: '*/15 * * * *' },
  { label: msg('UI_SCHEDULES_EVERY_30_MINUTES_2'),  value: '*/30 * * * *' },
  { label: msg('UI_SCHEDULES_EVERY_HOUR_2'),        value: '0 * * * *'    },
  { label: msg('UI_SCHEDULES_EVERY_2_HOURS_2'),     value: '0 */2 * * *'  },
  { label: msg('UI_SCHEDULES_EVERY_6_HOURS_2'),     value: '0 */6 * * *'  },
  { label: msg('UI_SCHEDULES_DAILY_AT_04_00_AM_2'), value: '0 4 * * *'    },
  { label: msg('UI_SCHEDULES_DAILY_AT_06_00_AM_2'), value: '0 6 * * *'    },
  { label: msg('UI_SCHEDULES_DAILY_AT_07_00_AM_2'), value: '0 7 * * *'    },
  { label: msg('UI_SCHEDULES_DAILY_AT_08_00_AM_2'), value: '0 8 * * *'    },
  { label: msg('UI_SCHEDULES_DAILY_AT_MIDNIGHT_2'), value: '0 0 * * *'    },
  { label: msg('UI_SCHEDULES_CUSTOM_2'),           value: '__custom__'   },
]

// ── Helpers ─────────────────────────────────────────────────────────────────

function fmtDate(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
}

function StatusDot({ status }) {
  if (status === 'RUNNING') return <span className="inline-block w-2 h-2 rounded-full bg-emerald-400 animate-pulse mr-1.5" />
  if (status === 'PAUSED')  return <span className="inline-block w-2 h-2 rounded-full bg-amber-400 mr-1.5" />
  return <span className="inline-block w-2 h-2 rounded-full bg-slate-500 mr-1.5" />
}

function RunStatusPill({ s, isDark }) {
  const MAP_D = { SUCCESS: 'bg-emerald-900/40 text-emerald-300', FAILED: 'bg-red-900/40 text-red-300', PARTIAL: 'bg-amber-900/40 text-amber-300' }
  const MAP_L = { SUCCESS: 'bg-emerald-50 text-emerald-700', FAILED: 'bg-red-50 text-red-700', PARTIAL: 'bg-amber-50 text-amber-700' }
  const cls = (isDark ? MAP_D : MAP_L)[s] ?? (isDark ? 'bg-slate-800 text-slate-400' : 'bg-slate-100 text-slate-500')
  return <span className={`inline-flex px-2 py-0.5 rounded-full text-[10px] font-semibold ${cls}`}>{s}</span>
}

function ModuleBadge({ module, isDark }) {
  const CTS_D = 'bg-violet-900/40 text-violet-300'
  const CTS_L = 'bg-violet-50 text-violet-700'
  const EJ_D  = 'bg-blue-900/40 text-blue-300'
  const EJ_L  = 'bg-blue-50 text-blue-700'
  const cls = module === 'CTS' ? (isDark ? CTS_D : CTS_L) : (isDark ? EJ_D : EJ_L)
  return <span className={`inline-flex px-1.5 py-0.5 rounded text-[10px] font-bold tracking-wide ${cls}`}>{module}</span>
}

// ── Edit Schedule Modal ──────────────────────────────────────────────────────

function EditScheduleModal({ schedule, isSample, isDark, onClose, onSave }) {
  const [cron, setCron] = useState(schedule.cron)
  const [preset, setPreset] = useState(
    CRON_PRESETS.find(p => p.value === schedule.cron) ? schedule.cron : '__custom__'
  )
  const [saving, setSaving] = useState(false)

  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm',
    modal:   isDark ? 'bg-navy-900 border border-white/10 rounded-2xl shadow-2xl w-full max-w-lg mx-4' : 'bg-white border border-slate-200 rounded-2xl shadow-2xl w-full max-w-lg mx-4',
    head:    isDark ? 'border-b border-white/8' : 'border-b border-slate-100',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    label:   isDark ? 'text-slate-300 text-xs font-medium' : 'text-slate-600 text-xs font-medium',
    input:   isDark ? 'bg-white/8 border-white/10 text-white' : 'bg-white border-slate-200 text-slate-800',
    select:  isDark ? 'bg-white/8 border-white/10 text-white' : 'bg-white border-slate-200 text-slate-800',
    info:    isDark ? 'bg-white/4 border-white/8 text-slate-300' : 'bg-slate-50 border-slate-200 text-slate-600',
  }

  const handlePresetChange = (v) => {
    setPreset(v)
    if (v !== '__custom__') setCron(v)
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      if (isSample) throw new Error(msg('UI_SCHEDULES_FAILED_TO_UPDATE_SCHEDULE_2'))
      const res = await fetch(`/v1/cts/schedules/${encodeURIComponent(schedule.schedule_id)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ cron }),
      })
      if (!res.ok) throw new Error(msg('UI_SCHEDULES_FAILED_TO_UPDATE_SCHEDULE_2'))
      onSave({ ...schedule, cron })
      onClose()
    } catch {
      // keep modal open on error so user can retry
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className={th.overlay} onClick={onClose}>
      <div className={th.modal} onClick={e => e.stopPropagation()}>
        {/* Header */}
        <div className={`flex items-start justify-between px-6 py-4 ${th.head}`}>
          <div>
            <div className={`text-sm font-semibold ${th.heading}`}>{msg('UI_SCHEDULES_EDIT_SCHEDULE_2')}</div>
            <div className={`text-xs mt-0.5 ${th.muted}`}>{schedule.label}</div>
          </div>
          <button onClick={onClose} className={`p-1 rounded-lg ${isDark ? 'hover:bg-white/10 text-slate-400' : 'hover:bg-slate-100 text-slate-500'}`}>
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" className="w-4 h-4">
              <path strokeLinecap="round" d="M4 4l8 8M12 4l-8 8" />
            </svg>
          </button>
        </div>

        {/* Body */}
        <div className="px-6 py-5 space-y-4">
          {/* Read-only info */}
          <div className={`rounded-xl border px-4 py-3 text-xs space-y-1.5 ${th.info}`}>
            <div className="flex justify-between"><span className={th.muted}>{msg('UI_SCHEDULES_WORKFLOW_2')}</span><span className="font-mono">{schedule.workflow}</span></div>
            <div className="flex justify-between"><span className={th.muted}>{msg('UI_SCHEDULES_TASK_QUEUE_2')}</span><span className="font-mono text-[11px]">{schedule.task_queue}</span></div>
            <div className="flex justify-between"><span className={th.muted}>{msg('UI_SCHEDULES_SCHEDULE_ID_2')}</span><span className="font-mono text-[10px] truncate ml-4">{schedule.schedule_id}</span></div>
          </div>

          {/* Cron preset */}
          <div>
            <label className={`block mb-1.5 ${th.label}`}>{msg('UI_SCHEDULES_FREQUENCY_2')}</label>
            <select
              value={preset}
              onChange={e => handlePresetChange(e.target.value)}
              className={`w-full h-9 px-3 rounded-lg border text-xs outline-none ${th.select}`}
            >
              {CRON_PRESETS.map(p => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </select>
          </div>

          {/* Cron expression */}
          <div>
            <label className={`block mb-1.5 ${th.label}`}>{msg('UI_SCHEDULES_CRON_EXPRESSION_2')}</label>
            <input
              value={cron}
              onChange={e => { setCron(e.target.value); setPreset('__custom__') }}
              placeholder={msg('UI_SCHEDULES_E_G_0_7_2')}
              className={`w-full h-9 px-3 rounded-lg border text-xs font-mono outline-none ${th.input}`}
            />
            <p className={`text-[11px] mt-1 ${th.muted}`}>
             {msg('UI_SCHEDULES_STANDARD_UNIX_CRON_MINUTE_HOUR_2')}
            </p>
          </div>

          {/* Warning */}
          <div className={`rounded-xl border px-4 py-3 text-xs ${isDark ? 'bg-amber-900/20 border-amber-700/30 text-amber-300' : 'bg-amber-50 border-amber-200 text-amber-700'}`}>
           {msg('UI_SCHEDULES_THIS_UPDATES_THE_TEMPORAL_SCHEDULE_2')}
          </div>
        </div>

        {/* Footer */}
        <div className={`flex items-center justify-end gap-3 px-6 py-4 border-t ${th.head}`}>
          <button onClick={onClose} className={`px-4 py-2 rounded-lg text-xs ${isDark ? 'text-slate-400 hover:text-white hover:bg-white/8' : 'text-slate-500 hover:text-slate-800 hover:bg-slate-100'}`}>
           {msg('UI_COMMON_CANCEL_2')}
          </button>
          <button
            onClick={handleSave}
            disabled={saving || !cron.trim()}
            className={`px-4 py-2 rounded-lg text-xs font-medium transition-all ${
              saving || !cron.trim()
                ? 'opacity-50 cursor-not-allowed bg-slate-700 text-slate-400'
                : (isDark ? 'bg-violet-600 hover:bg-violet-500 text-white' : 'bg-violet-600 hover:bg-violet-700 text-white')
            }`}
          >
            {saving ? msg('UI_COMMON_SAVING_2') : msg('UI_SCHEDULES_SAVE_SCHEDULE_2')}
          </button>
        </div>
      </div>
    </div>
  )
}

// ── Page ─────────────────────────────────────────────────────────────────────

export default function CTSSchedules() {
  const { bankId } = useBankContext()
  const { isDark } = useTheme()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(null)

  const th = {
    page:    isDark ? '' : 'bg-slate-50',
    card:    isDark ? 'bg-white/4 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    row:     isDark ? 'border-white/5 hover:bg-white/3' : 'border-slate-100 hover:bg-slate-50',
    input:   isDark ? 'bg-white/8 border-white/10 text-white placeholder-slate-500' : 'bg-white border-slate-200 text-slate-800 placeholder-slate-400',
  }

  const { data, isLoading } = useQuery({
    queryKey: ['cts-schedules', bankId],
    queryFn: async () => {
      const res = await fetch('/v1/cts/schedules', { credentials: 'include' })
      if (!res.ok) throw new Error(msg('UI_COMPLIANCE_FAILED'))
      return res.json()
    },
    staleTime: 30_000,
  })

  const toggleMutation = useMutation({
    mutationFn: async ({ scheduleId, action }) => {
      // when the list cannot be read, sample rows are shown; they send nothing
      if (!data?.schedules) throw new Error(msg('UI_SCHEDULES_TOGGLE_FAILED_2'))
      const res = await fetch(`/v1/cts/schedules/${encodeURIComponent(scheduleId)}/${action}`, {
        method: 'POST',
        credentials: 'include',
      })
      if (!res.ok) throw new Error(msg('UI_SCHEDULES_TOGGLE_FAILED_2'))
      return res.json()
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cts-schedules', bankId] })
    },
  })

  const handleToggle = (s) => {
    const action = s.status === 'RUNNING' ? 'pause' : 'resume'
    toggleMutation.mutate({ scheduleId: s.schedule_id, action })
  }

  const handleSave = (updated) => {
    queryClient.invalidateQueries({ queryKey: ['cts-schedules', bankId] })
    setEditing(null)
  }

  const schedules = data?.schedules ?? MOCK_SCHEDULES
  const displayed = schedules
  const running = schedules.filter(s => s.status === 'RUNNING').length
  const paused  = schedules.filter(s => s.status === 'PAUSED').length
  const togglingId = toggleMutation.isPending ? toggleMutation.variables?.scheduleId : null

  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto ${th.page} px-6 py-5`}>

        {/* Header */}
        <div className="flex items-start justify-between mb-5">
          <div>
            <h1 className={`text-lg font-semibold ${th.heading}`}>{msg('UI_APPSHELL_TEMPORAL_SCHEDULES')}</h1>
            <p className={`text-xs mt-0.5 ${th.muted}`}>
             {msg('UI_SCHEDULES_AUTOMATED_WORKFLOW_SCHEDULES_VIEW_PA_2')}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs ${th.card}`}>
              <StatusDot status="RUNNING" />
              <span className={th.body}>{msg('UI_SCHEDULES_RUNNING_2', { running })}</span>
            </div>
            {paused > 0 && (
              <div className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs ${th.card}`}>
                <StatusDot status="PAUSED" />
                <span className={th.body}>{msg('UI_SCHEDULES_PAUSED_2', { paused })}</span>
              </div>
            )}
          </div>
        </div>

        {/* Schedule cards */}
        <div className="space-y-3">
          {displayed.map(s => (
            <div key={s.schedule_id} className={`rounded-xl border ${th.card}`}>
              {/* Card header */}
              <div className={`flex items-start justify-between px-5 py-4 border-b ${th.divider}`}>
                <div className="flex items-start gap-3 min-w-0">
                  <div className="mt-0.5">
                    <StatusDot status={s.status} />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className={`text-sm font-semibold ${th.heading}`}>{s.label}</span>
                      <ModuleBadge module={s.module} isDark={isDark} />
                    </div>
                    <p className={`text-[11px] mt-0.5 ${th.muted}`}>{s.description}</p>
                  </div>
                </div>
                <div className="flex items-center gap-2 ml-4 shrink-0">
                  {/* Pause / Resume */}
                  <button
                    onClick={() => handleToggle(s)}
                    disabled={togglingId === s.schedule_id}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all border ${
                      togglingId === s.schedule_id
                        ? 'opacity-50 cursor-not-allowed ' + (isDark ? 'border-white/10 text-slate-500' : 'border-slate-200 text-slate-400')
                        : s.status === 'RUNNING'
                          ? (isDark ? 'border-amber-700/40 text-amber-300 hover:bg-amber-900/20' : 'border-amber-200 text-amber-700 hover:bg-amber-50')
                          : (isDark ? 'border-emerald-700/40 text-emerald-300 hover:bg-emerald-900/20' : 'border-emerald-200 text-emerald-700 hover:bg-emerald-50')
                    }`}
                  >
                    {togglingId === s.schedule_id ? '…' : s.status === 'RUNNING' ? msg('UI_SCHEDULES_PAUSE_2') : msg('UI_SCHEDULES_RESUME_2')}
                  </button>
                  {/* Edit */}
                  <button
                    onClick={() => setEditing(s)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all border ${
                      isDark
                        ? 'border-white/10 text-slate-300 hover:bg-white/8 hover:text-white'
                        : 'border-slate-200 text-slate-600 hover:bg-slate-100 hover:text-slate-800'
                    }`}
                  >
                   {msg('UI_COMMON_EDIT_2')}
                  </button>
                </div>
              </div>

              {/* Card body */}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-0 divide-x divide-y md:divide-y-0" style={{ borderColor: isDark ? 'rgba(255,255,255,0.06)' : '#e2e8f0' }}>
                {[
                  { label: msg('UI_SCHEDULES_CRON_2'), value: s.cron, sub: s.cron_human, mono: true },
                  { label: msg('UI_SCHEDULES_LAST_RUN_2'), value: fmtDate(s.last_run_at), sub: <RunStatusPill s={s.last_run_status} isDark={isDark} /> },
                  { label: msg('UI_SCHEDULES_NEXT_RUN_2'), value: fmtDate(s.next_run_at), sub: s.status === 'PAUSED' ? msg('UI_SCHEDULES_PAUSED_WILL_NOT_RUN_2') : null },
                  { label: msg('UI_SCHEDULES_WORKFLOW_2'), value: s.workflow, sub: <span className="font-mono text-[10px]">{s.task_queue.replace('bank001', '{bank_id}')}</span>, mono: true },
                ].map(({ label, value, sub, mono }) => (
                  <div key={label} className="px-5 py-3">
                    <div className={`text-[10px] uppercase tracking-widest font-semibold mb-1 ${th.muted}`}>{label}</div>
                    <div className={`text-[12px] font-medium ${th.heading} ${mono ? 'font-mono' : ''}`}>{value}</div>
                    {sub && <div className={`text-[11px] mt-0.5 ${th.muted}`}>{sub}</div>}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>

        {/* How it works callout */}
        <div className={`mt-6 rounded-xl border px-5 py-4 ${isDark ? 'bg-white/2 border-white/6' : 'bg-slate-50 border-slate-200'}`}>
          <div className={`text-xs font-semibold mb-2 ${th.heading}`}>{msg('UI_SCHEDULES_HOW_TEMPORAL_SCHEDULES_WORK_IN_2')}</div>
          <div className={`text-[11px] space-y-1 ${th.muted}`}>
            <p>{msg('UI_SCHEDULES_EACH_SCHEDULE_IS_A_2')} <strong className={th.body}>{msg('UI_SCHEDULES_TEMPORAL_SCHEDULE_2')}</strong> {msg('UI_SCHEDULES_NOT_A_CRON_JOB_DURABLE_2')}</p>
            <p>{msg('UI_SCHEDULES_EDITING_A_CRON_HERE_CALLS_2')} <strong className={th.body}>{msg('UI_SCHEDULES_PATCH_V1_CTS_SCHEDULES_2', { id: '{id}' })}</strong> {msg('UI_SCHEDULES_WHICH_CALLS_2')} <code className="font-mono">{msg('UI_SCHEDULES_TEMPORAL_CLIENT_GET_SCHEDULE_HANDLE_2')}</code> {msg('UI_SCHEDULES_THE_EXISTING_SCHEDULE_IS_UPDATED_2')}</p>
            <p>{msg('UI_SCHEDULES_PAUSING_STOPS_FUTURE_RUNS_WITHOUT_2')}</p>
            <p>{msg('UI_SCHEDULES_EACH_WORKFLOW_RUN_LOGS_A_2')} <strong className={th.body}>{msg('UI_SCHEDULES_TRIGGERED_BY_SCHEDULED_2')}</strong> {msg('UI_SCHEDULES_AUDIT_EVENT_TO_IMMUDB_VISIBLE_2')}</p>
          </div>
        </div>

      </div>

      {/* Edit modal */}
      {editing && (
        <EditScheduleModal
          schedule={editing}
          isSample={!data?.schedules}
          isDark={isDark}
          onClose={() => setEditing(null)}
          onSave={handleSave}
        />
      )}
    </AppShell>
  )
}
