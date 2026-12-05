"""The 13 clearing reports: who may open each one, how far they see, and the SQL behind it.

Scope is applied in one place (build_query), around every report: bank, sub-member, processing unit, branch and, for
reviewers, their own rows. A filter chosen on screen can only narrow it. A row with no recorded branch or unit is
hidden from anyone limited to branches or units. A value the platform does not record is NULL, never zero.
No report returns a customer name or a full account number.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import time
from dataclasses import dataclass
from typing import Any, Optional
from zoneinfo import ZoneInfo

from modules.cts.compliance.models import ReturnReasonCode, is_customer_fault
from modules.cts.outward_sessions import parse_cutoffs
from shared.auth.rbac import BankType, Role, UserContext

_ANY_PU = "ALL"
_SMB_REPORTS = {"daily-clearing", "iet-compliance", "return-reasons", "high-value", "smb-activity"}
_SMB_ROLES = {Role.SMB_ADMIN, Role.SMB_EDITOR, Role.SMB_VIEWER}


@dataclass(frozen=True)
class Settings:
    """Bank settings the figures depend on."""
    timezone: str = "Asia/Kolkata"
    near_miss_minutes: int = 15
    fraud_threshold: float = 0.72
    custody_hold_days: int = 7
    pps_min_amount: float = 500000.0      # rupees: positive pay is required from this amount
    cutoffs: tuple = ("14:30",)           # outward session cut-offs, local time


@dataclass(frozen=True)
class Report:
    id: str
    title_key: str
    columns: tuple          # (field, column heading message key)
    sql: str                # yields the fields plus pu_id, branch_id, smb_id
    roles: frozenset
    units: bool = True          # False: no processing unit / branch columns, newest first

    @property
    def by_user(self) -> bool:
        return any(f == "user_name" for f, _ in self.columns)

    @property
    def by_sub_member(self) -> bool:
        # a row that names its branch takes the branch's sub-member; only rows with neither cannot be narrowed
        return not ("NULL::text AS smb_id" in self.sql and "NULL::text AS branch_id" in self.sql)


def _columns(*pairs: str) -> tuple:
    return tuple((f, f"UI_RPT_COL_{k}") for f, k in (p.split(":") for p in pairs))


def _day(column: str) -> str:
    return f"{column} >= :starts AND {column} < :ends"


_OUTCOME = "COALESCE(ci.decision_outcome, d.decision)"
# The latest system decision of each cheque, read once and joined: a lookup per cheque is one database round trip each.
# A decision is never made before its cheque arrives, so the period's start bounds what has to be read.
_DECISIONS = ("LEFT JOIN (SELECT DISTINCT ON (a.instrument_id) a.instrument_id, a.decision, a.decision_reason, "
              "a.processing_duration_ms FROM cts.agent_decisions a WHERE a.bank_id = :bank AND a.created_at >= :starts "
              "ORDER BY a.instrument_id, a.created_at DESC) d ON d.instrument_id = ci.instrument_id")
_UNFILED_PAST = "(ci.filed_at IS NULL AND extract(epoch FROM now()) > ci.iet_deadline)"
_ITEM = "COALESCE(ci.ngch_instrument_ref, ci.instrument_id::text)"

# The reason codes the review screen sends, mapped to the NPCI return code that decides who is at fault.
_REVIEW_REASON_CODES = {
    "FUNDS_INSUFFICIENT": ReturnReasonCode.INSUFFICIENT_FUNDS, "ACCOUNT_CLOSED": ReturnReasonCode.ACCOUNT_CLOSED,
    "STOP_PAYMENT": ReturnReasonCode.STOP_PAYMENT, "SIGNATURE_DIFFER": ReturnReasonCode.SIGNATURE_MISMATCH,
    "ALTERATION": ReturnReasonCode.ALTERATION_CTS, "AMOUNT_MISMATCH": ReturnReasonCode.AMOUNT_WORDS_FIGURES_DIFFER,
    "ACCOUNT_FROZEN": ReturnReasonCode.ACCOUNT_FROZEN, "STALE_CHEQUE": ReturnReasonCode.STALE_CHEQUE}
REVIEW_REASON_FAULT = {code: "YES" if is_customer_fault(npci.value) else "NO" for code, npci in _REVIEW_REASON_CODES.items()}
_FAULT = ("CASE " + " ".join(f"WHEN h.reviewer_decision = 'RETURN' AND h.reviewer_notes = '{c}' THEN '{v}'"
                             for c, v in REVIEW_REASON_FAULT.items()) + " END")
# an accepted outward scan made after the day's last cut-off missed that day's clearing
_LATE = ("(e.outcome = 'ACCEPTED' AND ((e.scanned_at AT TIME ZONE 'UTC') + make_interval(mins => :tz_minutes))::time "
         "> (time '00:00' + make_interval(mins => :cutoff_minutes)))")
_SCAN_PROBLEM = f"(e.outcome LIKE '%REJECT%' OR e.mismatch_id IS NOT NULL OR {_LATE})"

MANAGER, COMPLIANCE, REVIEWER = Role.OPS_MANAGER, Role.COMPLIANCE_OFFICER, Role.OPS_REVIEWER
FRAUD, IT_ADMIN, BRANCH, EXAMINER = Role.FRAUD_ANALYST, Role.BANK_IT_ADMIN, Role.BRANCH_MANAGER, Role.RBI_EXAMINER


def _report(report_id: str, title: str, roles: tuple, columns: tuple, sql: str) -> Report:
    return Report(report_id, f"UI_RPT_T_{title}",
                  _columns("processing_unit:PROCESSING_UNIT", "branch:BRANCH", *columns), " ".join(sql.split()),
                  frozenset(roles) | {Role.PLATFORM_ADMIN})


REPORTS: dict[str, Report] = {r.id: r for r in (
    _report("daily-clearing", "DAILY_CLEARING_SUMMARY", (MANAGER,),
            ("inward_items:INWARD_ITEMS", "auto_confirmed:AUTO_CONFIRMED", "auto_returned:AUTO_RETURNED",
             "human_review:HUMAN_REVIEW", "outward_items:OUTWARD_ITEMS", "pending:PENDING"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id,
               count(*) FILTER (WHERE ci.direction = 'INWARD') AS inward_items,
               count(*) FILTER (WHERE ci.direction = 'INWARD' AND {_OUTCOME} = 'STP_CONFIRM') AS auto_confirmed,
               count(*) FILTER (WHERE ci.direction = 'INWARD' AND {_OUTCOME} = 'STP_RETURN') AS auto_returned,
               count(*) FILTER (WHERE ci.direction = 'INWARD' AND {_OUTCOME} = 'HUMAN_REVIEW') AS human_review,
               count(*) FILTER (WHERE ci.direction = 'OUTWARD') AS outward_items,
               count(*) FILTER (WHERE ci.direction = 'INWARD' AND ci.filed_at IS NULL) AS pending
          FROM cts.cheque_instruments ci
          {_DECISIONS}
         WHERE ci.bank_id = :bank AND {_day('ci.received_at')}
         GROUP BY 1, 2, 3"""),
    _report("iet-compliance", "IET_COMPLIANCE", (MANAGER, COMPLIANCE),
            ("items:ITEMS", "within_deadline:WITHIN_DEADLINE", "near_misses:NEAR_MISSES", "breaches:BREACHES",
             "median_decision_s:MEDIAN_DECISION_S"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id,
               count(*) AS items,
               count(*) FILTER (WHERE ci.filed_at IS NOT NULL AND NOT ci.iet_breached) AS within_deadline,
               count(*) FILTER (WHERE ci.filed_at IS NOT NULL AND NOT ci.iet_breached
                                  AND extract(epoch FROM ci.filed_at) > ci.iet_deadline - :near_miss_seconds) AS near_misses,
               count(*) FILTER (WHERE ci.iet_breached OR {_UNFILED_PAST}) AS breaches,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY d.processing_duration_ms) / 1000.0)::numeric, 1) AS median_decision_s
          FROM cts.cheque_instruments ci
          {_DECISIONS}
         WHERE ci.bank_id = :bank AND ci.direction = 'INWARD' AND {_day('ci.received_at')}
         GROUP BY 1, 2, 3"""),
    _report("return-reasons", "RETURN_REASON_ANALYSIS", (MANAGER, COMPLIANCE),
            ("reason:REASON", "items:ITEMS", "value_band:VALUE_BAND", "customer_fault:CUSTOMER_FAULT"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id,
               CASE WHEN h.reviewer_decision = 'RETURN'
                    THEN substring(h.reviewer_notes FROM '^[A-Z0-9_]+$')
                    WHEN h.status = 'TIMED_OUT' AND h.reviewer_decision IS NULL THEN 'REVIEW_TIMED_OUT'
                    ELSE substring(split_part(d.decision_reason, ':', 1) FROM '^[A-Za-z0-9_]+$') END AS reason,
               count(DISTINCT ci.instrument_id) AS items, ci.amount_range AS value_band, {_FAULT} AS customer_fault
          FROM cts.cheque_instruments ci
          {_DECISIONS}
          LEFT JOIN (SELECT DISTINCT ON (r.instrument_id) r.instrument_id, r.status, r.reviewer_decision, r.reviewer_notes
                       FROM cts.human_review_items r WHERE r.bank_id = :bank AND r.created_at >= :starts
                        AND (r.reviewer_decision = 'RETURN' OR r.status = 'TIMED_OUT')
                      ORDER BY r.instrument_id, r.created_at DESC) h ON h.instrument_id = ci.instrument_id
         WHERE ci.bank_id = :bank AND ci.direction = 'INWARD' AND {_day('ci.received_at')}
           AND (ci.final_decision = 'RETURN' OR {_OUTCOME} = 'STP_RETURN')
         GROUP BY ci.pu_id, ci.branch_id, ci.sub_member_id, 4, ci.amount_range, 7"""),
    _report("review-productivity", "HUMAN_REVIEW_PRODUCTIVITY", (MANAGER, REVIEWER),
            ("reviewer:REVIEWER", "items:ITEMS", "average_wait_min:AVERAGE_WAIT_MIN",
             "average_handling_s:AVERAGE_HANDLING_S", "overrode_maker:OVERRODE_MAKER",
             "overrode_system:OVERRODE_SYSTEM"), f"""
        SELECT COALESCE(h.assigned_pu_id, ci.pu_id) AS pu_id, ci.branch_id, ci.sub_member_id AS smb_id,
               e.actor AS reviewer, count(*) AS items,
               round(avg(extract(epoch FROM e.claimed_at - h.created_at) / 60.0)::numeric, 1) AS average_wait_min,
               round(avg(extract(epoch FROM e.at - e.claimed_at))::numeric, 0) AS average_handling_s,
               count(*) FILTER (WHERE e.event = 'DECIDED' AND e.said <> e.detail->>'decision') AS overrode_maker,
               count(*) FILTER (WHERE (s.decision = 'STP_CONFIRM' AND e.detail->>'decision' = 'RETURN')
                                   OR (s.decision = 'STP_RETURN' AND e.detail->>'decision' = 'CONFIRM')) AS overrode_system
          FROM (SELECT x.review_id, x.bank_id, x.event, x.actor, x.detail, x.at,
                       max(x.at) FILTER (WHERE x.event = 'ASSIGNED')
                           OVER (PARTITION BY x.review_id, x.actor ORDER BY x.at) AS claimed_at,
                       max(x.detail->>'decision') FILTER (WHERE x.event = 'MAKER_DECIDED')
                           OVER (PARTITION BY x.review_id ORDER BY x.at) AS said
                  FROM cts.human_review_history x
                 WHERE x.bank_id = :bank AND x.at >= (:starts)::timestamptz - interval '7 days' AND x.at < :ends) e
          JOIN cts.human_review_items h ON h.review_id = e.review_id AND h.bank_id = :bank
          LEFT JOIN cts.cheque_instruments ci ON ci.bank_id = :bank AND ci.instrument_id = h.instrument_id
          LEFT JOIN (SELECT DISTINCT ON (a.instrument_id) a.instrument_id, a.decision FROM cts.agent_decisions a
                      WHERE a.bank_id = :bank AND a.created_at >= (:starts)::timestamptz - interval '7 days'
                      ORDER BY a.instrument_id, a.created_at DESC) s ON s.instrument_id = h.instrument_id
         WHERE e.event IN ('MAKER_DECIDED', 'DECIDED') AND {_day('e.at')}
         GROUP BY 1, 2, 3, 4"""),
    _report("maker-checker", "MAKER_CHECKER_REGISTER", (MANAGER, COMPLIANCE, EXAMINER),
            ("instrument:INSTRUMENT", "maker:MAKER", "maker_decision:MAKER_DECISION", "checker:CHECKER",
             "checker_decision:CHECKER_DECISION"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id::text AS smb_id,
               COALESCE(ci.ngch_instrument_ref, h.instrument_ref)::text AS instrument, m.actor::text AS maker,
               m.detail->>'decision' AS maker_decision, c.actor::text AS checker, c.said AS checker_decision
          FROM cts.human_review_history m
          JOIN cts.human_review_items h ON h.review_id = m.review_id AND h.direction = 'INWARD'
          LEFT JOIN cts.cheque_instruments ci ON ci.bank_id = h.bank_id AND ci.instrument_id = h.instrument_id
          LEFT JOIN (SELECT DISTINCT ON (x.review_id) x.review_id, x.actor, x.detail->>'decision' AS said, x.at
                       FROM cts.human_review_history x
                      WHERE x.bank_id = :bank AND x.event = 'DECIDED' AND x.at >= :starts
                      ORDER BY x.review_id, x.at) c ON c.review_id = m.review_id AND c.at >= m.at
         WHERE m.bank_id = :bank AND m.event = 'MAKER_DECIDED' AND {_day('m.at')}
        UNION ALL
        SELECT NULL::text AS pu_id, e.branch_id, NULL::text AS smb_id,
               s.instrument_id::text AS instrument, s.maker_id::text AS maker, s.maker_decision, s.checker_id::text AS checker,
               CASE WHEN s.checker_id IS NULL THEN NULL ELSE s.status END AS checker_decision
          FROM cts.outward_review_stage s
          LEFT JOIN (SELECT DISTINCT ON (o.instrument_id) o.instrument_id, o.branch_id FROM cts.outward_scan_events o
                      WHERE o.bank_id = :bank AND o.scanned_at >= (:starts)::timestamptz - interval '30 days'
                      ORDER BY o.instrument_id, o.scanned_at DESC) e ON e.instrument_id = s.instrument_id
         WHERE s.bank_id = :bank AND {_day('s.made_at')}"""),
    _report("high-value", "HIGH_VALUE_CHEQUE_REGISTER", (MANAGER, COMPLIANCE),
            ("instrument:INSTRUMENT", "account:ACCOUNT", "value_band:VALUE_BAND", "decision:DECISION",
             "decided_by:DECIDED_BY"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id, {_ITEM} AS instrument,
               '****' || right(ci.account_last4, 4) AS account, ci.amount_range AS value_band,
               COALESCE(ci.final_decision, {_OUTCOME}) AS decision,
               h.assigned_reviewer_id AS decided_by
          FROM cts.cheque_instruments ci
          {_DECISIONS}
          LEFT JOIN (SELECT DISTINCT ON (r.instrument_id) r.instrument_id, r.assigned_reviewer_id
                       FROM cts.human_review_items r WHERE r.bank_id = :bank AND r.created_at >= :starts
                        AND r.status = 'DECIDED' ORDER BY r.instrument_id, r.created_at DESC) h
                 ON h.instrument_id = ci.instrument_id
         WHERE ci.bank_id = :bank AND ci.amount_range IN ('HIGH_VALUE', 'VERY_HIGH_VALUE') AND {_day('ci.received_at')}"""),
    _report("branch-scorecard", "BRANCH_AND_PU_SCORECARD", (MANAGER, BRANCH),
            ("scanned:SCANNED", "image_rejections:IMAGE_REJECTIONS", "mismatches:MISMATCHES",
             "cut_off_misses:CUT_OFF_MISSES", "score:SCORE"), f"""
        SELECT NULL::text AS pu_id, e.branch_id, NULL::text AS smb_id, count(*) AS scanned,
               count(*) FILTER (WHERE e.outcome LIKE '%REJECT%') AS image_rejections,
               count(*) FILTER (WHERE e.mismatch_id IS NOT NULL) AS mismatches,
               count(*) FILTER (WHERE {_LATE}) AS cut_off_misses,
               round(100.0 * count(*) FILTER (WHERE NOT {_SCAN_PROBLEM}) / count(*))::bigint AS score
          FROM cts.outward_scan_events e
         WHERE e.bank_id = :bank AND {_day('e.scanned_at')}
         GROUP BY e.branch_id"""),
    _report("pps-stop", "POSITIVE_PAY_AND_STOP_PAYMENT", (MANAGER,),
            ("items_needing_pps:ITEMS_NEEDING_PPS", "registered:REGISTERED", "mismatches:MISMATCHES",
             "stop_instructions:STOP_INSTRUCTIONS", "stops_honoured:STOPS_HONOURED"), f"""
        SELECT b.pu_id, b.branch_id, b.smb_id::text AS smb_id, sum(x.needing)::bigint AS items_needing_pps,
               sum(x.registered)::bigint AS registered, sum(x.mismatches)::bigint AS mismatches,
               sum(x.stops)::bigint AS stop_instructions, sum(x.honoured)::bigint AS stops_honoured
          FROM (SELECT p.account_hash, 1 AS registered, 0 AS mismatches, 0 AS stops, 0 AS needing, 0 AS honoured
                  FROM cts.pps_vault_entries p WHERE p.bank_id = :bank AND {_day('p.registered_at')}
                UNION ALL
                SELECT s.account_hash, 0, 0, 1, 0, 0
                  FROM cts.stop_payment_instructions s WHERE s.bank_id = :bank AND {_day('s.created_at')}
                UNION ALL
                SELECT ci.account_hash, 0, 1, 0, 0, 0
                  FROM cts.agent_decisions d
                  JOIN cts.cheque_instruments ci ON ci.bank_id = d.bank_id AND ci.instrument_id = d.instrument_id
                 WHERE d.bank_id = :bank AND d.pps_verdict LIKE '%MISMATCH%' AND {_day('d.created_at')}
                UNION ALL
                SELECT ci.account_hash, 0, 0, 0, 1, 0 FROM cts.cheque_instruments ci
                 WHERE ci.bank_id = :bank AND ci.direction = 'INWARD' AND ci.amount_paise >= :pps_min_paise
                   AND {_day('ci.received_at')}
                UNION ALL
                SELECT ci.account_hash, 0, 0, 0, 0, 1 FROM cts.cheque_instruments ci
                 WHERE ci.bank_id = :bank AND ci.direction = 'INWARD' AND ci.final_decision = 'RETURN'
                   AND {_day('ci.received_at')}
                   AND EXISTS (SELECT 1 FROM cts.stop_payment_instructions s WHERE s.bank_id = ci.bank_id
                                AND s.account_hash = ci.account_hash AND s.created_at <= ci.received_at
                                AND (s.revoked_at IS NULL OR s.revoked_at > ci.received_at)
                                AND (s.cheque_number = ci.cheque_number
                                     OR ci.cheque_number BETWEEN s.cheque_from AND s.cheque_to))) x
          LEFT JOIN cts.account_vault v ON v.bank_id = :bank AND v.account_hash = x.account_hash
          LEFT JOIN cts.branches b ON b.bank_id = v.bank_id AND b.branch_ifsc = v.branch_ifsc AND v.branch_ifsc <> ''
         GROUP BY b.pu_id, b.branch_id, b.smb_id"""),
    _report("fraud-alteration", "FRAUD_AND_ALTERATION_REVIEW", (MANAGER, FRAUD),
            ("flagged:FLAGGED", "confirmed_concern:CONFIRMED_CONCERN", "false_alarm:FALSE_ALARM", "open:OPEN"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id, count(DISTINCT ci.instrument_id) AS flagged,
               count(DISTINCT ci.instrument_id) FILTER (WHERE ci.final_decision = 'RETURN'
                     AND h.reviewer_notes IN ('ALTERATION', 'SIGNATURE_DIFFER')) AS confirmed_concern,
               count(DISTINCT ci.instrument_id) FILTER (WHERE ci.final_decision = 'CONFIRM') AS false_alarm,
               count(DISTINCT ci.instrument_id) FILTER (WHERE ci.filed_at IS NULL) AS open
          FROM cts.cheque_instruments ci
          JOIN cts.agent_decisions d ON d.bank_id = ci.bank_id AND d.instrument_id = ci.instrument_id
          LEFT JOIN (SELECT DISTINCT ON (r.instrument_id) r.instrument_id, r.reviewer_notes FROM cts.human_review_items r
                      WHERE r.bank_id = :bank AND r.created_at >= :starts AND r.reviewer_decision = 'RETURN'
                      ORDER BY r.instrument_id, r.created_at DESC) h ON h.instrument_id = ci.instrument_id
         WHERE ci.bank_id = :bank AND {_day('ci.received_at')}
           AND (d.alteration_detected OR d.fraud_score >= :fraud_threshold)
         GROUP BY 1, 2, 3"""),
    _report("recon-exceptions", "RECONCILIATION_EXCEPTIONS", (MANAGER,),
            ("instrument:INSTRUMENT", "exception:EXCEPTION", "age_days:AGE_DAYS", "status:STATUS"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id,
               COALESCE(ci.ngch_instrument_ref, r.cheque_number::text) AS instrument, r.return_reason_code AS exception,
               (current_date - r.created_at::date) AS age_days, r.status
          FROM cts.return_items r
          LEFT JOIN cts.cheque_instruments ci ON ci.bank_id = r.bank_id
               AND ci.instrument_id = COALESCE(r.inward_item_id, r.outward_item_id)
         WHERE r.bank_id = :bank AND {_day('r.created_at')}"""),
    _report("custody", "ORIGINAL_INSTRUMENT_CUSTODY", (MANAGER, BRANCH),
            ("held_at_branch:HELD_AT_BRANCH", "in_transit:IN_TRANSIT", "received_centrally:RECEIVED_CENTRALLY",
             "late_handovers:LATE_HANDOVERS", "missing:MISSING"), f"""
        SELECT NULL::text AS pu_id, e.branch_id, NULL::text AS smb_id,
               count(*) FILTER (WHERE c.status IS NULL) AS held_at_branch,
               count(*) FILTER (WHERE c.status = 'IN_TRANSIT') AS in_transit,
               count(*) FILTER (WHERE c.status = 'STORED') AS received_centrally,
               count(*) FILTER (WHERE c.status IS NULL AND e.scanned_at < now() - make_interval(days => :hold_days)) AS late_handovers,
               count(*) FILTER (WHERE c.status = 'MISSING') AS missing
          FROM cts.outward_scan_events e
          LEFT JOIN (SELECT DISTINCT ON (k.instrument_id) k.instrument_id, k.status FROM cts.instrument_custody k
                      WHERE k.bank_id = :bank ORDER BY k.instrument_id) c ON c.instrument_id = e.instrument_id
         WHERE e.bank_id = :bank AND e.outcome = 'ACCEPTED' AND e.instrument_id IS NOT NULL AND {_day('e.scanned_at')}
         GROUP BY e.branch_id"""),
    _report("outward-carried-forward", "OUTWARD_CARRIED_FORWARD", (MANAGER, BRANCH),
            ("instrument_id:INSTRUMENT", "reason:REASON", "value_band:VALUE_BAND", "held_on:HELD_ON", "lot:LOT",
             "presented_on:PRESENTED_ON", "approved_by:APPROVED_BY"), f"""
        SELECT h.pu_id, h.branch_id, NULL::text AS smb_id, h.instrument_id, h.violation AS reason,
               h.amount_range AS value_band, h.created_at::date::text AS held_on, h.lot_id AS lot,
               h.clearing_date::text AS presented_on, h.released_by AS approved_by
          FROM cts.outward_held h
         WHERE h.bank_id = :bank AND h.carried_forward AND {_day('h.released_at')}"""),
    _report("access-config", "ACCESS_AND_CONFIGURATION_CHANGES", (IT_ADMIN, COMPLIANCE, EXAMINER),
            ("changed_by:USER", "change:CHANGE", "maker:MAKER", "checker:CHECKER"), f"""
        SELECT NULL::text AS pu_id, NULL::text AS branch_id, NULL::text AS smb_id,
               p.submitted_by AS changed_by, p.config_key || ' (' || p.status || ')' AS change,
               p.submitted_by AS maker, p.actioned_by AS checker
          FROM platform.config_pending_changes p
         WHERE p.bank_id = :bank AND {_day('p.submitted_at')}
        UNION ALL
        SELECT NULL::text AS pu_id, NULL::text AS branch_id, NULL::text AS smb_id,
               u.changed_by, u.user_id || ': ' || u.change AS change, u.changed_by AS maker, NULL::text AS checker
          FROM platform.user_access_events u
         WHERE u.bank_id = :bank AND {_day('u.changed_at')}"""),
    _report("smb-activity", "SUB_MEMBER_ACTIVITY", (MANAGER,),
            ("sub_member:SUB_MEMBER", "inward_items:INWARD_ITEMS", "outward_items:OUTWARD_ITEMS", "returns:RETURNS"), f"""
        SELECT ci.pu_id, ci.branch_id, ci.sub_member_id AS smb_id, ci.sub_member_id AS sub_member,
               count(*) FILTER (WHERE ci.direction = 'INWARD') AS inward_items,
               count(*) FILTER (WHERE ci.direction = 'OUTWARD') AS outward_items,
               count(*) FILTER (WHERE ci.final_decision = 'RETURN') AS returns
          FROM cts.cheque_instruments ci
         WHERE ci.bank_id = :bank AND ci.sub_member_id IS NOT NULL AND {_day('ci.received_at')}
         GROUP BY ci.pu_id, ci.branch_id, ci.sub_member_id"""),
)}


_LOCAL = "to_char(({0} AT TIME ZONE 'UTC') + make_interval(mins => :tz_minutes), 'YYYY-MM-DD HH24:MI:SS')"
_NO_SCOPE = "NULL::text AS pu_id, NULL::text AS branch_id, NULL::text AS smb_id"

# What each user did: sign-ins and sign-outs, pages (with the time of leaving), actions and downloads.
REPORTS["user-activity"] = Report(
    "user-activity", "UI_RPT_T_USER_ACTIVITY",
    _columns("at_time:TIME", "user_name:USER", "role:ROLE", "event:EVENT", "page:PAGE", "left_at:LEFT_AT",
             "seconds_on_page:SECONDS_ON_PAGE", "detail:DETAIL", "ip_address:IP_ADDRESS", "browser:BROWSER"),
    " ".join(f"""
        SELECT {_NO_SCOPE}, {_LOCAL.format('a.occurred_at')} AS at_time, a.user_id AS user_name, a.role,
               a.kind AS event, a.page, {_LOCAL.format('v.occurred_at')} AS left_at,
               extract(epoch FROM v.occurred_at - a.occurred_at)::int AS seconds_on_page,
               COALESCE(a.detail->>'file', a.method || ' ' || a.status_code) AS detail,
               a.ip_address, a.user_agent AS browser
          FROM cts_activity_rows a
          LEFT JOIN (SELECT DISTINCT ON (l.user_id, l.visit_id) l.user_id, l.visit_id, l.occurred_at
                       FROM platform.user_activity l
                      WHERE l.bank_id = :bank AND l.kind = 'PAGE_LEAVE' AND l.occurred_at >= :starts
                      ORDER BY l.user_id, l.visit_id, l.occurred_at) v
            ON a.kind = 'PAGE_ENTER' AND v.user_id = a.user_id AND v.visit_id = a.visit_id
         WHERE a.bank_id = :bank AND a.kind <> 'PAGE_LEAVE' AND {_day('a.occurred_at')}
        UNION ALL
        SELECT {_NO_SCOPE}, {_LOCAL.format('e.occurred_at')}, COALESCE(e.username, e.user_id), e.role, e.event_type,
               NULL::text, NULL::text, NULL::int, e.failure_reason, e.ip_address, e.user_agent
          FROM platform.login_events e
         WHERE e.bank_id = :bank AND {_day('e.occurred_at')}""".replace("cts_activity_rows", "platform.user_activity").split()),
    frozenset({IT_ADMIN, Role.PLATFORM_ADMIN}), units=False)


def is_sub_member(user: UserContext) -> bool:
    return user.bank_type == BankType.SMB or user.role in _SMB_ROLES


def reports_for(user: UserContext, *, activity_for_compliance: bool = False) -> list[Report]:
    if user.role == Role.RBI_EXAMINER and (user.engagement_expires_at or 0) <= time.time():
        return []
    if is_sub_member(user):
        if user.role not in _SMB_ROLES | {Role.OPS_MANAGER}:
            return []
        return [r for r in REPORTS.values() if r.id in _SMB_REPORTS]
    return [r for r in REPORTS.values() if user.role in r.roles or (
        activity_for_compliance and r.id == "user-activity" and user.role == Role.COMPLIANCE_OFFICER)]


def clamp_dates(user: UserContext, date_from: dt.date, date_to: dt.date) -> tuple:
    """An examiner sees only the dates of the engagement; without recorded dates, nothing."""
    if user.role != Role.RBI_EXAMINER:
        return date_from, date_to
    if not (user.engagement_date_from and user.engagement_date_to):
        return dt.date(1900, 1, 2), dt.date(1900, 1, 1)      # an empty range
    return (max(date_from, dt.date.fromisoformat(user.engagement_date_from)),
            min(date_to, dt.date.fromisoformat(user.engagement_date_to)))


def build_query(report: Report, user: UserContext, *, date_from: dt.date, date_to: dt.date, settings: Settings,
                sponsor_bank_id: Optional[str] = None, pu: Optional[str] = None, branch: Optional[str] = None,
                smb: Optional[str] = None, person: Optional[str] = None, limit: int = 100, offset: int = 0) -> tuple:
    smb_user = is_sub_member(user)
    bank = (sponsor_bank_id or user.bank_id) if smb_user else user.bank_id
    zone = ZoneInfo(settings.timezone)
    midnight = dt.time(tzinfo=zone)
    values: dict[str, Any] = {
        "bank": bank, "starts": dt.datetime.combine(date_from, midnight),
        "ends": dt.datetime.combine(date_to + dt.timedelta(days=1), midnight),
        "near_miss_seconds": settings.near_miss_minutes * 60, "fraud_threshold": settings.fraud_threshold,
        "hold_days": settings.custody_hold_days, "limit": limit, "offset": offset,
        "pps_min_paise": int(round(settings.pps_min_amount * 100)),
        "tz_minutes": int(dt.datetime.combine(date_to, dt.time(12), tzinfo=zone).utcoffset().total_seconds() // 60),
        "cutoff_minutes": max(h * 60 + m for h, m in parse_cutoffs(list(settings.cutoffs))),
    }
    where: list = []

    def restrict(clause: str, name: str, value: Any) -> None:
        where.append(clause)
        values[name] = value

    if smb_user:
        restrict("scoped.smb_id = :own_smb", "own_smb", user.bank_id)
        smb = None
    if user.pu_ids and _ANY_PU not in user.pu_ids:
        restrict("scoped.pu_id = ANY(:scope_pus::text[])", "scope_pus", list(user.pu_ids))
    if user.branch_ids or user.role == Role.BRANCH_MANAGER:
        restrict("scoped.branch_id = ANY(:scope_branches::text[])", "scope_branches", list(user.branch_ids))
    if user.role == Role.OPS_REVIEWER:
        restrict("scoped.reviewer = :me", "me", user.user_id)
    if pu:
        restrict("scoped.pu_id = :f_pu", "f_pu", pu)
    if branch:
        restrict("scoped.branch_id = :f_branch", "f_branch", branch)
    if smb:
        restrict("scoped.smb_id = :f_smb", "f_smb", smb)
    if person and report.by_user:
        restrict("scoped.user_name = :f_person", "f_person", person)

    fields = [f for f, _ in report.columns[2 if report.units else 0:]]
    own = ", ".join(f"r.{f}" for f in fields)
    selected = ", ".join(f"scoped.{f}" for f in fields)
    sql = (
        # joined as whole sets: a row-by-row plan took minutes on 20,000 cheques (pg_hint_plan, this query only)
        "/*+ Set(enable_nestloop off) */ "
        + ("SELECT COALESCE(u.pu_name, scoped.pu_id) AS processing_unit, COALESCE(b.branch_name, scoped.branch_id) AS branch, "
           if report.units else "SELECT ") + f"{selected} "
        # the unit of a row is its own, or else its branch's
        f"FROM (SELECT COALESCE(r.pu_id, br.pu_id) AS pu_id, r.branch_id, COALESCE(r.smb_id, br.smb_id::text) AS smb_id, {own} FROM ({report.sql}) r "
        "LEFT JOIN cts.branches br ON br.bank_id = :bank AND br.branch_id = r.branch_id) AS scoped "
        "LEFT JOIN cts.branches b ON b.bank_id = :bank AND b.branch_id = scoped.branch_id "
        "LEFT JOIN cts.processing_units u ON u.bank_id = :bank AND u.pu_id = scoped.pu_id "
        + (f"WHERE {' AND '.join(where)} " if where else "")
        + ("ORDER BY 1 NULLS LAST, 2 NULLS LAST, 3" if report.units else "ORDER BY 1 DESC, 2")
        + " LIMIT :limit OFFSET :offset"
    )
    args: list = [bank]
    numbers: dict = {"bank": 1}

    def number(match: re.Match) -> str:
        name = match.group(1)
        if name not in numbers:
            args.append(values[name])
            numbers[name] = len(args)
        return f"${numbers[name]}"

    return re.sub(r"(?<![:\w]):([a-z_]+)", number, sql), args


def to_csv(headers: list, rows: list, *, not_recorded: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        cells = [not_recorded if v is None else str(v) for v in row]
        writer.writerow([f"'{c}" if c.startswith(("=", "+", "-", "@")) else c for c in cells])
    return out.getvalue()
