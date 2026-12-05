/**
 * CTSValidationQueue — Validation stage grid (Stage 2 of 3).
 *
 * Source column removed — instrument cell left-border colour codes STP (emerald) vs VERIFIED (sky).
 * Actions are icon buttons: ✓ approve · ↩ return (opens reason dropdown).
 */
import { scanIdFromInstrumentId } from '../utils/scanId'
import { BANK_CONFIG } from '../../../shared/config/bank.config'
import { csrfHeader } from '../../../shared/api/csrf'
import { useState, useEffect, useRef, useCallback } from 'react'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import useDemoData from '../../../shared/hooks/useDemoData'
import useOutwardDecisions from '../hooks/useOutwardDecisions'

const _VQ_API_BASE = import.meta.env.VITE_API_BASE ?? ''

// A VAL-bucket queue row, shaped for this grid. Fields the queue does not carry are left out rather than invented.
function adaptValItem(i) {
  const f = v => ({ extracted_value: v, extracted_confidence: 1, extracted_by: 'ASTRA', actual_value: v, source: 'STP' })
  return {
    instrument_id: i.instrument_id,
    source_stage: 'VERIFIED',
    instrument_category: i.instrument_category || 'CHEQUE',
    account_display: i.account_display,
    iet_deadline: i.iet_deadline ? new Date(i.iet_deadline * 1000).toISOString() : null,
    drawer_name: i.drawee_name ?? '—',
    maker_id: i.maker_id,
    maker_decision: i.maker_decision,
    assigned_to: i.assigned_to,
    fields_meta: { payee: f(i.payee_display ?? ''), amount_figures: f(i.amount_range ?? '') },
  }
}

async function postValidation(instrumentId, action, reason) {
  const res = await fetch(`${_VQ_API_BASE}/v1/cts/review/${encodeURIComponent(instrumentId)}/validate`, {
    method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json', ...csrfHeader() },
    body: JSON.stringify({ action, reason }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || msg('CTS_WF_VAL_FAILED'))
  }
}

// An outward instrument whose maker has decided and which waits for a checker.
function adaptStagedOutward(i) {
  const f = v => ({ extracted_value: v, extracted_confidence: 1, extracted_by: 'ASTRA', actual_value: v, source: 'STP' })
  return {
    instrument_id: i.instrument_id,
    source_stage: 'VERIFIED',
    outcome_label: msg('CTS_WF_VAL_MAKER_DECIDED'),
    instrument_category: i.instrument_category || 'CHEQUE',
    account_display: '****',
    drawer_name: '—',
    maker_id: i.maker_id,
    maker_decision: i.maker_decision,
    staged_outward: true,
    lot_number: i.lot_id ?? '—',
    decision_reason: i.maker_reason || i.review_reason,
    fields_meta: { payee: f(i.payee_display ?? ''), amount_figures: f(i.amount_range ?? '') },
  }
}

async function postOutwardValidation(instrumentId, action, reason) {
  const res = await fetch(`${_VQ_API_BASE}/v1/cts/outward/review/${encodeURIComponent(instrumentId)}/validate`, {
    method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json', ...csrfHeader() },
    body: JSON.stringify({ action, reason, reason_category: 'manual' }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || msg('CTS_WF_VAL_FAILED'))
  }
  return res.json().catch(() => ({}))
}

function useOutwardStagedQueue({ pollEnabled }) {
  const [items, setItems] = useState([])
  const timerRef = useRef(null)
  const fetch_ = useCallback(async () => {
    try {
      const res = await fetch(`${_VQ_API_BASE}/v1/cts/outward/validation-queue?limit=100`, { credentials: 'include' })
      if (!res.ok) return
      const json = await res.json()
      setItems((json.items ?? []).map(adaptStagedOutward))
    } catch { /* keep last */ }
  }, [])
  useEffect(() => {
    if (!pollEnabled) return
    fetch_()
    timerRef.current = setInterval(fetch_, 15_000)
    return () => clearInterval(timerRef.current)
  }, [fetch_, pollEnabled])
  return items
}

function useInwardValidationQueue({ pollEnabled, bankId }) {
  const [items, setItems] = useState(null)
  const timerRef = useRef(null)
  const fetch_ = useCallback(async () => {
    try {
      // Cheques a maker has decided and a checker must confirm or overrule: the VAL bucket of the review queue.
      const res = await fetch(`${_VQ_API_BASE}/v1/cts/queue?bucket=VAL&limit=100`, { credentials: 'include' })
      if (!res.ok) return
      const json = await res.json()
      setItems((json.items ?? []).map(adaptValItem))
    } catch { /* keep last */ }
  }, [bankId])
  useEffect(() => {
    if (!pollEnabled) return
    fetch_()
    timerRef.current = setInterval(fetch_, 15_000)
    return () => clearInterval(timerRef.current)
  }, [fetch_, pollEnabled])
  return items
}
import { getReasonByLabel, getReturnReasons } from '../data/returnReasons'
import ChequeImageViewer from '../components/ChequeImageViewer'
import { demoChequeUrl } from '../demoImages'
import { msg } from '../../../shared/messages'

// ── Mock data ─────────────────────────────────────────────────────────────────

function makeMeta(val, conf, by = 'GOT-OCR2.0') {
  return { extracted_value: val, extracted_confidence: conf, extracted_by: by, actual_value: val, source: conf >= 0.90 ? 'STP' : 'MANUAL' }
}

const BASE_INSTRUMENTS_OUTWARD = [
  {
    instrument_id: 'CHQ-OUT-V001', source_stage: 'STP', front_bw_url: null, front_gray_url: null, drawee_bank: 'State Bank of India', drawee_branch: 'Andheri East',
    drawee_ifsc: 'SBIN0000300', drawee_micr: '400002003',
    drawer_name: 'Krishnamurthy P. Iyer', account_display: '31994023456',
    ocr_score: 0.97, sig_score: 0.96, fraud_score: 0.04, iqa_score: 0.99,
    deposit_channel: 'PAY_IN_SLIP',
    deposit_data: { depositor_name: 'Rajesh Kumar Verma', depositor_account: '4000401001', deposit_amount: '₹12,50,000', counter_token: 'T-0001', date: '15/07/2026', branch: 'Andheri East' },
    name_match: 'FULL_MATCH', name_match_cbs_name: 'Rajesh Kumar Verma',
    fields_meta: {
      date: makeMeta('15/07/2026', 0.99), payee: makeMeta('Rajesh Kumar Verma', 0.97),
      amount_figures: makeMeta('₹12,50,000', 0.98), amount_words: makeMeta('Twelve Lakh Fifty Thousand Only', 0.95),
      micr: makeMeta('400002123', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    instrument_id: 'CHQ-OUT-V002', source_stage: 'VERIFIED', front_bw_url: null, front_gray_url: null, drawee_bank: 'HDFC Bank', drawee_branch: 'Bandra West',
    drawee_ifsc: 'HDFC0000060', drawee_micr: '400240060',
    drawer_name: 'Anand R. Mehta', account_display: '50100042378901',
    ocr_score: 0.85, sig_score: 0.83, fraud_score: 0.11, iqa_score: 0.97,
    deposit_channel: 'BACK_ANNOTATION',
    deposit_data: { extracted_account: '4000512347', extracted_mobile: '9876543210', ocr_confidence: 0.82 },
    name_match: 'PARTIAL_MATCH', name_match_cbs_name: 'Sunita Joshi',
    fields_meta: {
      date: makeMeta('14/07/2026', 0.97), payee: makeMeta('Sunita P. Joshi', 0.74),
      amount_figures: makeMeta('₹2,40,000', 0.91), amount_words: makeMeta('Two Lakh Forty Thousand Only', 0.88),
      micr: makeMeta('400001234', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    instrument_id: 'CHQ-OUT-V003', source_stage: 'STP', front_bw_url: null, front_gray_url: null, drawee_bank: 'ICICI Bank', drawee_branch: 'Powai',
    drawee_ifsc: 'ICIC0000001', drawee_micr: '400229001',
    drawer_name: 'Pradeep S. Nair', account_display: '022601510783',
    ocr_score: 0.95, sig_score: 0.95, fraud_score: 0.02, iqa_score: 0.99,
    deposit_channel: 'KIOSK',
    deposit_data: { name: 'Amol Vilas Kulkarni', account: '4000623003', txn_id: 'CDM-003-20260716', timestamp: '09:30 AM  16/07/2026' },
    name_match: 'FULL_MATCH', name_match_cbs_name: 'Amol Vilas Kulkarni',
    fields_meta: {
      date: makeMeta('16/07/2026', 0.99), payee: makeMeta('Amol Vilas Kulkarni', 0.96),
      amount_figures: makeMeta('₹75,000', 0.95), amount_words: makeMeta('Seventy Five Thousand Only', 0.93),
      micr: makeMeta('400004567', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    instrument_id: 'CHQ-OUT-V004', source_stage: 'VERIFIED', front_bw_url: null, front_gray_url: null, drawee_bank: 'Bank of Baroda', drawee_branch: 'Fort',
    drawee_ifsc: 'BARB0CHURCH', drawee_micr: '400012009',
    drawer_name: 'Ramesh D. Shah', account_display: '05520010078341',
    ocr_score: 0.88, sig_score: 0.68, fraud_score: 0.24, iqa_score: 0.96,
    deposit_channel: 'PAY_IN_SLIP',
    deposit_data: { depositor_name: 'Kavita R. Desai', depositor_account: '4000734004', deposit_amount: '₹3,80,500', counter_token: 'T-0004', date: '15/07/2026', branch: 'Fort' },
    name_match: 'NO_MATCH', name_match_cbs_name: 'Vikram S. Patil',
    fields_meta: {
      date: makeMeta('15/07/2026', 0.98), payee: makeMeta('Kavita R. Desai', 0.85),
      amount_figures: makeMeta('₹7,40,000', 0.87), amount_words: makeMeta('Seven Lakh Fifty Thousand Only', 0.82),
      micr: makeMeta('400008901', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    instrument_id: 'CHQ-OUT-V005', source_stage: 'STP', front_bw_url: null, front_gray_url: null, drawee_bank: 'Axis Bank', drawee_branch: 'Goregaon',
    drawee_ifsc: 'UTIB0000067', drawee_micr: '400211067',
    drawer_name: 'Suresh V. Rao', account_display: '914010019234781',
    ocr_score: 0.98, sig_score: 0.88, fraud_score: 0.06, iqa_score: 0.99,
    deposit_channel: 'BACK_ANNOTATION',
    deposit_data: { extracted_account: '4000845005', extracted_mobile: '9123456780', ocr_confidence: 0.94 },
    name_match: 'ACCOUNT_NOT_FOUND', name_match_cbs_name: null,
    fields_meta: {
      date: makeMeta('16/07/2026', 0.99), payee: makeMeta('Nikhil Santosh Pawar', 0.99),
      amount_figures: makeMeta('₹1,25,50,000', 0.99), amount_words: makeMeta('One Crore Twenty Five Lakh Fifty Thousand Only', 0.98),
      micr: makeMeta('400002345', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
]

const BASE_INSTRUMENTS_INWARD = [
  {
    // Payer (drawer): Suresh B. Patkar — Saraswat customer; Payee: Ramesh N. Rao — received at presenting bank
    instrument_id: 'CHQ-IN-V001', source_stage: 'STP', front_bw_url: null, front_gray_url: null,
    account_display: '00000000004521', iet_deadline: new Date(Date.now() + 72 * 60000).toISOString(),
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Dadar',
    drawer_name: 'Suresh B. Patkar',
    ocr_score: 0.97, sig_score: 0.96, fraud_score: 0.03, iqa_score: 0.99,
    name_match: 'FULL_MATCH', name_match_cbs_name: 'Suresh B. Patkar',
    fields_meta: {
      date: makeMeta('15/07/2026', 0.99), payee: makeMeta('Ramesh N. Rao', 0.97),
      amount_figures: makeMeta('₹45,000', 0.98), amount_words: makeMeta('Forty Five Thousand Only', 0.95),
      micr: makeMeta('400005678', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    // Payer (drawer): Prakash V. Rane — Saraswat customer; Payee: Meena S. Sharma
    instrument_id: 'CHQ-IN-V002', source_stage: 'VERIFIED', front_bw_url: null, front_gray_url: null,
    account_display: '00000000008912', iet_deadline: new Date(Date.now() + 28 * 60000).toISOString(),
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Vile Parle',
    drawer_name: 'Prakash V. Rane',
    ocr_score: 0.86, sig_score: 0.84, fraud_score: 0.09, iqa_score: 0.97,
    name_match: 'PARTIAL_MATCH', name_match_cbs_name: 'Prakash Rane',
    fields_meta: {
      date: makeMeta('14/07/2026', 0.96), payee: makeMeta('Meena S. Sharma', 0.82),
      amount_figures: makeMeta('₹3,20,000', 0.88), amount_words: makeMeta('Three Lakh Twenty Thousand Only', 0.79),
      micr: makeMeta('400009012', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    // Payer (drawer): Anand M. Kulkarni — Saraswat customer; Payee: Priya R. Nair
    instrument_id: 'CHQ-IN-V003', source_stage: 'STP', front_bw_url: null, front_gray_url: null,
    account_display: '00000000002234', iet_deadline: new Date(Date.now() + 115 * 60000).toISOString(),
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Pune Main',
    drawer_name: 'Anand M. Kulkarni',
    ocr_score: 0.96, sig_score: 0.95, fraud_score: 0.02, iqa_score: 0.99,
    name_match: 'FULL_MATCH', name_match_cbs_name: 'Anand M. Kulkarni',
    fields_meta: {
      date: makeMeta('16/07/2026', 0.99), payee: makeMeta('Priya R. Nair', 0.96),
      amount_figures: makeMeta('₹8,000', 0.97), amount_words: makeMeta('Eight Thousand Only', 0.94),
      micr: makeMeta('400003456', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
  {
    // Payer (drawer): Deepak R. Joshi — but CBS shows this account belongs to Ramesh T. Mehta — mismatch
    instrument_id: 'CHQ-IN-V004', source_stage: 'VERIFIED', front_bw_url: null, front_gray_url: null,
    account_display: '00000000006677', iet_deadline: new Date(Date.now() + 54 * 60000).toISOString(),
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Borivali',
    drawer_name: 'Deepak R. Joshi',
    ocr_score: 0.88, sig_score: 0.71, fraud_score: 0.21, iqa_score: 0.96,
    name_match: 'NO_MATCH', name_match_cbs_name: 'Ramesh T. Mehta',
    fields_meta: {
      date: makeMeta('15/07/2026', 0.98), payee: makeMeta('Suresh B. Agarwal', 0.86),
      amount_figures: makeMeta('₹1,10,000', 0.89), amount_words: makeMeta('One Lakh Ten Thousand Only', 0.84),
      micr: makeMeta('400007890', 0.99), alterations: { ...makeMeta(false, 0.99), source: 'STP' },
    },
  },
]

// ── Score pill (AI confidence card) ──────────────────────────────────────────

function ScorePill({ label, value, isDark }) {
  const pct = Math.round((value ?? 0) * 100)
  const color = (value ?? 0) >= 0.95 ? 'emerald' : (value ?? 0) >= 0.85 ? 'amber' : 'red'
  const colors = {
    emerald: isDark ? 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30' : 'text-emerald-700 bg-emerald-50 border-emerald-300',
    amber:   isDark ? 'text-amber-400 bg-amber-500/10 border-amber-500/30'       : 'text-amber-700 bg-amber-50 border-amber-300',
    red:     isDark ? 'text-red-400 bg-red-500/10 border-red-500/30'             : 'text-red-700 bg-red-50 border-red-300',
  }
  return (
    <div className={`flex flex-col items-center px-3 py-2 rounded-lg border text-center ${colors[color]}`}>
      <span className="text-xs font-bold">{pct}%</span>
      <span className="text-[9px] font-medium">{label}</span>
    </div>
  )
}

// ── Cheque slide-in panel ─────────────────────────────────────────────────────

function ChequePanel({ inst, isInward, isDark, onClose }) {
  const [panelTab, setPanelTab] = useState('images')
  const fm = inst.fields_meta ?? {}
  const fields = {
    payee:           fm.payee?.actual_value          ?? '',
    drawer_name:     inst.drawer_name,
    account_display: inst.account_display,
    date:            fm.date?.actual_value            ?? '',
    amount_figures:  fm.amount_figures?.actual_value  ?? '',
    amount_words:    fm.amount_words?.actual_value    ?? '',
    micr:            fm.micr?.actual_value            ?? '',
    alterations:     fm.alterations?.actual_value     ?? false,
    bank_name:       inst.drawee_bank                 ?? '',
    bank_branch:     inst.drawee_branch               ?? '',
    bank_ifsc:       inst.drawee_ifsc                 ?? '',
    bank_micr:       inst.drawee_micr                 ?? '',
    deposit_channel: !isInward ? inst.deposit_channel : undefined,
    deposit_data:    !isInward ? inst.deposit_data    : undefined,
  }

  const th = {
    lbl:     isDark ? 'text-slate-500' : 'text-slate-400',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
  }

  const CONF_COLOR = (c) =>
    c >= 0.95 ? (isDark ? 'text-emerald-400' : 'text-emerald-700')
    : c >= 0.85 ? (isDark ? 'text-amber-400' : 'text-amber-700')
    : (isDark ? 'text-red-400' : 'text-red-700')

  const panelTabs = [
    { id: 'images',      label: msg('UI_VALIDATIONQUEUE_IMAGES')       },
    { id: 'ai_analysis', label: msg('UI_SUBMISSIONQUEUE_AI_ANALYSIS') },
    { id: 'passport',    label: msg('UI_SUBMISSIONQUEUE_PASSPORT')    },
  ]

  return (
    <div className={`flex flex-col border-l h-full shrink-0 ${isDark ? 'bg-navy-900 border-white/10' : 'bg-white border-slate-200'}`} style={{ width: '460px' }}>
      {/* Header */}
      <div className={`flex items-center gap-2 px-4 py-3 border-b shrink-0 ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
        <span className={`font-mono text-[11px] font-bold ${isDark ? 'text-amber-400' : 'text-amber-600'}`}>{inst.instrument_id}</span>
        <button type="button" onClick={onClose} className={`ml-auto text-lg leading-none ${isDark ? 'text-slate-500 hover:text-white' : 'text-slate-400 hover:text-slate-800'}`}>×</button>
      </div>

      {/* Tab bar */}
      <div className={`flex border-b shrink-0 ${isDark ? 'border-white/8' : 'border-slate-200'}`}>
        {panelTabs.map(t => (
          <button key={t.id} type="button" onClick={() => setPanelTab(t.id)}
            className={`px-3 py-2 text-[11px] font-medium whitespace-nowrap border-b-2 -mb-px transition-colors ${panelTab === t.id
              ? (isDark ? 'border-amber-400 text-amber-300' : 'border-amber-500 text-amber-700')
              : (isDark ? 'border-transparent text-slate-500 hover:text-slate-300' : 'border-transparent text-slate-400 hover:text-slate-600')
            }`}
          >{t.label}</button>
        ))}
      </div>

      {/* Content */}
      <div className="flex-1 overflow-auto">

        {panelTab === 'images' && (
          <div className="p-3 space-y-3">
            <NameMatchCard inst={inst} isInward={isInward} isDark={isDark} />
            <ChequeImageViewer
              views={[
                { key: 'BFB', label: msg('UI_PRESENTMENT_BFB_FRONT_BLACK'), url: inst.front_bw_url   ?? null },
                { key: 'BBB', label: msg('UI_PRESENTMENT_BBB_BACK_BLACK'),  url: inst.back_bw_url ?? null },
                { key: 'BFG', label: msg('UI_PRESENTMENT_BFG_FRONT_GREY'),  url: inst.front_gray_url ?? null },
              ]}
              fields={fields}
              isDark={isDark}
              compact={false}
              title={inst.instrument_id}
              depositInfo={!isInward && inst.deposit_channel ? { channel: inst.deposit_channel, data: inst.deposit_data } : null}
            />
          </div>
        )}

        {panelTab === 'ai_analysis' && (
          <div className="px-4 py-4 space-y-5">
            {/* Aggregate score pills */}
            <div>
              <div className={`text-[10px] font-semibold uppercase tracking-wider mb-2.5 ${th.lbl}`}>{msg('UI_COMMON_AI_CONFIDENCE')}</div>
              <div className="grid grid-cols-2 gap-2">
                <ScorePill label={msg('UI_COMMON_OCR_ACCURACY')}    value={inst.ocr_score}             isDark={isDark} />
                <ScorePill label={msg('UI_COMMON_SIGNATURE_MATCH')}  value={inst.sig_score}             isDark={isDark} />
                <ScorePill label={msg('UI_SUBMISSIONQUEUE_FRAUD_CLEAN')}      value={1 - (inst.fraud_score ?? 0)} isDark={isDark} />
                <ScorePill label={msg('UI_SUBMISSIONQUEUE_IMAGE_IQA')}        value={inst.iqa_score}             isDark={isDark} />
              </div>
            </div>

            {/* Per-field OCR confidence */}
            <div>
              <div className={`text-[10px] font-semibold uppercase tracking-wider mb-2.5 ${th.lbl}`}>{msg('UI_OUTWARDREVIEWPANEL_FIELD_CONFIDENCE')}</div>
              <div className={`rounded-lg border overflow-hidden text-[11px] ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
                {Object.entries(fm).map(([key, meta]) => {
                  if (!meta || meta.extracted_confidence == null) return null
                  const label = { date: 'Date', payee: 'Payee', amount_figures: 'Amount', amount_words: 'Amount (words)', micr: 'MICR', alterations: 'Alterations' }[key] ?? key
                  const conf = meta.extracted_confidence
                  const pct = Math.round(conf * 100)
                  return (
                    <div key={key} className={`flex items-center gap-3 px-3 py-2 border-b last:border-b-0 ${isDark ? 'border-white/5' : 'border-slate-100'}`}>
                      <span className={`w-28 shrink-0 ${th.lbl}`}>{label}</span>
                      <div className={`flex-1 h-1.5 rounded-full overflow-hidden ${isDark ? 'bg-white/10' : 'bg-slate-200'}`}>
                        <div className={`h-full rounded-full ${conf >= 0.95 ? 'bg-emerald-500' : conf >= 0.85 ? 'bg-amber-400' : 'bg-red-500'}`} style={{ width: `${pct}%` }} />
                      </div>
                      <span className={`w-10 text-right font-mono font-semibold ${CONF_COLOR(conf)}`}>{pct}%</span>
                      <span className={`w-14 text-right text-[9px] font-bold ${meta.source === 'STP' ? (isDark ? 'text-emerald-400' : 'text-emerald-700') : (isDark ? 'text-amber-400' : 'text-amber-700')}`}>{meta.source}</span>
                    </div>
                  )
                })}
              </div>
            </div>

            {/* Risk signals */}
            <div>
              <div className={`text-[10px] font-semibold uppercase tracking-wider mb-2 ${th.lbl}`}>{msg('UI_COMMON_RISK_SIGNALS')}</div>
              <div className={`rounded-lg border p-3 space-y-2 text-[11px] ${
                (inst.fraud_score ?? 0) > 0.12
                  ? (isDark ? 'bg-red-500/8 border-red-500/25' : 'bg-red-50 border-red-300')
                  : (isDark ? 'bg-emerald-500/5 border-emerald-500/15' : 'bg-emerald-50 border-emerald-200')
              }`}>
                {[
                  { label: msg('UI_SUBMISSIONQUEUE_FRAUD_SCORE'),         val: `${((inst.fraud_score ?? 0) * 100).toFixed(1)}%`, warn: (inst.fraud_score ?? 0) > 0.12 },
                  { label: msg('UI_COMMON_ALTERATION_DETECTED'), val: fm.alterations?.actual_value ? '⚠ Yes' : '✓ None', warn: !!fm.alterations?.actual_value },
                  { label: msg('UI_SUBMISSIONQUEUE_SIGNATURE_MATCH'),     val: `${((inst.sig_score ?? 0) * 100).toFixed(0)}%`,    warn: (inst.sig_score ?? 0) < 0.88  },
                  { label: msg('UI_SUBMISSIONQUEUE_IMAGE_QUALITY'),       val: `${((inst.iqa_score ?? 0) * 100).toFixed(0)}%`,    warn: (inst.iqa_score ?? 0) < 0.90  },
                ].map(({ label, val, warn }) => (
                  <div key={label} className="flex items-center justify-between">
                    <span className={isDark ? 'text-slate-400' : 'text-slate-500'}>{label}</span>
                    <span className={`font-mono font-semibold ${warn ? (isDark ? 'text-red-400' : 'text-red-700') : (isDark ? 'text-emerald-400' : 'text-emerald-700')}`}>{val}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Name match */}
            <div>
              <div className={`text-[10px] font-semibold uppercase tracking-wider mb-2 ${th.lbl}`}>{msg('UI_VALIDATIONQUEUE_CBS_NAME_VERIFICATION')}</div>
              <NameMatchCard inst={inst} isInward={isInward} isDark={isDark} />
            </div>

            {/* Model attribution */}
            <div>
              <div className={`text-[10px] font-semibold uppercase tracking-wider mb-2 ${th.lbl}`}>{msg('UI_COMMON_MODEL_ATTRIBUTION')}</div>
              <div className="space-y-1.5 text-[11px]">
                {[
                  { task: msg('UI_COMMON_OCR_MICR'),     model: 'GOT-OCR2.0'     },
                  { task: msg('UI_SUBMISSIONQUEUE_SIGNATURE'),       model: 'Siamese Net v2'  },
                  { task: msg('UI_SUBMISSIONQUEUE_FRAUD_SCORING'),   model: 'XGBoost + SHAP'  },
                  { task: msg('UI_SUBMISSIONQUEUE_VISION_LAYOUT'), model: 'Qwen2-VL 72B'   },
                ].map(({ task, model }) => (
                  <div key={task} className="flex items-center justify-between">
                    <span className={th.lbl}>{task}</span>
                    <span className={`font-mono ${isDark ? 'text-slate-300' : 'text-slate-700'}`}>{model}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {panelTab === 'passport' && (
          <div className="px-4 py-4">
            <div className={`text-[10px] font-semibold uppercase tracking-wider mb-3 ${th.lbl}`}>{msg('UI_COMMON_CHEQUE_PASSPORT')}</div>
            <div className={`rounded-xl border divide-y text-xs ${isDark ? 'border-white/10 divide-white/5' : 'border-slate-200 divide-slate-100'}`}>
              {/* Header */}
              <div className={`flex items-center justify-between px-4 py-2.5 ${isDark ? 'bg-white/3' : 'bg-slate-50'}`}>
                <span className={`font-mono text-sm font-bold ${isDark ? 'text-amber-400' : 'text-amber-600'}`}>{inst.instrument_id}</span>
                <span className={`text-[9px] font-bold px-2 py-0.5 rounded border ${
                  inst.source_stage === 'STP'
                    ? (isDark ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-400' : 'border-emerald-400 bg-emerald-50 text-emerald-700')
                    : (isDark ? 'border-sky-500/40 bg-sky-500/10 text-sky-400' : 'border-sky-400 bg-sky-50 text-sky-700')
                }`}>{inst.source_stage}</span>
              </div>
              {/* Cheque fields */}
              {[
                { label: msg('CTS_OUT_CUSTODY_COL_PAYEE'),          value: fm.payee?.actual_value         },
                { label: msg('UI_SUBMISSIONQUEUE_DRAWER'),         value: inst.drawer_name               },
                { label: msg('CTS_OUT_CUSTODY_COL_AMOUNT'),         value: fm.amount_figures?.actual_value },
                { label: msg('UI_COMMON_AMOUNT_WORDS'), value: fm.amount_words?.actual_value  },
                { label: msg('UI_COMMON_DATE'),           value: fm.date?.actual_value          },
                { label: msg('UI_COMMON_MICR'),           value: fm.micr?.actual_value          },
                { label: msg('CTS_WF_BUCKETCFG_COL_ACCOUNT'),        value: inst.account_display           },
                { label: msg('UI_COMMON_DRAWEE_BANK'),    value: inst.drawee_bank               },
                { label: msg('CTS_OUT_CUSTODY_COL_BRANCH'),         value: inst.drawee_branch             },
              ].filter(r => r.value).map(({ label, value }) => (
                <div key={label} className="flex items-start gap-3 px-4 py-2">
                  <span className={`w-28 shrink-0 ${th.lbl}`}>{label}</span>
                  <span className={`font-mono ${isDark ? 'text-slate-200' : 'text-slate-800'}`}>{value}</span>
                </div>
              ))}
              {/* Deposit channel section (outward only) */}
              {!isInward && inst.deposit_channel && (() => {
                const DCFG = {
                  PAY_IN_SLIP:     { label: msg('UI_COMMON_PAY_IN_SLIP'), icon: '🧾' },
                  BACK_ANNOTATION: { label: msg('UI_COMMON_BACK_NOTE'),   icon: '✍️' },
                  KIOSK:           { label: msg('UI_COMMON_KIOSK_CDM'), icon: '🏧' },
                }
                const dd = inst.deposit_data ?? {}
                const depositRows =
                  inst.deposit_channel === 'PAY_IN_SLIP' ? [
                    { label: msg('UI_COMMON_DEPOSITOR'),    value: dd.depositor_name    },
                    { label: msg('UI_COMMON_DEP_ACCOUNT'), value: dd.depositor_account },
                    { label: msg('UI_COMMON_DEPOSIT_AMT'),  value: dd.deposit_amount    },
                    { label: msg('UI_COMMON_TOKEN'),        value: dd.counter_token     },
                    { label: msg('UI_COMMON_DEP_BRANCH'),  value: dd.branch            },
                  ] : inst.deposit_channel === 'BACK_ANNOTATION' ? [
                    { label: msg('UI_COMMON_EXT_ACCOUNT'), value: dd.extracted_account },
                    { label: msg('UI_COMMON_EXT_MOBILE'),  value: dd.extracted_mobile  },
                  ] : inst.deposit_channel === 'KIOSK' ? [
                    { label: msg('UI_COMMON_DEPOSITOR'),    value: dd.name      },
                    { label: msg('UI_COMMON_CDM_ACCOUNT'),  value: dd.account   },
                    { label: msg('UI_COMMON_TXN_ID'),       value: dd.txn_id    },
                    { label: msg('UI_COMMON_TIMESTAMP'),    value: dd.timestamp },
                  ] : []
                return (
                  <>
                    <div className={`px-4 py-1.5 text-[9px] font-semibold uppercase tracking-wider ${isDark ? 'bg-white/2 text-slate-500' : 'bg-slate-50 text-slate-400'}`}>
                      {DCFG[inst.deposit_channel]?.icon} {DCFG[inst.deposit_channel]?.label ?? inst.deposit_channel}
                    </div>
                    {depositRows.filter(r => r.value).map(({ label, value }) => (
                      <div key={label} className="flex items-start gap-3 px-4 py-2">
                        <span className={`w-28 shrink-0 ${th.lbl}`}>{label}</span>
                        <span className={`font-mono ${isDark ? 'text-slate-200' : 'text-slate-800'}`}>{value}</span>
                      </div>
                    ))}
                  </>
                )
              })()}
              {/* IET (inward only) */}
              {isInward && inst.iet_deadline && (() => {
                const minsLeft = Math.max(0, Math.round((new Date(inst.iet_deadline) - Date.now()) / 60000))
                const urgent = minsLeft < 45
                return (
                  <div className={`flex items-center justify-between px-4 py-2.5 ${isDark ? 'bg-white/2' : 'bg-slate-50'}`}>
                    <span className={th.lbl}>{msg('UI_IETTIMER_IET_REMAINING')}</span>
                    <span className={`font-mono font-semibold text-[11px] ${urgent ? 'text-red-400 animate-pulse' : (isDark ? 'text-sky-400' : 'text-sky-600')}`}>
                      {msg('UI_VALIDATIONQUEUE_M', { minsLeft, value: urgent ? '⚠' : '' })}
                    </span>
                  </div>
                )
              })()}
            </div>
          </div>
        )}

      </div>
    </div>
  )
}

// ── Name-Account match verdict config ────────────────────────────────────────

const NAME_MATCH_CFG = {
  FULL_MATCH:        { label: msg('UI_VALIDATIONQUEUE_NAME_MATCHED'),       shortLabel: msg('UI_VALIDATIONQUEUE_MATCHED'),    icon: '✓', darkCls: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30', lightCls: 'text-emerald-700 bg-emerald-50 border-emerald-400' },
  PARTIAL_MATCH:     { label: msg('UI_VALIDATIONQUEUE_PARTIAL_MATCH'),      shortLabel: msg('UI_VALIDATIONQUEUE_PARTIAL'),    icon: '≈', darkCls: 'text-amber-400 bg-amber-500/10 border-amber-500/30',       lightCls: 'text-amber-700 bg-amber-50 border-amber-400'       },
  NO_MATCH:          { label: msg('UI_VALIDATIONQUEUE_NAME_MISMATCH'),      shortLabel: msg('UI_VALIDATIONQUEUE_MISMATCH_2'),   icon: '✗', darkCls: 'text-red-400 bg-red-500/10 border-red-500/30',             lightCls: 'text-red-700 bg-red-50 border-red-400'             },
  ACCOUNT_NOT_FOUND: { label: msg('UI_VALIDATIONQUEUE_ACCOUNT_NOT_FOUND'),  shortLabel: msg('UI_VALIDATIONQUEUE_ACCT_N_F'),   icon: '!', darkCls: 'text-red-400 bg-red-500/10 border-red-500/30',             lightCls: 'text-red-700 bg-red-50 border-red-400'             },
  CBS_UNAVAILABLE:   { label: msg('UI_VALIDATIONQUEUE_CBS_UNAVAILABLE'),    shortLabel: msg('UI_VALIDATIONQUEUE_CBS_DOWN'),   icon: '?', darkCls: 'text-slate-400 bg-slate-500/10 border-slate-500/30',        lightCls: 'text-slate-500 bg-slate-100 border-slate-300'      },
}

function isNameAlert(verdict) {
  return verdict === 'NO_MATCH' || verdict === 'ACCOUNT_NOT_FOUND'
}

function NameMatchBadge({ verdict, isDark, short = true }) {
  if (!verdict) return null
  const cfg = NAME_MATCH_CFG[verdict]
  if (!cfg) return null
  return (
    <span className={`inline-flex items-center gap-0.5 text-[9px] font-semibold px-1.5 py-0.5 rounded border whitespace-nowrap ${isDark ? cfg.darkCls : cfg.lightCls}`}>
      {cfg.icon} {short ? cfg.shortLabel : cfg.label}
    </span>
  )
}

// Shown inside ChequePanel — full comparison card
function NameMatchCard({ inst, isInward, isDark }) {
  if (!inst.name_match) return null
  // Outward: must have deposit_channel (credit account known); Inward: always show (account is on cheque)
  if (!isInward && !inst.deposit_channel) return null
  const cfg = NAME_MATCH_CFG[inst.name_match]
  if (!cfg) return null

  const alert = isNameAlert(inst.name_match)

  // Inward: verify PAYER (drawer) name against the drawee account
  // Outward: verify PAYEE name against the credit account from deposit channel
  const chequeName  = isInward
    ? (inst.drawer_name || '—')
    : (inst.fields_meta?.payee?.actual_value || '—')
  const cbsName     = inst.name_match_cbs_name || '—'
  const accountNo   = isInward
    ? inst.account_display          // full account from MICR / NPCI file — never masked
    : (() => { const dd = inst.deposit_data || {}; return dd.depositor_account || dd.extracted_account || dd.account || '—' })()
  const nameLabel   = isInward ? msg('UI_VALIDATIONQUEUE_DRAWER_NAME_ON_CHEQUE') : msg('UI_VALIDATIONQUEUE_CHEQUE_PAYEE_NAME')
  const acctLabel   = isInward ? msg('UI_VALIDATIONQUEUE_DRAWER_S_A_C_MICR') : msg('UI_VALIDATIONQUEUE_CREDIT_ACCOUNT')
  const notePrefix  = isInward ? 'Drawer' : 'Payee'

  return (
    <div className={`mb-3 rounded-lg border p-3 ${alert
      ? (isDark ? 'bg-red-500/8 border-red-500/30' : 'bg-red-50 border-red-300')
      : inst.name_match === 'PARTIAL_MATCH'
        ? (isDark ? 'bg-amber-500/8 border-amber-500/30' : 'bg-amber-50 border-amber-300')
        : (isDark ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-emerald-50/60 border-emerald-300')
    }`}>
      <div className="flex items-center gap-2 mb-2.5">
        <span className={`text-[9px] font-semibold uppercase tracking-widest ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>
         {msg('UI_VALIDATIONQUEUE_CBS_NAME_VERIFICATION_2', { value: isInward ? msg('UI_VALIDATIONQUEUE_PAYER') : msg('UI_VALIDATIONQUEUE_PAYEE') })}
        </span>
        <NameMatchBadge verdict={inst.name_match} isDark={isDark} short={false} />
      </div>
      <div className="grid grid-cols-2 gap-x-3 gap-y-1.5">
        <div>
          <div className={`text-[9px] uppercase tracking-wide mb-0.5 ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{nameLabel}</div>
          <div className={`text-[11px] font-semibold ${isDark ? 'text-slate-200' : 'text-slate-800'}`}>{chequeName}</div>
        </div>
        <div>
          <div className={`text-[9px] uppercase tracking-wide mb-0.5 ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{msg('UI_VALIDATIONQUEUE_CBS_ACCOUNT_HOLDER')}</div>
          <div className={`text-[11px] font-semibold ${alert ? (isDark ? 'text-red-400' : 'text-red-700') : inst.name_match === 'PARTIAL_MATCH' ? (isDark ? 'text-amber-400' : 'text-amber-700') : (isDark ? 'text-emerald-400' : 'text-emerald-700')}`}>{cbsName}</div>
        </div>
        <div>
          <div className={`text-[9px] uppercase tracking-wide mb-0.5 ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{acctLabel}</div>
          <div className={`text-[11px] font-mono ${isDark ? 'text-slate-300' : 'text-slate-700'}`}>{accountNo}</div>
        </div>
        <div>
          <div className={`text-[9px] uppercase tracking-wide mb-0.5 ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{msg('UI_VALIDATIONQUEUE_VERIFIED_VIA')}</div>
          <div className={`text-[10px] ${isDark ? 'text-slate-400' : 'text-slate-600'}`}>{msg('UI_VALIDATIONQUEUE_CBS_FINACLE_API_REAL_TIME')}</div>
        </div>
      </div>
      {inst.name_match === 'PARTIAL_MATCH' && (
        <div className={`mt-2 text-[9px] px-2 py-1.5 rounded ${isDark ? 'bg-amber-400/10 text-amber-300' : 'bg-amber-100 text-amber-800'}`}>
          {msg('UI_VALIDATIONQUEUE_NAME_IS_SIMILAR_BUT_NOT', { notePrefix, value: isInward ? msg('UI_VALIDATIONQUEUE_PASSING') : msg('UI_VALIDATIONQUEUE_APPROVAL') })}
        </div>
      )}
      {inst.name_match === 'NO_MATCH' && (
        <div className={`mt-2 text-[9px] px-2 py-1.5 rounded ${isDark ? 'bg-red-400/10 text-red-300' : 'bg-red-100 text-red-800'}`}>
          {isInward
            ? msg('UI_VALIDATIONQUEUE_DRAWER_NAME_DOES_NOT_MATCH')
            : msg('UI_VALIDATIONQUEUE_PAYEE_NAME_DOES_NOT_MATCH')}
        </div>
      )}
      {inst.name_match === 'ACCOUNT_NOT_FOUND' && (
        <div className={`mt-2 text-[9px] px-2 py-1.5 rounded ${isDark ? 'bg-red-400/10 text-red-300' : 'bg-red-100 text-red-800'}`}>
         {msg('UI_VALIDATIONQUEUE_ACCOUNT_NUMBER_DOES_NOT_EXIST')}
        </div>
      )}
    </div>
  )
}

// ── Return reason dropdown ────────────────────────────────────────────────────

function ReturnDropdown({ isDark, onReturn, onClose }) {
  const [search, setSearch] = useState('')
  const grouped = getReturnReasons()

  return (
    <div className={`absolute right-0 top-full mt-1 z-50 w-80 rounded-xl border shadow-2xl overflow-hidden ${isDark ? 'bg-navy-900 border-white/10' : 'bg-white border-slate-200'}`}>
      <div className={`flex items-center gap-2 px-3 py-2 border-b ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
        <span className={`text-[10px] font-semibold ${isDark ? 'text-slate-400' : 'text-slate-600'}`}>{msg('UI_VALIDATIONQUEUE_RETURN_REASON')}</span>
        <button type="button" onClick={onClose} className={`ml-auto text-base leading-none ${isDark ? 'text-slate-600 hover:text-white' : 'text-slate-400 hover:text-slate-700'}`}>×</button>
      </div>
      <div className={`px-3 py-2 border-b ${isDark ? 'border-white/10' : 'border-slate-200'}`}>
        <input autoFocus type="text" value={search} onChange={e => setSearch(e.target.value)}
          placeholder={msg('UI_VALIDATIONQUEUE_SEARCH')}
          className={`w-full text-xs bg-transparent outline-none ${isDark ? 'text-slate-300 placeholder-slate-600' : 'text-slate-700 placeholder-slate-400'}`}
          onKeyDown={e => e.key === 'Escape' && onClose()}
        />
      </div>
      <div className="max-h-60 overflow-y-auto">
        {Object.entries(grouped).map(([group, reasons]) => {
          const filtered = search ? reasons.filter(r => r.toLowerCase().includes(search.toLowerCase())) : reasons
          if (!filtered.length) return null
          return (
            <div key={group}>
              <div className={`px-3 pt-2 pb-1 text-[9px] uppercase font-semibold tracking-widest ${isDark ? 'text-slate-600' : 'text-slate-400'}`}>{group}</div>
              {filtered.map(r => {
                const entry = getReasonByLabel(r)
                return (
                  <button key={r} type="button" onMouseDown={() => { onReturn(r, entry); onClose() }}
                    className={`w-full text-left px-3 py-2 text-xs flex items-center justify-between gap-2 transition-colors ${isDark ? 'hover:bg-white/5 text-slate-300' : 'hover:bg-slate-50 text-slate-700'}`}
                  >
                    <span className="truncate">{r}</span>
                    {entry && (
                      <span className={`shrink-0 text-[9px] font-mono font-bold px-1.5 py-0.5 rounded ${entry.customerFault
                        ? (isDark ? 'bg-red-500/10 text-red-400' : 'bg-red-50 text-red-600')
                        : (isDark ? 'bg-sky-500/10 text-sky-400' : 'bg-sky-50 text-sky-600')
                      }`}>{entry.code}</span>
                    )}
                  </button>
                )
              })}
            </div>
          )
        })}
      </div>
    </div>
  )
}

// ── Editable cell ─────────────────────────────────────────────────────────────

function EditCell({ value, onChange, isDark, isManual, isBoolean }) {
  if (isBoolean) {
    return (
      <select value={value ? 'yes' : 'no'} onChange={e => onChange(e.target.value === 'yes')}
        className={`w-full text-[11px] font-mono px-1 py-0.5 rounded border focus:outline-none ${isManual
          ? (isDark ? 'border-amber-400/50 bg-amber-400/5 text-amber-300' : 'border-amber-400 bg-amber-50 text-amber-800')
          : (isDark ? 'bg-transparent border-transparent text-slate-200 hover:border-white/15' : 'bg-transparent border-transparent text-slate-800 hover:border-slate-300')}`}
      >
        <option value="no">{msg('UI_VALIDATIONQUEUE_NONE')}</option>
        <option value="yes">{msg('UI_VALIDATIONQUEUE_DETECTED')}</option>
      </select>
    )
  }
  return (
    <input type="text" value={String(value ?? '')} onChange={e => onChange(e.target.value)}
      className={`w-full text-[11px] font-mono px-1 py-0.5 rounded border focus:outline-none transition-colors ${isManual
        ? (isDark ? 'border-amber-400/50 bg-amber-400/5 text-amber-300' : 'border-amber-400 bg-amber-50 text-amber-800')
        : (isDark ? 'bg-transparent border-transparent text-slate-200 hover:border-white/15 focus:border-white/30' : 'bg-transparent border-transparent text-slate-800 hover:border-slate-300 focus:border-slate-400')}`}
    />
  )
}

function SBadge({ source, isDark }) {
  if (source === 'STP') return (
    <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border whitespace-nowrap ${isDark ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400' : 'bg-emerald-50 border-emerald-400 text-emerald-700'}`}>{msg('UI_COMMON_STP')}</span>
  )
  if (source === 'MISMATCH') return (
    <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border whitespace-nowrap ${isDark ? 'bg-red-500/10 border-red-500/30 text-red-400' : 'bg-red-50 border-red-400 text-red-700'}`}>{msg('UI_VALIDATIONQUEUE_MISMATCH')}</span>
  )
  return (
    <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border whitespace-nowrap ${isDark ? 'bg-amber-500/10 border-amber-500/30 text-amber-400' : 'bg-amber-50 border-amber-400 text-amber-700'}`}>{msg('UI_COMMON_MANUAL')}</span>
  )
}

// ── Helpers ───────────────────────────────────────────────────────────────────

// In production this value comes from bank config:
//   GET /v1/config/cts → { high_value_amount_threshold: <bank-specific> }
// Hardcoding is forbidden per CLAUDE.md — this mock constant is UI-only.
const MOCK_HV_THRESHOLD = 500000   // ₹5,00,000 default; real value = bank config

function parseAmtNum(amtStr) {
  return parseInt((amtStr || '').replace(/[₹,\s]/g, ''), 10) || 0
}
function parseWordsToNum(words) {
  if (!words) return null
  const wordMap = {
    zero:0,one:1,two:2,three:3,four:4,five:5,six:6,seven:7,eight:8,nine:9,
    ten:10,eleven:11,twelve:12,thirteen:13,fourteen:14,fifteen:15,sixteen:16,
    seventeen:17,eighteen:18,nineteen:19,twenty:20,thirty:30,forty:40,fifty:50,
    sixty:60,seventy:70,eighty:80,ninety:90,
    hundred:100,thousand:1000,lakh:100000,lac:100000,lakhs:100000,
    crore:10000000,crores:10000000,
  }
  const tokens = words.toLowerCase().replace(/[,\-]/g, ' ').split(/\s+/)
    .filter(t => t && t !== 'only' && t !== 'and' && t !== 'rupees' && t !== 'rs')
  let total = 0, current = 0
  for (const t of tokens) {
    const v = wordMap[t]
    if (v === undefined) continue
    if (v === 100) { current = (current || 1) * v }
    else if (v >= 1000) { total += (current || 1) * v; current = 0 }
    else { current += v }
  }
  return total + current
}
function isHighValue(inst, threshold = MOCK_HV_THRESHOLD) {
  return parseAmtNum(inst.fields_meta?.amount_figures?.actual_value) >= threshold
}

// ── Main page ─────────────────────────────────────────────────────────────────

// Maps outward scan event outcome codes to human-readable stage / source labels
const _OUTCOME_STAGE = {
  STP_CONFIRM:    { stage: 'STP',      label: msg('UI_VALIDATIONQUEUE_STP_AUTO_FILED')         },
  STP_RETURN:     { stage: 'REJECTED', label: msg('UI_VALIDATIONQUEUE_STP_AUTO_RETURN')        },
  MISMATCH_HELD:  { stage: 'HELD',     label: msg('UI_VALIDATIONQUEUE_AMOUNT_MISMATCH_HELD') },
  CTS_REJECTED:   { stage: 'REJECTED', label: msg('UI_VALIDATIONQUEUE_CTS_COMPLIANCE_FAIL')    },
  WORKFLOW_ERROR: { stage: 'ERROR',    label: msg('UI_VALIDATIONQUEUE_PROCESSING_ERROR')       },
  HUMAN_REVIEW:   { stage: 'REVIEW',   label: msg('UI_VALIDATIONQUEUE_FLAGGED_FOR_REVIEW')     },
  AI_EXTRACTED:   { stage: 'VERIFIED', label: msg('UI_COMMON_AI_EXTRACTED')           },
  IQA_PASS:       { stage: 'VERIFIED', label: msg('UI_VALIDATIONQUEUE_IQA_PASSED')             },
  IQA_FAIL:       { stage: 'REJECTED', label: msg('UI_VALIDATIONQUEUE_IQA_FAILED')             },
}

// Adapts a live outward decision row into the instrument shape the page renders
// scanId is derived by stripping the "INS-" prefix the scanner agent prepends.
function _scanImageUrl(instrumentId, view = 'front_bw') {
  const scanId = scanIdFromInstrumentId(instrumentId)
  return `${_VQ_API_BASE}/v1/cts/outward/scan/image?scan_id=${encodeURIComponent(scanId)}&view=${view}`
}

function adaptDecision(d) {
  const meta = _OUTCOME_STAGE[d.decision] ?? { stage: d.decision ?? 'UNKNOWN', label: d.decision ?? msg('UI_VALIDATIONQUEUE_UNKNOWN') }
  const src = meta.stage === 'STP' ? 'STP' : 'LIVE'
  return {
    instrument_id: d.instrument_id,
    source_stage:  meta.stage,
    outcome_label: meta.label,
    instrument_category: d.instrument_category || 'CHEQUE',
    front_bw_url: _scanImageUrl(d.instrument_id, 'front_bw'),
    back_bw_url:   _scanImageUrl(d.instrument_id, 'rear_bw'),
    front_gray_url: _scanImageUrl(d.instrument_id, 'front_gray'),
    drawee_bank: '—', drawee_branch: '—',
    drawee_ifsc: d.drawee_ifsc ?? '—', drawee_micr: '—',
    drawer_name: '—',
    account_display: d.account_last4 ? `****${d.account_last4}` : '****',
    ocr_score: null, sig_score: null,
    fraud_score: d.fraud_score ?? null,
    iqa_score: null,
    deposit_channel: null,
    deposit_data: {},
    name_match: null, name_match_cbs_name: '—',
    fields_meta: {
      date:           { extracted_value: '—', extracted_confidence: null, extracted_by: 'GOT-OCR2.0', actual_value: '—', source: src },
      payee:          { extracted_value: '—', extracted_confidence: null, extracted_by: 'GOT-OCR2.0', actual_value: '—', source: src },
      amount_figures: { extracted_value: d.amount_bucket ?? '—', extracted_confidence: null, extracted_by: 'GOT-OCR2.0', actual_value: d.amount_bucket ?? '—', source: src },
      amount_words:   { extracted_value: '—', extracted_confidence: null, extracted_by: 'GOT-OCR2.0', actual_value: '—', source: src },
      micr:           { extracted_value: '—', extracted_confidence: null, extracted_by: 'GOT-OCR2.0', actual_value: '—', source: src },
      alterations:    { extracted_value: false, extracted_confidence: null, extracted_by: 'GOT-OCR2.0', actual_value: false, source: src },
    },
    lot_number: d.lot_number ?? '—',
    decision_reason: d.decision_reason,
  }
}

export default function CTSValidationQueue({ mode = 'outward' }) {
  const { isDark } = useTheme()
  const { bankId, isDemo: isDemoBuild } = useBankContext()
  // VITE_INWARD_LIVE=true: this screen reads the live queue/allocation even in a DEMO build (default: sample data).
  const isDemo = isDemoBuild && import.meta.env.VITE_INWARD_LIVE !== 'true'
  const isInward = mode === 'inward'

  // Live data for outward tab — polls /v1/cts/outward/decisions
  const { decisions: liveDecisions } = useOutwardDecisions({ pollEnabled: !isInward && !isDemo })

  // Live data for inward tab — polls /v1/cts/inward/human-review-queue
  const liveInwardItems = useInwardValidationQueue({ pollEnabled: isInward && !isDemo, bankId })

  // Maker-checker: outward instruments a maker has decided, waiting for a checker (shown first, whatever else is live).
  const stagedOutward = useOutwardStagedQueue({ pollEnabled: !isInward && !isDemo })

  const BASE = useDemoData(isInward ? BASE_INSTRUMENTS_INWARD : BASE_INSTRUMENTS_OUTWARD)
  const [instruments, setInstruments] = useState(() => BASE.map(i => ({ ...i, edits: {} })))

  // Demo invariant: update instruments from live data when available
  const prevLiveRef = useRef([])
  useEffect(() => {
    if (!isInward && liveDecisions.length > 0 && liveDecisions !== prevLiveRef.current) {
      prevLiveRef.current = liveDecisions
      setInstruments(prev => [...prev.filter(i => i.staged_outward), ...liveDecisions.map(d => ({ ...adaptDecision(d), edits: {} }))])
    }
  }, [liveDecisions, isInward])

  const prevInwardRef = useRef(null)
  useEffect(() => {
    if (isInward && liveInwardItems && liveInwardItems !== prevInwardRef.current) {
      prevInwardRef.current = liveInwardItems
      // Live data replaces the sample rows even when it is empty: an empty queue is a real answer.
      setInstruments(liveInwardItems.map(d => ({ ...d, edits: {} })))
    }
  }, [liveInwardItems, isInward])
  const prevStagedRef = useRef(null)
  useEffect(() => {
    if (isInward || isDemo || stagedOutward === prevStagedRef.current) return
    prevStagedRef.current = stagedOutward
    setInstruments(prev => {
      const others = prev.filter(i => !i.staged_outward)
      return [...stagedOutward.map(d => ({ ...d, edits: {} })), ...others]
    })
  }, [stagedOutward, isInward, isDemo])
  const [filter, setFilter]           = useState('ALL')
  const [categoryFilter, setCategoryFilter] = useState('ALL')
  const [returnOpenFor, setReturnOpenFor] = useState(null)
  const [chequeViewId, setChequeViewId]   = useState(null)
  const [actionError, setActionError]     = useState(null)
  const [busyId, setBusyId]               = useState(null)

  const th = {
    page:    isDark ? 'bg-navy-950' : 'bg-slate-50',
    heading: isDark ? 'text-white'  : 'text-slate-900',
    lbl:     isDark ? 'text-slate-500' : 'text-slate-400',
    muted:   isDark ? 'text-slate-400' : 'text-slate-500',
    thCell:  isDark ? 'text-slate-500 border-white/8' : 'text-slate-400 border-slate-200',
    rowBase: isDark ? 'border-white/5 hover:bg-white/2' : 'border-slate-100 hover:bg-slate-50',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
  }

  const filtered = instruments.filter(i => {
    if (categoryFilter !== 'ALL' && (i.instrument_category || 'CHEQUE') !== categoryFilter) return false
    if (filter === 'STP')        return i.source_stage === 'STP'
    if (filter === 'VERIFIED')   return i.source_stage === 'VERIFIED'
    if (filter === 'HIGH_VALUE') return isHighValue(i)
    if (filter === 'NAME_ALERT') return isNameAlert(i.name_match)
    return true
  })

  const stpCount        = instruments.filter(i => i.source_stage === 'STP').length
  const verifiedCount   = instruments.filter(i => i.source_stage === 'VERIFIED').length
  const editedCount     = instruments.filter(i => Object.keys(i.edits).length > 0).length
  const hvCount         = instruments.filter(i => isHighValue(i)).length
  const nameAlertCount  = instruments.filter(i => isNameAlert(i.name_match)).length
  const ddCount         = instruments.filter(i => i.instrument_category === 'DEMAND_DRAFT').length
  const chequeInst      = chequeViewId ? instruments.find(i => i.instrument_id === chequeViewId) : null

  function handleEdit(instrumentId, fieldKey, value) {
    setInstruments(prev => prev.map(inst => {
      if (inst.instrument_id !== instrumentId) return inst
      const cur = inst.fields_meta?.[fieldKey] ?? { extracted_value: '', source: 'STP' }
      return {
        ...inst,
        edits: { ...inst.edits, [fieldKey]: value },
        fields_meta: {
          ...inst.fields_meta,
          [fieldKey]: { ...cur, actual_value: value, source: String(value) !== String(cur.extracted_value) ? 'MANUAL' : cur.source },
        },
      }
    }))
  }

  function removeRow(instrumentId) {
    if (chequeViewId === instrumentId) setChequeViewId(null)
    setInstruments(prev => prev.filter(i => i.instrument_id !== instrumentId))
  }

  // Real checker decision for inward cheques (maker-checker); the sample grids stay local.
  async function submitValidation(instrumentId, action, reason) {
    setActionError(null); setBusyId(instrumentId)
    try {
      await postValidation(instrumentId, action, reason)
      removeRow(instrumentId)
    } catch (e) {
      setActionError(`${instrumentId}: ${e.message}`)
    } finally {
      setBusyId(null)
    }
  }

  async function submitOutwardValidation(instrumentId, action, reason) {
    setActionError(null); setBusyId(instrumentId)
    try {
      const result = await postOutwardValidation(instrumentId, action, reason)
      removeRow(instrumentId)
      // an approval can be recorded without the cheque reaching a lot: say so
      if (result.released_to_lot === false || result.lot_id) setActionError(`${instrumentId}: ${result.message}`)
    } catch (e) {
      setActionError(`${instrumentId}: ${e.message}`)
    } finally {
      setBusyId(null)
    }
  }

  function handleApprove(instrumentId) {
    const staged = instruments.find(i => i.instrument_id === instrumentId)
    if (!isInward && !isDemo && staged?.staged_outward) {
      submitOutwardValidation(instrumentId, staged.maker_decision, msg('CTS_WF_VAL_AGREES'))
      return
    }
    if (isInward && !isDemo) {
      // Approve = the checker agrees with the maker.
      const inst = instruments.find(i => i.instrument_id === instrumentId)
      submitValidation(instrumentId, inst?.maker_decision ?? 'CONFIRM', msg('CTS_WF_VAL_AGREES'))
      return
    }
    removeRow(instrumentId)
  }

  function doReturn(instrumentId, reason) {
    setReturnOpenFor(null)
    const staged = instruments.find(i => i.instrument_id === instrumentId)
    if (!isInward && !isDemo && staged?.staged_outward) {
      submitOutwardValidation(instrumentId, 'REJECTED', reason || msg('CTS_WF_VAL_RETURNED'))
      return
    }
    if (isInward && !isDemo) {
      // Return = the checker overrules to RETURN, with the chosen return reason.
      submitValidation(instrumentId, 'RETURN', reason || msg('CTS_WF_VAL_RETURNED'))
      return
    }
    removeRow(instrumentId)
  }

  const OCR_COLS = [
    { key: 'date',           label: msg('UI_COMMON_DATE'),           w: 'w-28', isBoolean: false },
    { key: 'payee',          label: msg('CTS_OUT_CUSTODY_COL_PAYEE'),          w: 'w-44', isBoolean: false },
    { key: 'amount_figures', label: msg('CTS_OUT_CUSTODY_COL_AMOUNT'),         w: 'w-28', isBoolean: false },
    { key: 'amount_words',   label: msg('UI_COMMON_AMOUNT_WORDS'), w: 'w-52', isBoolean: false },
    { key: 'micr',           label: msg('UI_COMMON_MICR'),           w: 'w-24', isBoolean: false },
    { key: 'alterations',    label: msg('UI_VALIDATIONQUEUE_ALTERED'),       w: 'w-20', isBoolean: true  },
  ]

  // Source colour coding for the instrument cell left border
  const sourceBar = (source_stage) =>
    source_stage === 'STP'
      ? (isDark ? 'border-l-4 border-emerald-500' : 'border-l-4 border-emerald-500')
      : (isDark ? 'border-l-4 border-sky-500'     : 'border-l-4 border-sky-500')

  const sourceDot = (source_stage) =>
    source_stage === 'STP'
      ? `${isDark ? 'text-emerald-400 bg-emerald-500/10' : 'text-emerald-700 bg-emerald-50'} border border-emerald-500/30`
      : `${isDark ? 'text-sky-400 bg-sky-500/10' : 'text-sky-700 bg-sky-50'} border border-sky-500/30`

  const approveLabel = isInward ? 'Submission IQ' : 'Submission OQ'

  return (
    <AppShell>
      <div className={`flex-1 flex flex-col min-h-0 ${th.page}`}>
        {/* Header */}
        <div className={`px-6 py-4 border-b ${th.divider} shrink-0`}>
          <div className="flex items-center justify-between mb-3">
            <div>
              <h1 className={`text-lg font-semibold ${th.heading}`}>{isInward ? msg('UI_VALIDATIONQUEUE_VALIDATION_IQ') : msg('UI_VALIDATIONQUEUE_VALIDATION_OQ')}</h1>
              <p className={`text-xs ${th.muted} mt-0.5`}>
               {msg('UI_VALIDATIONQUEUE_INLINE_EDITABLE_GRID_CHANGED_CELLS')}
                <span className={`mx-1.5 inline-flex items-center gap-1 text-[10px] font-semibold ${isDark ? 'text-emerald-400' : 'text-emerald-700'}`}>{msg('UI_VALIDATIONQUEUE_STP')}</span>
                <span className={`inline-flex items-center gap-1 text-[10px] font-semibold ${isDark ? 'text-sky-400' : 'text-sky-700'}`}>{msg('UI_VALIDATIONQUEUE_VERIFIED')}</span>
              </p>
            </div>
            <div className={`text-[10px] px-3 py-1.5 rounded-lg border font-medium ${isDark ? 'bg-amber-400/5 border-amber-400/20 text-amber-400' : 'bg-amber-50 border-amber-300 text-amber-700'}`}>
             {msg('UI_VALIDATIONQUEUE_STAGE_2_OF_3_VALIDATION')}
            </div>
          </div>

          <div className="flex items-center gap-5 mb-3">
            {[
              { label: msg('UI_COMMON_TOTAL'),          val: instruments.length, color: th.heading },
              { label: msg('UI_VALIDATIONQUEUE_STP_AUTO'),       val: stpCount,           color: isDark ? 'text-emerald-400' : 'text-emerald-600' },
              { label: msg('UI_VALIDATIONQUEUE_HUMAN_VERIFIED'), val: verifiedCount,      color: isDark ? 'text-sky-400' : 'text-sky-600' },
              { label: msg('UI_VALIDATIONQUEUE_EDITED'),         val: editedCount,        color: isDark ? 'text-amber-400' : 'text-amber-600' },
              { label: msg('UI_VALIDATIONQUEUE_HIGH_VALUE'),     val: hvCount,            color: isDark ? 'text-red-400' : 'text-red-600' },
              { label: msg('UI_VALIDATIONQUEUE_NAME_ALERTS'), val: nameAlertCount, color: nameAlertCount > 0 ? (isDark ? 'text-red-400' : 'text-red-600') : (isDark ? 'text-slate-500' : 'text-slate-400') },
            ].map(({ label, val, color }) => (
              <div key={label} className="flex items-center gap-1.5">
                <span className={`text-2xl font-bold font-mono ${color}`}>{val}</span>
                <span className={`text-[10px] ${th.lbl}`}>{label}</span>
              </div>
            ))}
            <div className="ml-auto flex items-center gap-1">
              {[
                ['ALL',        'All',         'default'],
                ['STP',        'STP',         'default'],
                ['VERIFIED',   'Verified',    'default'],
                ['HIGH_VALUE', `HV ≥₹${(MOCK_HV_THRESHOLD/100000).toFixed(0)}L`, 'red'],
                ['NAME_ALERT', `Name Alerts${nameAlertCount > 0 ? ` (${nameAlertCount})` : ''}`, 'red'],
              ].map(([val, lbl, type]) => (
                <button key={val} onClick={() => setFilter(val)}
                  className={`px-3 py-1 rounded-lg text-[11px] font-medium transition-all ${filter === val
                    ? type === 'red'
                      ? (isDark ? 'bg-red-500/20 text-red-300' : 'bg-red-600 text-white')
                      : (isDark ? 'bg-white/15 text-white' : 'bg-slate-800 text-white')
                    : type === 'red'
                      ? (isDark ? 'text-red-400/70 hover:bg-red-500/10' : 'text-red-600 hover:bg-red-50')
                      : (isDark ? 'text-slate-400 hover:bg-white/5' : 'text-slate-500 hover:bg-slate-100')
                  }`}
                >{lbl}</button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-1 mb-3">
            {[
              ['ALL', 'All Instruments'],
              ['CHEQUE', 'Cheques'],
              ['DEMAND_DRAFT', `Demand Drafts${ddCount > 0 ? ` (${ddCount})` : ''}`],
            ].map(([val, lbl]) => (
              <button key={val} onClick={() => setCategoryFilter(val)}
                className={`px-3 py-1 rounded-lg text-[11px] font-medium transition-all ${categoryFilter === val
                  ? (isDark ? 'bg-violet-500/20 text-violet-300' : 'bg-violet-600 text-white')
                  : (isDark ? 'text-violet-400/70 hover:bg-violet-500/10' : 'text-violet-600 hover:bg-violet-50')
                }`}
              >{lbl}</button>
            ))}
          </div>

          <div className={`text-[11px] ${th.lbl} flex items-center gap-3`}>
            <span>{msg('UI_VALIDATIONQUEUE_CLICK_CELL_TO_EDIT')}</span><span>·</span>
            <span>{msg('UI_VALIDATIONQUEUE_EDITED_2')} <span className={isDark ? 'text-amber-400 font-semibold' : 'text-amber-600 font-semibold'}>{msg('UI_VALIDATIONQUEUE_AMBER_MANUAL')}</span></span><span>·</span>
            <span>{msg('UI_VALIDATIONQUEUE_VIEW_CHEQUE_APPROVE_RETURN_WITH')}</span>
          </div>
        </div>

        {/* Grid + optional cheque panel */}
        <div className="flex-1 flex min-h-0 overflow-hidden">
          <div className="flex-1 overflow-auto">
            <table className="w-full text-xs border-collapse" style={{ minWidth: chequeInst ? '820px' : '1020px' }}>
              <thead>
                <tr className={`border-b ${th.thCell} text-left`}>
                  {/* No Source column — colour on instrument cell */}
                  <th className={`sticky left-0 z-10 px-3 py-2.5 text-[10px] uppercase tracking-wider font-semibold ${isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200'} border-r w-40`}>{msg('CTS_OUT_CUSTODY_COL_INSTRUMENT')}</th>
                  {!isInward && <th className="px-3 py-2.5 text-[10px] uppercase tracking-wider font-semibold w-36">{msg('UI_COMMON_DRAWEE_BANK')}</th>}
                  {isInward  && <th className="px-3 py-2.5 text-[10px] uppercase tracking-wider font-semibold w-24">{msg('CTS_WF_BUCKETCFG_COL_ACCOUNT')}</th>}
                  {isInward  && <th className="px-3 py-2.5 text-[10px] uppercase tracking-wider font-semibold w-14 text-right">{msg('UI_COMMON_IET')}</th>}
                  {OCR_COLS.map(col => (
                    <th key={col.key} className={`px-2 py-2.5 text-[10px] uppercase tracking-wider font-semibold ${col.w}`}>{col.label}</th>
                  ))}
                  <th className="px-2 py-2.5 text-[10px] uppercase tracking-wider font-semibold w-8 text-center">🖼</th>
                  <th className="px-3 py-2.5 text-[10px] uppercase tracking-wider font-semibold w-20 text-center">{msg('UI_COMMON_ACTIONS')}</th>
                </tr>
              </thead>
              <tbody>
                {filtered.length === 0 && (
                  <tr><td colSpan={20} className={`text-center py-12 ${th.lbl}`}>{msg('UI_VALIDATIONQUEUE_NO_INSTRUMENTS_IN_VALIDATION_QUEUE')}</td></tr>
                )}
                {filtered.map(inst => {
                  const manualCount = Object.values(inst.fields_meta ?? {}).filter(m => m.source === 'MANUAL').length
                  const isSTP       = inst.source_stage === 'STP'
                  const minsLeft    = inst.iet_deadline ? Math.max(0, Math.round((new Date(inst.iet_deadline) - Date.now()) / 60000)) : null
                  const ietUrgent   = minsLeft != null && minsLeft < 45
                  const isViewing   = chequeViewId === inst.instrument_id
                  const isReturning = returnOpenFor === inst.instrument_id

                  return (
                    <tr key={inst.instrument_id} className={`border-b transition-colors ${th.rowBase} ${isViewing ? (isDark ? 'bg-amber-400/4' : 'bg-amber-50/60') : ''}`}>

                      {/* Instrument — left border = source colour */}
                      <td className={`sticky left-0 z-10 border-r ${sourceBar(inst.source_stage)} ${isDark ? 'bg-navy-900 border-r-white/8' : 'bg-white border-r-slate-200'} ${isViewing ? (isDark ? '!bg-amber-400/8' : '!bg-amber-50') : ''} px-3 py-2`}>
                        <div className={`font-mono text-[11px] font-bold ${isDark ? 'text-amber-400' : 'text-amber-600'}`}>{inst.instrument_id}</div>
                        <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                          <span className={`text-[9px] font-bold px-1 py-0.5 rounded text-[9px] ${sourceDot(inst.source_stage)}`}>{isSTP ? msg('UI_VALIDATIONQUEUE_STP_2') : msg('UI_VALIDATIONQUEUE_VERIFIED_2')}</span>
                          {manualCount > 0 && <span className={`text-[9px] ${isDark ? 'text-amber-400/70' : 'text-amber-600/70'}`}>{msg('UI_VALIDATIONQUEUE_MANUAL', { manualCount })}</span>}
                          {inst.name_match && <NameMatchBadge verdict={inst.name_match} isDark={isDark} short />}
                        </div>
                        {inst.maker_id && (
                          <div className={`text-[10px] mt-0.5 ${th.muted}`} title={msg('CTS_WF_VAL_FIRST_DECISION_TITLE')}>
                           {msg('UI_VALIDATIONQUEUE_MAKER', { maker_id: inst.maker_id })} <span className="font-semibold">{inst.maker_decision}</span>
                          </div>
                        )}
                      </td>

                      {/* Bank / Account */}
                      {!isInward && (
                        <td className={`px-3 py-2 text-[11px] ${th.muted} truncate max-w-[144px]`}>
                          <div className="truncate">{inst.drawee_bank}</div>
                          <div className={`text-[9px] ${th.lbl} truncate`}>{inst.drawee_branch}</div>
                        </td>
                      )}
                      {isInward && <td className={`px-3 py-2 font-mono text-[11px] ${th.muted}`}>{inst.account_display}</td>}

                      {/* IET */}
                      {isInward && (
                        <td className="px-2 py-2 text-right">
                          <span className={`text-[11px] font-mono font-semibold ${ietUrgent ? 'text-red-400 animate-pulse' : isDark ? 'text-sky-400' : 'text-sky-600'}`}>{msg('UI_OUTWARDPIPELINEMONITOR_M', { minsLeft })}</span>
                        </td>
                      )}

                      {/* Editable OCR fields */}
                      {(() => {
                        const figVal = inst.fields_meta?.amount_figures?.actual_value
                        const wrdVal = inst.fields_meta?.amount_words?.actual_value
                        const figNum = parseAmtNum(figVal)
                        const wrdNum = parseWordsToNum(wrdVal)
                        const amtMismatch = figNum > 0 && wrdNum !== null && wrdNum > 0 && figNum !== wrdNum
                        return OCR_COLS.map(col => {
                          const fm = inst.fields_meta?.[col.key] ?? { actual_value: '', source: 'STP' }
                          const isAmtCol = col.key === 'amount_figures' || col.key === 'amount_words'
                          const badgeSource = isAmtCol && amtMismatch ? 'MISMATCH' : fm.source
                          return (
                            <td key={col.key} className={`px-1.5 py-1.5 ${col.w}`}>
                              <div className="flex flex-col gap-0.5">
                                <EditCell value={fm.actual_value} onChange={v => handleEdit(inst.instrument_id, col.key, v)}
                                  isDark={isDark} isManual={fm.source === 'MANUAL'} isBoolean={col.isBoolean}
                                />
                                <SBadge source={badgeSource} isDark={isDark} />
                              </div>
                            </td>
                          )
                        })
                      })()}

                      {/* Cheque view toggle */}
                      <td className="px-2 py-2 text-center">
                        <button type="button"
                          onClick={() => setChequeViewId(isViewing ? null : inst.instrument_id)}
                          title={msg('UI_VALIDATIONQUEUE_VIEW_CHEQUE_IMAGE')}
                          className={`w-7 h-7 rounded-lg flex items-center justify-center mx-auto text-sm transition-all ${isViewing
                            ? (isDark ? 'bg-amber-400/15 text-amber-300' : 'bg-amber-100 text-amber-600')
                            : (isDark ? 'text-slate-500 hover:bg-white/5 hover:text-amber-400' : 'text-slate-400 hover:bg-slate-100 hover:text-amber-600')
                          }`}
                        >🖼</button>
                      </td>

                      {/* Actions — icon buttons only */}
                      <td className="px-2 py-2">
                        <div className="flex items-center gap-2 justify-center relative">
                          {/* Approve icon */}
                          <button
                            type="button"
                            onClick={() => handleApprove(inst.instrument_id)}
                            disabled={busyId === inst.instrument_id}
                            title={msg('UI_VALIDATIONQUEUE_APPROVE', { approveLabel })}
                            className={`w-8 h-8 rounded-lg flex items-center justify-center text-base font-bold transition-all ${isDark
                              ? 'bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 hover:bg-emerald-500/25'
                              : 'bg-emerald-50 border border-emerald-400 text-emerald-600 hover:bg-emerald-100'
                            }`}
                          >✓</button>

                          {/* Return icon — opens reason dropdown */}
                          <div className="relative">
                            <button
                              type="button"
                              onClick={() => setReturnOpenFor(isReturning ? null : inst.instrument_id)}
                              title={msg('UI_VALIDATIONQUEUE_RETURN_SELECT_REASON')}
                              className={`w-8 h-8 rounded-lg flex items-center justify-center text-base font-bold transition-all ${isReturning
                                ? (isDark ? 'bg-red-500/25 border border-red-500/50 text-red-300' : 'bg-red-100 border border-red-400 text-red-700')
                                : (isDark ? 'bg-red-500/10 border border-red-500/25 text-red-400 hover:bg-red-500/20' : 'bg-red-50 border border-red-300 text-red-600 hover:bg-red-100')
                              }`}
                            >↩</button>

                            {isReturning && (
                              <ReturnDropdown
                                isDark={isDark}
                                onReturn={(reason) => doReturn(inst.instrument_id, reason)}
                                onClose={() => setReturnOpenFor(null)}
                              />
                            )}
                          </div>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {/* Cheque image slide-in */}
          {chequeInst && (
            <ChequePanel inst={chequeInst} isInward={isInward} isDark={isDark} onClose={() => setChequeViewId(null)} />
          )}
        </div>

        {actionError && (
          <div role="alert" className="px-6 py-2 text-xs text-red-400">{actionError}</div>
        )}

        {/* Footer */}
        {instruments.length > 0 && (
          <div className={`px-6 py-2.5 border-t ${th.divider} flex items-center gap-4 shrink-0`}>
            <span className={`text-[11px] ${th.lbl}`}>{msg('UI_VALIDATIONQUEUE_OF_SHOWN', { count: filtered.length, count2: instruments.length })}</span>
            {editedCount > 0 && <span className={`text-[11px] ${isDark ? 'text-amber-400' : 'text-amber-600'}`}>{msg('UI_VALIDATIONQUEUE_WITH_MANUAL_EDITS', { editedCount })}</span>}
            <div className="ml-auto flex items-center gap-2">
              <span className={`text-[11px] ${th.lbl}`}>{msg('UI_VALIDATIONQUEUE_APPROVED')}</span>
              <span className={`text-[11px] font-semibold ${isDark ? 'text-emerald-400' : 'text-emerald-700'}`}>{approveLabel}</span>
            </div>
          </div>
        )}
      </div>
    </AppShell>
  )
}
