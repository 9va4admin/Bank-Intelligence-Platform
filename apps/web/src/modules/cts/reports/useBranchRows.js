import { useEffect, useState } from 'react'

const API = import.meta.env.VITE_API_BASE || ''
const get = (path) => fetch(`${API}${path}`, { credentials: 'include' }).then(r => (r.ok ? r.json() : null))

// With VITE_BRANCH_MASTER_LIVE=true the sample figures are shown against the bank's own branch and PU names.
// If the masters cannot be read, the sample ids stay.
export default function useBranchRows(sampleRows, bankId) {
  const live = import.meta.env.VITE_BRANCH_MASTER_LIVE === 'true'
  const [masters, setMasters] = useState(null)
  useEffect(() => {
    if (!live) return
    Promise.all([get('/v1/branches?limit=100'), get(`/v1/processing-units?bank_id=${bankId}`)])
      .then(([b, p]) => {
        const names = Object.fromEntries((p?.processing_units ?? []).map(u => [u.pu_id, u.pu_name]))
        const own = (b?.branches ?? []).filter(x => !x.smb_id)
        if (own.length) setMasters(own.map(x => [names[x.pu_id] ?? x.pu_id ?? '—', x.branch_name]))
      })
      .catch(() => {})
  }, [live, bankId])
  return masters ? masters.map((m, i) => [...m, ...sampleRows[i % sampleRows.length].slice(2)]) : sampleRows
}
