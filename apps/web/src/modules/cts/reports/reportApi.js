const API = import.meta.env.VITE_API_BASE || ''
const BASE = `${API}/v1/cts/reports`

const query = (filters) => {
  const q = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString()
  return q ? `?${q}` : ''
}

// Never throws: the caller gets the status, and a status of 0 means the service could not be reached.
export async function getJson(url) {
  try {
    const res = await fetch(url, { credentials: 'include' })
    return { status: res.status, body: res.ok ? await res.json() : null }
  } catch {
    return { status: 0, body: null }
  }
}

export const listReports = () => getJson(BASE)
export const readReport = (id, filters) => getJson(`${BASE}/${encodeURIComponent(id)}${query(filters)}`)
export const getMasters = async (bankId) => {
  const [b, p, s] = await Promise.all([getJson(`${API}/v1/branches?limit=100`), getJson(`${API}/v1/processing-units?bank_id=${encodeURIComponent(bankId)}`),
    getJson(`${API}/v1/cts/smb?active_only=false`)])   // refused for anyone but the sponsor bank: no list, no filter
  return {
    subMembers: (s.body?.sub_members ?? []).map(x => [x.sub_member_id, x.bank_name]),
    units: (p.body?.processing_units ?? []).map(u => [u.pu_id, u.pu_name]),
    branches: (b.body?.branches ?? []).map(x => [x.branch_id, x.branch_name]),
  }
}

// The file is built and audited by the server; the browser only saves it.
export async function downloadReport(id, filters) {
  try {
    const res = await fetch(`${BASE}/${encodeURIComponent(id)}/csv${query(filters)}`, { credentials: 'include' })
    if (!res.ok) return { ok: false }
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a')
    a.href = url
    a.download = `${id}.csv`
    a.click()
    URL.revokeObjectURL(url)
    return { ok: true, truncated: res.headers.get('X-Report-Truncated') === 'true' }
  } catch {
    return { ok: false }
  }
}
