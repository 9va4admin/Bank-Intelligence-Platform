/**
 * CTSInwardReviewQueue — Human review working queue for inward instruments.
 *
 * Route: /cts/inward/review-queue  (permission: cts:view_queue)
 * Tier filter: All / Standard / High Value / Very High
 * IET countdown live-ticks every second, turns red ≤ 30 min
 *
 * Claim — locks instrument to this reviewer (demo: local state)
 * Hold  — pauses for branch consultation (IET clock never pauses)
 * Confirm (PAY) — STP confirm
 * Return — return to drawer with CTS reason code
 *
 * Click any card to expand: cheque image + full AI analysis panel
 */
import { csrfHeader } from '../../../shared/api/csrf'
import { BANK_CONFIG } from '../../../shared/config/bank.config'
import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { usePageHeader } from '../../../shared/layout/PageHeaderContext'
import ChequeImageViewer from '../components/ChequeImageViewer'
import { msg } from '../../../shared/messages'
import { INWARD_BUCKETS, bucketLabel } from '../bucketLabels'
import SignatureAdvisory from '../components/SignatureAdvisory'

function _viewerProps(item) {
  return {
    views: [
      { key: 'BFB', label: msg('UI_INWARDREVIEWQUEUE_FRONT_B_W'),  url: null, iqaScore: 0.94 },
      { key: 'BBB', label: msg('UI_INWARDREVIEWQUEUE_BACK_B_W'),   url: null, iqaScore: 0.91 },
      { key: 'BFG', label: msg('UI_INWARDREVIEWQUEUE_FRONT_GRAY'), url: null, iqaScore: 0.89 },
    ],
    fields: {
      payee:           item.payee_name,
      date:            item.cheque_date,
      amount_figures:  item.amount_figures,
      amount_words:    item.amount_words,
      micr:            item.micr_code,
      alterations:     (item.risk_flags ?? []).some(f => f.includes('ALTERATION')),
      drawer_name:     item.drawer_name,
      bank_name:       item.drawee_bank,
      bank_branch:     item.drawee_branch,
      bank_ifsc:       item.branch_ifsc,
      bank_micr:       item.micr_code,
      account_display: item.account_display,
    },
  }
}

// ─── Mock data ────────────────────────────────────────────────────────────────

const TIERS = ['all', 'standard', 'high_value', 'very_high']
const TIER_LABEL = { all: 'All', standard: 'Standard', high_value: 'High Value', very_high: 'Very High' }
const CATEGORIES = ['all', 'CHEQUE', 'DEMAND_DRAFT']
const CATEGORY_LABEL = { all: 'All Instruments', CHEQUE: 'Cheques', DEMAND_DRAFT: 'Demand Drafts' }

// Review buckets: HVC high value, CA corporate, IP institution, LVC low value, FCC frequent customer,
// SIP system-processed (success / reject, held for a reviewer), HR general human review, MISC unallocated.
const BUCKETS = ['all', ...INWARD_BUCKETS]

const _T = (offsetMins) => Math.floor(Date.now() / 1000) + offsetMins * 60

const MOCK_REVIEW_ITEMS = [
  {
    instrument_id: 'INS-20260812-00142', queue_tier: 'high_value', status: 'PENDING',
    claimed_by: null, claimed_by_me: false,
    iet_deadline: _T(38),
    account_display: '0531010123456789',
    amount_display: '₹2,50,000', amount_words: 'Two Lakh Fifty Thousand Only',
    payee_display: 'Mahesh Kumar Sharma', payee_name: 'Mahesh Kumar Sharma',
    drawer_name: 'Rajan Industries Pvt. Ltd.',
    cheque_number: '000142', micr_code: '400026001',
    cheque_date: '10-Aug-2026', branch_ifsc: 'UBIN0530001',
    branch_name: 'Fort Branch, Mumbai',
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Fort Branch, Mumbai',
    date: '10-Aug-2026', payee: 'Mahesh Kumar Sharma',
    amount_figures: '2,50,000', micr: '400026001',
    risk_flags: ['HIGH_VALUE', 'ALTERATION_SUSPECTED'],
    ai_summary: msg('UI_INWARDREVIEWQUEUE_INK_INCONSISTENCY_DETECTED_IN_PAYEE'),
    ai: {
      ocr_confidence: 0.71, ocr_model: 'GOT-OCR2.0',
      signature_score: 0.84, signature_model: 'Siamese-SigNet',
      fraud_score: 0.61, fraud_model: 'XGBoost + LLM',
      alteration_risk: 0.68,
      shap: [
        { feature: msg('UI_INWARDREVIEWQUEUE_INK_INCONSISTENCY_IN_PAYEE_FIELD'), contribution: +0.18 },
        { feature: msg('UI_INWARDREVIEWQUEUE_HIGH_VALUE_2_5L'), contribution: +0.12 },
        { feature: msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MATCH_84'), contribution: -0.06 },
        { feature: msg('UI_INWARDREVIEWQUEUE_ACCOUNT_ACTIVE_NO_STOP_PAYMENT'), contribution: -0.09 },
        { feature: msg('UI_INWARDREVIEWQUEUE_CHEQUE_PRINTED_60_DAYS_AGO'), contribution: +0.04 },
      ],
    },
  },
  {
    instrument_id: 'INS-20260812-00143', queue_tier: 'standard', status: 'PENDING',
    claimed_by: null, claimed_by_me: false,
    iet_deadline: _T(102),
    account_display: '0532020987654321',
    amount_display: '₹45,000', amount_words: 'Forty Five Thousand Only',
    payee_display: 'Priya Nair', payee_name: 'Priya Nair',
    drawer_name: 'Suresh Menon',
    cheque_number: '000143', micr_code: '400026001',
    cheque_date: '11-Aug-2026', branch_ifsc: 'UBIN0530001',
    branch_name: 'Fort Branch, Mumbai',
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Fort Branch, Mumbai',
    date: '11-Aug-2026', payee: 'Priya Nair',
    amount_figures: '45,000', micr: '400026001',
    risk_flags: [],
    ai_summary: null,
    ai: {
      ocr_confidence: 0.97, ocr_model: 'GOT-OCR2.0',
      signature_score: 0.93, signature_model: 'Siamese-SigNet',
      fraud_score: 0.08, fraud_model: 'XGBoost + LLM',
      alteration_risk: 0.04,
      shap: [
        { feature: msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MATCH_93'), contribution: -0.14 },
        { feature: msg('UI_INWARDREVIEWQUEUE_ACCOUNT_IN_GOOD_STANDING'), contribution: -0.10 },
        { feature: msg('UI_INWARDREVIEWQUEUE_STANDARD_VALUE_RANGE'), contribution: -0.05 },
        { feature: msg('UI_INWARDREVIEWQUEUE_OCR_CONFIDENCE_97'), contribution: -0.08 },
      ],
    },
  },
  {
    instrument_id: 'INS-20260812-00144', queue_tier: 'very_high', status: 'PENDING',
    claimed_by: null, claimed_by_me: false,
    iet_deadline: _T(22),
    account_display: '0533030112233445',
    amount_display: '₹1,25,00,000', amount_words: 'One Crore Twenty Five Lakh Only',
    payee_display: 'Apex Infrastructure Ltd.', payee_name: 'Apex Infrastructure Ltd.',
    drawer_name: 'Apex Infrastructure Ltd.',
    cheque_number: '000144', micr_code: '110026001',
    cheque_date: '08-Aug-2026', branch_ifsc: 'UBIN0530002',
    branch_name: 'Connaught Place Branch, New Delhi',
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Connaught Place Branch, Delhi',
    date: '08-Aug-2026', payee: 'Apex Infrastructure Ltd.',
    amount_figures: '1,25,00,000', micr: '110026001',
    risk_flags: ['VERY_HIGH_VALUE', 'STOP_PAYMENT'],
    ai_summary: msg('UI_INWARDREVIEWQUEUE_STOP_PAYMENT_INSTRUCTION_REGISTERED'),
    ai: {
      ocr_confidence: 0.96, ocr_model: 'GOT-OCR2.0',
      signature_score: 0.79, signature_model: 'Siamese-SigNet',
      fraud_score: 0.88, fraud_model: 'XGBoost + LLM',
      alteration_risk: 0.12,
      shap: [
        { feature: msg('UI_INWARDREVIEWQUEUE_STOP_PAYMENT_INSTRUCTION_ACTIVE'), contribution: +0.35 },
        { feature: msg('UI_INWARDREVIEWQUEUE_VERY_HIGH_VALUE_1_CR'), contribution: +0.22 },
        { feature: msg('UI_INWARDREVIEWQUEUE_SIGNATURE_BELOW_80_THRESHOLD'), contribution: +0.10 },
        { feature: msg('UI_INWARDREVIEWQUEUE_SELF_DRAWN_CHEQUE_DRAWER_PAYEE'), contribution: +0.08 },
        { feature: msg('UI_INWARDREVIEWQUEUE_ACCOUNT_ACTIVE'), contribution: -0.05 },
      ],
    },
  },
  {
    instrument_id: 'INS-20260812-00145', queue_tier: 'standard', status: 'PENDING',
    claimed_by: null, claimed_by_me: false,
    iet_deadline: _T(145),
    account_display: '0534040556677889',
    amount_display: '₹12,500', amount_words: 'Twelve Thousand Five Hundred Only',
    payee_display: 'Kavitha Reddy', payee_name: 'Kavitha Reddy',
    drawer_name: 'Srinivas Reddy',
    cheque_number: '000145', micr_code: '500026001',
    cheque_date: '12-Aug-2026', branch_ifsc: 'UBIN0530006',
    branch_name: 'Abids Branch, Hyderabad',
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'Abids Branch, Hyderabad',
    date: '12-Aug-2026', payee: 'Kavitha Reddy',
    amount_figures: '12,500', micr: '500026001',
    risk_flags: [],
    ai_summary: null,
    ai: {
      ocr_confidence: 0.98, ocr_model: 'GOT-OCR2.0',
      signature_score: 0.96, signature_model: 'Siamese-SigNet',
      fraud_score: 0.05, fraud_model: 'XGBoost + LLM',
      alteration_risk: 0.02,
      shap: [
        { feature: msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MATCH_96'), contribution: -0.18 },
        { feature: msg('UI_INWARDREVIEWQUEUE_LOW_VALUE_LOW_RISK'), contribution: -0.12 },
        { feature: msg('UI_INWARDREVIEWQUEUE_NO_ADVERSE_ACCOUNT_HISTORY'), contribution: -0.09 },
      ],
    },
  },
  {
    instrument_id: 'INS-20260812-00146', queue_tier: 'high_value', status: 'PENDING',
    claimed_by: null, claimed_by_me: false,
    iet_deadline: _T(55),
    account_display: '0535050998877661',
    amount_display: '₹8,75,000', amount_words: 'Eight Lakh Seventy Five Thousand Only',
    payee_display: 'Anand Exports Pvt. Ltd.', payee_name: 'Anand Exports Pvt. Ltd.',
    drawer_name: 'Global Trade Finance Co.',
    cheque_number: '000146', micr_code: '560026001',
    cheque_date: '09-Aug-2026', branch_ifsc: 'UBIN0530005',
    branch_name: 'MG Road Branch, Bengaluru',
    drawee_bank: BANK_CONFIG.bank_name, drawee_branch: 'MG Road Branch, Bengaluru',
    date: '09-Aug-2026', payee: 'Anand Exports Pvt. Ltd.',
    amount_figures: '8,75,000', micr: '560026001',
    risk_flags: ['DORMANT_ACCOUNT'],
    ai_summary: msg('UI_INWARDREVIEWQUEUE_DRAWEE_ACCOUNT_DORMANT_FOR_14'),
    ai: {
      ocr_confidence: 0.94, ocr_model: 'GOT-OCR2.0',
      signature_score: 0.88, signature_model: 'Siamese-SigNet',
      fraud_score: 0.44, fraud_model: 'XGBoost + LLM',
      alteration_risk: 0.09,
      shap: [
        { feature: msg('UI_INWARDREVIEWQUEUE_ACCOUNT_DORMANT_14_MONTHS'), contribution: +0.28 },
        { feature: msg('UI_INWARDREVIEWQUEUE_HIGH_VALUE_8_75L'), contribution: +0.14 },
        { feature: msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MATCH_88'), contribution: -0.04 },
        { feature: msg('UI_INWARDREVIEWQUEUE_NO_STOP_PAYMENT'), contribution: -0.07 },
        { feature: msg('UI_INWARDREVIEWQUEUE_PAYEE_IS_A_REGISTERED_COMPANY'), contribution: -0.05 },
      ],
    },
  },
]

const RETURN_REASONS = [
  { code: 'FUNDS_INSUFFICIENT', label: msg('UI_INWARDREVIEWQUEUE_INSUFFICIENT_FUNDS') },
  { code: 'ACCOUNT_CLOSED',    label: msg('UI_INWARDREVIEWQUEUE_ACCOUNT_CLOSED') },
  { code: 'STOP_PAYMENT',      label: msg('UI_INWARDREVIEWQUEUE_STOP_PAYMENT_ISSUED') },
  { code: 'SIGNATURE_DIFFER',  label: msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MISMATCH') },
  { code: 'ALTERATION',        label: msg('UI_INWARDREVIEWQUEUE_ALTERATION_DETECTED') },
  { code: 'ACCOUNT_FROZEN',    label: msg('UI_INWARDREVIEWQUEUE_ACCOUNT_FROZEN') },
  { code: 'STALE_CHEQUE',      label: msg('UI_INWARDREVIEWQUEUE_STALE_CHEQUE_3_MONTHS') },
  { code: 'AMOUNT_MISMATCH',   label: msg('UI_INWARDREVIEWQUEUE_AMOUNT_IN_WORDS_FIGURES_MISMATCH') },
  { code: 'DORMANT_ACCOUNT',   label: msg('UI_INWARDREVIEWQUEUE_DORMANT_ACCOUNT') },
]

// ─── IET countdown ────────────────────────────────────────────────────────────

const _now = () => Date.now() / 1000

function useTickingCountdowns(items) {
  const [remaining, setRemaining] = useState({})
  const ref = useRef(items)
  ref.current = items
  useEffect(() => {
    function recompute() {
      const map = {}
      for (const it of ref.current) map[it.instrument_id] = Math.max(0, it.iet_deadline - _now())
      setRemaining(map)
    }
    recompute()
    const t = setInterval(recompute, 1000)
    return () => clearInterval(t)
  }, [])
  return remaining
}

function fmtCountdown(secs) {
  if (secs <= 0) return 'EXPIRED'
  const h = Math.floor(secs / 3600), m = Math.floor((secs % 3600) / 60), s = Math.floor(secs % 60)
  if (h > 0) return `${h}h ${m}m`
  return `${m}m ${String(s).padStart(2, '0')}s`
}

function ietColor(secs, isDark) {
  if (secs <= 0)        return 'text-red-500 font-bold animate-pulse'
  if (secs <= 30 * 60) return 'text-red-400 font-semibold'
  if (secs <= 60 * 60) return 'text-amber-400'
  return isDark ? 'text-emerald-400' : 'text-emerald-600'
}

// ─── Tier / status badges ─────────────────────────────────────────────────────

const TIER_D = {
  standard:   'bg-slate-700/60 text-slate-300 border-slate-600/40',
  high_value: 'bg-amber-900/50 text-amber-300 border-amber-700/40',
  very_high:  'bg-red-900/50   text-red-300   border-red-700/40',
}
const TIER_L = {
  standard:   'bg-slate-100 text-slate-600 border-slate-300',
  high_value: 'bg-amber-50  text-amber-700 border-amber-200',
  very_high:  'bg-red-50    text-red-700   border-red-200',
}

function BucketBadge({ bucket, origin, isDark }) {
  if (!bucket) return null
  const cls = isDark ? 'border-sky-700/50 bg-sky-900/30 text-sky-300' : 'border-sky-200 bg-sky-50 text-sky-700'
  return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${cls}`}
          title={origin ? msg('CTS_WF_BUCKET_MOVED_TO_MISC', { origin: bucketLabel(origin) }) : undefined}>
      {bucket === 'MISC' && origin ? msg('CTS_WF_BUCKET_MISC_FROM', { bucket: bucketLabel(bucket), origin: bucketLabel(origin) }) : bucketLabel(bucket)}
    </span>
  )
}

function TierBadge({ tier, isDark }) {
  return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${isDark ? TIER_D[tier] : TIER_L[tier]}`}>
      {TIER_LABEL[tier] ?? tier}
    </span>
  )
}

function StatusBadge({ status, claimedBy, isDark }) {
  if (status === 'CLAIMED') return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${isDark ? 'bg-violet-900/40 text-violet-300 border-violet-700/40' : 'bg-violet-50 text-violet-700 border-violet-200'}`}>
     {msg('UI_INWARDREVIEWQUEUE_CLAIMED', { value: (claimedBy ?? '').split('@')[0] })}
    </span>
  )
  if (status === 'CONFIRMED') return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${isDark ? 'bg-emerald-900/40 text-emerald-300 border-emerald-700/40' : 'bg-emerald-50 text-emerald-700 border-emerald-200'}`}>
     {msg('UI_INWARDREVIEWQUEUE_CONFIRMED_PAY')}
    </span>
  )
  if (status === 'RETURNED') return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${isDark ? 'bg-red-900/40 text-red-300 border-red-700/40' : 'bg-red-50 text-red-700 border-red-200'}`}>
     {msg('UI_COMMON_RETURNED')}
    </span>
  )
  if (status === 'ON_HOLD') return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${isDark ? 'bg-amber-900/40 text-amber-300 border-amber-700/40' : 'bg-amber-50 text-amber-700 border-amber-200'}`}>
     {msg('UI_COMMON_ON_HOLD')}
    </span>
  )
  return (
    <span className={`text-xs px-2 py-0.5 rounded border font-medium ${isDark ? 'bg-blue-900/40 text-blue-300 border-blue-700/40' : 'bg-blue-50 text-blue-700 border-blue-200'}`}>
     {msg('UI_COMMON_PENDING')}
    </span>
  )
}

// ─── AI score bar ─────────────────────────────────────────────────────────────

function ScoreBar({ label, value, good = 'high', isDark }) {
  const pct = Math.round(value * 100)
  const isGood = good === 'high' ? pct >= 90 : pct <= 20
  const isMid  = good === 'high' ? pct >= 70 && pct < 90 : pct > 20 && pct <= 50
  const color  = isGood ? 'bg-emerald-500' : isMid ? 'bg-amber-500' : 'bg-red-500'
  return (
    <div>
      <div className="flex justify-between text-[10px] mb-1">
        <span className={isDark ? 'text-slate-400' : 'text-slate-500'}>{label}</span>
        <span className={`font-mono font-semibold ${isGood ? (isDark?'text-emerald-400':'text-emerald-600') : isMid ? 'text-amber-500' : 'text-red-500'}`}>{pct}%</span>
      </div>
      <div className={`h-1.5 rounded-full overflow-hidden ${isDark ? 'bg-white/8' : 'bg-slate-200'}`}>
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

// ─── SHAP row ─────────────────────────────────────────────────────────────────

function ShapRow({ feature, contribution, isDark }) {
  const pct = Math.abs(contribution) * 100 / 0.40  // scale: max ±0.40 = full bar
  const pos = contribution > 0
  return (
    <div className="flex items-center gap-2 text-[11px]">
      <div className="flex-1 text-right">
        {pos ? '' : <span className={isDark ? 'text-slate-300' : 'text-slate-700'}>{feature}</span>}
        {!pos ? '' : null}
      </div>
      <div className="relative flex items-center" style={{ width: 120 }}>
        {pos ? (
          <div className="absolute left-1/2 h-3 rounded-r bg-red-400/70 transition-all" style={{ width: `${(pct/2).toFixed(1)}%`, maxWidth: 58 }} />
        ) : (
          <div className="absolute right-1/2 h-3 rounded-l bg-emerald-400/70 transition-all" style={{ width: `${(pct/2).toFixed(1)}%`, maxWidth: 58 }} />
        )}
        <div className={`absolute inset-x-0 top-1/2 h-px ${isDark ? 'bg-white/15' : 'bg-slate-300'}`} />
      </div>
      <div className="flex-1">
        {pos ? <span className={isDark ? 'text-slate-300' : 'text-slate-700'}>{feature}</span> : ''}
      </div>
    </div>
  )
}

// ─── Expanded AI + Cheque panel ───────────────────────────────────────────────

function ExpandedPanel({ item, isDark }) {
  const ai = item.ai ?? {}
  const th = {
    card:   isDark ? 'bg-navy-950/80 border-white/6' : 'bg-slate-50 border-slate-200',
    label:  isDark ? 'text-slate-500 text-[9px] uppercase tracking-widest' : 'text-slate-400 text-[9px] uppercase tracking-widest',
    val:    isDark ? 'text-slate-200 text-xs' : 'text-slate-800 text-xs',
    sec:    isDark ? 'text-slate-400 text-[10px] font-semibold uppercase tracking-wide mb-2' : 'text-slate-500 text-[10px] font-semibold uppercase tracking-wide mb-2',
  }

  return (
    <div className={`border rounded-xl mt-2 p-4 ${th.card}`}>
      <div className="flex flex-col lg:flex-row gap-5">

        {/* Left: cheque image */}
        <div className="flex-shrink-0" style={{ minWidth: 420, maxWidth: 580 }}>
          <div className={`${th.sec}`}>{msg('UI_INWARDREVIEWQUEUE_CHEQUE_IMAGE')}</div>
          <ChequeImageViewer {..._viewerProps(item)} isDark={isDark} title={item.instrument_id} />
        </div>

        {/* Right: AI analysis */}
        <div className="flex-1 space-y-4 min-w-0">

          {/* AI scores */}
          <div>
            <div className={th.sec}>{msg('UI_INWARDREVIEWQUEUE_AI_ANALYSIS')}</div>
            <div className="space-y-2">
              <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_OCR_CONFIDENCE', { value: ai.ocr_model ?? msg('UI_INWARDREVIEWQUEUE_OCR') })} value={ai.ocr_confidence ?? 0} good="high" isDark={isDark} />
              <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MATCH', { value: ai.signature_model ?? msg('UI_INWARDREVIEWQUEUE_SIGNET') })} value={ai.signature_score ?? 0} good="high" isDark={isDark} />
              <SignatureAdvisory isDark={isDark} />
              <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_FRAUD_SCORE', { value: ai.fraud_model ?? msg('UI_INWARDREVIEWQUEUE_XGBOOST') })} value={ai.fraud_score ?? 0} good="low" isDark={isDark} />
              <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_ALTERATION_RISK')} value={ai.alteration_risk ?? 0} good="low" isDark={isDark} />
            </div>
          </div>

          {/* SHAP */}
          {(ai.shap ?? []).length > 0 && (
            <div>
              <div className={th.sec}>{msg('UI_INWARDREVIEWQUEUE_SHAP_KEY_FACTORS')}</div>
              <div className={`text-[9px] mb-2 flex justify-center gap-4 ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>
                <span className="text-emerald-500">{msg('UI_INWARDREVIEWQUEUE_LOWERS_RISK')}</span>
                <span className="text-red-400">{msg('UI_INWARDREVIEWQUEUE_RAISES_RISK')}</span>
              </div>
              <div className="space-y-1.5">
                {ai.shap.map((s, i) => <ShapRow key={i} {...s} isDark={isDark} />)}
              </div>
            </div>
          )}

          {/* AI narrative */}
          {item.ai_summary && (
            <div className={`text-xs rounded-lg px-3 py-2 border-l-2 border-violet-500 ${isDark ? 'bg-violet-900/20 text-slate-300' : 'bg-violet-50 text-slate-700'}`}>
              <span className={`font-semibold ${isDark ? 'text-violet-300' : 'text-violet-700'}`}>{msg('UI_INWARDREVIEWQUEUE_AI_OBSERVATION')} </span>
              {item.ai_summary}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

// ─── Hold / Return modals ─────────────────────────────────────────────────────

function UnclaimModal({ instrument, onConfirm, onCancel, isDark }) {
  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60',
    modal:   isDark ? 'bg-navy-900 border border-white/10 rounded-2xl p-6 w-full max-w-sm shadow-2xl' : 'bg-white border border-slate-200 rounded-2xl p-6 w-full max-w-sm shadow-2xl',
    heading: isDark ? 'text-base font-semibold text-white' : 'text-base font-semibold text-slate-900',
  }
  return (
    <div className={th.overlay}>
      <div className={th.modal}>
        <h2 className={th.heading}>{msg('UI_INWARDREVIEWQUEUE_RELEASE_CLAIM')}</h2>
        <p className={`text-sm mt-2 mb-5 ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>
          {msg('UI_INWARDREVIEWQUEUE_WILL_RETURN_TO_THE_UNCLAIMED', { instrument_id: instrument.instrument_id })}
        </p>
        <div className="flex gap-2 justify-end">
          <button onClick={onCancel}
            className={`text-sm px-4 py-1.5 rounded-lg border font-medium ${isDark ? 'border-white/10 text-slate-400 hover:bg-white/5' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}>
           {msg('UI_INWARDREVIEWQUEUE_KEEP_CLAIM')}
          </button>
          <button onClick={onConfirm}
            className="text-sm px-4 py-1.5 rounded-lg font-medium bg-slate-600 hover:bg-slate-500 text-white">
           {msg('UI_INWARDREVIEWQUEUE_RELEASE')}
          </button>
        </div>
      </div>
    </div>
  )
}

function HoldModal({ instrument, onConfirm, onCancel, isDark }) {
  const [reason, setReason] = useState('')
  const [email, setEmail] = useState('')
  const [phone, setPhone] = useState('')
  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60',
    modal:   isDark ? 'bg-navy-900 border border-white/10 rounded-2xl p-6 w-full max-w-md shadow-2xl' : 'bg-white border border-slate-200 rounded-2xl p-6 w-full max-w-md shadow-2xl',
    label:   isDark ? 'text-xs font-medium text-slate-400 mb-1 block' : 'text-xs font-medium text-slate-500 mb-1 block',
    input:   isDark ? 'w-full rounded-lg bg-white/5 border border-white/10 text-slate-200 text-sm px-3 py-2 focus:outline-none focus:border-violet-500' : 'w-full rounded-lg bg-white border border-slate-200 text-slate-800 text-sm px-3 py-2 focus:outline-none focus:border-violet-400',
    heading: isDark ? 'text-base font-semibold text-white' : 'text-base font-semibold text-slate-900',
  }
  return (
    <div className={th.overlay}>
      <div className={th.modal}>
        <h2 className={th.heading}>{msg('UI_INWARDREVIEWQUEUE_PLACE_HOLD')}</h2>
        <p className={`text-xs mt-1 mb-4 ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>
          {instrument.instrument_id} — <span className="text-amber-400">{msg('UI_INWARDREVIEWQUEUE_IET_CLOCK_CONTINUES_RUNNING')}</span>
        </p>
        <div className="space-y-3">
          <div>
            <label className={th.label}>{msg('UI_INWARDREVIEWQUEUE_HOLD_REASON')}</label>
            <textarea rows={3} value={reason} onChange={e => setReason(e.target.value)}
              placeholder={msg('UI_INWARDREVIEWQUEUE_DESCRIBE_WHY_BRANCH_CONSULTATION_IS')} className={th.input} />
          </div>
          <div>
            <label className={th.label}>{msg('UI_INWARDREVIEWQUEUE_BRANCH_EMAIL')}</label>
            <input type="email" value={email} onChange={e => setEmail(e.target.value)}
              placeholder="mgr@branch.unionbank.in" className={th.input} />
          </div>
          <div>
            <label className={th.label}>{msg('UI_INWARDREVIEWQUEUE_BRANCH_WHATSAPP_OPTIONAL')}</label>
            <input type="tel" value={phone} onChange={e => setPhone(e.target.value)}
              placeholder="+919876543210" className={th.input} />
          </div>
        </div>
        <div className="flex gap-2 mt-5 justify-end">
          <button onClick={onCancel} className={`text-sm px-4 py-1.5 rounded-lg border font-medium ${isDark ? 'border-white/10 text-slate-400 hover:bg-white/5' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}>{msg('UI_COMMON_CANCEL')}</button>
          <button disabled={!reason.trim() || !email.trim()} onClick={() => onConfirm({ reason, email, phone })}
            className="text-sm px-4 py-1.5 rounded-lg font-medium bg-amber-500 hover:bg-amber-400 text-white disabled:opacity-40">
           {msg('UI_INWARDREVIEWQUEUE_PLACE_HOLD')}
          </button>
        </div>
      </div>
    </div>
  )
}

function ReturnModal({ instrument, onConfirm, onCancel, isDark }) {
  const [reason, setReason] = useState('')
  const th = {
    overlay: 'fixed inset-0 z-50 flex items-center justify-center bg-black/60',
    modal:   isDark ? 'bg-navy-900 border border-white/10 rounded-2xl p-6 w-full max-w-md shadow-2xl' : 'bg-white border border-slate-200 rounded-2xl p-6 w-full max-w-md shadow-2xl',
    label:   isDark ? 'text-xs font-medium text-slate-400 mb-1 block' : 'text-xs font-medium text-slate-500 mb-1 block',
    select:  isDark ? 'w-full rounded-lg bg-white/5 border border-white/10 text-slate-200 text-sm px-3 py-2 focus:outline-none focus:border-red-500' : 'w-full rounded-lg bg-white border border-slate-200 text-slate-800 text-sm px-3 py-2 focus:outline-none focus:border-red-400',
    heading: isDark ? 'text-base font-semibold text-white' : 'text-base font-semibold text-slate-900',
  }
  return (
    <div className={th.overlay}>
      <div className={th.modal}>
        <h2 className={th.heading}>{msg('UI_INWARDREVIEWQUEUE_RETURN_INSTRUMENT')}</h2>
        <p className={`text-xs mt-1 mb-4 ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>
          {msg('UI_INWARDREVIEWQUEUE_WILL_BE_RETURNED_TO_DRAWER', { instrument_id: instrument.instrument_id })}
        </p>
        <div>
          <label className={th.label}>{msg('UI_INWARDREVIEWQUEUE_RETURN_REASON')}</label>
          <select value={reason} onChange={e => setReason(e.target.value)} className={th.select}>
            <option value="">{msg('UI_INWARDREVIEWQUEUE_SELECT_REASON')}</option>
            {RETURN_REASONS.map(r => <option key={r.code} value={r.code}>{r.label}</option>)}
          </select>
        </div>
        <div className="flex gap-2 mt-5 justify-end">
          <button onClick={onCancel} className={`text-sm px-4 py-1.5 rounded-lg border font-medium ${isDark ? 'border-white/10 text-slate-400 hover:bg-white/5' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}>{msg('UI_COMMON_CANCEL')}</button>
          <button disabled={!reason} onClick={() => onConfirm(reason)}
            className="text-sm px-4 py-1.5 rounded-lg font-medium bg-red-600 hover:bg-red-500 text-white disabled:opacity-40">
           {msg('UI_INWARDREVIEWQUEUE_CONFIRM_RETURN')}
          </button>
        </div>
      </div>
    </div>
  )
}

// ─── Page ─────────────────────────────────────────────────────────────────────

// The full account number is asked for only for the item the reviewer has open (each view is audited).
// Until it arrives, or if it is not available, the masked number stays.
function AccountNumber({ item, live }) {
  const { data } = useQuery({
    queryKey: ['cts-review-account', item.instrument_id],
    queryFn: async () => {
      const res = await fetch(`/v1/cts/review/${item.instrument_id}/account`, { credentials: 'include' })
      return res.ok ? res.json() : null
    },
    enabled: live,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  })
  return <>{data?.account_number ?? item.account_display}</>
}

export default function CTSInwardReviewQueue() {
  const { isDark } = useTheme()
  const { bankId, isDemo: isDemoBuild } = useBankContext()
  // VITE_INWARD_LIVE=true: this screen reads the live queue/allocation even in a DEMO build (default: sample data).
  const isDemo = isDemoBuild && import.meta.env.VITE_INWARD_LIVE !== 'true'
  const { setHeader } = usePageHeader?.() ?? {}
  const queryClient = useQueryClient()

  const [tierFilter, setTierFilter]   = useState('all')
  const [categoryFilter, setCategoryFilter] = useState('all')
  const [bucketFilter, setBucketFilter] = useState('all')
  const [expandedId, setExpandedId]   = useState(null)
  const [holdTarget, setHoldTarget]   = useState(null)
  const [returnTarget, setReturnTarget] = useState(null)
  const [toast, setToast]             = useState(null)
  const [focusMode, setFocusMode]     = useState(false)
  const [focusIdx, setFocusIdx]       = useState(0)

  // Demo-mode local state: starts as MOCK_REVIEW_ITEMS, mutations update in-place
  const [demoItems, setDemoItems]     = useState(() => MOCK_REVIEW_ITEMS)
  const [unclaimTarget, setUnclaimTarget] = useState(null)

  useEffect(() => {
    setHeader?.({
      title: msg('UI_INWARDREVIEWQUEUE_INWARD_HUMAN_REVIEW_QUEUE'),
      subtitle: msg('UI_INWARDREVIEWQUEUE_CLAIM_AN_INSTRUMENT_TO_REVIEW'),
    })
  }, [])

  const th = {
    page:    isDark ? 'bg-navy-950'        : 'bg-slate-50',
    card:    isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white'         : 'text-slate-900',
    body:    isDark ? 'text-slate-300'     : 'text-slate-700',
    muted:   isDark ? 'text-slate-400'     : 'text-slate-500',
    faint:   isDark ? 'text-slate-600'     : 'text-slate-400',
    divider: isDark ? 'border-white/8'     : 'border-slate-200',
    tab:     (active) => active
      ? (isDark ? 'bg-white/8 text-white border-white/15' : 'bg-slate-100 text-slate-900 border-slate-300')
      : (isDark ? 'text-slate-400 border-transparent hover:border-white/10 hover:text-slate-300' : 'text-slate-500 border-transparent hover:text-slate-700'),
  }

  const showToast = useCallback((msg, type = 'success') => {
    setToast({ msg, type })
    setTimeout(() => setToast(null), 3500)
  }, [])


  // ── Remote data (non-demo) ──────────────────────────────────────────────────
  const { data, isLoading, isError } = useQuery({
    queryKey: ['cts-review-queue', bankId, tierFilter],
    queryFn: async () => {
      const url = tierFilter === 'all'
        ? `/v1/cts/queue?bank_id=${bankId}`
        : `/v1/cts/queue?bank_id=${bankId}&tier=${tierFilter}`
      const res = await fetch(url, { credentials: 'include' })
      if (!res.ok) throw new Error(msg('UI_INWARDREVIEWQUEUE_FAILED_TO_LOAD_REVIEW_QUEUE'))
      return res.json()
    },
    refetchInterval: 15_000,
    enabled: !isDemo,
    retry: false,
  })

  // The live queue names things differently from the sample rows this screen was built on: map them once here.
  const liveItems = useMemo(() => (data?.items ?? []).map(i => ({
    ...i,
    claimed_by: i.assigned_to ?? null,
    claimed_by_me: !!i.assigned_to_me,
    amount_display: i.amount_display ?? i.amount_range ?? '',
    queue_tier: i.queue_tier ?? (i.bucket === 'HVC' ? 'high_value' : 'standard'),
    risk_flags: i.risk_flags ?? (i.reason ? [i.reason] : []),   // the server gives one reason for review
    status: i.assigned_to ? 'CLAIMED' : (i.status ?? 'PENDING'),   // the screen reads 'CLAIMED' as held
  })), [data])
  const rawItems = isDemo ? demoItems : liveItems
  const items = useMemo(() => {
    let out = tierFilter === 'all' ? rawItems : rawItems.filter(it => it.queue_tier === tierFilter)
    if (categoryFilter !== 'all') {
      out = out.filter(it => (it.instrument_category || 'CHEQUE') === categoryFilter)
    }
    if (bucketFilter !== 'all') {
      out = out.filter(it => it.bucket === bucketFilter)
    }
    return out
  }, [rawItems, tierFilter, categoryFilter, bucketFilter])
  const hasBuckets = rawItems.some(it => it.bucket)
  const remaining = useTickingCountdowns(rawItems)
  const sorted = [...items].sort((a, b) => (remaining[a.instrument_id] ?? 0) - (remaining[b.instrument_id] ?? 0))

  // ── Mutations ───────────────────────────────────────────────────────────────

  function updateDemoItem(instrument_id, patch) {
    setDemoItems(prev => prev.map(it => it.instrument_id === instrument_id ? { ...it, ...patch } : it))
  }

  async function apiPost(url, body) {
    const res = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...csrfHeader() },
      credentials: 'include', body: JSON.stringify(body ?? {}),
    })
    if (!res.ok) { const err = await res.json().catch(() => ({})); throw new Error(err.message ?? `HTTP ${res.status}`) }
    return res.json()
  }

  async function handleClaim(item) {
    if (isDemo) {
      updateDemoItem(item.instrument_id, { status: 'CLAIMED', claimed_by: 'preethi.menon@unionbank.in', claimed_by_me: true })
      setExpandedId(item.instrument_id)
      showToast(msg('UI_INWARDREVIEWQUEUE_CLAIMED_CHEQUE_IMAGE_AND_AI', { instrument_id: item.instrument_id }))
      return
    }
    try {
      await apiPost(`/v1/cts/review/${item.instrument_id}/claim`)
      queryClient.invalidateQueries({ queryKey: ['cts-review-queue', bankId] })
      showToast(msg('UI_INWARDREVIEWQUEUE_CLAIMED_2', { instrument_id: item.instrument_id }))
    } catch (e) { showToast(e.message, 'error') }
  }

  async function handleHoldConfirm({ reason, email, phone }) {
    const item = holdTarget; setHoldTarget(null)
    if (isDemo) {
      updateDemoItem(item.instrument_id, { status: 'ON_HOLD' })
      showToast(msg('UI_INWARDREVIEWQUEUE_HOLD_PLACED_BRANCH_NOTIFIED_AT', { email }))
      return
    }
    try {
      await apiPost(`/v1/cts/holds/${item.instrument_id}`, { hold_reason: reason, iet_deadline: item.iet_deadline, branch_email: email, branch_phone: phone || undefined })
      queryClient.invalidateQueries({ queryKey: ['cts-review-queue', bankId] })
      showToast(msg('UI_INWARDREVIEWQUEUE_HOLD_PLACED_ON', { instrument_id: item.instrument_id }))
    } catch (e) { showToast(e.message, 'error') }
  }

  async function handleUnclaim(item) {
    setUnclaimTarget(null)
    if (isDemo) {
      updateDemoItem(item.instrument_id, { status: 'PENDING', claimed_by: null, claimed_by_me: false })
      showToast(msg('UI_INWARDREVIEWQUEUE_RELEASED_CLAIM_ON_BACK_TO', { instrument_id: item.instrument_id }))
      return
    }
    try {
      const res = await fetch(`/v1/cts/review/${item.instrument_id}/claim`, {
        method: 'DELETE', credentials: 'include', headers: csrfHeader(),
      })
      if (!res.ok) { const err = await res.json().catch(() => ({})); throw new Error(err.message ?? `HTTP ${res.status}`) }
      queryClient.invalidateQueries({ queryKey: ['cts-review-queue', bankId] })
      showToast(msg('UI_INWARDREVIEWQUEUE_RELEASED_CLAIM_ON', { instrument_id: item.instrument_id }))
    } catch (e) { showToast(e.message, 'error') }
  }

  async function handleConfirm(item) {
    if (isDemo) {
      updateDemoItem(item.instrument_id, { status: 'CONFIRMED' })
      setExpandedId(null)
      showToast(msg('UI_INWARDREVIEWQUEUE_CONFIRMED_PAY_FILED_TO_NGCH', { instrument_id: item.instrument_id }))
      return
    }
    try {
      await apiPost(`/v1/cts/review/${item.instrument_id}/decide`, { action: 'CONFIRM', reason: msg('CTS_WF_REVIEW_CONFIRMED_REASON') })
      queryClient.invalidateQueries({ queryKey: ['cts-review-queue', bankId] })
      showToast(msg('UI_INWARDREVIEWQUEUE_CONFIRMED_PAY_2', { instrument_id: item.instrument_id }))
    } catch (e) { showToast(e.message, 'error') }
  }

  async function handleReturnConfirm(returnReason) {
    const item = returnTarget; setReturnTarget(null)
    if (isDemo) {
      updateDemoItem(item.instrument_id, { status: 'RETURNED' })
      setExpandedId(null)
      showToast(msg('UI_INWARDREVIEWQUEUE_RETURNED', { instrument_id: item.instrument_id, returnReason }))
      return
    }
    try {
      await apiPost(`/v1/cts/review/${item.instrument_id}/decide`, { action: 'RETURN', reason: returnReason })
      queryClient.invalidateQueries({ queryKey: ['cts-review-queue', bankId] })
      showToast(msg('UI_INWARDREVIEWQUEUE_RETURNED', { instrument_id: item.instrument_id, returnReason }))
    } catch (e) { showToast(e.message, 'error') }
  }

  // ── Focus mode keyboard shortcuts ───────────────────────────────────────────
  const focusItem = sorted[focusIdx] ?? null

  useEffect(() => {
    if (!focusMode) return
    const handler = (e) => {
      if (['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName)) return
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
        e.preventDefault()
        setFocusIdx(i => Math.min(i + 1, sorted.length - 1))
      }
      if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
        e.preventDefault()
        setFocusIdx(i => Math.max(i - 1, 0))
      }
      if (e.key === 'Escape') setFocusMode(false)
      if (!focusItem || focusItem.status !== 'CLAIMED' || !focusItem.claimed_by_me) return
      if (e.key === 'a' || e.key === 'A') handleConfirm(focusItem)
      if (e.key === 'r' || e.key === 'R') setReturnTarget(focusItem)
      if (e.key === 'h' || e.key === 'H') setHoldTarget(focusItem)
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [focusMode, focusItem, sorted.length])

  // ── Render ──────────────────────────────────────────────────────────────────

  // ── Focus Mode render ────────────────────────────────────────────────────────
  if (focusMode) {
    const item = focusItem
    const secs = item ? (remaining[item.instrument_id] ?? 0) : 0
    const isClaimed = item?.status === 'CLAIMED'
    const isMine    = item?.claimed_by_me
    const isDone    = item?.status === 'CONFIRMED' || item?.status === 'RETURNED'
    const ai = item?.ai ?? {}

    return (
      <AppShell>
        {toast && (
          <div className={`fixed top-4 right-4 z-50 text-sm px-4 py-2 rounded-xl shadow-lg font-medium
            ${toast.type === 'error' ? 'bg-red-600 text-white' : (isDark ? 'bg-emerald-700 text-white' : 'bg-emerald-500 text-white')}`}>
            {toast.msg}
          </div>
        )}
        {holdTarget && <HoldModal instrument={holdTarget} onConfirm={handleHoldConfirm} onCancel={() => setHoldTarget(null)} isDark={isDark} />}
        {returnTarget && <ReturnModal instrument={returnTarget} onConfirm={handleReturnConfirm} onCancel={() => setReturnTarget(null)} isDark={isDark} />}
        {unclaimTarget && <UnclaimModal instrument={unclaimTarget} onConfirm={() => handleUnclaim(unclaimTarget)} onCancel={() => setUnclaimTarget(null)} isDark={isDark} />}

        <div className={`flex-1 flex flex-col overflow-hidden ${isDark ? 'bg-navy-950' : 'bg-slate-50'}`}>

          {/* Focus mode top bar */}
          <div className={`shrink-0 flex items-center justify-between px-5 py-3 border-b ${isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200'}`}>
            <div className="flex items-center gap-4">
              <button onClick={() => setFocusMode(false)}
                className={`flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg border font-medium transition-colors ${isDark ? 'border-white/10 text-slate-400 hover:text-white hover:bg-white/8' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}>
                <span>←</span> {msg('UI_INWARDREVIEWQUEUE_EXIT_FOCUS')}
              </button>
              <div className={`text-xs ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>
                {msg('UI_INWARDREVIEWQUEUE_INSTRUMENTS', { value: focusIdx + 1, count: sorted.length })}
              </div>
            </div>
            <div className="flex items-center gap-3">
              {/* IET */}
              {item && !isDone && (
                <div className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border ${isDark ? 'bg-navy-950 border-white/8' : 'bg-slate-50 border-slate-200'}`}>
                  <span className={`text-[10px] uppercase tracking-wide ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{msg('UI_COMMON_IET')}</span>
                  <span className={`font-mono text-sm font-semibold tabular-nums ${ietColor(secs, isDark)}`}>{fmtCountdown(secs)}</span>
                </div>
              )}
              {/* Prev / Next */}
              <div className="flex gap-1">
                <button onClick={() => setFocusIdx(i => Math.max(i - 1, 0))} disabled={focusIdx === 0}
                  className={`w-8 h-8 rounded-lg border flex items-center justify-center text-sm font-bold transition-colors disabled:opacity-30 ${isDark ? 'border-white/10 text-slate-300 hover:bg-white/8' : 'border-slate-200 text-slate-700 hover:bg-slate-100'}`}>
                  ←
                </button>
                <button onClick={() => setFocusIdx(i => Math.min(i + 1, sorted.length - 1))} disabled={focusIdx >= sorted.length - 1}
                  className={`w-8 h-8 rounded-lg border flex items-center justify-center text-sm font-bold transition-colors disabled:opacity-30 ${isDark ? 'border-white/10 text-slate-300 hover:bg-white/8' : 'border-slate-200 text-slate-700 hover:bg-slate-100'}`}>
                  →
                </button>
              </div>
            </div>
          </div>

          {!item ? (
            <div className={`flex-1 flex items-center justify-center ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{msg('UI_INWARDREVIEWQUEUE_NO_INSTRUMENTS_IN_QUEUE')}</div>
          ) : (
            <div className="flex-1 flex overflow-hidden">
              {/* Left: cheque image + meta */}
              <div className={`flex flex-col w-[52%] border-r overflow-y-auto ${isDark ? 'border-white/8' : 'border-slate-200'}`}>
                <div className="p-5">
                  {/* Instrument header */}
                  <div className="flex items-center gap-2 flex-wrap mb-4">
                    <span className={`font-mono text-sm font-semibold ${isDark ? 'text-white' : 'text-slate-900'}`}>{item.instrument_id}</span>
                    <TierBadge tier={item.queue_tier} isDark={isDark} />
                    {item.instrument_category === 'DEMAND_DRAFT' && (
                      <span className={`text-[10px] px-2 py-0.5 rounded font-medium border ${isDark ? 'bg-violet-900/30 text-violet-300 border-violet-700/40' : 'bg-violet-50 text-violet-700 border-violet-200'}`}>{msg('UI_INWARDREVIEWQUEUE_DD')}</span>
                    )}
                    <StatusBadge status={item.status} claimedBy={item.claimed_by} isDark={isDark} />
                    {(item.risk_flags ?? []).map(f => (
                      <span key={f} className={`text-[10px] px-2 py-0.5 rounded font-medium border ${isDark ? 'bg-red-900/40 text-red-300 border-red-700/40' : 'bg-red-50 text-red-700 border-red-200'}`}>{f}</span>
                    ))}
                  </div>
                  {/* Cheque image */}
                  <ChequeImageViewer {..._viewerProps(item)} isDark={isDark} title={item.instrument_id} />
                  {/* Field grid */}
                  <div className={`mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-xs`}>
                    {[
                      ['Account', <AccountNumber key={item.instrument_id} item={item} live={!isDemo} />],
                      ['Drawee (per CBS)', item.drawee_name ?? '—'],
                      ['Payee', item.payee_display],
                      ['Amount', item.amount_display],
                      ['In Words', item.amount_words],
                      ['Cheque No.', `#${item.cheque_number}`],
                      ['MICR Code', item.micr_code],
                      ['Date', item.cheque_date],
                      ['Branch', item.branch_name],
                    ].map(([label, val]) => (
                      <div key={label}>
                        <div className={`text-[10px] uppercase tracking-wide mb-0.5 ${isDark ? 'text-slate-600' : 'text-slate-400'}`}>{label}</div>
                        <div className={`font-medium ${isDark ? 'text-slate-200' : 'text-slate-800'}`}>{val}</div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Right: AI analysis + actions */}
              <div className="flex flex-col w-[48%] overflow-y-auto">
                <div className="flex-1 p-5 space-y-5">
                  {/* AI scores */}
                  <div>
                    <div className={`text-[10px] font-semibold uppercase tracking-wide mb-3 ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>{msg('UI_INWARDREVIEWQUEUE_AI_ANALYSIS')}</div>
                    <div className="space-y-2.5">
                      <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_OCR_CONFIDENCE', { value: ai.ocr_model ?? msg('UI_INWARDREVIEWQUEUE_OCR') })} value={ai.ocr_confidence ?? 0} good="high" isDark={isDark} />
                      <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_SIGNATURE_MATCH', { value: ai.signature_model ?? msg('UI_INWARDREVIEWQUEUE_SIGNET') })} value={ai.signature_score ?? 0} good="high" isDark={isDark} />
                      <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_FRAUD_SCORE', { value: ai.fraud_model ?? msg('UI_INWARDREVIEWQUEUE_XGBOOST') })} value={ai.fraud_score ?? 0} good="low" isDark={isDark} />
                      <ScoreBar label={msg('UI_INWARDREVIEWQUEUE_ALTERATION_RISK')} value={ai.alteration_risk ?? 0} good="low" isDark={isDark} />
                    </div>
                  </div>

                  {/* SHAP */}
                  {(ai.shap ?? []).length > 0 && (
                    <div>
                      <div className={`text-[10px] font-semibold uppercase tracking-wide mb-2 ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>{msg('UI_INWARDREVIEWQUEUE_SHAP_KEY_FACTORS')}</div>
                      <div className={`text-[9px] mb-2 flex gap-4 ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>
                        <span className="text-emerald-500">{msg('UI_INWARDREVIEWQUEUE_LOWERS_RISK')}</span>
                        <span className="text-red-400">{msg('UI_INWARDREVIEWQUEUE_RAISES_RISK')}</span>
                      </div>
                      <div className="space-y-1.5">
                        {ai.shap.map((s, i) => <ShapRow key={i} {...s} isDark={isDark} />)}
                      </div>
                    </div>
                  )}

                  {/* AI narrative */}
                  {item.ai_summary && (
                    <div className={`text-xs rounded-lg px-3 py-2.5 border-l-2 border-violet-500 ${isDark ? 'bg-violet-900/20 text-slate-300' : 'bg-violet-50 text-slate-700'}`}>
                      <span className={`font-semibold ${isDark ? 'text-violet-300' : 'text-violet-700'}`}>{msg('UI_INWARDREVIEWQUEUE_AI_OBSERVATION')} </span>
                      {item.ai_summary}
                    </div>
                  )}
                </div>

                {/* Action bar — always visible at bottom */}
                <div className={`shrink-0 border-t px-5 py-4 ${isDark ? 'border-white/8 bg-navy-900/50' : 'border-slate-200 bg-white'}`}>
                  {!isClaimed && !isDone && (
                    <div className="space-y-2">
                      <button onClick={() => handleClaim(item)}
                        className="w-full py-2.5 rounded-xl font-semibold text-sm bg-violet-600 hover:bg-violet-500 text-white transition-colors">
                       {msg('UI_INWARDREVIEWQUEUE_CLAIM_REVIEW')}
                      </button>
                    </div>
                  )}
                  {isClaimed && isMine && !isDone && (
                    <div className="space-y-2">
                      <button onClick={() => handleConfirm(item)}
                        className="w-full py-2.5 rounded-xl font-semibold text-sm bg-emerald-600 hover:bg-emerald-500 text-white transition-colors flex items-center justify-center gap-2">
                        <span>{msg('UI_INWARDREVIEWQUEUE_CONFIRM_PAY')}</span>
                        <kbd className="text-[10px] font-mono opacity-70 bg-white/20 px-1.5 py-0.5 rounded">A</kbd>
                      </button>
                      <div className="grid grid-cols-2 gap-2">
                        <button onClick={() => setHoldTarget(item)}
                          className="py-2 rounded-xl font-semibold text-sm bg-amber-600 hover:bg-amber-500 text-white transition-colors flex items-center justify-center gap-1.5">
                         {msg('UI_INWARDREVIEWQUEUE_HOLD')}
                          <kbd className="text-[10px] font-mono opacity-70 bg-white/20 px-1 rounded">H</kbd>
                        </button>
                        <button onClick={() => setReturnTarget(item)}
                          className="py-2 rounded-xl font-semibold text-sm bg-red-700 hover:bg-red-600 text-white transition-colors flex items-center justify-center gap-1.5">
                         {msg('UI_COMMON_RETURN_2')}
                          <kbd className="text-[10px] font-mono opacity-70 bg-white/20 px-1 rounded">R</kbd>
                        </button>
                      </div>
                      <button onClick={() => setUnclaimTarget(item)}
                        className={`w-full py-1.5 rounded-xl text-xs font-medium border transition-colors ${isDark ? 'border-white/10 text-slate-500 hover:text-slate-300 hover:bg-white/5' : 'border-slate-200 text-slate-400 hover:text-slate-600 hover:bg-slate-50'}`}>
                       {msg('UI_INWARDREVIEWQUEUE_RELEASE_CLAIM_RETURN_TO_POOL')}
                      </button>
                      <p className={`text-center text-[10px] ${isDark ? 'text-slate-600' : 'text-slate-400'}`}>
                       {msg('UI_INWARDREVIEWQUEUE_KEYBOARD_A_CONFIRM_R_RETURN')}
                      </p>
                    </div>
                  )}
                  {isClaimed && !isMine && (
                    <p className={`text-center text-xs ${isDark ? 'text-slate-500' : 'text-slate-400'}`}>{msg('UI_INWARDREVIEWQUEUE_LOCKED_BY_ANOTHER_REVIEWER')}</p>
                  )}
                  {isDone && (
                    <div className="flex items-center justify-between">
                      <span className={`text-sm ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>{msg('UI_INWARDREVIEWQUEUE_DECISION_RECORDED')}</span>
                      <button onClick={() => setFocusIdx(i => Math.min(i + 1, sorted.length - 1))}
                        className="text-sm px-4 py-2 rounded-xl bg-violet-600 hover:bg-violet-500 text-white font-medium">
                       {msg('UI_BRANCHMASTER_NEXT')}
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </AppShell>
    )
  }

  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto ${th.page} px-6 py-5 relative`}>

        {toast && (
          <div className={`fixed top-4 right-4 z-50 text-sm px-4 py-2 rounded-xl shadow-lg font-medium
            ${toast.type === 'error' ? 'bg-red-600 text-white' : (isDark ? 'bg-emerald-700 text-white' : 'bg-emerald-500 text-white')}`}>
            {toast.msg}
          </div>
        )}

        {holdTarget && <HoldModal instrument={holdTarget} onConfirm={handleHoldConfirm} onCancel={() => setHoldTarget(null)} isDark={isDark} />}
        {returnTarget && <ReturnModal instrument={returnTarget} onConfirm={handleReturnConfirm} onCancel={() => setReturnTarget(null)} isDark={isDark} />}
        {unclaimTarget && <UnclaimModal instrument={unclaimTarget} onConfirm={() => handleUnclaim(unclaimTarget)} onCancel={() => setUnclaimTarget(null)} isDark={isDark} />}

        {/* Header */}
        <div className="flex items-center justify-between flex-wrap gap-3 mb-5">
          <div>
            <h1 className={`text-lg font-semibold ${th.heading}`}>{msg('UI_INWARDREVIEWQUEUE_INWARD_HUMAN_REVIEW_QUEUE_2', { bank_name: BANK_CONFIG.bank_name })}</h1>
            <p className={`text-xs mt-0.5 ${th.muted}`}>
              {isLoading ? msg('UI_COMMON_LOADING') : msg('UI_INWARDREVIEWQUEUE_INSTRUMENT_CLICK_ANY_ROW_TO', { count: items.length, value: items.length !== 1 ? 's' : '' })}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {sorted.length > 0 && (
              <button
                onClick={() => { setFocusIdx(0); setFocusMode(true) }}
                className={`text-xs px-3 py-1.5 rounded-lg border font-medium transition-colors ${isDark ? 'border-violet-700/50 bg-violet-900/20 text-violet-300 hover:bg-violet-900/40' : 'border-violet-300 bg-violet-50 text-violet-700 hover:bg-violet-100'}`}
              >
               {msg('UI_INWARDREVIEWQUEUE_FOCUS_MODE')}
              </button>
            )}
            <div className={`text-xs px-3 py-1 rounded-full border ${isDark ? 'border-amber-700/40 bg-amber-900/30 text-amber-300' : 'border-amber-200 bg-amber-50 text-amber-700'}`}>
             {msg('UI_INWARDREVIEWQUEUE_IET_BREACH_RATE_MUST_BE')}
            </div>
          </div>
        </div>

        {/* Tier filter tabs */}
        <div className={`flex gap-1 mb-2 border-b ${th.divider}`}>
          {TIERS.map(t => (
            <button key={t} onClick={() => setTierFilter(t)}
              className={`text-xs px-3 py-2 border-b-2 -mb-px font-medium transition-colors ${th.tab(tierFilter === t)}`}>
              {TIER_LABEL[t]}
            </button>
          ))}
        </div>

        {/* Instrument category filter tabs — CHEQUE vs DEMAND_DRAFT */}
        <div className={`flex gap-1 mb-5 border-b ${th.divider}`}>
          {CATEGORIES.map(c => (
            <button key={c} onClick={() => setCategoryFilter(c)}
              className={`text-xs px-3 py-2 border-b-2 -mb-px font-medium transition-colors ${th.tab(categoryFilter === c)}`}>
              {CATEGORY_LABEL[c]}
            </button>
          ))}
        </div>

        {/* Bucket filter — shown once the bank has bucket routing on (items then carry a bucket) */}
        {hasBuckets && (
          <div className={`flex gap-1 mb-5 flex-wrap`}>
            {BUCKETS.map(b => (
              <button key={b} onClick={() => setBucketFilter(b)}
                className={`text-xs px-2.5 py-1 rounded-full border transition-colors ${
                  bucketFilter === b
                    ? (isDark ? 'border-sky-500 text-sky-300 bg-sky-900/30' : 'border-sky-500 text-sky-700 bg-sky-50')
                    : (isDark ? 'border-white/10 text-slate-400 hover:bg-white/5' : 'border-slate-200 text-slate-500 hover:bg-slate-50')}`}>
                {b === 'all' ? msg('CTS_WF_BUCKET_ALL') : bucketLabel(b)}
              </button>
            ))}
          </div>
        )}

        {isLoading && <div className={`text-center py-16 ${th.muted}`}>{msg('UI_INWARDREVIEWQUEUE_LOADING_QUEUE')}</div>}
        {isError && <div className="text-center py-16 text-amber-400/70">{msg('UI_COMMON_BACKEND_NOT_REACHABLE_RETRYING_EVERY')}</div>}
        {!isLoading && !isError && items.length === 0 && (
          <div className={`text-center py-16 ${th.muted}`}>{msg('UI_INWARDREVIEWQUEUE_NO_INSTRUMENTS_IN_THIS_TIER')}</div>
        )}

        {/* Instrument rows */}
        {!isLoading && !isError && sorted.length > 0 && (
          <div className="space-y-3">
            {sorted.map(item => {
              const secs = remaining[item.instrument_id] ?? 0
              const isExpanded = expandedId === item.instrument_id
              const isClaimed  = item.status === 'CLAIMED'
              const isDone     = item.status === 'CONFIRMED' || item.status === 'RETURNED'

              return (
                <div key={item.instrument_id}>
                  {/* Card header — always visible */}
                  <div
                    onClick={() => setExpandedId(isExpanded ? null : item.instrument_id)}
                    className={`rounded-xl border p-4 cursor-pointer transition-colors ${th.card}
                      ${secs <= 30 * 60 && secs > 0 && !isDone ? (isDark ? 'border-red-800/50' : 'border-red-200') : ''}
                      ${isExpanded ? (isDark ? 'rounded-b-none border-b-0' : 'rounded-b-none border-b-0') : ''}
                      ${isDark ? 'hover:bg-white/2' : 'hover:bg-slate-50'}`}
                  >
                    {/* Top row */}
                    <div className="flex items-start justify-between gap-4 flex-wrap">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className={`font-mono text-sm font-semibold ${th.heading}`}>{item.instrument_id}</span>
                        <TierBadge tier={item.queue_tier} isDark={isDark} />
                        <BucketBadge bucket={item.bucket} origin={item.origin_bucket} isDark={isDark} />
                        <StatusBadge status={item.status} claimedBy={item.claimed_by} isDark={isDark} />
                      </div>
                      <div className="flex items-center gap-3">
                        <div className="flex items-center gap-1.5">
                          <span className={`text-xs ${th.muted}`}>{msg('UI_COMMON_IET')}</span>
                          <span className={`font-mono text-sm tabular-nums ${isDone ? th.muted : ietColor(secs, isDark)}`}>
                            {isDone ? '—' : fmtCountdown(secs)}
                          </span>
                        </div>
                        <span className={`text-xs ${isDark ? 'text-slate-600' : 'text-slate-400'}`}>{isExpanded ? '▲' : '▼'}</span>
                      </div>
                    </div>

                    {/* Summary details */}
                    <div className={`mt-3 grid grid-cols-2 sm:grid-cols-4 gap-x-4 gap-y-2 text-xs ${th.muted}`}>
                      <div>
                        <div className={`uppercase tracking-wide text-[10px] mb-0.5 ${th.faint}`}>{msg('UI_INWARDREVIEWQUEUE_ACCOUNT_NO')}</div>
                        <div className={`font-mono ${th.body}`}>
                          {isExpanded ? <AccountNumber item={item} live={!isDemo} /> : item.account_display}
                        </div>
                      </div>
                      <div>
                        <div className={`uppercase tracking-wide text-[10px] mb-0.5 ${th.faint}`}>{msg('UI_INWARDREVIEWQUEUE_DRAWEE_PER_CBS')}</div>
                        <div className={th.body}>{item.drawee_name ?? '—'}</div>
                      </div>
                      <div>
                        <div className={`uppercase tracking-wide text-[10px] mb-0.5 ${th.faint}`}>{msg('CTS_OUT_CUSTODY_COL_PAYEE')}</div>
                        <div className={th.body}>{item.payee_display}</div>
                      </div>
                      <div>
                        <div className={`uppercase tracking-wide text-[10px] mb-0.5 ${th.faint}`}>{msg('CTS_OUT_CUSTODY_COL_AMOUNT')}</div>
                        <div className={`font-semibold ${isDark ? 'text-emerald-400' : 'text-emerald-700'}`}>{item.amount_display}</div>
                      </div>
                      <div>
                        <div className={`uppercase tracking-wide text-[10px] mb-0.5 ${th.faint}`}>{msg('UI_INWARDREVIEWQUEUE_BRANCH_CHEQUE_NO')}</div>
                        <div className={th.body}>{item.branch_name} · #{item.cheque_number}</div>
                      </div>
                    </div>

                    {/* Risk flags */}
                    {(item.risk_flags ?? []).length > 0 && (
                      <div className="mt-2.5 flex gap-1.5 flex-wrap">
                        {item.risk_flags.map(f => (
                          <span key={f} className={`text-[10px] px-2 py-0.5 rounded font-medium border ${isDark ? 'bg-red-900/40 text-red-300 border-red-700/40' : 'bg-red-50 text-red-700 border-red-200'}`}>{f}</span>
                        ))}
                      </div>
                    )}

                    {/* Action buttons — only when not done */}
                    {!isDone && (
                      <div className="mt-3 flex gap-2 flex-wrap" onClick={e => e.stopPropagation()}>
                        {!isClaimed && (
                          <button onClick={() => handleClaim(item)}
                            className={`text-xs px-3 py-1.5 rounded-lg font-medium transition-colors ${isDark ? 'bg-violet-600 hover:bg-violet-500 text-white' : 'bg-violet-600 hover:bg-violet-700 text-white'}`}>
                           {msg('UI_INWARDREVIEWQUEUE_CLAIM_REVIEW')}
                          </button>
                        )}
                        {isClaimed && item.claimed_by_me && (
                          <>
                            <button onClick={() => setHoldTarget(item)}
                              className="text-xs px-3 py-1.5 rounded-lg font-medium bg-amber-600 hover:bg-amber-500 text-white">
                             {msg('UI_INWARDREVIEWQUEUE_HOLD')}
                            </button>
                            <button onClick={() => handleConfirm(item)}
                              className="text-xs px-3 py-1.5 rounded-lg font-medium bg-emerald-600 hover:bg-emerald-500 text-white">
                             {msg('UI_INWARDREVIEWQUEUE_CONFIRM_PAY')}
                            </button>
                            <button onClick={() => setReturnTarget(item)}
                              className="text-xs px-3 py-1.5 rounded-lg font-medium bg-red-700 hover:bg-red-600 text-white">
                             {msg('UI_COMMON_RETURN_2')}
                            </button>
                            <button onClick={() => setUnclaimTarget(item)}
                              className={`text-xs px-3 py-1.5 rounded-lg font-medium border transition-colors ${isDark ? 'border-white/10 text-slate-500 hover:text-slate-300 hover:bg-white/5' : 'border-slate-200 text-slate-400 hover:text-slate-600'}`}>
                             {msg('UI_INWARDREVIEWQUEUE_RELEASE')}
                            </button>
                          </>
                        )}
                        {isClaimed && !item.claimed_by_me && (
                          <span className={`text-xs ${th.muted}`}>{msg('UI_INWARDREVIEWQUEUE_LOCKED_BY_ANOTHER_REVIEWER')}</span>
                        )}
                        {item.status === 'ON_HOLD' && (
                          <span className={`text-xs ${isDark ? 'text-amber-400' : 'text-amber-600'}`}>{msg('UI_INWARDREVIEWQUEUE_ON_HOLD_RELEASE_FROM_HOLD')}</span>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Expanded panel: cheque image + AI */}
                  {isExpanded && <ExpandedPanel item={item} isDark={isDark} />}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </AppShell>
  )
}
