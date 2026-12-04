"""Write what is learnt about an inward cheque back to its row, so reports can be built from it.

Both writes are best-effort: a failure is logged and never delays or changes a decision or a filing.
"""
from __future__ import annotations

from typing import Any

import structlog

from shared.utils.instrument_uuid import to_instrument_uuid

log = structlog.get_logger()

# Branch, processing unit and sub-member come from the account's home branch in the account vault.
_LINK_BRANCH_SQL = """
UPDATE cts.cheque_instruments AS ci
   SET branch_id = b.branch_id,
       pu_id = b.pu_id,
       sub_member_id = (SELECT s.sub_member_id FROM cts.sub_member_banks s WHERE s.sub_member_id::text = b.smb_id::text)
  FROM cts.account_vault v
  JOIN cts.branches b ON b.bank_id = v.bank_id AND b.branch_ifsc = v.branch_ifsc
 WHERE ci.instrument_id = $1 AND ci.bank_id = $2
   AND v.bank_id = ci.bank_id AND v.account_hash = ci.account_hash AND v.branch_ifsc <> ''
""".strip()

_RECORD_FILING_SQL = """
UPDATE cts.cheque_instruments
   SET filed_at = now(),
       status = 'FILED',
       final_decision = $3,
       ngch_acknowledgement_id = $4,
       decision_recorded_at = now(),
       iet_breached = extract(epoch FROM now()) > iet_deadline
 WHERE instrument_id = $1 AND bank_id = $2 AND direction = 'INWARD' AND filed_at IS NULL
""".strip()


async def _write(conn: Any, event: str, bank_id: str, instrument_id: str, sql: str, *extra: Any) -> bool:
    if conn is None:
        log.warning(f"{event}.db_unavailable", bank_id=bank_id, instrument_id=instrument_id)
        return False
    try:
        await conn.execute(sql, to_instrument_uuid(bank_id, instrument_id), bank_id, *extra)
        return True
    except Exception as exc:
        log.warning(f"{event}.failed", bank_id=bank_id, instrument_id=instrument_id, error=str(exc))
        return False


async def link_branch(conn: Any, bank_id: str, instrument_id: str) -> bool:
    return await _write(conn, "instrument_record.branch", bank_id, instrument_id, _LINK_BRANCH_SQL)


async def record_filing(conn: Any, bank_id: str, instrument_id: str, decision: str, acknowledgement_id: str) -> bool:
    return await _write(conn, "instrument_record.filing", bank_id, instrument_id, _RECORD_FILING_SQL,
                        decision, acknowledgement_id)
