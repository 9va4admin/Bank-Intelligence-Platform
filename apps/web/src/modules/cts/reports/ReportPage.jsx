import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import AppShell from '../../../shared/layout/AppShell'
import { useTheme } from '../../../shared/theme/ThemeContext'
import { useBankContext } from '../../../shared/context/BankContext'
import { msg } from '../../../shared/messages'
import { downloadReport, getMasters, readReport } from './reportApi'

const NO_FILTERS = { date_from: '', date_to: '', pu: '', branch: '', smb: '', person: '' }

function Report({ reportId, isDark }) {
  const { bankId } = useBankContext()
  const [query] = useSearchParams()
  // A link may open a report already narrowed to one sub-member.
  const [filters, setFilters] = useState(() => ({ ...NO_FILTERS, smb: query.get('smb') ?? '' }))
  const [cursor, setCursor] = useState('')
  const [result, setResult] = useState(null)
  const [masters, setMasters] = useState({ units: [], branches: [], subMembers: [] })
  const [bySubMember, setBySubMember] = useState(false)   // kept while the next page loads
  const [byUser, setByUser] = useState(false)
  const [notice, setNotice] = useState('')
  const th = {
    card: isDark ? 'bg-navy-900 border-white/8' : 'bg-white border-slate-200',
    heading: isDark ? 'text-white' : 'text-slate-900',
    body: isDark ? 'text-slate-300' : 'text-slate-700',
    muted: isDark ? 'text-slate-400' : 'text-slate-500',
    row: isDark ? 'border-white/5' : 'border-slate-100',
    input: isDark ? 'bg-navy-900 border-white/10 text-slate-200' : 'bg-white border-slate-200 text-slate-700',
    warn: isDark ? 'bg-amber-900/20 border-amber-700/40 text-amber-300' : 'bg-amber-50 border-amber-200 text-amber-700',
  }

  useEffect(() => {
    let live = true
    getMasters(bankId).then(m => { if (live) setMasters(m) })
    return () => { live = false }
  }, [bankId])

  useEffect(() => {
    let live = true
    setResult(null)
    readReport(reportId, { ...filters, cursor }).then(r => {
      if (!live) return
      setResult(r)
      if (r.body) { setBySubMember(Boolean(r.body.by_sub_member)); setByUser(Boolean(r.body.by_user)) }
    })
    return () => { live = false }
  }, [reportId, filters, cursor])

  const set = (name) => (e) => { setFilters(f => ({ ...f, [name]: e.target.value })); setCursor(''); setNotice('') }
  const save = async () => {
    const res = await downloadReport(reportId, filters)
    setNotice(!res.ok ? msg('UI_RPT_DOWNLOAD_FAILED') : res.truncated ? msg('UI_RPT_TRUNCATED') : '')
  }
  const field = (label, control) => <label className={`flex items-center gap-1.5 text-[11px] ${th.muted}`}>{label}{control}</label>
  const control = `border rounded-lg px-2 py-1 text-xs ${th.input}`
  const dateInput = (label, name) => field(label,
    <input type="date" aria-label={label} value={filters[name]} onChange={set(name)} className={control} />)
  const select = (label, name, options) => field(label,
    <select aria-label={label} value={filters[name]} onChange={set(name)} className={control}>
      <option value="">{msg('UI_RPT_ALL')}</option>
      {options.map(([id, text]) => <option key={id} value={id}>{text}</option>)}
    </select>)

  const data = result?.body
  return (
    <>
      <h1 className={`text-lg font-semibold ${th.heading}`}>{data?.title ?? msg('UI_APPSHELL_REPORTS')}</h1>
      {data && <p className={`text-xs mt-0.5 mb-3 font-mono ${th.muted}`}>{data.date_from} – {data.date_to}</p>}
      <div className="flex items-center gap-3 flex-wrap my-3">
        {dateInput(msg('UI_RPT_FROM'), 'date_from')}
        {dateInput(msg('UI_RPT_TO'), 'date_to')}
        {!byUser && select(msg('UI_RPT_PU'), 'pu', masters.units)}
        {!byUser && select(msg('UI_RPT_BRANCH'), 'branch', masters.branches)}
        {byUser && field(msg('UI_RPT_USER'),
          <input aria-label={msg('UI_RPT_USER')} value={filters.person} onChange={set('person')} className={control} />)}
        {bySubMember && masters.subMembers.length > 0 && select(msg('UI_RPT_SUB_MEMBER'), 'smb', masters.subMembers)}
        {data && <button type="button" onClick={save} className={`ml-auto text-xs px-3 py-1.5 rounded-lg border font-medium ${th.input}`}>{msg('UI_RPT_DOWNLOAD')}</button>}
      </div>
      {notice && <div role="status" className={`text-xs px-3 py-2 rounded-lg border mb-3 ${th.warn}`}>{notice}</div>}
      {!result && <p className={`text-xs ${th.muted}`}>{msg('UI_RPT_LOADING')}</p>}
      {result && !data && (
        <p className={`text-xs ${th.muted}`}>
          {msg(result.status === 404 ? 'UI_RPT_NOT_FOUND' : result.status === 422 ? 'UI_RPT_BAD_DATES' : 'UI_RPT_UNAVAILABLE')}
        </p>
      )}
      {data && (
        <div className={`border rounded-xl overflow-x-auto ${th.card}`}>
          <table className="w-full text-xs">
            <thead>
              <tr className={`border-b ${th.row}`}>
                {data.columns.map(c => <th key={c.field} className={`text-left font-semibold px-3 py-2 ${th.muted}`}>{c.label}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r, i) => (
                <tr key={i} className={`border-b last:border-b-0 ${th.row}`}>
                  {r.map((v, j) => <td key={j} className={`px-3 py-2 ${v === null ? th.muted : th.body}`}>{v === null ? msg('UI_RPT_NOT_RECORDED') : v}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
          {data.rows.length === 0 && <div className={`px-3 py-4 text-xs ${th.muted}`}>{msg('UI_RPT_NO_ROWS')}</div>}
        </div>
      )}
      {data && (cursor || data.next_cursor) && (
        <div className="flex gap-2 mt-3">
          <button type="button" disabled={!cursor} onClick={() => setCursor('')} className={`${control} disabled:opacity-40`}>{msg('UI_RPT_FIRST_PAGE')}</button>
          <button type="button" disabled={!data.next_cursor} onClick={() => setCursor(data.next_cursor)} className={`${control} disabled:opacity-40`}>{msg('UI_RPT_NEXT_PAGE')}</button>
        </div>
      )}
    </>
  )
}

export default function ReportPage() {
  const { isDark } = useTheme()
  const { reportId } = useParams()
  return (
    <AppShell>
      <div className={`flex-1 overflow-y-auto px-6 py-5 ${isDark ? 'bg-navy-950' : 'bg-slate-50'}`}>
        <Report key={reportId} reportId={reportId} isDark={isDark} />
      </div>
    </AppShell>
  )
}
