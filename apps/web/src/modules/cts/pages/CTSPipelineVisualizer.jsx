import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import AppShell from '../../../shared/layout/AppShell'
import { usePageHeader } from '../../../shared/layout/PageHeaderContext'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import useDemoData from '../../../shared/hooks/useDemoData'
import useDemoInterval from '../../../shared/hooks/useDemoInterval'
import ChequeImageViewer from '../components/ChequeImageViewer'
import { demoChequeUrl } from '../demoImages'
import { msg } from '../../../shared/messages'

// ─── Stage config ──────────────────────────────────────────────────────────────
// bank: 'd' = Drawee Bank (all processing stages) · 'g' = NGCH Gateway
// This visualizer shows the INWARD clearing pipeline (drawee bank role).
// Phase 3 order: Vision FIRST (early tamper discard), OCR removed (NGCH provides MICR),
// Account/CBS moved to after Fraud (status check at end, not at start).

const STAGES = [
  { id: 0, label: msg('UI_PIPELINEVISUALIZER_INGEST'),      icon: '📥', shortLabel: msg('UI_PIPELINEVISUALIZER_INGEST_2'),   avgMs: 3,   bank: 'd' },
  { id: 1, label: msg('UI_DEMOLIVE_VISION'),      icon: '🔍', shortLabel: msg('UI_PIPELINEVISUALIZER_VISION'),   avgMs: 110, bank: 'd' },
  { id: 2, label: msg('UI_PIPELINEVISUALIZER_COMPLIANCE'),  icon: '✅', shortLabel: msg('UI_PIPELINEVISUALIZER_COMPLY'),   avgMs: 80,  bank: 'd' },
  { id: 3, label: msg('UI_PIPELINEVISUALIZER_STOP_PAY'),    icon: '🛑', shortLabel: msg('UI_PIPELINEVISUALIZER_STOPPAY'),  avgMs: 50,  bank: 'd' },
  { id: 4, label: msg('UI_PIPELINEVISUALIZER_POS_PAY'),     icon: '📋', shortLabel: 'PPS',      avgMs: 30,  bank: 'd' },
  { id: 5, label: msg('UI_COMMON_SIGNATURE'),   icon: '✍️', shortLabel: msg('UI_PIPELINEVISUALIZER_SIG'),      avgMs: 95,  bank: 'd' },
  { id: 6, label: msg('UI_COMMON_FRAUD'),       icon: '🛡️', shortLabel: msg('UI_PIPELINEVISUALIZER_FRAUD'),    avgMs: 45,  bank: 'd' },
  { id: 7, label: msg('UI_PIPELINEVISUALIZER_CBS_ACCT'),  icon: '🏦', shortLabel: 'CBS',      avgMs: 60,  bank: 'd' },
  { id: 8, label: msg('UI_COMMON_DECISION'),    icon: '⚖️', shortLabel: msg('UI_PIPELINEVISUALIZER_DECIDE'),   avgMs: 12,  bank: 'd' },
  { id: 9, label: msg('UI_COMMON_NGCH'),        icon: '🌐', shortLabel: 'NGCH',     avgMs: 485, bank: 'g' },
]

// ─── Mock data ────────────────────────────────────────────────────────────────

const MOCK_QUEUE = [
  {
    id: 'CHQ-MUM-001847',
    front_bw_url: null, front_gray_url: null,
    fraud_score: 0.81,
    sig_match_score: 0.61,
    vision_confidence: 0.97,
    reason: 'SIGNATURE_LOW_CONFIDENCE',
    amount_range: '₹[5L-10L]',
    account_suffix: '****7823',
    bank: 'State Bank of India',
    stop_payment: false, dormant: false, pps_match: true, kyc_expired: false,
    // Phase 3 stage order: Vision(1) FIRST → Comply(2) → StopPay(3) → PPS(4) → Sig(5) → Fraud(6) → CBS(7) → Decision(8)
    stageResults: {
      0: { ms: 3,   ok: true,  detail: msg('UI_PIPELINEVISUALIZER_IQA_PASSED_INSTRUMENT_ACCEPTED_FROM') },
      1: { ms: 30,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_ALTERATION_DETECTED_ON_AMOUNT') },
      2: { ms: 60,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_DATE_VALID_FIGURES_WORDS_MATCH') },
      3: { ms: 80,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_STOP_PAYMENT_INSTRUCTION_ON') },
      4: { ms: 110, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_PPS_RECORD_FOUND_AMOUNT_5L') },
      5: { ms: 205, ok: false, detail: msg('UI_PIPELINEVISUALIZER_MATCH_SCORE_0_61_THRESHOLD') },
      6: { ms: 250, ok: false, detail: msg('UI_PIPELINEVISUALIZER_FRAUD_SCORE_0_81_SHAP') },
      7: { ms: 310, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_ACCOUNT_ACTIVE_BALANCE_SUFFICIENT_NO') },
      8: { ms: 320, ok: false, detail: msg('UI_PIPELINEVISUALIZER_HELD_AWAITING_REVIEWER_DECISION') },
    },
  },
  {
    id: 'CHQ-MUM-001901',
    front_bw_url: null, front_gray_url: null,
    fraud_score: 0.77,
    sig_match_score: 0.88,
    vision_confidence: 0.95,
    reason: 'HIGH_VALUE_DUAL_APPROVAL',
    amount_range: '₹[>1Cr]',
    account_suffix: '****3341',
    bank: 'HDFC Bank',
    stop_payment: false, dormant: false, pps_match: true, kyc_expired: false,
    stageResults: {
      0: { ms: 2,   ok: true,  detail: msg('UI_PIPELINEVISUALIZER_IQA_PASSED_INSTRUMENT_ACCEPTED_FROM') },
      1: { ms: 28,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_ALTERATION_DETECTED_TAMPER_RISK') },
      2: { ms: 55,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_DATE_VALID_FIGURES_WORDS_MATCH') },
      3: { ms: 78,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_STOP_PAYMENT_INSTRUCTION_ON') },
      4: { ms: 108, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_PPS_RECORD_FOUND_AMOUNT_1CR') },
      5: { ms: 203, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_MATCH_SCORE_0_88') },
      6: { ms: 248, ok: false, detail: msg('UI_PIPELINEVISUALIZER_FRAUD_0_77_SHAP_HIGH') },
      7: { ms: 308, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_ACCOUNT_ACTIVE_BALANCE_SUFFICIENT') },
      8: { ms: 318, ok: false, detail: msg('UI_PIPELINEVISUALIZER_HELD_DUAL_APPROVAL_REQUIRED_1CR') },
    },
  },
  {
    id: 'CHQ-MUM-001733',
    front_bw_url: null, front_gray_url: null,
    fraud_score: null,
    sig_match_score: null,
    vision_confidence: 0.09,
    reason: 'ALTERATION_DETECTED',
    amount_range: '₹[1L-5L]',
    account_suffix: '****5512',
    bank: 'ICICI Bank',
    stop_payment: false, dormant: false, pps_match: false, kyc_expired: false,
    // Vision FIRST: tamper detected at step 1 — downstream stages not reached
    stageResults: {
      0: { ms: 4,   ok: true,  detail: msg('UI_PIPELINEVISUALIZER_IQA_PASSED_INSTRUMENT_ACCEPTED_FROM') },
      1: { ms: 108, ok: false, detail: msg('UI_PIPELINEVISUALIZER_ALTERATION_DETECTED_AMOUNT_FIELD_REW') },
    },
  },
]

const MOCK_EXCEPTIONS = [
  {
    id: 'CHQ-MUM-001654',
    front_bw_url: null, front_gray_url: null,
    reason: 'VAULT_MISS',
    fraud_score: null,
    sig_match_score: null,
    vision_confidence: 0.98,
    amount_range: '₹[5L-10L]',
    account_suffix: '****9904',
    bank: 'Thane Janata → SBI',
    stop_payment: false, dormant: false, pps_match: true, kyc_expired: false,
    stageResults: {
      0: { ms: 3,   ok: true,  detail: msg('UI_PIPELINEVISUALIZER_IQA_PASSED_INSTRUMENT_ACCEPTED_FROM') },
      1: { ms: 28,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_ALTERATION_DETECTED_TAMPER_RISK_2') },
      2: { ms: 52,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_DATE_VALID_FIGURES_WORDS_MATCH_2') },
      3: { ms: 78,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_STOP_PAYMENT_INSTRUCTION_ON') },
      4: { ms: 110, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_PPS_MATCHED') },
      5: { ms: 162, ok: false, detail: msg('UI_PIPELINEVISUALIZER_VAULT_MISS_NO_SIGNATURE_SPECIMEN') },
    },
  },
  {
    id: 'CHQ-MUM-001712',
    front_bw_url: null, front_gray_url: null,
    reason: 'DORMANT_ACCOUNT',
    fraud_score: null,
    sig_match_score: 0.91,
    vision_confidence: 0.96,
    amount_range: '₹[1L-5L]',
    account_suffix: '****2278',
    bank: 'Bharat Co-op → PNB',
    stop_payment: false, dormant: true, pps_match: false, kyc_expired: true,
    // Account status check is step 7 (after fraud) in Phase 3
    stageResults: {
      0: { ms: 2,   ok: true,  detail: msg('UI_PIPELINEVISUALIZER_IQA_PASSED_INSTRUMENT_ACCEPTED_FROM') },
      1: { ms: 27,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_ALTERATION_DETECTED_TAMPER_RISK_2') },
      2: { ms: 48,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_DATE_VALID_FIGURES_WORDS_MATCH_2') },
      3: { ms: 74,  ok: true,  detail: msg('UI_PIPELINEVISUALIZER_NO_STOP_PAYMENT_INSTRUCTION_ON') },
      4: { ms: 98,  ok: false, detail: msg('UI_PIPELINEVISUALIZER_PPS_NOT_REGISTERED_AMOUNT_1L') },
      5: { ms: 193, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_MATCH_SCORE_0_91') },
      6: { ms: 238, ok: true,  detail: msg('UI_PIPELINEVISUALIZER_FRAUD_SCORE_0_21_CLEAN') },
      7: { ms: 295, ok: false, detail: msg('UI_PIPELINEVISUALIZER_DORMANT_NO_TXN_28_MONTHS') },
    },
  },
]

// ─── Sample board helpers ─────────────────────────────────────────────────────
// A sample instrument placed mid-pipeline must carry a result for each stage behind it.
export const seedStageResults = (stage) =>
  Object.fromEntries(STAGES.slice(0, stage).map((s, i) => [i, { ms: s.avgMs, ok: true }]))

// Drawn specimen cheques (not real instruments) for sample items that have no scanned image.
const SPECIMEN_BY_RANGE = { '₹[<1L]': 'lt1l', '₹[1L-5L]': '1l-5l', '₹[5L-10L]': '5l-10l', '₹[10L-1Cr]': '10l-1cr', '₹[>1Cr]': 'gt1cr' }
export const specimenViews = (range) => {
  const key = SPECIMEN_BY_RANGE[range] ?? '1l-5l'
  return { front: `/demo-specimens/${key}-front.jpg`, back: `/demo-specimens/${key}-back.jpg` }
}

// ─── Particle factory ──────────────────────────────────────────────────────────

let _pid = 1000
function makeParticle(bankName = 'ASTRA Bank') {
  const id = `CHQ-MUM-0${++_pid}`
  const r = Math.random()
  const outcome = r < 0.72 ? 'STP_CONFIRM' : r < 0.88 ? 'STP_RETURN' : 'HUMAN_REVIEW'
  return {
    id,
    stage: 0,
    stageProgress: 0,
    outcome,
    fraud_score: +(Math.random() * 0.5 + (outcome === 'STP_CONFIRM' ? 0.1 : 0.5)).toFixed(2),
    vision_confidence: +(Math.random() * 0.1 + 0.88).toFixed(2),
    sig_match_score: +(Math.random() * 0.2 + (outcome === 'STP_CONFIRM' ? 0.78 : 0.6)).toFixed(2),
    amount_range: ['₹[<1L]', '₹[1L-5L]', '₹[5L-10L]', '₹[10L-1Cr]'][Math.floor(Math.random() * 4)],
    account_suffix: `****${String(Math.floor(Math.random() * 9000) + 1000)}`,
    bank: bankName,
    reason: outcome === 'HUMAN_REVIEW'
      ? ['SIGNATURE_LOW_CONFIDENCE', 'HIGH_VALUE_DUAL_APPROVAL', 'FRAUD_SCORE_HIGH', 'VAULT_MISS', 'PPS_ABSENT'][Math.floor(Math.random() * 5)]
      : outcome === 'STP_RETURN'
      ? ['DORMANT_ACCOUNT', 'STOP_PAYMENT', 'FUNDS_INSUFFICIENT', 'ALTERATION_DETECTED'][Math.floor(Math.random() * 4)]
      : null,
    stop_payment: Math.random() < 0.04,
    dormant: Math.random() < 0.06,
    pps_match: Math.random() > 0.1,
    kyc_expired: Math.random() < 0.05,
    front_bw_url: null,
    front_gray_url: null,
    speed: 0.008 + Math.random() * 0.006,
    stageResults: {},
    finalized: false,
    exitProgress: 0,
  }
}

const initStats = () => STAGES.map(s => ({
  throughput: Math.floor(Math.random() * 40 + 60),
  avgMs: s.avgMs + Math.floor(Math.random() * 10 - 5),
  errRate: +(Math.random() * 2).toFixed(1),
}))

// ─── Child panel ──────────────────────────────────────────────────────────────
// View-only: decision reasons (Proceed / Return) live in Inward Q, not here.

export function ChildPanel({ item, onClose, isException }) {
  const { isDark } = useTheme()
  const [panelTab, setPanelTab] = useState('pipeline')

  const stageCount = Object.keys(item.stageResults).length
  const allStages = STAGES.map((s, i) => {
    const r = item.stageResults[i]
    let status = 'pending'
    if (r) status = r.ok ? 'done' : (i === stageCount - 1 && isException ? 'error' : 'warn')
    return { ...s, result: r, status }
  })

  const heldStage = allStages.find(s => s.status === 'warn' || s.status === 'error')

  const statusIcon  = { done: '✓', warn: '⚠', error: '✗', pending: '·' }
  const statusBorder = {
    done:    'border-emerald-500/40 bg-emerald-500/8',
    warn:    'border-amber-500/40 bg-amber-500/8',
    error:   msg('UI_PIPELINEVISUALIZER_BORDER_RED_500_40_BG'),
    pending: 'border-white/6 bg-white/2',
  }
  const statusText = {
    done: 'text-emerald-400', warn: 'text-amber-400', error: 'text-red-400', pending: 'text-slate-600',
  }

  // build cheque views for the image viewer; sample (demo) items have no scans, so they show specimens
  const specimen = useDemoData(specimenViews(item.amount_range), {})
  // static assets live under the app base path
  const asset = (path) => (path ? `${import.meta.env.BASE_URL.replace(/\/$/, '')}${path}` : null)
  const chqViews = [
    { key: 'BFB', label: msg('UI_COMMON_FRONT_B_W'),  url: item.front_bw_url   ?? asset(specimen.front), iqaScore: item.iqa_front_bw   ?? null },
    { key: 'BBB', label: msg('UI_COMMON_BACK_B_W'),   url: item.back_bw_url    ?? asset(specimen.back), iqaScore: item.iqa_back_bw    ?? null },
    { key: 'BFG', label: msg('UI_COMMON_FRONT_GRAY'), url: item.front_gray_url ?? asset(specimen.front), iqaScore: item.iqa_front_gray ?? null },
  ]
  const chqFields = {
    payee:          item.ocr_fields?.payee,
    date:           item.ocr_fields?.date,
    amount_figures: item.ocr_fields?.amount_figures,
    amount_words:   item.ocr_fields?.amount_words,
    micr:           item.ocr_fields?.micr,
    alterations:    item.ocr_fields?.alterations,
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center"
      style={{ background: 'rgba(2,8,23,0.92)', backdropFilter: 'blur(12px)' }}
      onClick={onClose}
    >
      <div
        className="relative w-full max-w-5xl mx-4 rounded-2xl border border-white/10 overflow-hidden flex flex-col"
        style={{
          background: 'linear-gradient(145deg, #0b1340 0%, #060d2e 100%)',
          boxShadow: '0 0 80px rgba(251,191,36,0.08), 0 40px 80px rgba(0,0,0,0.8)',
          maxHeight: '90vh',
        }}
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-white/8 shrink-0">
          <div className="flex items-center gap-3 flex-wrap">
            <div className={`w-2 h-2 rounded-full animate-pulse ${isException ? 'bg-red-400' : 'bg-amber-400'}`} />
            <span className="text-white font-mono text-sm font-semibold">{item.id}</span>
            <span className="text-[11px] px-2 py-0.5 rounded-full border font-medium bg-amber-400/10 text-amber-400 border-amber-400/30">
              {item.account_suffix} · {item.amount_range}
            </span>
            {item.reason && (
              <span className={`text-[11px] px-2 py-0.5 rounded-full border font-medium ${isException ? 'bg-red-400/10 text-red-400 border-red-400/30' : 'bg-amber-400/10 text-amber-400 border-amber-400/30'}`}>
                {item.reason}
              </span>
            )}
          </div>
          <button
            onClick={onClose}
            className="w-7 h-7 flex items-center justify-center rounded-lg text-slate-400 hover:text-white hover:bg-white/10 transition-colors text-lg leading-none shrink-0"
          >×</button>
        </div>

        {/* Tab bar */}
        <div className="flex items-center gap-1 px-6 pt-3 pb-0 border-b border-white/8 shrink-0">
          {[
            { key: 'pipeline', label: msg('UI_PIPELINEVISUALIZER_PIPELINE') },
            { key: 'chq',      label: msg('UI_PIPELINEVISUALIZER_CHQ_IMAGES') },
          ].map(t => (
            <button
              key={t.key}
              onClick={() => setPanelTab(t.key)}
              className={`px-4 py-2 text-[11px] font-semibold rounded-t-lg border-b-2 transition-colors ${
                panelTab === t.key
                  ? 'border-amber-400 text-amber-400 bg-amber-400/8'
                  : 'border-transparent text-slate-500 hover:text-slate-300 hover:bg-white/4'
              }`}
            >{t.label}</button>
          ))}
        </div>

        {/* Tab content — scrollable */}
        <div className="overflow-y-auto flex-1">

          {/* ── Pipeline tab ── */}
          {panelTab === 'pipeline' && (
            <div className="p-5">
              {/* Phase header labels */}
              <div className="flex items-center gap-2 mb-2">
                <span className="text-[9px] font-bold uppercase tracking-widest px-2 py-0.5 rounded-full border" style={{ color: 'rgba(139,92,246,0.7)', borderColor: 'rgba(139,92,246,0.2)', background: 'rgba(139,92,246,0.06)' }}>{msg('UI_COMMON_DRAWEE_BANK')}</span>
                <span className="text-slate-700 text-xs">·</span>
                <span className="text-[9px] font-bold uppercase tracking-widest px-2 py-0.5 rounded-full border" style={{ color: 'rgba(6,182,212,0.7)', borderColor: 'rgba(6,182,212,0.2)', background: 'rgba(6,182,212,0.06)' }}>{msg('UI_PIPELINEVISUALIZER_NGCH_GATEWAY')}</span>
              </div>

              <div className="flex items-start gap-0">
                {allStages.map((s, i) => {
                  const bc = BANK_COLORS[STAGES[i].bank] || BANK_COLORS.p
                  const borderByStatus = {
                    done:    `1px solid rgba(52,211,153,0.35)`,
                    warn:    `1px solid rgba(251,191,36,0.40)`,
                    error:   msg('UI_PIPELINEVISUALIZER_1PX_SOLID_RGBA_239_68'),
                    pending: `1px solid rgba(255,255,255,0.05)`,
                  }
                  const bgByStatus = {
                    done:    'rgba(52,211,153,0.06)',
                    warn:    'rgba(251,191,36,0.06)',
                    error:   msg('UI_PIPELINEVISUALIZER_RGBA_239_68_68_0'),
                    pending: 'rgba(255,255,255,0.015)',
                  }
                  const showSep = i > 0 && STAGES[i].bank !== STAGES[i-1].bank

                  return (
                    <div key={i} className="flex items-center flex-1 min-w-0">
                      {showSep && (
                        <div className="flex flex-col items-center justify-center shrink-0" style={{ width: 10, height: 88 }}>
                          <div className="w-px flex-1" style={{ background: `linear-gradient(180deg, transparent, ${bc.idle}, transparent)` }} />
                        </div>
                      )}
                      <div
                        className="rounded-lg p-2 flex flex-col gap-1.5 flex-1 min-w-0"
                        style={{
                          border: borderByStatus[s.status],
                          background: bgByStatus[s.status],
                          boxShadow: s.status === 'done' ? '0 0 10px rgba(52,211,153,0.06)'
                            : s.status === 'error' ? '0 0 12px rgba(239,68,68,0.10)'
                            : s.status === 'warn' ? '0 0 12px rgba(251,191,36,0.10)'
                            : 'none',
                        }}
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-xs">{STAGES[i].icon}</span>
                          <span className={`text-sm font-bold leading-none ${statusText[s.status]}`}>{statusIcon[s.status]}</span>
                        </div>
                        <div>
                          <div className="text-[10px] font-semibold text-white/80 truncate">{s.label}</div>
                          <div className={`text-[9px] mt-0.5 ${s.result ? 'text-slate-400' : 'text-slate-700'}`}>
                            {s.result ? msg('UI_PIPELINEVISUALIZER_MS', { ms: s.result.ms }) : '—'}
                          </div>
                        </div>
                        <div className="text-[9px] text-slate-400 leading-tight border-t border-white/5 pt-1.5" style={{ minHeight: 24 }}>
                          {s.result ? s.result.detail : msg('UI_PIPELINEVISUALIZER_NOT_REACHED')}
                        </div>
                      </div>
                      {i < allStages.length - 1 && STAGES[i].bank === STAGES[i+1].bank && (
                        <div className="shrink-0 flex items-center justify-center" style={{ width: 8 }}>
                          <span className="text-slate-700 text-xs font-bold">›</span>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>

              {/* Score row */}
              <div className="mt-4 flex gap-3 flex-wrap">
                {[
                  { label: msg('UI_PIPELINEVISUALIZER_VISION_CONF'),     val: item.vision_confidence, fmt: v => v == null ? 'N/A' : `${(v*100).toFixed(0)}%`, good: v => v != null && v > 0.70 },
                  { label: msg('UI_COMMON_SIGNATURE_MATCH'), val: item.sig_match_score,   fmt: v => v == null ? 'N/A' : `${(v*100).toFixed(0)}%`, good: v => v != null && v > 0.85 },
                  { label: msg('UI_COMMON_FRAUD_SCORE'),     val: item.fraud_score,       fmt: v => v == null ? 'N/A' : `${(v*100).toFixed(0)}%`, good: v => v != null && v < 0.72 },
                  { label: msg('UI_COMMON_AMOUNT_RANGE'),    val: item.amount_range,      fmt: v => v, good: () => true },
                  { label: msg('UI_PIPELINEVISUALIZER_PPS_MATCH'),       val: item.pps_match,         fmt: v => v == null ? 'N/A' : v ? 'YES' : 'NO', good: v => v === true },
                  { label: msg('UI_PIPELINEVISUALIZER_DORMANT_ACCT'),    val: item.dormant,           fmt: v => v == null ? 'N/A' : v ? 'YES' : 'NO', good: v => v === false },
                ].map(({ label, val, fmt, good }) => (
                  <div key={label} className="flex-1 min-w-[90px] bg-white/3 rounded-xl border border-white/6 px-4 py-3">
                    <div className="text-[10px] text-slate-500 mb-1">{label}</div>
                    <div className={`text-lg font-bold font-mono ${val == null ? 'text-slate-600' : good(val) ? 'text-emerald-400' : 'text-red-400'}`}>
                      {fmt(val)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* ── Chq Images tab ── */}
          {panelTab === 'chq' && (
            <div className="p-5">
              <ChequeImageViewer
                views={chqViews}
                fields={chqFields}
                isDark={isDark}
                compact={false}
                title={item.id}
              />
            </div>
          )}

        </div>{/* end scrollable content */}

        {/* View-only status banner — Inward Monitor takes no action. Decide in Inward Q. */}
        {heldStage && (
          <div className="px-6 py-4 border-t border-white/8 flex items-center gap-3 flex-wrap shrink-0">
            <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse shrink-0" />
            <div className="flex-1 text-[11px] text-slate-400 min-w-0">
              {isException ? msg('UI_PIPELINEVISUALIZER_EXCEPTION_2') : msg('UI_PIPELINEVISUALIZER_HELD_FOR_HUMAN_REVIEW')}
              <span className="text-amber-400 font-mono">{item.id}</span>
              {msg('UI_PIPELINEVISUALIZER_IS_MONITORING_ONLY_HERE_DECIDE')} <span className="text-slate-300 font-medium">{msg('UI_PIPELINEVISUALIZER_INWARD_Q')}</span>.
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ─── Pool list modal ──────────────────────────────────────────────────────────

function PoolListModal({ type, items, baseCount, onSelect, onClose }) {
  const cfg = {
    confirm: { label: msg('UI_COMMON_STP_CONFIRMED'), accent: '#10b981', border: 'border-emerald-500/30', bg: 'rgba(16,185,129,0.06)', tagCls: 'text-emerald-400', rowBg: 'rgba(16,185,129,0.04)', rowBorder: 'rgba(16,185,129,0.15)' },
    return:  { label: msg('UI_COMMON_STP_RETURNED'),  accent: '#ef4444', border: 'border-red-500/30',     bg: 'rgba(239,68,68,0.06)',  tagCls: 'text-red-400',     rowBg: 'rgba(239,68,68,0.04)',  rowBorder: 'rgba(239,68,68,0.15)'  },
    review:  { label: msg('UI_COMMON_HUMAN_REVIEW'),  accent: '#f59e0b', border: 'border-amber-500/30',   bg: 'rgba(245,158,11,0.06)', tagCls: 'text-amber-400',   rowBg: 'rgba(245,158,11,0.04)', rowBorder: 'rgba(245,158,11,0.15)' },
  }[type]
  const total = items.length + baseCount
  const list = type === 'confirm' ? [...items].reverse() : items

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-end p-4" style={{ background: 'rgba(2,8,23,0.6)', backdropFilter: 'blur(4px)' }} onClick={onClose}>
      <div
        className={`w-96 max-h-[80vh] flex flex-col rounded-2xl border ${cfg.border} overflow-hidden mt-14`}
        style={{ background: '#050f2e', boxShadow: `0 0 60px ${cfg.accent}22, 0 24px 60px rgba(0,0,0,0.7)` }}
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-white/8 shrink-0">
          <div className="flex items-center gap-2">
            <div className="w-2 h-2 rounded-full" style={{ background: cfg.accent, boxShadow: `0 0 6px ${cfg.accent}` }} />
            <span className={`text-[11px] font-semibold uppercase tracking-wider ${cfg.tagCls}`}>{cfg.label}</span>
          </div>
          <div className="flex items-center gap-3">
            <span className={`font-mono text-sm font-bold ${cfg.tagCls}`}>{total}</span>
            <button onClick={onClose} className="w-6 h-6 flex items-center justify-center rounded-md text-slate-500 hover:text-white hover:bg-white/10 text-base leading-none">×</button>
          </div>
        </div>
        <div className="overflow-y-auto flex-1" style={{ scrollbarWidth: 'thin', scrollbarColor: `${cfg.accent}30 transparent` }}>
          {list.slice(0, 60).map(item => (
            <button
              key={item.id}
              onClick={() => { onSelect(item); onClose() }}
              className="w-full flex items-center gap-3 px-4 py-2.5 hover:bg-white/4 transition-colors border-b text-left"
              style={{ borderColor: 'rgba(255,255,255,0.04)' }}
            >
              <div className="flex-1 min-w-0">
                <div className={`text-[11px] font-mono font-semibold ${cfg.tagCls} truncate`}>{item.id}</div>
                <div className="text-[10px] text-slate-500 mt-0.5">{item.account_suffix} · {item.amount_range}</div>
              </div>
              {item.reason && (
                <div className="text-[9px] text-slate-600 truncate max-w-[120px] text-right">{item.reason}</div>
              )}
              <div className="text-[10px] font-mono text-slate-500 shrink-0">{Math.round((item.fraud_score ?? 0) * 100)}%</div>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}

// ─── IET Timer strip ──────────────────────────────────────────────────────────

function IETTimerStrip({ confirmCount, returnCount, reviewCount, manualConfirmCount = 0, manualRejectCount = 0, onOpenPool, isDemo }) {
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    if (!isDemo) return  // no active session in POC/PROD with no backend
    const t = setInterval(() => setElapsed(e => e + 1), 1000)
    return () => clearInterval(t)
  }, [isDemo])
  const ietSecs = 180 * 60
  const pct = Math.min((elapsed / ietSecs) * 100, 100)
  const remaining = ietSecs - elapsed
  const mm = String(Math.floor(Math.abs(remaining) / 60)).padStart(2, '0')
  const ss = String(Math.abs(remaining) % 60).padStart(2, '0')
  const barColor = pct < 50 ? '#10b981' : pct < 80 ? '#f59e0b' : '#ef4444'

  const pools = [
    { key: 'confirm',        label: msg('UI_COMMON_STP_CONFIRMED'),    val: confirmCount + (isDemo ? 847 : 0),  color: 'text-emerald-400', hoverCls: 'hover:text-emerald-300 hover:bg-emerald-500/8' },
    { key: 'return',         label: msg('UI_COMMON_STP_RETURNED'),     val: returnCount  + (isDemo ? 124 : 0),  color: 'text-red-400',     hoverCls: 'hover:text-red-300 hover:bg-red-500/8'     },
    { key: 'review',         label: msg('UI_COMMON_HUMAN_REVIEW'),     val: reviewCount,          color: 'text-amber-400',   hoverCls: 'hover:text-amber-300 hover:bg-amber-500/8'  },
    { key: 'manualConfirm',  label: msg('UI_COMMON_MANUAL_CONFIRMED'), val: manualConfirmCount,   color: 'text-emerald-300', hoverCls: 'hover:text-emerald-200 hover:bg-emerald-500/8', disabled: true },
    { key: 'manualReject',   label: msg('UI_PIPELINEVISUALIZER_MANUAL_REJECTED'),  val: manualRejectCount,    color: 'text-red-300',     hoverCls: 'hover:text-red-200 hover:bg-red-500/8',         disabled: true },
  ]

  return (
    <div className="flex items-center gap-5 bg-white/2 border border-white/6 rounded-xl px-5 py-3 shrink-0">
      <div className="flex items-center gap-3 shrink-0">
        <div>
          <div className="text-[10px] text-slate-500 uppercase tracking-widest mb-0.5">{msg('UI_COMMON_IET_WINDOW')}</div>
          <div
            className="font-mono text-2xl font-bold text-amber-400"
            style={{ letterSpacing: '-0.02em', textShadow: '0 0 20px rgba(251,191,36,0.4)' }}
          >{mm}:{ss}</div>
        </div>
        <div className="w-28 h-1.5 rounded-full bg-white/5 overflow-hidden">
          <div className="h-full rounded-full" style={{ width: `${pct}%`, background: barColor, transition: 'width 1s linear, background 1s' }} />
        </div>
      </div>

      <div className="w-px h-8 bg-white/8 shrink-0" />

      {pools.map(({ key, label, val, color, hoverCls, disabled }) => (
        <button
          key={key}
          onClick={disabled ? undefined : () => onOpenPool(key)}
          disabled={disabled}
          className={`flex flex-col items-center shrink-0 rounded-lg px-3 py-1 transition-colors ${disabled ? 'cursor-default' : `cursor-pointer ${hoverCls}`}`}
          title={disabled ? label : msg('UI_PIPELINEVISUALIZER_VIEW_ALL', { label })}
        >
          <div className="text-[10px] text-slate-500 uppercase tracking-wide mb-0.5 whitespace-nowrap">{label}</div>
          <div className={`font-mono text-xl font-bold ${disabled ? '' : 'underline-offset-2 hover:underline'} ${color}`}>{val}</div>
        </button>
      ))}

      <div className="ml-auto flex items-center gap-2 shrink-0">
        <div className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
        <span className="text-[11px] text-emerald-400 font-medium whitespace-nowrap">{msg('UI_PIPELINEVISUALIZER_IET_WATCHDOG_ACTIVE')}</span>
      </div>
    </div>
  )
}

// ─── Stage node ───────────────────────────────────────────────────────────────

const BANK_COLORS = {
  p: { active: 'rgba(251,191,36,0.95)',  idle: 'rgba(251,191,36,0.22)',  bgActive: 'rgba(251,191,36,0.18)',  bgIdle: 'rgba(251,191,36,0.04)',  glow: 'rgba(251,191,36,0.7)',  glowFar: 'rgba(251,191,36,0.3)',  label: msg('UI_PIPELINEVISUALIZER_RGBA_251_191_36_0') },
  g: { active: 'rgba(6,182,212,0.95)',   idle: 'rgba(6,182,212,0.30)',   bgActive: 'rgba(6,182,212,0.18)',   bgIdle: 'rgba(6,182,212,0.06)',   glow: 'rgba(6,182,212,0.7)',   glowFar: 'rgba(6,182,212,0.3)',   label: msg('UI_PIPELINEVISUALIZER_RGBA_6_182_212_0') },
  d: { active: 'rgba(139,92,246,0.95)',  idle: 'rgba(139,92,246,0.25)',  bgActive: 'rgba(139,92,246,0.18)',  bgIdle: 'rgba(139,92,246,0.04)',  glow: 'rgba(139,92,246,0.7)',  glowFar: 'rgba(139,92,246,0.3)',  label: msg('UI_PIPELINEVISUALIZER_RGBA_139_92_246_0') },
}

function StageNode({ stage, leftPct, isPulsing }) {
  const c = BANK_COLORS[stage.bank] || BANK_COLORS.p
  return (
    <div
      className="absolute flex flex-col items-center z-10"
      style={{ left: `${leftPct}%`, top: '50%', transform: 'translate(-50%, -50%)' }}
    >
      <div
        className="w-10 h-10 rounded-full border-2 flex items-center justify-center text-base relative"
        style={{
          borderColor: isPulsing ? c.active : c.idle,
          background: isPulsing ? c.bgActive : c.bgIdle,
          boxShadow: isPulsing
            ? `0 0 18px ${c.glow}, 0 0 36px ${c.glowFar}, inset 0 0 10px ${c.bgActive}`
            : `0 0 8px ${c.bgIdle}`,
          transition: 'all 0.25s ease',
        }}
      >
        <span>{stage.icon}</span>
      </div>
      <div
        className="text-[9px] font-semibold tracking-wider uppercase whitespace-nowrap mt-1"
        style={{ color: isPulsing ? c.label : 'rgba(148,163,184,0.6)', transition: 'color 0.25s' }}
      >
        {stage.shortLabel}
      </div>
    </div>
  )
}

// ─── Moving particle dot ──────────────────────────────────────────────────────

function ParticleDot({ particle }) {
  // Cap at last stage so dot never travels past Decision node
  const rawProgress = (particle.stage + particle.stageProgress) / (STAGES.length - 1)
  const progress = Math.min(rawProgress, 1)
  const leftPct = 5 + progress * 90

  // Outcome is pre-determined by the fraud model (stage 6).
  // Reveal color from Fraud stage onward so particles travel green/red/amber
  // for 4 visible stages before exiting — easy to see the transition.
  const REVEAL_STAGE = 6
  const revealOutcome = particle.stage >= REVEAL_STAGE

  const colorMap = {
    STP_CONFIRM:  { dot: '#10b981', glow: '#10b981' },
    STP_RETURN:   { dot: '#ef4444', glow: '#ef4444' },
    HUMAN_REVIEW: { dot: '#f59e0b', glow: '#f59e0b' },
  }
  const { dot, glow } = revealOutcome
    ? (colorMap[particle.outcome] || colorMap.STP_CONFIRM)
    : { dot: '#8b9bbd', glow: '#8b9bbd' }   // neutral slate-blue while in early stages

  // Colored particles are slightly larger and glow more strongly
  const size = revealOutcome ? 14 : 12

  return (
    <div
      className="absolute z-20 rounded-full pointer-events-none"
      style={{
        width: size,
        height: size,
        left: `${leftPct}%`,
        top: '50%',
        transform: 'translate(-50%, -50%)',
        background: dot,
        boxShadow: revealOutcome
          ? `0 0 8px ${glow}, 0 0 20px ${glow}90, 0 0 40px ${glow}40`
          : `0 0 6px ${glow}, 0 0 14px ${glow}70`,
        transition: 'left 0.05s linear, width 0.3s ease, height 0.3s ease, box-shadow 0.3s ease',
      }}
    />
  )
}

// ─── Stats strip ──────────────────────────────────────────────────────────────

function StatsStrip({ stats, stageActive }) {
  return (
    <div className="flex gap-1.5 mt-3 shrink-0">
      {STAGES.map((s, i) => {
        const st = stats[i]
        const active = !!stageActive[i]
        return (
          <div
            key={i}
            className="flex-1 rounded-xl border px-2 py-2 flex flex-col gap-1"
            style={{
              borderColor: active ? 'rgba(251,191,36,0.35)' : 'rgba(255,255,255,0.06)',
              background: active ? 'rgba(251,191,36,0.06)' : 'rgba(255,255,255,0.02)',
              transition: 'all 0.3s ease',
              boxShadow: active ? '0 0 12px rgba(251,191,36,0.06)' : 'none',
            }}
          >
            <div className="text-[9px] font-semibold uppercase tracking-wide truncate" style={{ color: active ? 'rgba(251,191,36,0.7)' : 'rgba(148,163,184,0.5)' }}>
              {s.shortLabel}
            </div>
            <div className="text-[11px] font-mono font-bold text-amber-400">{msg('UI_INWARDPIPELINE_MS_2', { avgMs: st.avgMs })}</div>
            <div className="flex items-center">
              <div className="text-[9px] text-slate-600">{msg('UI_PIPELINEVISUALIZER_M', { throughput: st.throughput })}</div>
              <div className={`text-[9px] ml-auto font-mono ${st.errRate < 1 ? 'text-emerald-600' : 'text-red-400'}`}>{st.errRate}%</div>
            </div>
          </div>
        )
      })}
    </div>
  )
}

// ─── Exit pools ───────────────────────────────────────────────────────────────

function ConfirmPool({ items, onSelect, isDemo }) {
  const total = items.length + (isDemo ? 847 : 0)
  return (
    <div
      className="flex-1 rounded-2xl border border-emerald-500/20 flex flex-col p-4 relative overflow-hidden min-w-0"
      style={{ background: 'linear-gradient(145deg, rgba(16,185,129,0.07) 0%, rgba(16,185,129,0.02) 100%)', boxShadow: '0 0 40px rgba(16,185,129,0.04)' }}
    >
      <div className="absolute inset-x-0 bottom-0 h-px" style={{ background: 'linear-gradient(90deg, transparent, rgba(16,185,129,0.5), transparent)' }} />
      <div className="flex items-center gap-2 mb-3 shrink-0">
        <div className="w-2 h-2 rounded-full bg-emerald-400" style={{ boxShadow: '0 0 6px #10b981' }} />
        <span className="text-[10px] font-semibold text-emerald-400 uppercase tracking-wider">{msg('UI_COMMON_STP_CONFIRMED')}</span>
        <span className="ml-auto font-mono text-xl font-bold text-emerald-400" style={{ textShadow: '0 0 16px rgba(16,185,129,0.5)' }}>{total}</span>
      </div>
      <div className="flex gap-2 overflow-hidden flex-1">
        {items.slice(-4).reverse().map((item) => (
          <button
            key={item.id}
            onClick={() => onSelect(item)}
            className="flex-1 min-w-0 rounded-xl border border-emerald-500/20 bg-emerald-500/5 hover:bg-emerald-500/12 hover:border-emerald-500/40 transition-all px-3 py-2.5 text-left group"
          >
            <div className="text-[10px] font-mono font-semibold text-emerald-300 group-hover:text-emerald-200 truncate">{item.id}</div>
            <div className="text-[9px] text-slate-500 mt-0.5">{item.account_suffix}</div>
            <div className="flex items-center gap-1 mt-1.5">
              <span className="text-[9px] text-emerald-600 truncate">{item.amount_range}</span>
              <span className="ml-auto text-[9px] font-mono text-emerald-500 shrink-0">{Math.round((item.fraud_score ?? 0) * 100)}%</span>
            </div>
          </button>
        ))}
        {items.length === 0 && (
          <div className="flex items-center justify-center w-full text-[11px] text-slate-700 py-4">{msg('UI_HOLDQUEUE_AWAITING')}</div>
        )}
      </div>
    </div>
  )
}

function ReturnPool({ items, onSelect, isDemo }) {
  const total = items.length + (isDemo ? 124 : 0)
  return (
    <div
      className="flex-1 rounded-2xl border border-red-500/20 flex flex-col p-4 relative overflow-hidden min-w-0"
      style={{ background: 'linear-gradient(145deg, rgba(239,68,68,0.07) 0%, rgba(239,68,68,0.02) 100%)', boxShadow: '0 0 40px rgba(239,68,68,0.04)' }}
    >
      <div className="absolute inset-x-0 bottom-0 h-px" style={{ background: 'linear-gradient(90deg, transparent, rgba(239,68,68,0.5), transparent)' }} />
      <div className="flex items-center gap-2 mb-3 shrink-0">
        <div className="w-2 h-2 rounded-full bg-red-400 animate-pulse" style={{ boxShadow: '0 0 6px #ef4444' }} />
        <span className="text-[10px] font-semibold text-red-400 uppercase tracking-wider">{msg('UI_COMMON_STP_RETURNED')}</span>
        <span className="ml-auto font-mono text-xl font-bold text-red-400" style={{ textShadow: '0 0 16px rgba(239,68,68,0.5)' }}>{total}</span>
      </div>
      <div className="flex gap-2 overflow-hidden flex-1">
        {items.slice(-4).reverse().map((item) => (
          <button
            key={item.id}
            onClick={() => onSelect(item)}
            className="flex-1 min-w-0 rounded-xl border border-red-500/20 bg-red-500/5 hover:bg-red-500/12 hover:border-red-500/40 transition-all px-3 py-2.5 text-left group"
          >
            <div className="text-[10px] font-mono font-semibold text-red-300 group-hover:text-red-200 truncate">{item.id}</div>
            <div className="text-[9px] text-slate-500 mt-0.5">{item.account_suffix}</div>
            <div className="flex items-center gap-1 mt-1.5">
              <span className="text-[9px] text-red-700 truncate">{item.amount_range}</span>
              <span className="ml-auto text-[9px] font-mono text-red-400 shrink-0">{Math.round((item.fraud_score ?? 0) * 100)}%</span>
            </div>
            <div className="text-[8px] text-red-800 mt-1 truncate">{item.reason || '—'}</div>
          </button>
        ))}
        {items.length === 0 && (
          <div className="flex items-center justify-center w-full text-[11px] text-slate-700 py-4">{msg('UI_HOLDQUEUE_AWAITING')}</div>
        )}
      </div>
    </div>
  )
}

function ReviewDock({ items, onSelect }) {
  return (
    <div
      className="flex-1 rounded-2xl border border-amber-500/20 flex flex-col p-4 relative overflow-hidden min-w-0"
      style={{ background: 'linear-gradient(145deg, rgba(245,158,11,0.06) 0%, rgba(245,158,11,0.02) 100%)', boxShadow: '0 0 40px rgba(245,158,11,0.04)' }}
    >
      <div className="absolute inset-x-0 bottom-0 h-px" style={{ background: 'linear-gradient(90deg, transparent, rgba(245,158,11,0.5), transparent)' }} />
      <div className="flex items-center gap-2 mb-3 shrink-0">
        <div className="w-2 h-2 rounded-full bg-amber-400 animate-pulse" style={{ boxShadow: '0 0 8px #f59e0b' }} />
        <span className="text-[10px] font-semibold text-amber-400 uppercase tracking-wider">{msg('UI_PIPELINEVISUALIZER_HUMAN_REVIEW_DOCK')}</span>
        <span className="ml-auto bg-amber-400/15 border border-amber-400/25 text-amber-400 text-[10px] font-bold rounded-full px-2 py-0.5 shrink-0">
          {items.length}
        </span>
      </div>
      <div className="flex gap-2 overflow-x-auto pb-1" style={{ scrollbarWidth: 'none', msOverflowStyle: 'none' }}>
        {items.slice(0, 12).map((item) => (
          <button
            key={item.id}
            onClick={() => onSelect(item)}
            className="shrink-0 rounded-xl border border-amber-400/20 bg-amber-400/5 hover:bg-amber-400/12 hover:border-amber-400/40 transition-all px-3 py-2.5 text-left group"
            style={{ minWidth: 126 }}
          >
            <div className="text-[10px] font-mono font-semibold text-amber-300 group-hover:text-amber-200 truncate" style={{ maxWidth: 108 }}>{item.id}</div>
            <div className="text-[9px] text-slate-500 mt-0.5">{item.account_suffix}</div>
            <div className="flex items-center gap-1 mt-1.5">
              <span className="text-[9px] font-medium text-amber-400">{item.amount_range}</span>
              {item.fraud_score != null && (
                <span className="ml-auto text-[9px] font-mono text-red-400">{(item.fraud_score * 100).toFixed(0)}%</span>
              )}
            </div>
            <div className="text-[8px] text-slate-600 mt-1 truncate" style={{ maxWidth: 108 }}>{item.reason}</div>
          </button>
        ))}
        {items.length === 0 && (
          <div className="flex items-center justify-center w-full text-[11px] text-slate-700 py-4">{msg('UI_PIPELINEVISUALIZER_QUEUE_EMPTY')}</div>
        )}
      </div>
    </div>
  )
}

// ─── Batch summary stats bar ─────────────────────────────────────────────────

const BATCH_STATS_DEF = [
  { key: 'total',       label: msg('UI_PIPELINEVISUALIZER_TOTAL_BATCH'),     color: 'text-white',        base: 487 },
  { key: 'iqa_fail',    label: msg('UI_COMMON_IQA_FAIL'),         color: 'text-red-400',      base: 3   },
  { key: 'ai_extract',  label: msg('UI_COMMON_AI_EXTRACTED'),     color: 'text-violet-400',   base: 0   },
  { key: 'submitted',   label: msg('UI_PIPELINEVISUALIZER_SUBMITTED_NGCH'),   color: 'text-cyan-400',     base: 0   },
  { key: 'ngch_ack',    label: msg('UI_BATCHES_NGCH_ACK'),         color: 'text-emerald-400',  base: 0   },
  { key: 'ngch_reject', label: msg('UI_PIPELINEVISUALIZER_NGCH_REJECT'),      color: 'text-red-400',      base: 4   },
  { key: 'amt_mismatch',label: msg('UI_COMMON_AMT_MISMATCH'),     color: 'text-amber-400',    base: 1   },
  { key: 'date_invalid',label: msg('UI_PIPELINEVISUALIZER_DATE_INVALID'),     color: 'text-slate-500',    base: 0   },
]

function BatchSummaryBar({ confirmCount, returnCount, reviewCount, onClickStat }) {
  const vals = {
    total:        487 + confirmCount + returnCount + reviewCount,
    iqa_fail:     3,
    ai_extract:   confirmCount + returnCount + reviewCount,
    submitted:    confirmCount + returnCount,
    ngch_ack:     confirmCount,
    ngch_reject:  4 + returnCount,
    amt_mismatch: 1,
    date_invalid: 0,
  }
  return (
    <div className="flex gap-2 shrink-0">
      {BATCH_STATS_DEF.map(({ key, label, color }) => (
        <button
          key={key}
          onClick={() => onClickStat(key)}
          className="flex-1 min-w-0 rounded-xl border border-white/6 bg-white/2 hover:bg-white/4 hover:border-white/12 transition-all px-3 py-2.5 text-left group"
        >
          <div className="text-[9px] font-semibold uppercase tracking-wider text-slate-600 group-hover:text-slate-500 truncate mb-1">{label}</div>
          <div className={`font-mono text-xl font-bold ${color}`}>{vals[key]}</div>
        </button>
      ))}
    </div>
  )
}

// ─── Main page component ──────────────────────────────────────────────────────

const _API_BASE_PV = import.meta.env.VITE_API_BASE ?? ''

export function PipelineLiveBoard({ fullscreenMode = false, bankName = 'ASTRA Bank', isDark = true }) {
  const { isDemo } = useBankContext()
  const reviewDockSeed = useDemoData(MOCK_QUEUE)
  const exceptionsSeed = useDemoData(MOCK_EXCEPTIONS)

  const zeroStats = useMemo(() => STAGES.map(() => ({ throughput: 0, avgMs: 0, errRate: 0 })), [])
  const statsSeed = useDemoData(initStats(), zeroStats)

  const [manualConfirm, setManualConfirm] = useState(() => isDemo ? 53 : 0)
  const [manualReject,  setManualReject]  = useState(() => isDemo ? 11 : 0)

  const [running, setRunning] = useState(true)
  // Pre-seed particles across ALL stages — including Decision (8) and NGCH (9) so
  // colored dots are visible immediately on load without waiting ~13 seconds.
  const [particles, setParticles] = useState(() =>
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((stage, i) => ({
      ...makeParticle(bankName),
      stage,
      stageResults: seedStageResults(stage),
      stageProgress: 0.15 + (i % 3) * 0.25,   // stagger positions within each stage
    }))
  )
  const [stats] = useState(statsSeed)
  const [stageActive, setStageActive] = useState({})
  const [confirmPool, setConfirmPool] = useState([])
  const [returnPool, setReturnPool] = useState([])
  const [reviewDock, setReviewDock] = useState(reviewDockSeed)
  const [exceptions] = useState(exceptionsSeed)
  const [selectedItem, setSelectedItem] = useState(null)
  const [isException, setIsException] = useState(false)
  const [poolModal, setPoolModal] = useState(null)   // 'confirm' | 'return' | 'review' | null
  const [statModal, setStatModal]   = useState(null) // batch stat key

  const runningRef = useRef(running)
  runningRef.current = running
  const frameRef = useRef(null)
  const spawnRef = useRef(null)
  const liveTimerPV = useRef(null)

  // Live data: seed reviewDock + counters from backend
  useEffect(() => {
    if (isDemo) return
    const fetch_ = async () => {
      try {
        const [qRes, dashRes] = await Promise.all([
          fetch(`${_API_BASE_PV}/v1/cts/queue?limit=20`, { credentials: 'include' }),
          fetch(`${_API_BASE_PV}/v1/cts/dashboard/today`, { credentials: 'include' }),
        ])
        if (qRes.ok) {
          const qData = await qRes.json()
          const items = (qData.items ?? []).map(i => ({
            id: i.instrument_id,
            cheque: i.cheque_number ?? '—',
            amount: i.amount_range ?? '—',
            payee: i.payee_display ?? '—',
            risk: i.fraud_score > 0.5 ? 'HIGH' : i.fraud_score > 0.3 ? 'MED' : 'LOW',
            fraud_score: i.fraud_score ?? 0,
          }))
          if (items.length > 0) setReviewDock(items)
        }
        if (dashRes.ok) {
          const dash = await dashRes.json()
          setManualConfirm(dash.stp_confirm ?? 0)
          setManualReject(dash.stp_return ?? 0)
        }
      } catch { /* keep last */ }
    }
    fetch_()
    liveTimerPV.current = setInterval(fetch_, 30_000)
    return () => clearInterval(liveTimerPV.current)
  }, [isDemo])

  usePageHeader({
    subtitle: msg('UI_PIPELINEVISUALIZER_LIVE_500_AGENTS_600MS_WALL'),
    actions: (
      <button
        onClick={() => setRunning(r => !r)}
        className={`flex items-center gap-1.5 px-3 py-1 rounded-full text-[11px] font-semibold transition-all border ${
          running
            ? 'bg-emerald-500/15 border-emerald-500/30 text-emerald-400 hover:bg-emerald-500/25'
            : 'bg-amber-500/15 border-amber-500/30 text-amber-400 hover:bg-amber-500/25'
        }`}
      >
        <span className={`w-1.5 h-1.5 rounded-full ${running ? 'bg-emerald-400 animate-pulse' : 'bg-amber-400'}`} />
        {running ? msg('UI_PIPELINEVISUALIZER_RUNNING') : msg('UI_PIPELINEVISUALIZER_PAUSED')}
      </button>
    ),
  })

  // Animation tick
  useEffect(() => {
    const tick = () => {
      if (runningRef.current) {
        setParticles(prev => {
          if (prev.length === 0) return prev   // nothing to animate — skip state update
          const next = []
          const newActive = {}
          const toConfirm = []
          const toReturn = []
          const toReview = []

          for (const p of prev) {
            if (p.finalized) {
              const np = { ...p, exitProgress: p.exitProgress + 0.05 }
              if (np.exitProgress < 1) next.push(np)
              continue
            }
            const np = { ...p, stageProgress: p.stageProgress + p.speed }
            if (np.stageProgress >= 1) {
              const stageMs = STAGES[np.stage].avgMs + Math.floor(Math.random() * 20 - 10)
              np.stageResults = { ...np.stageResults, [np.stage]: { ms: stageMs, ok: true } }
              newActive[np.stage] = Date.now()
              if (np.stage < STAGES.length - 1) {
                np.stage = np.stage + 1
                np.stageProgress = 0
              } else {
                np.finalized = true
                np.exitProgress = 0
                const exitItem = {
                  id: np.id,
                  fraud_score: np.fraud_score,
                  sig_match_score: np.sig_match_score,
                  vision_confidence: np.vision_confidence,
                  reason: np.reason,
                  amount_range: np.amount_range,
                  account_suffix: np.account_suffix,
                  bank: np.bank,
                  stop_payment: np.stop_payment,
                  dormant: np.dormant,
                  pps_match: np.pps_match,
                  stageResults: np.stageResults,
                }
                if (np.outcome === 'STP_CONFIRM') toConfirm.push(exitItem)
                else if (np.outcome === 'STP_RETURN') toReturn.push(exitItem)
                else toReview.push(exitItem)
              }
            }
            next.push(np)
          }

          if (Object.keys(newActive).length) setStageActive(sa => ({ ...sa, ...newActive }))
          if (toConfirm.length) setConfirmPool(c => [...c, ...toConfirm].slice(-60))
          if (toReturn.length)  setReturnPool(r => [...r, ...toReturn].slice(-60))
          if (toReview.length)  setReviewDock(d => [...d, ...toReview].slice(-20))
          return next
        })
      }
      frameRef.current = requestAnimationFrame(tick)
    }
    frameRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frameRef.current)
  }, [])

  // Spawn interval — only animate in demo mode
  useDemoInterval(() => {
    if (!runningRef.current) return
    setParticles(prev => {
      if (prev.filter(p => !p.finalized).length >= 18) return prev
      return [...prev, makeParticle(bankName)]
    })
  }, 1400)

  // Pulse cleanup
  useEffect(() => {
    const t = setInterval(() => {
      const now = Date.now()
      setStageActive(sa => {
        const u = {}
        for (const [k, v] of Object.entries(sa)) {
          if (now - v < 700) u[k] = v
        }
        return u
      })
    }, 200)
    return () => clearInterval(t)
  }, [])

  const openItem = useCallback((item, exc) => {
    setSelectedItem(item)
    setIsException(!!exc)
  }, [])

  const activeParticles = particles.filter(p => !p.finalized)

  return (
    <>
      <div
        className="flex flex-col h-full overflow-hidden select-none"
        style={{ background: 'linear-gradient(180deg, #020817 0%, #030c24 50%, #020817 100%)', minHeight: 0, ...(fullscreenMode ? { height: '100vh' } : {}) }}
      >
        {/* Top accent line */}
        <div
          className="absolute top-0 left-0 right-0 h-px pointer-events-none"
          style={{ background: 'linear-gradient(90deg, transparent 0%, rgba(251,191,36,0.35) 30%, rgba(251,191,36,0.7) 50%, rgba(251,191,36,0.35) 70%, transparent 100%)' }}
        />

        <div className="flex-1 flex flex-col min-h-0 px-6 py-4 gap-4">

          {/* IET strip */}
          <IETTimerStrip
            confirmCount={confirmPool.length}
            returnCount={returnPool.length}
            reviewCount={reviewDock.length}
            manualConfirmCount={manualConfirm}
            manualRejectCount={manualReject}
            onOpenPool={setPoolModal}
            isDemo={isDemo}
          />

          {/* Circuit board track */}
          <div className="shrink-0 flex flex-col">
            {/* Pipeline label */}
            <div className="flex items-center gap-2 mb-2">
              <span className="text-[10px] font-bold uppercase tracking-widest text-slate-500">{msg('UI_PIPELINEVISUALIZER_INWARD_CLEARING_PIPELINE')}</span>
              <div className="flex-1 h-px bg-white/4" />
              <span className="text-[9px] text-slate-700 font-mono">{msg('UI_PIPELINEVISUALIZER_LIVE_500_PARALLEL_AGENTS_600MS')}</span>
            </div>
            {/* Track wrapper */}
            <div
              className="relative w-full rounded-2xl border border-amber-400/10 overflow-visible"
              style={{
                height: 130,
                background: 'radial-gradient(ellipse at 50% 50%, rgba(251,191,36,0.04) 0%, transparent 70%)',
                boxShadow: 'inset 0 0 60px rgba(251,191,36,0.03), 0 0 0 1px rgba(251,191,36,0.06)',
              }}
            >
              {/* Subtle grid */}
              {[12.5, 25, 37.5, 50, 62.5, 75, 87.5].map(p => (
                <div key={p} className="absolute top-0 bottom-0 w-px pointer-events-none" style={{ left: `${p}%`, background: 'rgba(255,255,255,0.015)' }} />
              ))}

              {/* Track glow line — violet (drawee bank) → cyan (NGCH) */}
              <div
                className="absolute pointer-events-none"
                style={{
                  top: '50%',
                  left: '5%',
                  right: '5%',
                  height: '2px',
                  transform: 'translateY(-50%)',
                  background: 'linear-gradient(90deg, rgba(139,92,246,0.05) 0%, rgba(139,92,246,0.7) 15%, rgba(139,92,246,0.8) 80%, rgba(6,182,212,0.8) 92%, rgba(6,182,212,0.05) 100%)',
                  boxShadow: '0 0 10px rgba(139,92,246,0.25), 0 0 22px rgba(6,182,212,0.15)',
                }}
              />

              {/* Bank phase labels */}
              <div className="absolute top-2 left-[5%] text-[9px] font-semibold uppercase tracking-widest pointer-events-none" style={{ color: 'rgba(139,92,246,0.45)' }}>{msg('UI_COMMON_DRAWEE_BANK')}</div>
              <div className="absolute top-2 right-[4%] text-[9px] font-semibold uppercase tracking-widest pointer-events-none" style={{ color: 'rgba(6,182,212,0.45)' }}>{msg('UI_COMMON_NGCH')}</div>

              {/* Separator: Drawee Bank (0-9) → NGCH Gateway (10) */}
              {(() => {
                const leftA = 5 + (9 / (STAGES.length - 1)) * 90
                const leftB = 5 + (10 / (STAGES.length - 1)) * 90
                const mid = (leftA + leftB) / 2
                return (
                  <div className="absolute top-0 bottom-0 w-px pointer-events-none"
                    style={{ left: `${mid}%`, background: 'linear-gradient(180deg, transparent 0%, rgba(255,255,255,0.12) 30%, rgba(255,255,255,0.12) 70%, transparent 100%)', borderRight: '1px dashed rgba(255,255,255,0.08)' }}
                  />
                )
              })()}

              {/* Stage nodes */}
              {STAGES.map((s, i) => {
                const leftPct = 5 + (i / (STAGES.length - 1)) * 90
                return <StageNode key={i} stage={s} leftPct={leftPct} isPulsing={!!stageActive[i]} />
              })}

              {/* Particles */}
              {activeParticles.map(p => (
                <ParticleDot key={p.id} particle={p} />
              ))}

              {/* Exception indicators */}
              {exceptions.map((exc) => {
                const stuckStage = Object.keys(exc.stageResults).length - 1
                const leftPct = 5 + (stuckStage / (STAGES.length - 1)) * 90 + 2.5
                return (
                  <button
                    key={exc.id}
                    onClick={() => openItem(exc, true)}
                    title={`${exc.id}: ${exc.reason}`}
                    className="absolute z-30 group flex flex-col items-center"
                    style={{ left: `${leftPct}%`, top: '14%', transform: 'translateX(-50%)' }}
                  >
                    <div
                      className="w-3 h-3 rounded-full border border-red-400/80 bg-red-500"
                      style={{
                        boxShadow: '0 0 8px #ef4444, 0 0 16px rgba(239,68,68,0.5)',
                        animation: 'pulse 0.8s infinite',
                      }}
                    />
                    <div
                      className="opacity-0 group-hover:opacity-100 transition-opacity absolute pointer-events-none"
                      style={{ top: '100%', marginTop: 4, left: '50%', transform: 'translateX(-50%)' }}
                    >
                      <div className="bg-red-950/95 border border-red-500/40 rounded-lg px-2.5 py-1.5 text-[10px] text-red-300 whitespace-nowrap shadow-lg">
                        <div className="font-mono font-semibold">{exc.id}</div>
                        <div className="text-red-500">{exc.reason}</div>
                      </div>
                    </div>
                  </button>
                )
              })}

              {/* Exception label top-right */}
              {exceptions.length > 0 && (
                <div className="absolute top-2.5 right-4 flex items-center gap-1.5 pointer-events-none">
                  <div className="w-1.5 h-1.5 rounded-full bg-red-400 animate-pulse" />
                  <span className="text-[10px] text-red-400 font-medium">{msg('UI_PIPELINEVISUALIZER_EXCEPTION', { count: exceptions.length, value: exceptions.length > 1 ? 's' : '' })}</span>
                </div>
              )}
            </div>

            {/* Stats */}
            <StatsStrip stats={stats} stageActive={stageActive} />
          </div>

          {/* Exit pools — all three clickable */}
          <div className="flex gap-3 shrink-0" style={{ height: 144 }}>
            <ConfirmPool items={confirmPool} onSelect={item => openItem(item, false)} isDemo={isDemo} />
            <ReviewDock  items={reviewDock}  onSelect={item => openItem(item, false)} />
            <ReturnPool  items={returnPool}  onSelect={item => openItem(item, false)} isDemo={isDemo} />
          </div>

          {/* Batch summary stats */}
          <BatchSummaryBar
            confirmCount={confirmPool.length}
            returnCount={returnPool.length}
            reviewCount={reviewDock.length}
            onClickStat={setStatModal}
          />
        </div>
      </div>

      {/* Batch stat drill-down */}
      {statModal && (() => {
        const def = BATCH_STATS_DEF.find(d => d.key === statModal)
        const vals = {
          total:        487 + confirmPool.length + returnPool.length + reviewDock.length,
          iqa_fail:     3,
          ai_extract:   confirmPool.length + returnPool.length + reviewDock.length,
          submitted:    confirmPool.length + returnPool.length,
          ngch_ack:     confirmPool.length,
          ngch_reject:  4 + returnPool.length,
          amt_mismatch: 1,
          date_invalid: 0,
        }
        return (
          <div className="fixed inset-0 z-50 flex items-center justify-center" style={{ background: 'rgba(2,8,23,0.7)', backdropFilter: 'blur(6px)' }} onClick={() => setStatModal(null)}>
            <div className="rounded-2xl border border-white/10 p-6 w-80" style={{ background: '#050f2e' }} onClick={e => e.stopPropagation()}>
              <div className="flex items-center justify-between mb-4">
                <div>
                  <div className="text-[10px] text-slate-500 uppercase tracking-wider">{def?.label}</div>
                  <div className={`font-mono text-4xl font-bold mt-1 ${def?.color}`}>{vals[statModal]}</div>
                </div>
                <button onClick={() => setStatModal(null)} className="w-7 h-7 flex items-center justify-center rounded-lg text-slate-500 hover:text-white hover:bg-white/10 text-lg">×</button>
              </div>
              <div className="text-[11px] text-slate-500">{msg('UI_PIPELINEVISUALIZER_SESSION_SES_0619_001')}</div>
              <div className="mt-4 pt-4 border-t border-white/6 text-[11px] text-slate-600">
                {statModal === 'ngch_ack'    && msg('UI_PIPELINEVISUALIZER_CHEQUES_CONFIRMED_AND_ACKNOWLEDGED_B')}
                {statModal === 'ngch_reject' && msg('UI_PIPELINEVISUALIZER_NGCH_RETURNED_ERROR_TEMPORAL_AUTO')}
                {statModal === 'iqa_fail'    && msg('UI_PIPELINEVISUALIZER_IMAGE_QUALITY_BELOW_CTS_2010')}
                {statModal === 'ai_extract'  && msg('UI_PIPELINEVISUALIZER_SUCCESSFULLY_PARSED_BY_AI_OCR')}
                {statModal === 'submitted'   && msg('UI_PIPELINEVISUALIZER_FILED_TO_NGCH_CONFIRM_RETURN')}
                {statModal === 'total'       && msg('UI_PIPELINEVISUALIZER_TOTAL_INWARD_INSTRUMENTS_RECEIVED_TH')}
                {statModal === 'amt_mismatch'&& msg('UI_PIPELINEVISUALIZER_WORDS_VS_FIGURES_AMOUNT_DISCREPANCY')}
                {statModal === 'date_invalid'&& msg('UI_PIPELINEVISUALIZER_NO_STALE_OR_POST_DATED')}
              </div>
            </div>
          </div>
        )
      })()}

      {/* Pool list modal */}
      {poolModal && (
        <PoolListModal
          type={poolModal}
          items={poolModal === 'confirm' ? confirmPool : poolModal === 'return' ? returnPool : reviewDock}
          baseCount={poolModal === 'confirm' ? (isDemo ? 847 : 0) : poolModal === 'return' ? (isDemo ? 124 : 0) : 0}
          onSelect={item => { openItem(item, false); setPoolModal(null) }}
          onClose={() => setPoolModal(null)}
        />
      )}

      {/* Child panel */}
      {selectedItem && (
        <ChildPanel
          item={selectedItem}
          isException={isException}
          onClose={() => setSelectedItem(null)}
        />
      )}
    </>
  )
}

export default function CTSPipelineVisualizer() {
  const { bankId, bankName, bankIfsc, bankType, isSB, isSMB, isDemo } = useBankContext()
  const { isDark } = useTheme()
  return (
    <AppShell>
      <PipelineLiveBoard bankName={bankName} isDark={isDark} />
    </AppShell>
  )
}
