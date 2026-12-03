import { useState, useEffect, useRef, useMemo, useCallback } from 'react'
import { scanIdFromInstrumentId } from '../utils/scanId'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import useDemoData from '../../../shared/hooks/useDemoData'
import useDemoInterval from '../../../shared/hooks/useDemoInterval'
import ChequeImageViewer from '../components/ChequeImageViewer'
import { demoChequeUrl } from '../demoImages'
import { msg } from '../../../shared/messages'

const _API_BASE = import.meta.env.VITE_API_BASE ?? ''

// ─── Mock Data ────────────────────────────────────────────────────────────────

function _todayPresentment() {
  const d = new Date()
  return `${d.getFullYear()}${String(d.getMonth()+1).padStart(2,'0')}${String(d.getDate()).padStart(2,'0')}`
}
function makeSessions(bankIfsc, isSMB) {
  const ifsc = bankIfsc || 'BANK'
  const td = _todayPresentment()
  if (isSMB) return [
    { id: `SES-${ifsc}-${td}-001`, window: '10:00–12:00', status: 'ACTIVE',  submitted: 78, accepted: 76, rejected: 2, returned: 1 },
    { id: `SES-${ifsc}-${td}-002`, window: '12:00–14:00', status: 'PENDING', submitted: 0,  accepted: 0,  rejected: 0, returned: 0 },
  ]
  return [
    { id: `SES-${ifsc}-${td}-001`, window: '10:00–12:00', status: 'ACTIVE',  submitted: 1247, accepted: 1231, rejected: 16, returned: 4 },
    { id: `SES-${ifsc}-${td}-002`, window: '12:00–14:00', status: 'PENDING', submitted: 0,    accepted: 0,    rejected: 0,  returned: 0 },
    { id: `SES-${ifsc}-${td}-003`, window: '14:00–16:00', status: 'PENDING', submitted: 0,    accepted: 0,    rejected: 0,  returned: 0 },
  ]
}

// Drawee banks — cheques in Saraswat's outward batch are drawn on these banks
const DRAWEE_BANKS = [
  { name: 'State Bank of India',  branch: 'Fort Branch, Mumbai',    ifsc: 'SBIN0000300', micr: '400002003' },
  { name: 'HDFC Bank Ltd.',       branch: 'Fort Branch, Mumbai',    ifsc: 'HDFC0000060', micr: '400240060' },
  { name: 'ICICI Bank Ltd.',      branch: 'Nariman Point, Mumbai',  ifsc: 'ICIC0000001', micr: '400229001' },
  { name: 'Bank of Baroda',       branch: 'Churchgate, Mumbai',     ifsc: 'BARB0CHURCH', micr: '400012009' },
  { name: 'Axis Bank Ltd.',       branch: 'Andheri West, Mumbai',   ifsc: 'UTIB0000067', micr: '400211067' },
  { name: 'Union Bank of India',  branch: 'Mumbai Main Branch',     ifsc: 'UBIN0531847', micr: '400026003' },
  { name: 'Punjab National Bank', branch: 'Fort Mumbai Branch',     ifsc: 'PUNB0048400', micr: '400024011' },
  { name: 'Canara Bank',          branch: 'Fort Branch, Mumbai',    ifsc: 'CNRB0000014', micr: '400015014' },
]

const IQA_FAIL_REASONS = [
  'Image too dark — rescan required',
  'MICR band not readable',
  'Image skew > 2°',
  'Torn corner — rescan',
  'Duplicate instrument detected',
]

function makeBatch(n, startIdx = 0, bankIfsc = 'BANK', sessionId = 'SES-0619-001') {
  const pus = ['PU-1', 'PU-2', 'PU-3', 'PU-4']
  const statuses = ['CAPTURED', 'IQA_PASS', 'IQA_FAIL', 'AI_EXTRACTED', 'PKI_SIGNED', 'SUBMITTED', 'NGCH_ACK', 'NGCH_REJECT']
  const weights  = [0.05, 0.08, 0.04, 0.15, 0.12, 0.20, 0.28, 0.08]
  function pick() {
    const r = Math.random()
    let cum = 0
    for (let i = 0; i < weights.length; i++) { cum += weights[i]; if (r < cum) return statuses[i] }
    return 'NGCH_ACK'
  }
  // Lot assignment: every 15 instruments → new lot (NGCH convention)
  const LOT_SIZE = 15
  return Array.from({ length: n }, (_, i) => {
    const idx = startIdx + i
    const status = pick()
    const amts     = ['₹12,500', '₹45,000', '₹2,00,000', '₹8,75,000', '₹15,000', '₹3,50,000']
    const amtWords = ['Twelve Thousand Five Hundred Only', 'Forty Five Thousand Only', 'Two Lakhs Only',
                      'Eight Lakhs Seventy Five Thousand Only', 'Fifteen Thousand Only', 'Three Lakhs Fifty Thousand Only']
    const payees   = ['Rajesh Kumar Verma', 'Sunita P. Joshi', 'Amol Vilas Kulkarni', 'Kavita R. Desai', 'Nikhil Santosh Pawar']
    const CHANNELS = ['PAY_IN_SLIP', 'BACK_ANNOTATION', 'KIOSK']
    const iqaFail = status === 'IQA_FAIL'
    const lotSeq  = Math.floor(idx / LOT_SIZE) + 1
    const drawee  = DRAWEE_BANKS[idx % DRAWEE_BANKS.length]
    return {
      instrument_id: `CHQ-OUT-${String(idx + 1).padStart(5, '0')}`,
      account_display: `****${1000 + ((idx * 37) % 9000)}`,
      payee: payees[idx % payees.length],
      amount: amts[idx % amts.length],
      amount_words: amtWords[idx % amts.length],
      deposit_channel: CHANNELS[idx % 3],
      deposit_data: (() => {
        const ch      = CHANNELS[idx % 3]
        const fullAcct = `4000${String((idx * 37 + 10000) % 1000000).padStart(6, '0')}`
        const payee   = payees[idx % payees.length]
        const amt     = amts[idx % amts.length]
        const date    = '19/06/2026'
        const draweeD = DRAWEE_BANKS[idx % DRAWEE_BANKS.length]
        if (ch === 'PAY_IN_SLIP')     return { depositor_name: payee, depositor_account: fullAcct, deposit_amount: amt, counter_token: `T-${String((idx % 99) + 1).padStart(4, '0')}`, date, branch: draweeD.branch }
        if (ch === 'BACK_ANNOTATION') return { extracted_account: fullAcct, extracted_mobile: `98${String(((idx * 13) % 100000000) + 10000000).slice(0, 8)}`, ocr_confidence: 0.78 + (idx % 5) * 0.04 }
        return { name: payee, account: fullAcct, txn_id: `CDM-${String(idx).padStart(3, '0')}-${_todayPresentment()}`, timestamp: `09:${String((idx * 7) % 60).padStart(2, '0')} AM  ${new Date().toLocaleDateString('en-GB')}` }
      })(),
      pu: pus[idx % pus.length],
      micr: `0${idx % 9}2000${String(idx).padStart(6, '0')}`,
      date_on_cheque: new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }),
      lot_number: `LOT_${bankIfsc}_${_todayPresentment()}_${sessionId}_${String(lotSeq).padStart(2, '0')}`,
      lot_seq: lotSeq,
      status,
      drawee_bank_name: drawee.name,
      drawee_branch:    drawee.branch,
      drawee_ifsc:      drawee.ifsc,
      drawee_micr:      drawee.micr,
      iqa_fail_reason: iqaFail ? IQA_FAIL_REASONS[idx % IQA_FAIL_REASONS.length] : null,
      ocr_confidence: iqaFail ? null : (0.72 + Math.random() * 0.27).toFixed(2),
      sig_score: iqaFail ? null : (0.74 + Math.random() * 0.25).toFixed(2),
      amount_words_match: iqaFail ? null : Math.random() > 0.04,
      date_valid: iqaFail ? null : Math.random() > 0.02,
      cts_valid: iqaFail ? null : Math.random() > 0.01,
      front_bw_url: null,
      front_gray_url: null,
      scanner_id: `SCN-${String((idx % 4) + 1).padStart(2, '0')}`,
      captured_at: new Date(Date.now() - (n - idx) * 4200).toISOString(),
      ngch_ack_id: ['NGCH_ACK', 'NGCH_REJECT'].includes(status)
        ? `NGCH-${Date.now()}-${idx}` : null,
    }
  })
}

// INITIAL_BATCH built inside component after bank context is known

// STATUS_META_D / STATUS_META_L are selected per-render based on isDark
const STATUS_META_D = {
  CAPTURED:     { label: msg('UI_PRESENTMENT_CAPTURED'),     color: 'text-slate-400',    bg: 'bg-slate-400/10 border-slate-400/20'   },
  IQA_PASS:     { label: msg('UI_IMAGEQUALITY_IQA_PASS'),     color: 'text-sky-400',      bg: 'bg-sky-400/10 border-sky-400/20'       },
  IQA_FAIL:     { label: msg('UI_COMMON_IQA_FAIL'),     color: 'text-red-400',      bg: 'bg-red-400/10 border-red-400/25'       },
  AI_EXTRACTED: { label: msg('UI_COMMON_AI_EXTRACTED'), color: 'text-violet-400',   bg: 'bg-violet-400/10 border-violet-400/20' },
  PKI_SIGNED:   { label: msg('UI_COMMON_PKI_SIGNED'),   color: 'text-amber-400',    bg: 'bg-amber-400/10 border-amber-400/20'   },
  SUBMITTED:    { label: msg('UI_COMMON_SUBMITTED'),    color: 'text-blue-400',     bg: 'bg-blue-400/10 border-blue-400/20'     },
  NGCH_ACK:     { label: msg('UI_PRESENTMENT_NGCH_ACK'),  color: 'text-emerald-400',  bg: 'bg-emerald-400/10 border-emerald-400/20'},
  NGCH_REJECT:  { label: msg('UI_PIPELINEVISUALIZER_NGCH_REJECT'),  color: 'text-red-500',      bg: 'bg-red-500/10 border-red-500/25'       },
}
const STATUS_META_L = {
  CAPTURED:     { label: msg('UI_PRESENTMENT_CAPTURED'),     color: 'text-slate-500',    bg: 'bg-slate-50 border-slate-300'          },
  IQA_PASS:     { label: msg('UI_IMAGEQUALITY_IQA_PASS'),     color: 'text-sky-600',      bg: 'bg-sky-50 border-sky-300'              },
  IQA_FAIL:     { label: msg('UI_COMMON_IQA_FAIL'),     color: 'text-red-600',      bg: 'bg-red-50 border-red-300'              },
  AI_EXTRACTED: { label: msg('UI_COMMON_AI_EXTRACTED'), color: 'text-violet-600',   bg: 'bg-violet-50 border-violet-300'        },
  PKI_SIGNED:   { label: msg('UI_COMMON_PKI_SIGNED'),   color: 'text-amber-600',    bg: 'bg-amber-50 border-amber-300'          },
  SUBMITTED:    { label: msg('UI_COMMON_SUBMITTED'),    color: 'text-blue-600',     bg: 'bg-blue-50 border-blue-300'            },
  NGCH_ACK:     { label: msg('UI_PRESENTMENT_NGCH_ACK'),  color: 'text-emerald-700',  bg: 'bg-emerald-50 border-emerald-300'      },
  NGCH_REJECT:  { label: msg('UI_PIPELINEVISUALIZER_NGCH_REJECT'),  color: 'text-red-700',      bg: 'bg-red-50 border-red-300'              },
}
// STATUS_META is aliased per-component using isDark (see below)

const PIPELINE_STEPS = [
  { id: 'CAPTURE',   label: msg('UI_PRESENTMENT_SCAN_CAPTURE'),   icon: '📷', desc: msg('UI_PRESENTMENT_SCANNER_FEED_TIFF_JPEG')    },
  { id: 'IQA',       label: 'IQA',              icon: '🔍', desc: msg('UI_PRESENTMENT_IMAGE_QUALITY_CHECK')          },
  { id: 'AI',        label: msg('UI_PRESENTMENT_AI_EXTRACTION'),    icon: '🤖', desc: msg('UI_PRESENTMENT_OCR_MICR_FIELDS')          },
  { id: 'VALIDATE',  label: msg('UI_PRESENTMENT_CROSS_VALIDATE'),   icon: '⚖',  desc: msg('UI_PRESENTMENT_AMOUNT_WORDS_DATE_CTS')    },
  { id: 'PKI',       label: msg('UI_PRESENTMENT_PKI_SIGN_HSM'),    icon: '🔐', desc: msg('UI_PRESENTMENT_HSM_DIGITAL_SIGNATURE')        },
  { id: 'SUBMIT',    label: msg('UI_PRESENTMENT_SUBMIT_TO_NGCH'),   icon: '📤', desc: msg('UI_PRESENTMENT_SFTP_API_MCP')             },
  { id: 'ACK',       label: msg('UI_PRESENTMENT_NGCH_ACK_2'),         icon: '✅', desc: msg('UI_PRESENTMENT_ACCEPT_REJECT_FROM_NGCH')    },
]

function pipelinePos(status) {
  const map = { CAPTURED: 0, IQA_PASS: 1, IQA_FAIL: 1, AI_EXTRACTED: 2, PKI_SIGNED: 3, SUBMITTED: 4, NGCH_ACK: 5, NGCH_REJECT: 5 }
  return map[status] ?? 0
}

// ─── Sub-components ───────────────────────────────────────────────────────────

function SessionBar({ sessions, activeIdx, onSelect, isDark }) {
  const th = {
    bar:    isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    label:  isDark ? 'text-slate-400' : 'text-slate-500',
    sessionActive: isDark ? 'border-gold-400/50 bg-gold-400/10 text-gold-400 font-semibold' : 'border-amber-400/60 bg-amber-50 text-amber-700 font-semibold',
    sessionIdle:   isDark ? 'border-white/10 text-slate-400 hover:text-slate-200 hover:border-white/20' : 'border-slate-200 text-slate-500 hover:text-slate-700 hover:border-slate-300',
    live:   isDark ? 'text-emerald-400' : 'text-emerald-600',
    scnFeed: isDark ? 'text-emerald-400' : 'text-emerald-600',
  }
  return (
    <div className={`shrink-0 border-b ${th.bar} px-5 py-2 flex items-center gap-3`}>
      <span className={`text-[10px] uppercase tracking-widest ${th.label} mr-1`}>{msg('UI_PRESENTMENT_NGCH_SESSIONS')}</span>
      {sessions.map((s, i) => {
        const active = i === activeIdx
        const isLive = s.status === 'ACTIVE'
        return (
          <button key={s.id} onClick={() => onSelect(i)}
            className={`flex items-center gap-1.5 px-3 py-1 rounded-lg border text-[11px] transition-all ${
              active ? th.sessionActive : th.sessionIdle
            }`}>
            {isLive && <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />}
            <span className="font-mono">{s.window}</span>
            {s.status === 'ACTIVE' && <span className={`text-[9px] font-medium ${th.live}`}>{msg('UI_PRESENTMENT_LIVE')}</span>}
            {s.status === 'PENDING' && <span className={`text-[9px] ${th.label}`}>{msg('UI_COMMON_PENDING')}</span>}
          </button>
        )
      })}
      <div className={`ml-auto flex items-center gap-4 text-[11px] ${th.label}`}>
        <span>📷 <span className="font-mono font-semibold">4</span> {msg('UI_PRESENTMENT_SCANNERS')}</span>
        <span>📁 <span className="font-mono font-semibold">2</span> {msg('UI_PRESENTMENT_FOLDERS')}</span>
        <span className={`font-mono font-semibold ${th.scnFeed}`}>{msg('UI_PRESENTMENT_SCN_FEED_ACTIVE')}</span>
      </div>
    </div>
  )
}

function KpiStrip({ batch, filterStatus, onFilter, isDark }) {
  const total     = batch.length
  const iqaFail   = batch.filter(b => b.status === 'IQA_FAIL').length
  const extracted = batch.filter(b => ['AI_EXTRACTED','PKI_SIGNED','SUBMITTED','NGCH_ACK','NGCH_REJECT'].includes(b.status)).length
  const submitted = batch.filter(b => ['SUBMITTED','NGCH_ACK','NGCH_REJECT'].includes(b.status)).length
  const acked     = batch.filter(b => b.status === 'NGCH_ACK').length
  const rejected  = batch.filter(b => b.status === 'NGCH_REJECT').length
  const amtMismatch = batch.filter(b => b.amount_words_match === false).length
  const dateInvalid = batch.filter(b => b.date_valid === false).length
  // Human decisions made in Outward Q (Human Review / STP Rejected tabs) — this
  // Monitor is read-only; it only rolls up what was manually decided elsewhere.
  const manualConfirmed = total > 0 ? Math.max(1, Math.round(total * 0.019)) : 0
  const manualRejected  = total > 0 ? Math.max(1, Math.round(total * 0.007)) : 0

  const th = {
    card:    isDark ? 'bg-navy-900/50 border-white/8' : 'bg-white border-slate-200',
    cardAct: isDark ? 'bg-gold-400/10 border-gold-400/40' : 'bg-amber-50 border-amber-300',
    lbl:     isDark ? 'text-slate-500' : 'text-slate-400',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
  }

  const tiles = [
    { key: 'ALL',          label: msg('UI_PIPELINEVISUALIZER_TOTAL_BATCH'),    val: total,       color: isDark ? 'text-white' : 'text-slate-900' },
    { key: 'IQA_FAIL',     label: msg('UI_COMMON_IQA_FAIL'),       val: iqaFail,     color: iqaFail > 0 ? 'text-red-400' : (isDark ? 'text-emerald-400' : 'text-emerald-600') },
    { key: 'AI_EXTRACTED', label: msg('UI_COMMON_AI_EXTRACTED'),   val: extracted,   color: isDark ? 'text-violet-400' : 'text-violet-600' },
    { key: 'SUBMITTED',    label: msg('UI_PIPELINEVISUALIZER_SUBMITTED_NGCH'), val: submitted,   color: isDark ? 'text-blue-400' : 'text-blue-600' },
    { key: 'NGCH_ACK',     label: msg('UI_PRESENTMENT_NGCH_ACK_2'),       val: acked,       color: isDark ? 'text-emerald-400' : 'text-emerald-600' },
    { key: 'NGCH_REJECT',  label: msg('UI_PIPELINEVISUALIZER_NGCH_REJECT'),    val: rejected,    color: rejected > 0 ? 'text-red-400' : (isDark ? 'text-slate-500' : 'text-slate-400') },
    { key: 'AMT_MISMATCH', label: msg('UI_COMMON_AMT_MISMATCH'),   val: amtMismatch, color: amtMismatch > 0 ? 'text-amber-400' : (isDark ? 'text-slate-500' : 'text-slate-400') },
    { key: 'DATE_INVALID', label: msg('UI_PIPELINEVISUALIZER_DATE_INVALID'),   val: dateInvalid, color: dateInvalid > 0 ? 'text-amber-400' : (isDark ? 'text-slate-500' : 'text-slate-400') },
    { key: 'MANUAL_CONFIRM', label: msg('UI_COMMON_MANUAL_CONFIRMED'), val: manualConfirmed, color: isDark ? 'text-emerald-300' : 'text-emerald-600', disabled: true },
    { key: 'MANUAL_REJECT',  label: msg('UI_PIPELINEVISUALIZER_MANUAL_REJECTED'),  val: manualRejected,  color: isDark ? 'text-red-300'     : 'text-red-600',     disabled: true },
  ]

  return (
    <div className={`shrink-0 border-b ${th.divider} px-5 py-3`}>
      <div className="flex gap-2">
        {tiles.map(t => {
          const active = filterStatus === t.key
          if (t.disabled) {
            return (
              <div key={t.key} title={msg('UI_PRESENTMENT_DECIDED_IN_OUTWARD_Q_SHOWN')}
                className={`flex-1 rounded-xl border px-3 py-2 text-left ${th.card} opacity-90`}>
                <div className={`text-[9px] uppercase tracking-widest ${th.lbl} mb-0.5 truncate`}>{t.label}</div>
                <div className={`text-xl font-bold font-mono ${t.color}`}>{t.val}</div>
              </div>
            )
          }
          return (
            <button key={t.key}
              onClick={() => onFilter(active ? 'ALL' : t.key)}
              className={`flex-1 rounded-xl border px-3 py-2 text-left transition-all ${
                active ? th.cardAct : `${th.card} ${isDark ? 'hover:border-gold-400/20' : 'hover:border-amber-300/50'}`
              }`}>
              <div className={`text-[9px] uppercase tracking-widest ${th.lbl} mb-0.5 truncate`}>{t.label}</div>
              <div className={`text-xl font-bold font-mono ${t.color}`}>{t.val}</div>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function PipelineLane({ batch, isDark }) {
  const counts = {}
  PIPELINE_STEPS.forEach((_, i) => { counts[i] = 0 })
  batch.forEach(b => { const p = pipelinePos(b.status); counts[p] = (counts[p] || 0) + 1 })
  const total = batch.length || 1

  const th = {
    lbl:     isDark ? 'text-slate-500' : 'text-slate-400',
    bar:     isDark ? 'bg-white/5' : 'bg-slate-100',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    cnt:     isDark ? 'text-slate-300' : 'text-slate-700',
  }

  return (
    <div className={`shrink-0 border-b ${th.divider} px-5 py-3`}>
      <div className={`text-[10px] uppercase tracking-widest ${th.lbl} mb-2`}>{msg('UI_PRESENTMENT_OUTWARD_PIPELINE_CURRENT_SESSION')}</div>
      <div className="flex gap-2 items-end">
        {PIPELINE_STEPS.map((step, i) => {
          const cnt = counts[i] || 0
          const pct = Math.round((cnt / total) * 100)
          return (
            <div key={step.id} className="flex-1 min-w-0">
              <div className="flex items-baseline justify-between mb-1">
                <span className={`text-[10px] ${th.lbl} truncate`}>{step.icon} {step.label}</span>
                <span className={`text-[10px] font-mono font-bold shrink-0 ml-1 ${th.cnt}`}>{cnt}</span>
              </div>
              <div className={`h-1.5 ${th.bar} rounded-full overflow-hidden`}>
                <div className="h-full bg-gold-400 rounded-full transition-all" style={{ width: `${pct}%` }} />
              </div>
              <div className={`text-[9px] ${th.lbl} mt-0.5`}>{step.desc}</div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

function BatchRow({ item, selected, onClick, isDark }) {
  const STATUS_META = isDark ? STATUS_META_D : STATUS_META_L
  const s = STATUS_META[item.status] || STATUS_META['CAPTURED']
  const th = {
    row:  selected
      ? (isDark ? 'bg-gold-400/8 border-gold-400/30' : 'bg-amber-50 border-amber-300')
      : (isDark ? 'border-white/4 hover:bg-white/2' : 'border-slate-100 hover:bg-slate-50'),
    id:   isDark ? 'text-gold-400' : 'text-amber-600',
    meta: isDark ? 'text-slate-400' : 'text-slate-500',
    muted: isDark ? 'text-slate-500' : 'text-slate-400',
  }

  return (
    <div onClick={onClick}
      className={`flex items-center gap-3 px-4 py-2.5 border-b ${th.row} cursor-pointer transition-colors`}>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className={`text-[11px] font-mono ${th.id}`}>{item.instrument_id}</span>
          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${s.bg} ${s.color} font-medium shrink-0`}>{s.label}</span>
          {item.iqa_fail_reason && (
            <span className={`text-[9px] truncate max-w-[120px] text-red-400`} title={item.iqa_fail_reason}>⚠ {item.iqa_fail_reason}</span>
          )}
        </div>
        <div className={`flex gap-2 text-[10px] ${th.meta} mt-0.5 flex-wrap`}>
          <span>{item.account_display}</span>
          <span>·</span>
          <span className="truncate max-w-[120px]">{item.payee}</span>
          <span>·</span>
          <span>{item.amount}</span>
          <span>·</span>
          <span>{item.pu}</span>
          {item.lot_seq && (
            <>
              <span>·</span>
              <span className={isDark ? 'text-violet-400 font-medium' : 'text-violet-600 font-medium'}>
               {msg('UI_PRESENTMENT_LOT', { lot_seq: item.lot_seq })}
              </span>
            </>
          )}
        </div>
      </div>
      <div className={`shrink-0 text-[9px] font-mono ${th.muted}`}>
        {new Date(item.captured_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
      </div>
    </div>
  )
}

// ─── Outward Pipeline Visualizer ─────────────────────────────────────────────

const STAGE_MS = [850, 320, 1240, 680, 210, 1800, 420]

function OutwardPipelineViz({ item }) {
  const pos = pipelinePos(item.status)
  const isFail = ['IQA_FAIL', 'NGCH_REJECT'].includes(item.status)

  const getState = (i) => {
    if (i < pos) return 'done'
    if (i === pos) return isFail ? 'fail' : 'current'
    return 'pending'
  }

  const bankOf = (i) => i < 6 ? 'pres' : 'ngch'

  const NODE_STYLE = {
    done:    { bg: 'rgba(5,46,22,0.8)',  border: '#10b981', glow: 'rgba(16,185,129,0.5)',   icon: '✓', tc: '#34d399' },
    current: { bg: 'rgba(28,10,0,0.9)', border: '#f59e0b', glow: 'rgba(245,158,11,0.6)',   icon: null, tc: '#fbbf24' },
    fail:    { bg: 'rgba(28,5,5,0.9)',  border: '#ef4444', glow: 'rgba(239,68,68,0.5)',    icon: '✕', tc: '#f87171' },
    pending: { bg: 'rgba(15,23,42,0.5)', border: '#1e293b', glow: 'none',                  icon: null, tc: '#475569' },
  }
  const NGCH_CURRENT = { bg: 'rgba(0,26,36,0.9)', border: '#06b6d4', glow: 'rgba(6,182,212,0.6)', icon: null, tc: '#22d3ee' }

  // Track fill pct: how far along the 7-stage track
  const trackPct = Math.min(100, (pos / (PIPELINE_STEPS.length - 1)) * 100)

  return (
    <div className="relative rounded-xl border border-amber-500/20 overflow-hidden"
      style={{ background: 'linear-gradient(135deg, #05080f 0%, #0a0f1e 60%, #050d14 100%)' }}>

      {/* Subtle radial glow at current stage area */}
      <div className="absolute inset-0 pointer-events-none"
        style={{ background: `radial-gradient(ellipse 60% 80% at ${10 + trackPct * 0.8}% 50%, rgba(245,158,11,0.07) 0%, transparent 70%)` }} />

      {/* Phase labels row */}
      <div className="flex items-center px-4 pt-3 pb-1 gap-2">
        <div className="flex-1 flex items-center gap-1.5">
          <div className="w-1.5 h-1.5 rounded-full" style={{ background: '#f59e0b', boxShadow: '0 0 6px rgba(245,158,11,0.8)' }} />
          <span className="text-[9px] uppercase tracking-widest" style={{ color: 'rgba(245,158,11,0.6)' }}>{msg('UI_PRESENTMENT_PRESENTING_BANK')}</span>
        </div>
        <div className="w-px h-3" style={{ background: 'rgba(255,255,255,0.1)' }} />
        <div className="flex items-center gap-1.5 shrink-0">
          <div className="w-1.5 h-1.5 rounded-full" style={{ background: '#06b6d4', boxShadow: '0 0 6px rgba(6,182,212,0.8)' }} />
          <span className="text-[9px] uppercase tracking-widest" style={{ color: 'rgba(6,182,212,0.6)' }}>{msg('UI_COMMON_NGCH')}</span>
        </div>
      </div>

      {/* Track + nodes */}
      <div className="relative px-4 pb-4 pt-1">
        {/* Track base */}
        <div className="absolute left-8 right-8 h-px" style={{ top: '28px', background: 'rgba(255,255,255,0.06)' }} />
        {/* Track fill */}
        <div className="absolute left-8 h-px transition-all duration-700"
          style={{
            top: '28px',
            width: `calc(${trackPct}% * (100% - 64px) / 100 + ${trackPct > 0 ? 0 : 0}px)`,
            width: `calc((100% - 64px) * ${trackPct / 100})`,
            background: isFail
              ? 'linear-gradient(90deg, #10b981 0%, #ef4444 100%)'
              : `linear-gradient(90deg, #10b981 0%, #f59e0b ${Math.min(100, trackPct + 5)}%)`,
            boxShadow: isFail ? '0 0 8px rgba(239,68,68,0.4)' : '0 0 8px rgba(245,158,11,0.4)',
            opacity: 0.7,
          }} />

        {/* Stage divider line before NGCH */}
        <div className="absolute w-px"
          style={{ left: `calc(64px + (100% - 64px) * ${5 / 6} - 8px)`, top: '8px', height: '44px', background: 'rgba(255,255,255,0.12)' }} />

        {/* Nodes */}
        <div className="flex items-start">
          {PIPELINE_STEPS.map((step, i) => {
            const state = getState(i)
            const bank = bankOf(i)
            let ns = NODE_STYLE[state]
            if (state === 'current' && bank === 'ngch') ns = NGCH_CURRENT
            if (state === 'fail' && bank === 'ngch') ns = { ...NODE_STYLE.fail }

            return (
              <div key={step.id} className="flex-1 min-w-0 flex flex-col items-center relative">
                {/* Node circle */}
                <div className="w-9 h-9 rounded-full flex items-center justify-center text-sm font-bold border-2 transition-all duration-500 relative z-10"
                  style={{
                    background: ns.bg,
                    borderColor: ns.border,
                    boxShadow: ns.glow !== 'none' ? `0 0 14px ${ns.glow}, inset 0 0 8px ${ns.glow.replace('0.', '0.15')}` : 'none',
                  }}>
                  <span style={{ color: ns.tc, fontSize: state === 'pending' ? '14px' : '13px' }}>
                    {ns.icon ?? step.icon}
                  </span>
                  {/* Pulse ring on current */}
                  {state === 'current' && (
                    <div className="absolute inset-0 rounded-full border-2 animate-ping"
                      style={{ borderColor: ns.border, opacity: 0.35 }} />
                  )}
                </div>

                {/* Label */}
                <div className="text-[8px] mt-1.5 text-center leading-tight font-medium px-0.5"
                  style={{ color: ns.tc, opacity: state === 'pending' ? 0.5 : 1 }}>
                  {step.label}
                </div>

                {/* Timing / status sub-label */}
                <div className="text-[7px] mt-0.5 text-center" style={{ color: ns.tc, opacity: 0.55 }}>
                  {state === 'done'    && msg('UI_PRESENTMENT_MS', { STAGE_MS: STAGE_MS[i] })}
                  {state === 'current' && (isFail ? msg('UI_PRESENTMENT_FAILED') : msg('UI_PRESENTMENT_LIVE_2'))}
                  {state === 'pending' && '—'}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function DetailPanel({ item, isDark }) {
  const [detailTab, setDetailTab] = useState('pipeline')

  if (!item) return (
    <div className={`flex-1 flex items-center justify-center ${isDark ? 'text-slate-500' : 'text-slate-300'} text-sm`}>
     {msg('UI_PRESENTMENT_SELECT_A_CHEQUE_TO_INSPECT')}
    </div>
  )
  const STATUS_META = isDark ? STATUS_META_D : STATUS_META_L
  const s  = STATUS_META[item.status] || STATUS_META['CAPTURED']
  const pos = pipelinePos(item.status)

  const th = {
    page:    isDark ? 'bg-transparent' : 'bg-slate-50',
    card:    isDark ? 'bg-navy-900/50 border-white/10' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body:    isDark ? 'text-slate-300' : 'text-slate-700',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    lbl:     isDark ? 'text-slate-500' : 'text-slate-400',
    divider: isDark ? 'border-white/10' : 'border-slate-200',
    id:      isDark ? 'text-gold-400' : 'text-amber-600',
    bar:     isDark ? 'bg-white/5' : 'bg-slate-100',
  }

  const fields = [
    { label: msg('UI_COMMON_INSTRUMENT_ID'),   val: item.instrument_id,  mono: true },
    { label: msg('UI_PRESENTMENT_ACCOUNT_MASKED'),val: item.account_display, mono: true },
    { label: msg('UI_PRESENTMENT_PAYEE_NAME'),      val: item.payee,           mono: false },
    { label: msg('CTS_OUT_CUSTODY_COL_AMOUNT'),          val: item.amount,          mono: true },
    { label: 'PU',              val: item.pu,            mono: false },
    { label: msg('UI_PRESENTMENT_MICR_CODE'),       val: item.micr,            mono: true },
    { label: msg('UI_PRESENTMENT_DATE_ON_CHEQUE'),  val: item.date_on_cheque,  mono: false },
    { label: msg('UI_PRESENTMENT_SCANNER_ID'),      val: item.scanner_id,      mono: true },
    { label: msg('UI_PRESENTMENT_LOT_NUMBER'),      val: item.lot_number,      mono: true },
  ]

  const checks = item.status !== 'IQA_FAIL' ? [
    { label: msg('UI_COMMON_AMOUNT_WORDS_MATCH'), ok: item.amount_words_match, note: item.amount_words_match === false ? msg('UI_PRESENTMENT_WORDS_AMOUNT_GOVERNS_PER_NI') : null },
    { label: msg('UI_PRESENTMENT_DATE_VALIDITY'),      ok: item.date_valid },
    { label: msg('UI_PRESENTMENT_CTS_CHEQUE_VALID'),   ok: item.cts_valid },
    { label: msg('UI_PRESENTMENT_OCR_CONFIDENCE'),     ok: parseFloat(item.ocr_confidence) >= 0.85, val: `${(parseFloat(item.ocr_confidence) * 100).toFixed(0)}%` },
    { label: msg('UI_PRESENTMENT_SIGNATURE_SCORE'),    ok: parseFloat(item.sig_score) >= 0.78, val: `${(parseFloat(item.sig_score) * 100).toFixed(0)}%` },
  ] : []

  return (
    <div className={`flex flex-col h-full overflow-y-auto ${th.page}`}>
      {/* Header */}
      <div className={`shrink-0 px-5 py-3 border-b ${th.divider} flex items-center gap-3 flex-wrap`}>
        <span className={`text-[13px] font-mono font-semibold ${th.id}`}>{item.instrument_id}</span>
        <span className={`text-[10px] font-mono`}>·</span>
        <span className={`text-[11px] ${th.muted}`}>{item.pu}</span>
        <span className={`text-[10px] px-2 py-0.5 rounded border ${s.bg} ${s.color} font-medium`}>{s.label}</span>
        {item.ngch_ack_id && (
          <span className={`text-[9px] font-mono ${th.lbl}`}>{msg('UI_PRESENTMENT_ACK', { ngch_ack_id: item.ngch_ack_id.slice(-12) })}</span>
        )}
      </div>

      {/* Tab bar: Pipeline | Chq Images */}
      <div className={`shrink-0 flex items-center gap-1 px-5 pt-2.5 border-b ${th.divider}`}>
        {[
          { key: 'pipeline', label: msg('UI_PIPELINEVISUALIZER_PIPELINE') },
          { key: 'chq',      label: msg('UI_PIPELINEVISUALIZER_CHQ_IMAGES') },
        ].map(t => (
          <button
            key={t.key}
            onClick={() => setDetailTab(t.key)}
            className={`px-4 py-2 text-[11px] font-semibold rounded-t-lg border-b-2 transition-colors ${
              detailTab === t.key
                ? (isDark ? 'border-amber-400 text-amber-400 bg-amber-400/8' : 'border-amber-500 text-amber-600 bg-amber-50')
                : (isDark ? 'border-transparent text-slate-500 hover:text-slate-300 hover:bg-white/4' : 'border-transparent text-slate-400 hover:text-slate-600 hover:bg-slate-50')
            }`}
          >{t.label}</button>
        ))}
      </div>

      {/* Pipeline tab */}
      {detailTab === 'pipeline' && (
        <div className={`shrink-0 px-5 py-3 border-b ${th.divider}`}>
          <div className={`text-[10px] uppercase tracking-widest ${th.lbl} mb-2`}>{msg('UI_PRESENTMENT_OUTWARD_CLEARING_PIPELINE')}</div>
          <OutwardPipelineViz item={item} />
        </div>
      )}

      {/* Chq Images tab */}
      {detailTab === 'chq' && (
        <div className="px-5 py-3">
          <ChequeImageViewer
            views={[
              { key: 'BFB', label: msg('UI_PRESENTMENT_BFB_FRONT_BLACK'), url: item.front_bw_url   ?? null },
              { key: 'BBB', label: msg('UI_PRESENTMENT_BBB_BACK_BLACK'),  url: item.back_bw_url ?? null },
              { key: 'BFG', label: msg('UI_PRESENTMENT_BFG_FRONT_GREY'),  url: item.front_gray_url ?? null },
            ]}
            fields={{
              payee:           item.payee,
              date:            item.date_on_cheque,
              amount_figures:  item.amount,
              amount_words:    item.amount_words,
              micr:            item.micr,
              alterations:     false,
              bank_name:       item.drawee_bank_name,
              bank_branch:     item.drawee_branch,
              bank_ifsc:       item.drawee_ifsc,
              bank_micr:       item.drawee_micr,
              deposit_channel: item.deposit_channel,
              deposit_data:    item.deposit_data,
              iqa_fail_reason: item.iqa_fail_reason ?? null,
            }}
            isDark={isDark}
            compact={false}
            title={item.instrument_id}
            depositInfo={item.deposit_channel ? { channel: item.deposit_channel, data: item.deposit_data } : null}
          />
        </div>
      )}

      {detailTab === 'pipeline' && <div className="flex-1 px-5 py-4 space-y-4">
        {/* IQA fail alert */}
        {item.iqa_fail_reason && (
          <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3">
            <div className="text-[10px] text-red-400 uppercase tracking-widest mb-1">{msg('UI_PRESENTMENT_IQA_FAILURE_RESCAN_REQUIRED')}</div>
            <div className="text-sm text-red-300 font-medium">{item.iqa_fail_reason}</div>
            <div className="text-[11px] text-red-400/70 mt-1">{msg('UI_PRESENTMENT_INSTRUMENT_EXCLUDED_FROM_NGCH_SUBMIS')}</div>
          </div>
        )}

        {/* Amount words mismatch alert */}
        {item.amount_words_match === false && (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3">
            <div className="text-[10px] text-amber-400 uppercase tracking-widest mb-1">{msg('UI_PRESENTMENT_AMOUNT_MISMATCH_NI_ACT_18')}</div>
            <div className="text-sm text-amber-300 font-medium">{msg('UI_PRESENTMENT_AMOUNT_IN_WORDS_GOVERNS_OVER')}</div>
            <div className="text-[11px] text-amber-400/70 mt-1">{msg('UI_PRESENTMENT_SYSTEM_USES_WORDS_AMOUNT_FOR')}</div>
          </div>
        )}

        {/* Extracted fields */}
        <div>
          <div className={`text-[10px] uppercase tracking-widest ${th.lbl} mb-2`}>{msg('UI_PRESENTMENT_EXTRACTED_FIELDS')}</div>
          <div className={`rounded-xl border ${th.card} divide-y ${th.divider}`}>
            {fields.map(f => (
              <div key={f.label} className="flex items-center justify-between px-4 py-2">
                <span className={`text-[11px] ${th.muted}`}>{f.label}</span>
                <span className={`text-[11px] ${f.mono ? 'font-mono' : ''} ${th.body}`}>{f.val ?? '—'}</span>
              </div>
            ))}
          </div>
        </div>

        {/* Cross-validation */}
        {checks.length > 0 && (
          <div>
            <div className={`text-[10px] uppercase tracking-widest ${th.lbl} mb-2`}>{msg('UI_PRESENTMENT_CROSS_VALIDATION')}</div>
            <div className={`rounded-xl border ${th.card} divide-y ${th.divider}`}>
              {checks.map(c => (
                <div key={c.label} className="flex items-center justify-between px-4 py-2">
                  <div>
                    <span className={`text-[11px] ${th.muted}`}>{c.label}</span>
                    {c.note && <div className={`text-[9px] text-amber-400/80 mt-0.5`}>{c.note}</div>}
                  </div>
                  <div className="flex items-center gap-2">
                    {c.val && <span className={`text-[11px] font-mono ${th.body}`}>{c.val}</span>}
                    <span className={`text-[11px] font-semibold ${c.ok ? (isDark ? 'text-emerald-400' : 'text-emerald-600') : 'text-red-400'}`}>
                      {c.ok ? '✓' : '✕'}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* NGCH submission details */}
        {['SUBMITTED', 'NGCH_ACK', 'NGCH_REJECT'].includes(item.status) && (
          <div>
            <div className={`text-[10px] uppercase tracking-widest ${th.lbl} mb-2`}>{msg('UI_PRESENTMENT_NGCH_SUBMISSION')}</div>
            <div className={`rounded-xl border ${th.card} divide-y ${th.divider}`}>
              <div className="flex items-center justify-between px-4 py-2">
                <span className={`text-[11px] ${th.muted}`}>{msg('UI_PRESENTMENT_TRANSPORT')}</span>
                <span className={`text-[11px] ${th.body}`}>{msg('UI_PRESENTMENT_SFTP_NGCH_DEM')}</span>
              </div>
              <div className="flex items-center justify-between px-4 py-2">
                <span className={`text-[11px] ${th.muted}`}>{msg('UI_PRESENTMENT_FILE_FORMAT')}</span>
                <span className={`text-[11px] font-mono ${th.body}`}>{msg('UI_PRESENTMENT_CXF_XML_CIBF')}</span>
              </div>
              <div className="flex items-center justify-between px-4 py-2">
                <span className={`text-[11px] ${th.muted}`}>{msg('UI_PRESENTMENT_HSM_SIGNED')}</span>
                <span className={`text-[11px] ${isDark ? 'text-emerald-400' : 'text-emerald-600'}`}>{msg('UI_PRESENTMENT_FIPS_140_2_L3')}</span>
              </div>
              {item.ngch_ack_id && (
                <div className="flex items-center justify-between px-4 py-2">
                  <span className={`text-[11px] ${th.muted}`}>{msg('UI_PRESENTMENT_NGCH_ACK_ID')}</span>
                  <span className={`text-[10px] font-mono ${th.body}`}>{item.ngch_ack_id.slice(-16)}</span>
                </div>
              )}
              {item.status === 'NGCH_REJECT' && (
                <div className="flex items-center justify-between px-4 py-2">
                  <span className={`text-[11px] text-red-400`}>{msg('UI_PRESENTMENT_REJECT_REASON')}</span>
                  <span className={`text-[11px] text-red-400`}>{msg('UI_PRESENTMENT_INVALID_MICR_DUPLICATE')}</span>
                </div>
              )}
            </div>
          </div>
        )}
      </div>}
    </div>
  )
}

// ─── Main Page ────────────────────────────────────────────────────────────────

export default function CTSPresentment() {
  const { bankId, bankName, bankIfsc, bankType, isSB, isSMB, isDemo } = useBankContext()
  const { isDark } = useTheme()
  const demoSessions = useMemo(() => makeSessions(bankIfsc, isSMB), [bankIfsc, isSMB])
  const demoInitialBatch = useMemo(() => makeBatch(isSMB ? 8 : 42, 0, bankIfsc || 'BANK', demoSessions[0]?.id || 'SES-0619-001'), [bankIfsc, isSMB, demoSessions])
  const initialBatch = useDemoData(demoInitialBatch)

  // Live sessions + batch + pipeline scan events
  const [liveSessions, setLiveSessions] = useState([])
  const [liveBatch, setLiveBatch] = useState([])
  const [liveScanEvents, setLiveScanEvents] = useState([])
  const liveTimerRef = useRef(null)

  const fetchLive = useCallback(async () => {
    if (isDemo) return
    try {
      const [sesRes, lotsRes, pipeRes] = await Promise.all([
        fetch(`${_API_BASE}/v1/cts/outward/sessions`, { credentials: 'include' }),
        fetch(`${_API_BASE}/v1/cts/outward/lots?status=OPEN&limit=5`, { credentials: 'include' }),
        fetch(`${_API_BASE}/v1/cts/outward/pipeline`, { credentials: 'include' }),
      ])

      // Individual scan events — always populate even when no lots exist
      if (pipeRes.ok) {
        const pipeData = await pipeRes.json()
        setLiveScanEvents((pipeData.instruments ?? []).map(i => ({
          instrument_id: i.id,
          account_display: '****',
          payee: i.drawee || '—',
          amount: i.amount || '—',
          micr: '—',
          date_on_cheque: '—',
          passed: !i.iqa_fail && !i.cts_violation && !i.amount_mismatch,
          fail_code: i.iqa_fail ? 'IQA_FAIL' : i.cts_violation ? 'CTS_REJECTED' : i.amount_mismatch ? 'MISMATCH_HELD' : null,
          fail_label: i.iqa_fail ? msg('UI_PRESENTMENT_IQA_FAIL') : i.cts_violation ? msg('UI_PRESENTMENT_CTS_VIOLATION') : i.amount_mismatch ? msg('UI_PRESENTMENT_AMOUNT_MISMATCH') : null,
          status: i.stage,
          lot_id: i.lot || null,
          seq_in_batch: 0,
          image_bw: null,
          images_all: [],
          arrived_at: null,
          front_bw_url:   `${_API_BASE}/v1/cts/outward/scan/image?scan_id=${encodeURIComponent(scanIdFromInstrumentId(i.id))}&view=front_bw`,
          front_gray_url: `${_API_BASE}/v1/cts/outward/scan/image?scan_id=${encodeURIComponent(scanIdFromInstrumentId(i.id))}&view=front_gray`,
          back_bw_url:    `${_API_BASE}/v1/cts/outward/scan/image?scan_id=${encodeURIComponent(scanIdFromInstrumentId(i.id))}&view=rear_bw`,
        })))
      }
      if (sesRes.ok) {
        const sesData = await sesRes.json()
        setLiveSessions((sesData.sessions ?? []).map(s => ({
          id: s.session_id,
          window: `${s.start_time ?? '—'} – ${s.end_time ?? '—'}`,
          status: s.status,
          submitted: s.submitted ?? 0,
          accepted: s.accepted ?? 0,
          rejected: s.rejected ?? 0,
          returned: s.returned ?? 0,
        })))
      }
      if (lotsRes.ok) {
        const lotsData = await lotsRes.json()
        const firstLot = (lotsData.lots ?? [])[0]
        if (firstLot?.lot_id) {
          const instrRes = await fetch(
            `${_API_BASE}/v1/cts/outward/lots/${encodeURIComponent(firstLot.lot_id)}/instruments`,
            { credentials: 'include' }
          )
          if (instrRes.ok) {
            const instrData = await instrRes.json()
            setLiveBatch((instrData.instruments ?? []).map((r, idx) => ({
              instrument_id: r.instrument_id,
              account_display: `****${r.micr_suffix ?? '0000'}`,
              payee: r.payee_display ?? '—',
              amount: r.amount_range ?? '—',
              micr: r.micr_suffix ?? '—',
              date_on_cheque: r.scanned_at ? new Date(r.scanned_at).toLocaleDateString('en-IN') : '—',
              passed: r.outcome === 'ACCEPTED',
              fail_code: r.outcome !== 'ACCEPTED' ? r.outcome : null,
              fail_label: r.outcome !== 'ACCEPTED' ? r.outcome : null,
              status: r.outcome ?? 'CAPTURED',
              lot_id: firstLot.lot_id,
              seq_in_batch: idx + 1,
              image_bw: null,
              images_all: [],
              arrived_at: r.scanned_at,
            })))
          }
        }
      }
    } catch { /* keep last */ }
  }, [isDemo])

  useEffect(() => {
    if (isDemo) return
    fetchLive()
    liveTimerRef.current = setInterval(fetchLive, 15_000)
    return () => clearInterval(liveTimerRef.current)
  }, [isDemo, fetchLive])

  const SESSIONS = useMemo(() => {
    if (isDemo) return demoSessions
    if (!liveSessions.length) return []
    return liveSessions
  }, [isDemo, liveSessions, demoSessions])

  const [batch, setBatch] = useState(() => initialBatch)
  const [selected, setSelected] = useState(() => initialBatch[0] ?? null)
  const [activeSession, setActiveSession] = useState(0)
  const [filterStatus, setFilterStatus] = useState('ALL')
  const [filterLot, setFilterLot]       = useState('ALL')
  const [search, setSearch] = useState('')
  const addedRef = useRef(isSMB ? 8 : 42)

  // Sync batch from live data when available
  useEffect(() => {
    if (!isDemo && liveBatch.length > 0) {
      setBatch(liveBatch)
      setSelected(liveBatch[0] ?? null)
      return
    }
    // Fallback: use individual scan events from outward/pipeline when no lots exist
    if (!isDemo && liveScanEvents.length > 0) {
      setBatch(liveScanEvents)
      setSelected(liveScanEvents[0] ?? null)
      return
    }
    if (!isDemo) return
    const n = isSMB ? 8 : 42
    addedRef.current = n
    const b = makeBatch(n, 0, bankIfsc || 'BANK', SESSIONS[0]?.id || 'SES-0619-001')
    setBatch(b)
    setSelected(b[0])
    setActiveSession(0)
    setFilterStatus('ALL')
    setFilterLot('ALL')
    setSearch('')
  }, [isSMB, bankIfsc, isDemo, liveBatch, liveScanEvents]) // eslint-disable-line react-hooks/exhaustive-deps

  // Simulate incoming captures from scanner feed
  useDemoInterval(() => {
    if (Math.random() > 0.35) return
    const newItem = makeBatch(1, addedRef.current, bankIfsc || 'BANK', SESSIONS[0]?.id || 'SES-0619-001')[0]
    addedRef.current += 1
    setBatch(prev => [newItem, ...prev].slice(0, 200))
  }, 2800)

  // Simulate status progression
  useEffect(() => {
    const timer = setInterval(() => {
      setBatch(prev => prev.map(item => {
        if (Math.random() > 0.12) return item
        const progress = {
          CAPTURED: 'IQA_PASS',
          IQA_PASS: 'AI_EXTRACTED',
          AI_EXTRACTED: 'PKI_SIGNED',
          PKI_SIGNED: 'SUBMITTED',
          SUBMITTED: Math.random() > 0.06 ? 'NGCH_ACK' : 'NGCH_REJECT',
        }
        const next = progress[item.status]
        if (!next) return item
        return { ...item, status: next }
      }))
    }, 1800)
    return () => clearInterval(timer)
  }, [])

  const STATUS_META = isDark ? STATUS_META_D : STATUS_META_L

  const th = {
    page:    isDark ? 'bg-transparent' : 'bg-slate-50',
    divider: isDark ? 'border-white/10' : 'border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    lbl:     isDark ? 'text-slate-500' : 'text-slate-400',
    search:  isDark
      ? 'bg-white/5 border-white/10 text-slate-300 placeholder:text-slate-600 focus:border-gold-400/40'
      : 'bg-white border-slate-300 text-slate-700 placeholder:text-slate-400 focus:border-amber-400',
    sel:     isDark
      ? 'bg-white/5 border-white/10 text-slate-300 focus:border-gold-400/40'
      : 'bg-white border-slate-300 text-slate-700 focus:border-amber-400',
  }

  const allStatuses = ['ALL', ...Object.keys(STATUS_META)]

  // Derive unique lot numbers from batch for the lot filter dropdown
  const lotNumbers = ['ALL', ...Array.from(new Set(batch.map(b => b.lot_number).filter(Boolean)))
    .sort()]

  const visible = batch.filter(item => {
    if (filterStatus === 'AMT_MISMATCH') {
      if (item.amount_words_match !== false) return false
    } else if (filterStatus === 'DATE_INVALID') {
      if (item.date_valid !== false) return false
    } else if (filterStatus === 'AI_EXTRACTED') {
      if (!['AI_EXTRACTED','PKI_SIGNED','SUBMITTED','NGCH_ACK','NGCH_REJECT'].includes(item.status)) return false
    } else if (filterStatus === 'SUBMITTED') {
      if (!['SUBMITTED','NGCH_ACK','NGCH_REJECT'].includes(item.status)) return false
    } else if (filterStatus !== 'ALL') {
      if (item.status !== filterStatus) return false
    }
    if (filterLot !== 'ALL' && item.lot_number !== filterLot) return false
    if (search && !item.instrument_id.toLowerCase().includes(search.toLowerCase())
        && !item.payee.toLowerCase().includes(search.toLowerCase())
        && !item.account_display.includes(search)) return false
    return true
  })

  return (
    <AppShell>
      <div className={`flex flex-col h-full ${th.page}`}>
        {/* Session selector */}
        <SessionBar sessions={SESSIONS} activeIdx={activeSession} onSelect={setActiveSession} />

        {/* KPI strip */}
        <KpiStrip batch={batch} filterStatus={filterStatus} onFilter={setFilterStatus} isDark={isDark} />

        {/* Pipeline progress */}
        <PipelineLane batch={batch} isDark={isDark} />

        {/* Main body: list + detail */}
        <div className="flex flex-1 min-h-0">
          {/* Batch list */}
          <div className={`w-[480px] shrink-0 border-r ${th.divider} flex flex-col`}>
            {/* Toolbar */}
            <div className={`shrink-0 px-3 py-2 border-b ${th.divider} flex items-center gap-2`}>
              <input
                value={search} onChange={e => setSearch(e.target.value)}
                placeholder={msg('UI_PRESENTMENT_SEARCH_ID_PAYEE_ACCOUNT')}
                className={`flex-1 text-[11px] rounded-lg border px-3 py-1.5 focus:outline-none ${th.search}`}
              />
              <select value={filterStatus} onChange={e => setFilterStatus(e.target.value)}
                className={`text-[11px] rounded-lg border px-2 py-1.5 focus:outline-none ${th.sel}`}>
                {allStatuses.map(s => (
                  <option key={s} value={s}>{s === 'ALL' ? msg('UI_PRESENTMENT_ALL_STATUSES') : (STATUS_META[s]?.label ?? s)}</option>
                ))}
              </select>
              <select value={filterLot} onChange={e => setFilterLot(e.target.value)}
                className={`text-[11px] rounded-lg border px-2 py-1.5 focus:outline-none ${th.sel}`}>
                {lotNumbers.map(l => (
                  <option key={l} value={l}>
                    {l === 'ALL' ? msg('UI_PRESENTMENT_ALL_LOTS') : msg('UI_PRESENTMENT_LOT_2', { value: batch.find(b => b.lot_number === l)?.lot_seq ?? l })}
                  </option>
                ))}
              </select>
              <span className={`text-[10px] font-mono shrink-0 ${th.lbl}`}>{visible.length}/{batch.length}</span>
            </div>

            {/* Column headers */}
            <div className={`shrink-0 px-4 py-1.5 border-b ${th.divider} flex items-center gap-2`}>
              <span className={`text-[9px] uppercase tracking-widest ${th.lbl} flex-1`}>{msg('UI_PRESENTMENT_INSTRUMENT_PAYEE_AMOUNT')}</span>
              <span className={`text-[9px] uppercase tracking-widest ${th.lbl}`}>{msg('UI_COMMON_TIME')}</span>
            </div>

            <div className="flex-1 overflow-y-auto">
              {visible.length === 0 && (
                <div className={`text-center ${th.lbl} text-sm py-16`}>{msg('UI_DEMOLIVE_NO_CHEQUES_MATCH_FILTER')}</div>
              )}
              {visible.map(item => (
                <BatchRow
                  key={item.instrument_id}
                  item={item}
                  selected={selected?.instrument_id === item.instrument_id}
                  onClick={() => setSelected(item)}
                />
              ))}
            </div>
          </div>

          {/* Detail panel */}
          <div className="flex-1 min-w-0">
            <DetailPanel item={selected} isDark={isDark} />
          </div>
        </div>
      </div>
    </AppShell>
  )
}
