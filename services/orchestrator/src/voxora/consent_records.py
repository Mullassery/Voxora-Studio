"""Canonical consent (``consent.v1``) for outbound calls.

The CMP decides consent. Voxora stores each contact's ``consent.v1`` records
(append-only, revision-ordered) and checks the latest one with pyconsent's
``evaluate`` for the ``marketing_calls`` purpose immediately before every
dial, so a withdrawal, denial or expiry recorded after a call was queued
stops the dial. This is separate from India's TRAI DND/NCPR registry, which
is a calling rule, not consent; keep using the suppression list (or your
DND scrubbing) for that.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from pyconsent import ConsentValidationError, evaluate, parse_record

PURPOSE = "marketing_calls"


class InvalidConsentRecord(ValueError):
    pass


def state_for(record: Any, now: Optional[datetime] = None) -> str:
    """The contact ``consent_state`` a record implies for calls."""
    decision = evaluate(record, PURPOSE, now=now)
    if decision.permits:
        return "granted"
    if decision.outcome == "DENY":
        return "revoked"
    return "unknown"


def apply_record(db: Any, tenant_id: str, contact_id: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and store a record; on a new revision, update the contact's
    consent state (a denial or withdrawal also suppresses the contact)."""
    try:
        record = parse_record(raw)
    except ConsentValidationError as exc:
        raise InvalidConsentRecord(str(exc)) from exc
    result, held = db.put_consent_record(
        tenant_id, contact_id, raw, record.consent_revision, record.status
    )
    state = None
    if result == "applied":
        state = state_for(record)
        db.update_contact_consent(
            tenant_id,
            contact_id,
            state,
            f"consent.v1:{record.consent_id}#{record.consent_revision}",
        )
    return {"result": result, "consentRevision": held, "consentState": state}


def dial_check(
    db: Any, tenant_id: str, contact_id: Optional[str], now: datetime
) -> Optional[Tuple[str, str]]:
    """``(code, reason)`` when the latest record does not permit a call now,
    or ``None`` (no record held, or permitted)."""
    if not contact_id:
        return None
    raw = db.latest_consent_record(tenant_id, contact_id)
    if raw is None:
        return None
    decision = evaluate(raw, PURPOSE, now=now)
    if decision.permits:
        return None
    return (
        f"consent_{decision.reason}",
        f"Consent record revision {decision.consent_revision} does not permit calls"
        f" ({decision.outcome} {decision.reason})",
    )
