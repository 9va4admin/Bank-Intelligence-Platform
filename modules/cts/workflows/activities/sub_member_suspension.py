"""Is this inward cheque drawn on a sub-member bank the sponsor has suspended?

The drawee bank is matched on the MICR sort code (registered prefix, longest first), then on the IFSC bank code.
"""
from typing import Any

from temporalio import activity

from shared.observability.otel_setup import get_tracer

tracer = get_tracer(__name__)

_SQL = """
SELECT sub_member_id, is_active
  FROM cts.sub_member_banks
 WHERE bank_id = $1
   AND (($2 <> '' AND $2 LIKE micr_prefix || '%') OR ($3 <> '' AND upper(left(ifsc_prefix, 4)) = $3))
 ORDER BY ($2 <> '' AND $2 LIKE micr_prefix || '%') DESC, length(micr_prefix) DESC
 LIMIT 1
"""


@activity.defn(name="check_sub_member_suspension")
async def check_sub_member_suspension(inp: dict, db: Any = None) -> dict:
    with tracer.start_as_current_span("activity.check_sub_member_suspension") as span:
        span.set_attribute("bank_id", inp["bank_id"])
        if db is None:
            raise RuntimeError("no database for the sub-member suspension check")
        row = await db.fetchrow(_SQL, inp["bank_id"], (inp.get("sort_code") or "").strip(),
                                (inp.get("ifsc") or "").strip()[:4].upper())
        if row is None:
            return {"suspended": False, "sub_member_id": None}
        return {"suspended": not row["is_active"], "sub_member_id": row["sub_member_id"]}
