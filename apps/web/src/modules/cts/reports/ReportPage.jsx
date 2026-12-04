import { useState } from 'react'
import { useParams } from 'react-router-dom'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { msg } from '../../../shared/messages'
import { REPORTS } from './reportData'
import useBranchRows from './useBranchRows'

// A leading = + - @ would be run as a formula by a spreadsheet.
const cell = (v) => {
  const s = String(v)
  return `"${(/^[=+\-@]/.test(s) ? `'${s}` : s).replaceAll('"', '""')}"`
}

export const toCsv = (headers, rows) =>
  [[msg('UI_RPT_SAMPLE_NOTICE')], headers, ...rows].map(r => r.map(cell).join(',')).join('\n')

function download(name, text) {
  const url = URL.createObjectURL(new Blob([`﻿${text}`], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `${name}-sample.csv`
  a.click()
  URL.revokeObjectURL(url)
}

function Report({ report, isDark }) {
  const { isSMB, bankId } = useBankContext()
  const named = useBranchRows(report.rows, bankId)
  const [pu, setPu] = useState('')
  const [branch, setBranch] = useState('')
  const th = {
    card: isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body: isDark ? 'text-slate-300' : 'text-slate-700',
    muted: isDark ? 'text-slate-400' : 'text-slate-500',
    row: isDark ? 'border-white/5' : 'border-slate-100',
    input: isDark ? 'bg-navy-900 border-white/10 text-slate-200' : 'bg-white border-slate-200 text-slate-700',
  }
  // These sample rows are the sponsor bank's own branches, so a sub-member sees none of them.
  const all = isSMB ? [] : named
  const rows = all.filter(r => (!pu || r[0] === pu) && (!branch || r[1] === branch))
  const headers = report.columns.map(k => msg(k))
  const select = (label, value, set, options) => (
    <label className={`flex items-center gap-1.5 text-[11px] ${th.muted}`}>{label}
      <select aria-label={label} value={value} onChange={e => set(e.target.value)} className={`border rounded-lg px-2 py-1 text-xs ${th.input}`}>
        <option value="">{msg('UI_RPT_ALL')}</option>
        {options.map(o => <option key={o} value={o}>{o}</option>)}
      </select>
    </label>
  )
  return (
    <>
      <h1 className={`text-lg font-semibold ${th.heading}`}>{msg(report.title)}</h1>
      <p className={`text-xs mt-0.5 mb-3 ${th.muted}`}>{msg(report.desc)}</p>
      <div className={`text-xs px-3 py-2 rounded-lg border mb-3 ${isDark ? 'bg-amber-900/20 border-amber-700/40 text-amber-300' : 'bg-amber-50 border-amber-200 text-amber-700'}`}>
        {msg('UI_RPT_SAMPLE_NOTICE')}
      </div>
      <div className="flex items-center gap-3 flex-wrap mb-3">
        <span className={`text-[11px] ${th.muted}`}>{msg('UI_RPT_DATE')}: <span className="font-mono">2026-12-04</span></span>
        {select(msg('UI_RPT_PU'), pu, setPu, [...new Set(all.map(r => r[0]))])}
        {select(msg('UI_RPT_BRANCH'), branch, setBranch, [...new Set(all.map(r => r[1]))])}
        <button type="button" onClick={() => download(report.id, toCsv(headers, rows))}
          className={`ml-auto text-xs px-3 py-1.5 rounded-lg border font-medium ${th.input}`}>{msg('UI_RPT_DOWNLOAD')}</button>
      </div>
      <div className={`border rounded-xl overflow-x-auto ${th.card}`}>
        <table className="w-full text-xs">
          <thead>
            <tr className={`border-b ${th.row}`}>
              {headers.map(h => <th key={h} className={`text-left font-semibold px-3 py-2 ${th.muted}`}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className={`border-b last:border-b-0 ${th.row}`}>
                {r.map((v, j) => <td key={j} className={`px-3 py-2 ${th.body}`}>{v}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <div className={`px-3 py-4 text-xs ${th.muted}`}>{msg('UI_RPT_NO_ROWS')}</div>}
      </div>
    </>
  )
}

export default function ReportPage() {
  const { isDark } = useTheme()
  const { reportId } = useParams()
  const report = REPORTS.find(r => r.id === reportId)
  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto px-6 py-5 ${isDark ? 'bg-navy-950' : 'bg-slate-50'}`}>
        {report ? <Report key={report.id} report={report} isDark={isDark} />
          : <p className="text-sm text-slate-500">{msg('UI_RPT_NOT_FOUND')}</p>}
      </div>
    </AppShell>
  )
}
