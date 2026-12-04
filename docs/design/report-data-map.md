# Report data map (4 Dec 2026)

What each of the 13 reports can be built from. Based on the code on `claude/landing-platform` and the local database,
which holds only test data (47 inward, 7 outward cheques). "Not checked" means exactly that.

## Gaps that affect several reports

| # | Gap | Evidence |
|---|---|---|
| G1 | Inward cheques have no branch or processing unit | 0 of 47 filled; drawee IFSC is present but matches no local branch (may be test data) |
| G2 | Inward cheque date stored is the day of receipt, not the date on the cheque | `insert_inward_instrument.py` |
| G3 | Inward presenting bank stored is the drawee IFSC | `insert_inward_instrument.py` |
| G4 | Deadline breach is never updated, and inward filing time is not saved | no code writes `iet_breached` after insert; `filed_at` is set for outward only |
| G5 | Inward deadline empty on stored cheques | 0 of 47 locally |
| G6 | Final decision on the cheque row is empty; decisions are in `agent_decisions` | 0 of 54; 17 of 68 decisions match no cheque row |
| G7 | Decisions carry no processing unit or sub-member | 0 of 68 |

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

## Order of work

1. Fix G1 to G6 where cheques are written, with tests. Branch and unit come from the drawee account's home branch
   (core banking) or branch IFSC; which one is the bank's decision.
2. Shared report API with scoping, export audit and access tests.
3. Reports in batches. A value that is not recorded shows "not recorded", never zero.

Cheques already stored cannot all be back-filled.
