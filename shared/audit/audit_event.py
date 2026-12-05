"""
AuditEvent — immutable schema for every audit record written to Immudb.

Every write to YugabyteDB that modifies a cheque or EJ record must be
followed by an ImmudbClient.write_event(audit_event.to_json()) call.

HSM signing is required before Immudb write on all production paths.
In tests the HSM is mocked — AuditEvent.sign(mock_hsm) works the same way.
"""
import json
import time
import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from shared.messages import get_message


class AuditEventType(str, Enum):
    # ── CTS Inward ─────────────────────────────────────────────────────────────
    CTS_DECISION = "CTS_DECISION"
    CTS_VAULT_MISS = "CTS_VAULT_MISS"
    CTS_NGCH_FILED = "CTS_NGCH_FILED"
    CTS_HUMAN_REVIEW_ESCALATED = "CTS_HUMAN_REVIEW_ESCALATED"
    CTS_HUMAN_REVIEW_RESOLVED = "CTS_HUMAN_REVIEW_RESOLVED"
    CTS_IET_WATCHDOG_FIRED = "CTS_IET_WATCHDOG_FIRED"       # T-30s emergency path fired
    CTS_REVIEW_TIMEOUT = "CTS_REVIEW_TIMEOUT"               # 55-min human review auto-return
    CTS_ACCOUNT_VIEWED = "CTS_ACCOUNT_VIEWED"               # a reviewer was shown a full account number
    CTS_REPORT_EXPORTED = "CTS_REPORT_EXPORTED"             # a report was downloaded
    CTS_REVIEW_ASSIGNED = "CTS_REVIEW_ASSIGNED"             # instrument pushed to human queue

    # ── CTS Outward ────────────────────────────────────────────────────────────
    CTS_OUTWARD_QUEUE_DECISION = "CTS_OUTWARD_QUEUE_DECISION"  # Outward Q: manual confirm/reject decided

    # ── CTS Sub-Member Bank forwarding ──────────────────────────────────────────
    CTS_SMB_CHEQUE_FORWARDED = "CTS_SMB_CHEQUE_FORWARDED"  # forwarding hop terminal state written

    # ── CTS NGCH / transport ───────────────────────────────────────────────────
    CTS_NGCH_TERMINAL_FAILURE = "CTS_NGCH_TERMINAL_FAILURE"  # max retries exhausted
    CTS_NGCH_CERT_EXPIRED = "CTS_NGCH_CERT_EXPIRED"          # mTLS cert expired

    # ── Kill switch ────────────────────────────────────────────────────────────
    CTS_KILL_SWITCH_ENGAGED = "CTS_KILL_SWITCH_ENGAGED"    # operator activates kill switch
    CTS_KILL_SWITCH_RELEASED = "CTS_KILL_SWITCH_RELEASED"  # operator deactivates kill switch
    CTS_KILL_SWITCH_APPLIED = "CTS_KILL_SWITCH_APPLIED"    # per-instrument: KP or KC applied

    # ── CBS connector ──────────────────────────────────────────────────────────
    CBS_UNREACHABLE = "CBS_UNREACHABLE"                     # CBS not responding during clearing
    CBS_AUTH_FAILED = "CBS_AUTH_FAILED"                     # CBS authentication failure
    CBS_RECOVERED = "CBS_RECOVERED"                         # CBS connectivity restored

    # ── Vault ──────────────────────────────────────────────────────────────────
    VAULT_STALE = "VAULT_STALE"                             # vault not synced for >24 hrs
    VAULT_INTEGRITY_FAIL = "VAULT_INTEGRITY_FAIL"           # vault integrity check failed
    VAULT_SYNC_FAILED = "VAULT_SYNC_FAILED"                 # VaultSyncWorkflow failed
    VAULT_SYNC = "VAULT_SYNC"                               # successful vault sync (existing)
    VAULT_SIG_STAGING_PURGED = "VAULT_SIG_STAGING_PURGED"  # staging image deleted post-embed → Immudb

    # ── EJ module ──────────────────────────────────────────────────────────────
    EJ_PARSED = "EJ_PARSED"
    EJ_DISPUTE_RESOLVED = "EJ_DISPUTE_RESOLVED"
    EJ_DISPUTE_ESCALATED = "EJ_DISPUTE_ESCALATED"
    EJ_ATM_HEALTH_CHANGED = "EJ_ATM_HEALTH_CHANGED"        # HEALTHY→DEGRADED→CRITICAL transition
    EJ_OEM_UNKNOWN = "EJ_OEM_UNKNOWN"                       # fingerprint produced no match

    # ── MCP connection config ──────────────────────────────────────────────────
    MCP_CONN_CREATED = "MCP_CONN_CREATED"           # new connection configured
    MCP_CONN_UPDATED = "MCP_CONN_UPDATED"           # endpoint/vendor/secret changed → status PENDING
    MCP_CONN_DELETED = "MCP_CONN_DELETED"           # connection removed
    MCP_CONN_TESTED_OK = "MCP_CONN_TESTED_OK"       # test passed → status ACTIVE
    MCP_CONN_TESTED_FAIL = "MCP_CONN_TESTED_FAIL"   # test failed → status ERROR
    MCP_CONN_SYNC_TRIGGERED = "MCP_CONN_SYNC_TRIGGERED"  # vault sync workflow started

    # ── Instrument Passport ────────────────────────────────────────────────────
    CTS_INSTRUMENT_PASSPORT = "CTS_INSTRUMENT_PASSPORT"   # per-instrument full analysis record

    # ── CTS Hold Queue (Phase F) ───────────────────────────────────────────────
    CTS_HOLD_PLACED = "CTS_HOLD_PLACED"
    CTS_HOLD_RELEASED = "CTS_HOLD_RELEASED"

    # ── CTS Allocation / Lock (Phase E) ───────────────────────────────────────
    CTS_LOCK_ACQUIRED = "CTS_LOCK_ACQUIRED"
    CTS_LOCK_RELEASED = "CTS_LOCK_RELEASED"
    CTS_LOCK_EXPIRED = "CTS_LOCK_EXPIRED"
    CTS_ALLOC_CLAIMED = "CTS_ALLOC_CLAIMED"
    CTS_ALLOC_AUTO_ASSIGNED = "CTS_ALLOC_AUTO_ASSIGNED"
    CTS_ALLOC_UNCLAIMED = "CTS_ALLOC_UNCLAIMED"

    # ── Scanner Config ─────────────────────────────────────────────────────────
    SCANNER_CONFIG_CREATED = "SCANNER_CONFIG_CREATED"
    SCANNER_CONFIG_UPDATED = "SCANNER_CONFIG_UPDATED"  # every field change — path changes are critical
    SCANNER_CONFIG_DELETED = "SCANNER_CONFIG_DELETED"  # soft-delete (is_active=false)

    # ── Branch Master ──────────────────────────────────────────────────────────
    BRANCH_CREATED = "BRANCH_CREATED"
    BRANCH_UPDATED = "BRANCH_UPDATED"
    BRANCH_DELETED = "BRANCH_DELETED"             # soft-delete (is_active=false)
    BRANCH_BULK_IMPORTED = "BRANCH_BULK_IMPORTED" # CSV bulk upsert completed

    # ── Custody of original instruments ────────────────────────────────────────
    SUB_MEMBER_CHANGED = "SUB_MEMBER_CHANGED"     # suspended, reactivated or limits changed
    CUSTODY_HANDED_OVER = "CUSTODY_HANDED_OVER"   # branch sent a batch of originals to central storage
    CUSTODY_RECEIVED = "CUSTODY_RECEIVED"         # central storage received the batch (missing items flagged)
    CUSTODY_DISPOSED = "CUSTODY_DISPOSED"         # an original was disposed of after its retention ended

    # ── Processing Unit Master ─────────────────────────────────────────────────
    PU_CREATED = "PU_CREATED"
    PU_UPDATED = "PU_UPDATED"
    PU_DEACTIVATED = "PU_DEACTIVATED"             # soft-deactivate (is_active=false)
    PU_BRANCH_ASSIGNED = "PU_BRANCH_ASSIGNED"     # branch first-time mapped to a PU
    PU_BRANCH_REASSIGNED = "PU_BRANCH_REASSIGNED" # branch moved from one PU to another

    # ── Platform / infra ───────────────────────────────────────────────────────
    CONFIG_CHANGE = "CONFIG_CHANGE"
    CONFIG_L2_CHANGE_REQUESTED = "CONFIG_L2_CHANGE_REQUESTED"
    DIAGNOSTIC_ACCESS = "DIAGNOSTIC_ACCESS"
    BANK_ONBOARDED = "BANK_ONBOARDED"

    # ── Alerting (docs/design/alerting-blueprint.md, section 6) ───────────────────
    ALERT_RAISED = "ALERT_RAISED"
    ALERT_UPDATED = "ALERT_UPDATED"
    ALERT_RESOLVED = "ALERT_RESOLVED"
    ALERT_SUPPRESSED = "ALERT_SUPPRESSED"
    ALERT_DISPATCH_INTENDED = "ALERT_DISPATCH_INTENDED"       # written BEFORE a notification is sent
    ALERT_DELIVERY_SUCCEEDED = "ALERT_DELIVERY_SUCCEEDED"     # written AFTER: the provider accepted it
    ALERT_DELIVERY_FAILED = "ALERT_DELIVERY_FAILED"           # written AFTER: the attempt failed
    ALERT_ACKNOWLEDGED = "ALERT_ACKNOWLEDGED"
    ALERT_ESCALATED = "ALERT_ESCALATED"
    ALERT_COMMENTED = "ALERT_COMMENTED"
    ALERT_ROUTING_POLICY_CHANGED = "ALERT_ROUTING_POLICY_CHANGED"
    ALERT_SILENCE_CHANGED = "ALERT_SILENCE_CHANGED"
    ALERT_CONTACT_CHANGED = "ALERT_CONTACT_CHANGED"
    ALERT_TEMPLATE_CHANGED = "ALERT_TEMPLATE_CHANGED"
    ALERT_REVIEW_CHANGED = "ALERT_REVIEW_CHANGED"             # a post-incident review due or submitted, an action added or moved on
    ALERT_RISK_CHANGED = "ALERT_RISK_CHANGED"                 # a risk seeded, updated, declared mitigated, verified or reopened
    ALERT_ONCALL_CHANGED = "ALERT_ONCALL_CHANGED"             # a rota saved, an override added or removed

    # ── Session reports ────────────────────────────────────────────────────────
    SESSION_REPORT_GENERATED = "SESSION_REPORT_GENERATED"  # outward clearing session digest stored


class HSMSigningError(RuntimeError):
    """Raised when the HSM fails to sign an audit event."""


class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_type: AuditEventType
    bank_id: str
    payload: dict[str, Any]

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: float = Field(default_factory=time.time)
    signature: bytes | None = Field(default=None)

    def to_record(self) -> dict:
        """JSON-safe dict for ImmudbClient.write_event (which requires a dict containing bank_id).
        to_json() returns BYTES for signing/storage and must not be passed to write_event."""
        return json.loads(self.to_json())

    def to_json(self) -> bytes:
        """Return canonical JSON bytes for storage and signing."""
        data = {
            "event_id": self.event_id,
            "event_type": self.event_type.value,
            "bank_id": self.bank_id,
            "timestamp": self.timestamp,
            "payload": self.payload,
        }
        if self.signature is not None:
            data["signature"] = self.signature.hex()
        return json.dumps(data, sort_keys=True, default=str).encode()

    def sign(self, hsm: Any) -> "AuditEvent":
        """
        Return a new AuditEvent with the HSM signature attached.

        hsm must expose: hsm.sign(bytes) -> bytes
        The bytes signed are to_json() of the unsigned event.
        Raises HSMSigningError on HSM failure.
        Raises ValueError if the event is already signed.
        """
        if self.signature is not None:
            raise ValueError(get_message("PLATFORM_AUDITEVENT_IS_ALREADY_SIGNED_CANNOT"))

        canonical = self.to_json()
        try:
            sig = hsm.sign(canonical)
        except Exception as exc:
            raise HSMSigningError(get_message("PLATFORM_HSM_SIGNING_FAILED", exc=exc)) from exc

        return self.model_copy(update={"signature": sig})
