import { useEffect, useState } from 'react'

const API = import.meta.env.VITE_API_BASE || ''
const get = (path) => fetch(`${API}${path}`, { credentials: 'include' }).then(r => (r.ok ? r.json() : null)).catch(() => null)
const NONE = { branch: {}, pu: {} }

// branch_id -> the bank's own branch name and processing-unit name, from Branch Master and PU Master.
// An id the masters do not know stays as it is.
export default function useMasterNames(bankId, enabled = true) {
  const [names, setNames] = useState(NONE)
  useEffect(() => {
    if (!enabled) return
    Promise.all([get('/v1/branches?limit=100'), get(`/v1/processing-units?bank_id=${bankId}`)]).then(([b, p]) => {
      const units = Object.fromEntries((p?.processing_units ?? []).map(u => [u.pu_id, u.pu_name]))
      const list = b?.branches ?? []
      setNames({
        branch: Object.fromEntries(list.map(x => [x.branch_id, x.branch_name])),
        pu: Object.fromEntries(list.map(x => [x.branch_id, units[x.pu_id] ?? x.pu_id])),
      })
    })
  }, [bankId, enabled])
  return names
}
