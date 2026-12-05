/**
 * CTSOutwardQueue — "Outward Q". Actionable, unlike Outward Monitor (view-only).
 *
 * Two tabs:
 *   Human Review   — outward instruments flagged before NGCH filing. Confirm (proceed)
 *                     or Reject (with reason) — both close the review.
 *   STP Rejected   — instruments auto-rejected by STP pre-checks. Only Confirm
 *                     (override, mandatory reason) is offered — they're already rejected.
 *
 * Processing Unit (PU) tagging: every instrument here is tagged bank/branch/PU
 * BEFORE it goes to NGCH (mirrors CRLService's IFSC/MICR -> branch resolution on
 * the backend, per docs/astra-multi-scenario-cts-plan.html). This page shows that
 * tag on every row. Real per-user branch/PU visibility scoping (who is mapped to
 * which PUs) is a backend RBAC feature — see the note at the bottom of this file.
 */
import { scanIdFromInstrumentId } from '../utils/scanId'
import { extractedToRow } from '../utils/extractedFields'
import useMasterNames from '../hooks/useMasterNames'
import { csrfHeader } from '../../../shared/api/csrf'
import { useState, useEffect, useCallback, useRef } from 'react'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { usePageHeader } from '../../../shared/layout/PageHeaderContext'
import { useBankContext } from '../../../shared/context/BankContext'
import useDemoData from '../../../shared/hooks/useDemoData'
import OutwardReviewPanel from '../components/OutwardReviewPanel'
import { demoChequeUrl } from '../demoImages'
import { BANK_CONFIG, sampleSmb } from '../../../shared/config/bank.config'
import { msg } from '../../../shared/messages'
import { bucketShort } from '../bucketLabels'

const API_BASE = import.meta.env.VITE_API_BASE ?? ''

// ─── Mock data ──────────────────────────────────────────────────────────────
// bank_slug mirrors Inward Q's convention: SMB sees only its own bank's rows.
// pu / branch: tagged pre-NGCH, same as the backend CRL resolution.
// bank / branch / pu = presenting bank (Saraswat or SMB that scanned the cheque).
// ocr_fields.bank_name etc. = drawee bank (the bank on which the cheque is drawn).

function ocrFields(over = {}) {
  return {
    date: '19-Jun-2026', payee: over.payee ?? 'Payee', amount_figures: over.amount_figures ?? '₹0',
    amount_words: over.amount_words ?? '', micr: '400160002' + Math.floor(Math.random() * 900 + 100),
    alterations: over.alterations ?? false, ...over,
  }
}

// Build fields_meta from ocr_fields + per-field confidence overrides.
// This models the extracted_value (immutable AI output) vs actual_value (what goes to NGCH).
function makeFieldsMeta(ocr, confidences = {}) {
  const defaults = { date: 0.97, payee: 0.95, amount_figures: 0.93, amount_words: 0.88, micr: 0.99, alterations: 0.99 }
  const out = {}
  Object.keys(defaults).forEach(k => {
    const conf = confidences[k] ?? defaults[k]
    out[k] = {
      extracted_value:      ocr[k] ?? '',
      extracted_confidence: conf,
      extracted_by:         'GOT-OCR2.0',
      actual_value:         ocr[k] ?? '',
      source:               conf >= 0.90 ? 'STP' : 'MANUAL',
      corrected_by:         null,
      corrected_at:         null,
    }
  })
  return out
}

const DEPOSIT_CHANNEL_CFG = {
  PAY_IN_SLIP:     { label: msg('UI_COMMON_PAY_IN_SLIP'), icon: '🧾', clr: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30', clrL: 'text-emerald-700 bg-emerald-50 border-emerald-400' },
  BACK_ANNOTATION: { label: msg('UI_COMMON_BACK_NOTE'),   icon: '✍️',  clr: 'text-sky-400 bg-sky-500/10 border-sky-500/30',             clrL: 'text-sky-700 bg-sky-50 border-sky-400'             },
  KIOSK:           { label: msg('UI_OUTWARDQUEUE_KIOSK_CDM'),   icon: '🏧',  clr: 'text-violet-400 bg-violet-500/10 border-violet-500/30',    clrL: 'text-violet-700 bg-violet-50 border-violet-400'    },
}

const MOCK_HUMAN_REVIEW = [
  {
    instrument_id: 'CHQ-OUT-00512', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.94, iqa_back_bw: 0.93, iqa_front_gray: 0.91,
    account_display: '****4471', payee_display: 'Kiran Traders',
    amount_range: '₹[5L-10L]', micr: '400001002841', bank: BANK_CONFIG.bank_name,
    branch: 'Fort Mumbai Branch', pu: 'UBIN-PU-WEST', bank_slug: BANK_CONFIG.bank_id,
    reason: 'AMOUNT_MISMATCH', reason_label: msg('UI_OUTWARDQUEUE_AMOUNT_WORDS_FIGURES_VARIANCE'), received_at: '11:42 AM',
    scanner_id: 'SCN-FRT-02', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260811_01`,
    ocr_confidence: 0.91, vision_compliance: 0.97, micr_confidence: 0.99,
    checks: { signature_present: true, amount_words_match: false, date_valid: true, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'BACK_ANNOTATION',
    deposit_data: { extracted_account: '4000123471', extracted_mobile: '9876543210', ocr_confidence: 0.91 },
    ocr_fields: ocrFields({
      payee: 'Kiran Traders', amount_figures: '₹7,40,000', amount_words: 'Seven lakhs fifty thousand only', alterations: false,
      bank_name: 'HDFC Bank Ltd.', bank_branch: 'Fort Branch, Mumbai', bank_ifsc: 'HDFC0000060', bank_micr: '400240060',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { amount_words: 0.74, amount_figures: 0.91 }) },
  },
  {
    instrument_id: 'CHQ-OUT-00519', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.91, iqa_back_bw: 0.89, iqa_front_gray: 0.88,
    account_display: '****9021', payee_display: 'Om Enterprises',
    amount_range: '₹[1L-5L]', micr: '400001002855', bank: BANK_CONFIG.bank_name,
    branch: 'FC Road Pune Branch', pu: 'UBIN-PU-WEST', bank_slug: BANK_CONFIG.bank_id,
    reason: 'ENDORSEMENT_IRREGULAR', reason_label: msg('UI_OUTWARDQUEUE_ENDORSEMENT_IRREGULAR'), received_at: '11:47 AM',
    scanner_id: 'SCN-FCR-01', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260811_02`,
    ocr_confidence: 0.95, vision_compliance: 0.88, micr_confidence: 0.98,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: false },
    security_features: { void_pantograph: false, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: false, missing: ['void_pantograph', 'printer_name_cts2010'] },
    deposit_channel: 'PAY_IN_SLIP',
    deposit_data: { depositor_name: 'Om Enterprises', depositor_account: '4000295021', deposit_amount: '₹2,15,000', counter_token: 'T-0019', date: '11/08/2026', branch: 'Ernakulam Main' },
    ocr_fields: ocrFields({
      payee: 'Om Enterprises', amount_figures: '₹2,15,000', amount_words: 'Two lakhs fifteen thousand only',
      bank_name: 'ICICI Bank Ltd.', bank_branch: 'Nariman Point, Mumbai', bank_ifsc: 'ICIC0000001', bank_micr: '400229001',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields) },
  },
  {
    instrument_id: 'CHQ-OUT-00527', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.97, iqa_back_bw: 0.96, iqa_front_gray: 0.95,
    account_display: '****3308', payee_display: 'Deshmukh & Co.',
    amount_range: '₹[10L-1Cr]', micr: '400160002863', bank: sampleSmb(0).name,
    branch: 'Andheri (W)', pu: 'PU-MUM-03', bank_slug: sampleSmb(0).id,
    reason: 'HIGH_VALUE_DUAL_APPROVAL', reason_label: msg('UI_OUTWARDQUEUE_HIGH_VALUE_DUAL_APPROVAL'), received_at: '11:53 AM',
    scanner_id: 'SCN-ANDH-03', lot_number: `LOT_${sampleSmb(0).ifsc}_20260619_01`,
    ocr_confidence: 0.98, vision_compliance: 0.99, micr_confidence: 0.99,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'KIOSK',
    deposit_data: { name: 'Deshmukh & Co.', account: '4000273308', txn_id: 'CDM-027-20260619', timestamp: '10:47 AM  19/06/2026' },
    ocr_fields: ocrFields({
      payee: 'Deshmukh & Co.', amount_figures: '₹42,00,000', amount_words: 'Forty two lakhs only',
      bank_name: 'State Bank of India', bank_branch: 'Fort Branch, Mumbai', bank_ifsc: 'SBIN0000300', bank_micr: '400002003',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { date: 0.99, payee: 0.99, amount_figures: 0.99, amount_words: 0.98, micr: 0.99 }) },
    opa_rule: 'cts_routing.rego · rule: high_value_dual_approval',
  },
]

const MOCK_STP_REJECTED = [
  {
    instrument_id: 'CHQ-OUT-00488', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.72, iqa_back_bw: 0.68, iqa_front_gray: 0.71,
    account_display: '****7712', payee_display: 'Bhagwati Steels',
    amount_range: '₹[1L-5L]', micr: '400001002771', bank: BANK_CONFIG.bank_name,
    branch: 'Anna Salai Chennai Branch', pu: 'UBIN-PU-SOUTH', bank_slug: BANK_CONFIG.bank_id,
    reason: 'CTS_COMPLIANCE_FAILURE', reason_label: msg('UI_OUTWARDQUEUE_CTS_COMPLIANCE_FAILURE_AUTO_REJECTED'), received_at: '10:58 AM',
    scanner_id: 'SCN-ANS-01', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260811_01`,
    ocr_confidence: 0.86, vision_compliance: 0.61, micr_confidence: 0.94,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: false },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'PAY_IN_SLIP',
    deposit_data: { depositor_name: 'Bhagwati Steels', depositor_account: '4000187712', deposit_amount: '₹1,88,000', counter_token: 'T-0088', date: '11/08/2026', branch: 'Aluva' },
    ocr_fields: ocrFields({
      payee: 'Bhagwati Steels', amount_figures: '₹1,88,000', amount_words: 'One lakh eighty eight thousand only',
      bank_name: 'Axis Bank Ltd.', bank_branch: 'Andheri West, Mumbai', bank_ifsc: 'UTIB0000067', bank_micr: '400211067',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { payee: 0.86, amount_figures: 0.88 }) },
    stp_decision: {
      engine: 'CTS-2010 Compliance Validator', rule: 'crossing_lines_missing',
      confidence: 0.61, threshold: 0.85, decided_at: '10:58:41 AM',
      detail: msg('UI_OUTWARDQUEUE_VISION_COMPLIANCE_SCORE_61_BELOW'),
    },
  },
  {
    instrument_id: 'CHQ-OUT-00495', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.94, iqa_back_bw: 0.92, iqa_front_gray: 0.93,
    account_display: '****2245', payee_display: 'Shree Ambika Traders',
    amount_range: '₹[<1L]', micr: '400160002788', bank: 'Andheri Urban Co-op Bank',
    branch: 'Andheri (E)', pu: 'PU-MUM-04', bank_slug: 'smb-mh-andheri',
    reason: 'DATE_INVALID', reason_label: msg('UI_OUTWARDQUEUE_DATE_INVALID_STALE_AUTO_REJECTED'), received_at: '11:05 AM',
    scanner_id: 'SCN-ANDE-02', lot_number: `LOT_${sampleSmb(0).ifsc}_20260619_02`,
    ocr_confidence: 0.93, vision_compliance: 0.95, micr_confidence: 0.97,
    checks: { signature_present: true, amount_words_match: true, date_valid: false, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'BACK_ANNOTATION',
    deposit_data: { extracted_account: '4000272245', extracted_mobile: '9765432100', ocr_confidence: 0.87 },
    ocr_fields: ocrFields({
      payee: 'Shree Ambika Traders', amount_figures: '₹42,500', amount_words: 'Forty two thousand five hundred only', date: '02-Jan-2026',
      bank_name: 'Bank of Baroda', bank_branch: 'Churchgate, Mumbai', bank_ifsc: 'BARB0CHURCH', bank_micr: '400012009',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { date: 0.97 }) },
    stp_decision: {
      engine: 'CTS-2010 Compliance Validator', rule: 'stale_instrument_date',
      confidence: 0.97, threshold: 0.90, decided_at: '11:05:18 AM',
      detail: msg('UI_OUTWARDQUEUE_CHEQUE_DATE_02_JAN_2026'),
    },
  },
]

const MOCK_STP_SUCCESS = [
  {
    instrument_id: 'CHQ-OUT-00461', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.97, iqa_back_bw: 0.96, iqa_front_gray: 0.95,
    account_display: '****9182', payee_display: 'Malabar Trading Co.',
    amount_range: '₹[<1L]', micr: '400001002661', bank: BANK_CONFIG.bank_name,
    branch: 'MG Road Bengaluru Branch', pu: 'UBIN-PU-SOUTH', bank_slug: BANK_CONFIG.bank_id,
    reason: 'STP_CONFIRMED', reason_label: msg('UI_VALIDATIONQUEUE_STP_AUTO_FILED'),
    received_at: '10:15 AM', filed_at: '10:15:03 AM', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260812_01`,
    scanner_id: 'SCN-MGB-01', ngch_ref: 'NGCH-20260812-CTS2-00461',
    ocr_confidence: 0.98, vision_compliance: 0.99, micr_confidence: 0.99,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: null, deposit_data: null,
    ocr_fields: ocrFields({
      payee: 'Malabar Trading Co.', amount_figures: '₹68,000', amount_words: 'Sixty eight thousand only',
      bank_name: 'State Bank of India', bank_branch: 'Kozhikode Main', bank_ifsc: 'SBIN0070275', bank_micr: '673002003',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { date: 0.99, payee: 0.98, amount_figures: 0.98, amount_words: 0.97 }) },
  },
  {
    instrument_id: 'CHQ-OUT-00467', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.96, iqa_back_bw: 0.95, iqa_front_gray: 0.94,
    account_display: '****3340', payee_display: 'Rajasthan Spices Exports',
    amount_range: '₹[1L-5L]', micr: '400001002704', bank: BANK_CONFIG.bank_name,
    branch: 'Connaught Place Delhi Branch', pu: 'UBIN-PU-SOUTH', bank_slug: BANK_CONFIG.bank_id,
    reason: 'STP_CONFIRMED', reason_label: msg('UI_VALIDATIONQUEUE_STP_AUTO_FILED'),
    received_at: '10:28 AM', filed_at: '10:28:07 AM', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260812_01`,
    scanner_id: 'SCN-CPD-01', ngch_ref: 'NGCH-20260812-CTS2-00467',
    ocr_confidence: 0.97, vision_compliance: 0.98, micr_confidence: 0.99,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'PAY_IN_SLIP',
    deposit_data: { depositor_name: 'Kerala Spices Exports', depositor_account: '4000213340', deposit_amount: '₹2,15,000', counter_token: 'T-0041', date: '12/08/2026', branch: 'Ernakulam Main' },
    ocr_fields: ocrFields({
      payee: 'Kerala Spices Exports', amount_figures: '₹2,15,000', amount_words: 'Two lakhs fifteen thousand only',
      bank_name: 'HDFC Bank Ltd.', bank_branch: 'MG Road, Ernakulam', bank_ifsc: 'HDFC0001234', bank_micr: '682240001',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { date: 0.98, payee: 0.97, amount_figures: 0.97, amount_words: 0.96 }) },
  },
  {
    instrument_id: 'CHQ-OUT-00471', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.98, iqa_back_bw: 0.97, iqa_front_gray: 0.96,
    account_display: '****5501', payee_display: 'Dalhousie Auto Parts',
    amount_range: '₹[<1L]', micr: '400001002731', bank: BANK_CONFIG.bank_name,
    branch: 'Dalhousie Kolkata Branch', pu: 'UBIN-PU-SOUTH', bank_slug: BANK_CONFIG.bank_id,
    reason: 'STP_CONFIRMED', reason_label: msg('UI_VALIDATIONQUEUE_STP_AUTO_FILED'),
    received_at: '10:44 AM', filed_at: '10:44:05 AM', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260812_01`,
    scanner_id: 'SCN-DLS-01', ngch_ref: 'NGCH-20260812-CTS2-00471',
    ocr_confidence: 0.99, vision_compliance: 0.99, micr_confidence: 0.99,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'BACK_ANNOTATION',
    deposit_data: { extracted_account: '4000285501', extracted_mobile: '9876501234', ocr_confidence: 0.96 },
    ocr_fields: ocrFields({
      payee: 'Thrissur Auto Parts', amount_figures: '₹52,500', amount_words: 'Fifty two thousand five hundred only',
      bank_name: 'Canara Bank', bank_branch: 'Thrissur Main', bank_ifsc: 'CNRB0000682', bank_micr: '680015001',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { date: 0.99, payee: 0.99, amount_figures: 0.99, amount_words: 0.98, micr: 0.99 }) },
  },
  {
    instrument_id: 'CHQ-OUT-00479', front_bw_url: null, front_gray_url: null,
    iqa_front_bw: 0.95, iqa_back_bw: 0.94, iqa_front_gray: 0.93,
    account_display: '****8826', payee_display: 'Abids Textiles Exports',
    amount_range: '₹[<1L]', micr: '400001002791', bank: BANK_CONFIG.bank_name,
    branch: 'Abids Hyderabad Branch', pu: 'UBIN-PU-SOUTH', bank_slug: BANK_CONFIG.bank_id,
    reason: 'STP_CONFIRMED', reason_label: msg('UI_VALIDATIONQUEUE_STP_AUTO_FILED'),
    received_at: '11:02 AM', filed_at: '11:02:04 AM', lot_number: `LOT_${BANK_CONFIG.ifsc_prefix}0000001_20260812_02`,
    scanner_id: 'SCN-ABD-01', ngch_ref: 'NGCH-20260812-CTS2-00479',
    ocr_confidence: 0.96, vision_compliance: 0.97, micr_confidence: 0.98,
    checks: { signature_present: true, amount_words_match: true, date_valid: true, cts_valid: true },
    security_features: { void_pantograph: true, rupee_symbol: true, micro_lettering: true, printer_name_cts2010: true, missing: [] },
    deposit_channel: 'KIOSK',
    deposit_data: { name: 'Coimbatore Textiles', account: '4000318826', txn_id: 'CDM-012-20260812', timestamp: '11:01 AM  12/08/2026' },
    ocr_fields: ocrFields({
      payee: 'Coimbatore Textiles', amount_figures: '₹88,000', amount_words: 'Eighty eight thousand only',
      bank_name: 'Indian Bank', bank_branch: 'RS Puram, Coimbatore', bank_ifsc: 'IDIB000C001', bank_micr: '641017001',
    }),
    get fields_meta() { return makeFieldsMeta(this.ocr_fields, { date: 0.97, payee: 0.96, amount_figures: 0.96, amount_words: 0.95 }) },
  },
]

// ─── Row card ───────────────────────────────────────────────────────────────

function OutwardRow({ item, isDark, selected, onClick }) {
  const th = isDark
    ? { idle: 'border-white/8 bg-white/5 hover:border-white/15 hover:bg-white/8', id: 'text-slate-500', name: 'text-white', sub: 'text-slate-400' }
    : { idle: 'border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50', id: 'text-slate-400', name: 'text-slate-900', sub: 'text-slate-500' }

  return (
    <button onClick={onClick} className={`w-full text-left rounded-xl border p-4 transition-all ${selected ? 'border-gold-400/40 bg-gold-400/5' : th.idle}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className={`text-[11px] font-mono ${th.id}`}>{item.instrument_id}</div>
          <div className={`text-sm font-semibold ${th.name} mt-0.5 truncate`}>{item.account_display} · {item.payee_display}</div>
          <div className={`text-[10px] mt-0.5 truncate ${th.sub}`}>{item.bank} · {item.branch} · {item.pu}</div>
        </div>
        <span className={`text-[10px] shrink-0 ${th.sub}`}>{item.received_at}</span>
      </div>
      <div className="flex items-center gap-2 flex-wrap mt-2">
        <span className={`text-[10px] font-mono px-2 py-0.5 rounded border ${isDark ? 'text-amber-300 bg-amber-400/10 border-amber-400/20' : 'text-amber-700 bg-amber-100 border-amber-400'}`}>
          {item.reason_label}
        </span>
        {item.deposit_channel && (() => {
          const ch = DEPOSIT_CHANNEL_CFG[item.deposit_channel]
          return ch ? (
            <span className={`text-[9px] font-semibold px-1.5 py-0.5 rounded border inline-flex items-center gap-1 ${isDark ? ch.clr : ch.clrL}`}>
              {ch.icon} {ch.label}
            </span>
          ) : null
        })()}
        <span className={`text-[10px] ml-auto ${th.sub}`}>{item.amount_range}</span>
      </div>
    </button>
  )
}

// ─── STP Success read-only row ──────────────────────────────────────────────

function STPSuccessRow({ item, isDark, selected, onClick }) {
  const th = isDark
    ? { idle: 'border-white/8 bg-white/5 hover:border-emerald-500/30 hover:bg-emerald-500/5', id: 'text-slate-500', name: 'text-white', sub: 'text-slate-400' }
    : { idle: 'border-slate-200 bg-white hover:border-emerald-400 hover:bg-emerald-50/40', id: 'text-slate-400', name: 'text-slate-900', sub: 'text-slate-500' }
  return (
    <button onClick={onClick} className={`w-full text-left rounded-xl border p-4 transition-all ${selected ? 'border-emerald-500/40 bg-emerald-500/5' : th.idle}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className={`text-[11px] font-mono ${th.id}`}>{item.instrument_id}</div>
          <div className={`text-sm font-semibold ${th.name} mt-0.5 truncate`}>{item.account_display} · {item.payee_display}</div>
          <div className={`text-[10px] mt-0.5 truncate ${th.sub}`}>{item.bank} · {item.branch} · {item.pu}</div>
        </div>
        <span className={`text-[10px] shrink-0 ${th.sub}`}>{item.received_at}</span>
      </div>
      <div className="flex items-center gap-2 mt-2">
        <span className={`text-[10px] font-semibold px-2 py-0.5 rounded border ${isDark ? 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30' : 'text-emerald-700 bg-emerald-50 border-emerald-300'}`}>
         {msg('UI_OUTWARDQUEUE_STP_FILED_TO_NGCH')}
        </span>
        <span className={`text-[10px] ml-auto ${th.sub}`}>{item.amount_range}</span>
      </div>
    </button>
  )
}

// ─── STP Success read-only detail panel ─────────────────────────────────────

function STPSuccessPanel({ item, isDark }) {
  const th = {
    panel:   isDark ? 'bg-transparent' : 'bg-slate-50',
    card:    isDark ? 'bg-white/4 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    label:   isDark ? 'text-slate-400' : 'text-slate-500',
    value:   isDark ? 'text-slate-200' : 'text-slate-800',
    mono:    isDark ? 'text-slate-300 font-mono' : 'text-slate-700 font-mono',
  }
  if (!item) return (
    <div className={`flex-1 flex items-center justify-center ${th.panel}`}>
      <div className={`text-sm ${th.label} text-center`}>
        <div className="text-3xl mb-3">✓</div>
       {msg('UI_OUTWARDQUEUE_SELECT_AN_INSTRUMENT_TO_VIEW')}
      </div>
    </div>
  )
  const fields = [
    ['Instrument ID',   item.instrument_id],
    ['Account',         item.account_display],
    ['Payee',           item.payee_display],
    ['Amount Range',    item.amount_range],
    ['MICR',            item.micr],
    ['Bank / Branch',   `${item.bank} · ${item.branch}`],
    ['Processing Unit', item.pu],
    ['Scanner',         item.scanner_id],
    ['Lot',             item.lot_number],
    ['Received',        item.received_at],
    ['Filed to NGCH',   item.filed_at],
    ['NGCH Reference',  item.ngch_ref],
    ['OCR Confidence',  `${(item.ocr_confidence * 100).toFixed(0)}%`],
    ['Vision Score',    `${(item.vision_compliance * 100).toFixed(0)}%`],
    ['MICR Confidence', `${(item.micr_confidence * 100).toFixed(0)}%`],
  ]
  return (
    <div className={`flex-1 overflow-y-auto px-6 py-5 ${th.panel}`}>
      <div className="flex items-center gap-3 mb-5">
        <span className={`text-xs font-semibold px-3 py-1 rounded-full border ${isDark ? 'text-emerald-400 border-emerald-500/40 bg-emerald-500/10' : 'text-emerald-700 border-emerald-300 bg-emerald-50'}`}>
         {msg('UI_OUTWARDQUEUE_STP_CONFIRMED_FILED_TO_NGCH')}
        </span>
        <span className={`text-xs ${th.label}`}>{msg('UI_OUTWARDQUEUE_READ_ONLY_NO_ACTION_REQUIRED')}</span>
      </div>
      <div className={`border rounded-xl overflow-hidden ${th.card} mb-4`}>
        <table className="w-full">
          <tbody>
            {fields.map(([label, val]) => (
              <tr key={label} className={`border-b last:border-0 ${isDark ? 'border-white/5' : 'border-slate-100'}`}>
                <td className={`px-4 py-2.5 text-xs ${th.label} w-40`}>{label}</td>
                <td className={`px-4 py-2.5 text-xs ${th.mono}`}>{val}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {item.stp_detail && (
        <div className={`rounded-xl border px-4 py-3 text-xs ${isDark ? 'border-emerald-500/20 bg-emerald-500/5 text-emerald-300' : 'border-emerald-300 bg-emerald-50 text-emerald-800'}`}>
          {item.stp_detail}
        </div>
      )}
    </div>
  )
}

// ─── Main page ──────────────────────────────────────────────────────────────

// The panel names its buttons its own way; the server accepts CONFIRMED or REJECTED with a text reason.
function filedDecision(action, reason, confirmedText) {
  const approved = action === 'APPROVE_TO_VALIDATION' || action === 'CONFIRMED'
  const text = typeof reason === 'string' ? reason : [reason?.code, reason?.label].filter(v => v !== null && v !== undefined && v !== '').join(' - ')
  return { action: approved ? 'CONFIRMED' : 'REJECTED', reason: text || (approved ? confirmedText : ''), reason_category: approved ? 'confirm' : 'reject' }
}

export default function CTSOutwardQueue() {
  const { isDark } = useTheme()
  const { bankId, isSMB, isDemo: isDemoBuild } = useBankContext()
  // VITE_INWARD_LIVE=true: read the live outward queue (with allocation) even in a DEMO build; default is the sample data.
  const isDemo = isDemoBuild && import.meta.env.VITE_INWARD_LIVE !== 'true'
  const [tab, setTab] = useState('review') // 'review' | 'stp_rejected' | 'stp_success'
  const tabPicked = useRef(false)          // once the user picks a tab, live data never moves them
  const demoReview    = useDemoData(MOCK_HUMAN_REVIEW)
  const demoRejected  = useDemoData(MOCK_STP_REJECTED)
  const demoSuccess   = useDemoData(MOCK_STP_SUCCESS)
  const [review, setReview]     = useState(demoReview)
  const [rejected, setRejected] = useState(demoRejected)
  const [stpSuccess, setStpSuccess] = useState(demoSuccess)
  const [decided, setDecided]   = useState([])
  const [decideError, setDecideError] = useState(null)
  const [selected, setSelected] = useState(null)

  const names = useMasterNames(bankId, !isDemo)

  // POC/PROD: fetch live outward queue from backend every 10s
  const fetchLiveQueue = useCallback(async () => {
    if (isDemo) return
    try {
      const res = await fetch(`${API_BASE}/v1/cts/outward/human-review-queue?limit=500`, { credentials: 'include' })
      if (!res.ok) return
      const data = await res.json()
      const items = data.items ?? []

      // Human-readable labels for outcomes shown on the card reason badge
      const OUTCOME_LABEL = Object.fromEntries(
        ['HUMAN_REVIEW', 'MISMATCH_HELD', 'CTS_REJECTED', 'WORKFLOW_ERROR', 'STP_RETURN', 'STP_CONFIRMED']
          .map(k => [k, msg(`CTS_OUT_Q_OUTCOME_${k}`)]))

      // Mapper: produces the shape OutwardRow / STPSuccessRow expect
      const scanImgUrl = (instrumentId, view = 'front_bw') => {
        const scanId = scanIdFromInstrumentId(instrumentId)
        return `${API_BASE}/v1/cts/outward/scan/image?scan_id=${encodeURIComponent(scanId)}&view=${view}`
      }
      const toRow = (i) => ({
        instrument_id:  i.instrument_id,
        cheque_number:  i.cheque_number || i.instrument_id.slice(-8),
        account_display: '****',
        payee_display:  i.payee_display || '—',
        amount_range:   i.amount_range  || '—',
        bank_slug:      bankId,
        pu:             names.pu[i.branch_id] ?? i.branch_id ?? '—',
        branch:         names.branch[i.branch_id] ?? i.branch_id ?? '—',
        bank:           BANK_CONFIG.bank_name,
        reason:         i.outcome,
        reason_label:   (OUTCOME_LABEL[i.outcome] ?? i.outcome)
                        + (i.bucket ? ` · ${bucketShort(i.bucket)}` : '')
                        + (i.assigned_to ? ` · ${i.assigned_to_me ? msg('CTS_OUT_Q_YOURS') : msg('CTS_OUT_Q_HELD_BY', { holder: i.assigned_to })}` : ''),
        bucket:         i.bucket ?? null,
        assigned_to:    i.assigned_to ?? null,
        assigned_to_me: !!i.assigned_to_me,
        reject_reason:  i.review_reason ?? i.outcome,
        review_reason:  i.review_reason ?? '',
        fraud_score:    i.fraud_score   ?? 0,
        ocr_confidence: i.ocr_confidence ?? null,
        received_at:    i.received_at,
        ...extractedToRow(i.extracted_fields),
        front_bw_url:   scanImgUrl(i.instrument_id, 'front_bw'),
        front_gray_url: scanImgUrl(i.instrument_id, 'front_gray'),
        back_bw_url:    scanImgUrl(i.instrument_id, 'rear_bw'),
      })

      const inReview = items.filter(i => i.outcome === 'HUMAN_REVIEW')
      const inRejected = items.filter(i => i.outcome === 'STP_RETURN' || i.outcome === 'MISMATCH_HELD' ||
        i.outcome === 'CTS_REJECTED' || i.outcome === 'WORKFLOW_ERROR')
      // Open on the tab that has work in it rather than an empty one.
      if (!tabPicked.current && inReview.length === 0 && inRejected.length > 0) setTab('stp_rejected')
      setReview(inReview.map(toRow))
      setRejected(items.filter(i =>
        i.outcome === 'STP_RETURN' || i.outcome === 'MISMATCH_HELD' ||
        i.outcome === 'CTS_REJECTED' || i.outcome === 'WORKFLOW_ERROR'
      ).map(toRow))
      setStpSuccess(items.filter(i => i.outcome === 'STP_CONFIRMED').map(toRow))
    } catch { }
  }, [isDemo, bankId, names])

  useEffect(() => {
    fetchLiveQueue()
    if (!isDemo) {
      const t = setInterval(fetchLiveQueue, 10000)
      return () => clearInterval(t)
    }
  }, [fetchLiveQueue, isDemo])

  const inScope = (item) => (isSMB ? item.bank_slug === bankId : true)

  const reviewQueue   = review.filter(inScope)
  const rejectedQueue = rejected.filter(inScope)
  const successQueue  = stpSuccess.filter(inScope)
  const activeList = tab === 'review' ? reviewQueue : tab === 'stp_rejected' ? rejectedQueue : successQueue

  usePageHeader({
    subtitle: msg('UI_OUTWARDQUEUE_OUTWARD_Q_HUMAN_REVIEW_STP'),
    actions: (
      <div className={`text-[10px] font-mono px-3 py-1.5 rounded-lg border ${isDark ? 'border-white/10 text-slate-300 bg-white/4' : 'border-slate-200 text-slate-600 bg-white'}`}>
        {msg('UI_OUTWARDQUEUE_PENDING', { value: reviewQueue.length + rejectedQueue.length })}
      </div>
    ),
  })

  async function decide(instrumentId, action, reason, corrections) {
    const filed = filedDecision(action, reason, msg('CTS_WF_REVIEW_CONFIRMED_REASON'))
    // demo mode keeps its history as it was
    const entry = { instrument_id: instrumentId, action: isDemo ? action : filed.action, reason: isDemo ? reason : filed.reason, ts: new Date().toLocaleTimeString() }
    setDecided(d => [entry, ...d])
    if (tab === 'review') setReview(r => r.filter(i => i.instrument_id !== instrumentId))
    else setRejected(r => r.filter(i => i.instrument_id !== instrumentId))
    setSelected(null)

    // The server decides: another reviewer may hold the item, and with maker-checker on this is only the first decision.
    // A refusal puts the item back in the list and says why.
    if (isDemo) return
    try {
      const res = await fetch(`${API_BASE}/v1/cts/outward/review/${encodeURIComponent(instrumentId)}/decide`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json', ...csrfHeader() },
        body: JSON.stringify(corrections ? { ...filed, corrections } : filed),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        setDecided(d => d.filter(e => e !== entry))
        setDecideError(`${instrumentId}: ${err.detail || `HTTP ${res.status}`}`)
        fetchLiveQueue()
      } else {
        // an approval can be recorded without the cheque reaching a lot: say so
        const result = await res.json().catch(() => ({}))
        // also say which lot an approved held cheque went to, and when it was carried forward
        setDecideError(result.released_to_lot === false || result.lot_id ? `${instrumentId}: ${result.message}` : null)
      }
    } catch (err) {
      setDecided(d => d.filter(e => e !== entry))
      setDecideError(`${instrumentId}: ${err.message}`)
      fetchLiveQueue()
    }
  }

  function selectItem(item) {
    setSelected(item)
  }

  const th = {
    page: isDark ? 'bg-transparent' : 'bg-slate-50',
    divider: isDark ? 'border-white/8' : 'border-slate-200',
    muted: isDark ? 'text-slate-400' : 'text-slate-500',
    empty: isDark ? 'text-slate-500' : 'text-slate-400',
  }

  return (
    <AppShell>
      <div className={`flex h-full ${th.page}`}>
        {/* List column */}
        <div className={`w-96 shrink-0 border-r ${th.divider} flex flex-col`}>
          {decideError && (
            <div role="alert" className="px-3 py-2 text-xs text-red-400 border-b border-red-500/30">{decideError}</div>
          )}
          {/* Tabs */}
          <div className={`flex gap-1 px-3 pt-3 border-b ${th.divider} pb-2`}>
            {[['review', 'Human Review', reviewQueue.length], ['stp_rejected', 'Rejected', rejectedQueue.length], ['stp_success', 'STP Success', successQueue.length]].map(([key, label, count]) => (
              <button
                key={key}
                onClick={() => { tabPicked.current = true; setTab(key); setSelected(null) }}
                className={`flex-1 text-[11px] font-semibold px-2 py-2 rounded-lg border transition-all flex items-center justify-center gap-1.5 ${
                  tab === key
                    ? (isDark ? 'bg-white/10 text-white border-white/15' : 'bg-slate-800 text-white border-slate-800')
                    : (isDark ? 'text-slate-400 border-white/8 hover:bg-white/5' : 'text-slate-500 border-slate-200 hover:bg-slate-50')
                }`}
              >
                {label}
                <span className={`text-[9px] font-mono px-1.5 rounded-full ${tab === key ? 'bg-white/20' : (isDark ? 'bg-white/10' : 'bg-slate-200')}`}>{count}</span>
              </button>
            ))}
          </div>

          <div className="flex-1 overflow-y-auto px-3 py-3 space-y-2">
            {activeList.length === 0 && (
              <div className={`text-center ${th.empty} text-sm py-12`}>
                <div className="text-3xl mb-2">✓</div>
                <div>{tab === 'review' ? msg('UI_OUTWARDQUEUE_NO_ITEMS_AWAITING_REVIEW') : msg('UI_OUTWARDQUEUE_NO_STP_REJECTIONS_PENDING')}</div>
              </div>
            )}
            {activeList.map(item => (
              tab === 'stp_success'
                ? <STPSuccessRow key={item.instrument_id} item={item} isDark={isDark}
                    selected={selected?.instrument_id === item.instrument_id} onClick={() => selectItem(item)} />
                : <OutwardRow key={item.instrument_id} item={item} isDark={isDark}
                    selected={selected?.instrument_id === item.instrument_id} onClick={() => selectItem(item)} />
            ))}

            {decided.length > 0 && (
              <>
                <div className={`text-[10px] ${th.muted} uppercase tracking-widest pt-3 pb-1 px-1`}>{msg('UI_COMMON_DECIDED_THIS_SESSION')}</div>
                {decided.map(d => (
                  <div key={d.instrument_id} className={`rounded-xl border px-4 py-3 opacity-50 ${isDark ? 'border-white/5 bg-white/5' : 'border-slate-100 bg-slate-50'}`}>
                    <div className="flex items-center justify-between">
                      <span className={`text-[11px] font-mono ${th.muted}`}>{d.instrument_id}</span>
                      <span className={`text-[10px] font-semibold ${d.action === 'CONFIRMED' ? 'text-emerald-500' : 'text-red-500'}`}>
                        {d.action === 'CONFIRMED' ? msg('UI_COMMON_CONFIRMED_2') : msg('UI_OUTWARDQUEUE_REJECTED')}
                      </span>
                    </div>
                  </div>
                ))}
              </>
            )}
          </div>
        </div>

        {/* Decision panel — tabKind drives footer visibility; stp_success shows read-only banner */}
        <OutwardReviewPanel item={selected} tabKind={tab} onDecision={decide} isDark={isDark} canCorrect={!isDemo && tab !== 'stp_success'} />
      </div>
    </AppShell>
  )
}

// ─── PU / branch scoping — current state and what's next ───────────────────
//
// Every row above is tagged bank / branch / pu (mirrors the backend CRLService
// IFSC/MICR -> BranchResolution mapping that runs before NGCH filing). Today the
// frontend only enforces bank-level scoping (isSMB -> own bank_slug only, same
// pattern as Inward Q), because there is no live backend feeding this page yet.
//
// Real branch/PU-level scoping needs a user->PU/branch assignment, which is a
// backend RBAC extension (a user record listing which PU(s)/branch(es) they may
// see), enforced server-side the same way bank_id isolation is enforced today —
// not something this frontend mock can decide on its own.
