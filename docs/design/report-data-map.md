# Report data map (4 Dec 2026)

What each of the 13 reports can be built from. Based on the code on `claude/landing-platform` and the local database,
which holds only test data (47 inward, 7 outward cheques). "Not checked" means exactly that.

## Gaps that affect several reports

Status after the recording fixes. They apply to cheques processed from now on.

| # | Gap | Status |
|---|---|---|
| G1 | Inward cheques had no branch or processing unit | Fixed: from the account's home branch in the account vault. Needs the vault to hold the branch IFSC |
| G2 | Cheque date stored was the day of receipt | Fixed: receipt day and cheque date are separate (migration `20261204_043`) |
| G3 | Presenting bank stored was the drawee IFSC | Fixed: presenting routing number |
| G4 | Filing time and breach not saved for inward | Fixed at filing. The report also counts unfiled cheques past their deadline |
| G5 | Inward deadline empty | **Not a gap.** A misread query result; all 47 are filled |
| G6 | Final decision empty; 17 decisions match no cheque row | Final decision fixed. The 17 unmatched decisions are not yet traced |
| G7 | Decisions carried no processing unit or sub-member | Fixed: copied from the cheque row |
| G8 | Batch ingestion hashed accounts without the bank's secret | Fixed |

## Reports

| Report | Source | Recorded | Missing or unconfirmed | Who sees it (proposed) |
|---|---|---|---|---|
| Daily clearing summary | cheque_instruments, agent_decisions, human_review_items | counts, outcomes; outward branch and unit | G1, G6, G7 | ops manager |
| Deadline compliance | agent_decisions | time taken, time left at decision | G4, G5: breaches cannot be reported today | ops manager, compliance |
| Return reasons | agent_decisions, return_items | decision reason; return codes for outward returns | inward return code as filed: not checked; G1 | ops manager, compliance |
| High-value register | cheque_instruments, decisions | amount band, last 4 digits, decision | decider: not checked; G1, G2 | ops manager, compliance |
| Maker-checker register | outward_review_stage, human_review_history | outward maker and checker | inward checker record: not checked (none exercised locally) | ops manager, compliance |
| Reviewer productivity | human_review_items, history | columns and writing code exist | all 48 local reviews are pending, so unproven | ops manager; reviewer sees own |
| Custody | instrument_custody, custody_handovers, custody_events | status, branch, handover | none seen; no local rows | ops manager, branch (own) |
| Positive pay and stop payment | pps_vault_entries, cheque_leaves, agent_decisions | registrations, stops, check verdict | which items required positive pay; "stop honoured"; no branch on vault rows | ops manager |
| Branch scorecard | outward_scan_events, lots, mismatch_queue | scans and rejections by branch | cut-off misses and the score formula are not defined | ops manager, branch (own) |
| Fraud and alteration | agent_decisions, review items | score, alteration flag | confirmed concern or false alarm is not captured | fraud analyst (no personal data) |
| Reconciliation exceptions | return_items, session reconciliation | returns by session | exception type and open/closed status: not checked | ops manager |
| Access and configuration changes | audit trail, user and config tables | configuration changes are audited | user changes and maker/checker names: not checked | IT admin, compliance |
| Sub-member activity | cheque_instruments, sub_member_batch_ledgers | per-sub-member totals in the ledger | G7; no local sub-member data | sponsor bank; each sub-member its own |

## Built

Report service: `modules/cts/report_service.py`, `apps/api/routers/cts_reports.py` (`/v1/cts/reports`). Downloads are
audited (`CTS_REPORT_EXPORTED`, notifies nobody). The web screens read this service; no sample data remains.
RBI examiners see no reports until sign-in passes their engagement dates through.
The "Missing or unconfirmed" column above describes the position before the fixes.
