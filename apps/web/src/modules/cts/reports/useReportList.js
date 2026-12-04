import { useEffect, useState } from 'react'
import { listReports } from './reportApi'

// The reports this signed-in user may open; the server decides.
export default function useReportList() {
  const [reports, setReports] = useState([])
  useEffect(() => {
    let live = true
    listReports().then(({ body }) => { if (live && Array.isArray(body?.reports)) setReports(body.reports) })
    return () => { live = false }
  }, [])
  return reports
}
