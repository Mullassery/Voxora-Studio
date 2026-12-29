"""Data-subject requests from PyDSR (``dsr-task.v1``).

PyDSR sends one signed task per request; Voxora acts on the calls,
transcripts and recording references it holds and answers with PyDSR's
outcome (``done``, ``not_found``, ``pending``, ``failed``).

People are found by phone, email or consent ``subject_id`` within one
tenant. Erasure deletes the contact, consent records, campaign recipients,
calls, call events, voice sessions (transcripts, checkpoints, events,
instructions, deliveries) and webhook payloads that mention the person,
then keeps only a keyed fingerprint of the phone and email so the person is
not re-imported or re-dialled. Audit log rows stay: they hold ids and
codes, not personal data.

Recordings held by the telephony provider are not deleted here: Voxora
stores only their reference. When an erased person had recordings, the
outcome is ``pending`` and the response lists the provider and recording
ids so an operator can delete them at the provider and report the result.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .db import Database, erasure_fingerprint, iso
from .security import new_id

SIGNATURE_HEADER = "X-DSR-Signature"
RECTIFIABLE = ("first_name", "last_name", "phone", "email", "timezone", "locale")


def verify_signature(secret: bytes, header: str, body: bytes, *, now: Optional[int] = None, tolerance: int = 300) -> bool:
    """Check ``t=<unix>,v1=<hex HMAC-SHA256 of "<t>." + body>``."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t = int(parts["t"])
        given = parts["v1"]
    except (KeyError, ValueError):
        return False
    now = int(time.time()) if now is None else now
    if abs(now - t) > tolerance:
        return False
    expected = hmac.new(secret, f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given)


def _marks(values: Sequence[Any]) -> str:
    return ",".join("?" for _ in values)


def _phone_variants(value: str) -> List[str]:
    raw = value.strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    out = {raw}
    if digits:
        out.update({digits, "+" + digits})
    return [v for v in out if v]


def find_contacts(db: Database, tenant_id: str, task: Dict[str, Any]) -> List[str]:
    identifiers = {k: str(v) for k, v in (task.get("identifiers") or {}).items()}
    subjects = {str(task.get("subject_id") or "")}
    if identifiers.get("subject_id"):
        subjects.add(identifiers["subject_id"])
    subjects.discard("")
    found: set = set()
    with db._read() as connection:
        phone = identifiers.get("phone", "")
        if phone.strip():
            variants = _phone_variants(phone)
            rows = connection.execute(
                f"SELECT id FROM contacts WHERE tenant_id=? AND phone IN ({_marks(variants)})",
                (tenant_id, *variants),
            ).fetchall()
            found.update(r["id"] for r in rows)
        email = identifiers.get("email", "").strip().lower()
        if email:
            rows = connection.execute(
                "SELECT id FROM contacts WHERE tenant_id=? AND LOWER(email)=?", (tenant_id, email)
            ).fetchall()
            found.update(r["id"] for r in rows)
        contact_id = identifiers.get("contact_id", "").strip()
        if contact_id:
            rows = connection.execute(
                "SELECT id FROM contacts WHERE tenant_id=? AND id=?", (tenant_id, contact_id)
            ).fetchall()
            found.update(r["id"] for r in rows)
        if subjects:
            rows = connection.execute(
                "SELECT DISTINCT contact_id, record FROM consent_records WHERE tenant_id=?", (tenant_id,)
            ).fetchall()
            for row in rows:
                try:
                    if json.loads(row["record"]).get("subject_id") in subjects:
                        found.add(row["contact_id"])
                except (TypeError, ValueError):
                    continue
    return sorted(found)


def _related(connection: Any, tenant_id: str, contacts: Sequence[str]) -> Tuple[List[str], List[str]]:
    if not contacts:
        return [], []
    calls = [
        r["id"]
        for r in connection.execute(
            f"SELECT id FROM calls WHERE tenant_id=? AND contact_id IN ({_marks(contacts)})",
            (tenant_id, *contacts),
        ).fetchall()
    ]
    session_sql = f"SELECT id FROM voice_sessions WHERE tenant_id=? AND (contact_id IN ({_marks(contacts)})"
    params: List[Any] = [tenant_id, *contacts]
    if calls:
        session_sql += f" OR call_id IN ({_marks(calls)})"
        params.extend(calls)
    sessions = [r["id"] for r in connection.execute(session_sql + ")", tuple(params)).fetchall()]
    return calls, sessions


def _rows(connection: Any, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    return [Database._decode(r) for r in connection.execute(sql, tuple(params)).fetchall()]


def export(db: Database, tenant_id: str, contacts: Sequence[str]) -> Dict[str, Any]:
    with db._read() as connection:
        calls, sessions = _related(connection, tenant_id, contacts)
        c = _marks(contacts)
        data: Dict[str, Any] = {
            "contacts": _rows(connection, f"SELECT * FROM contacts WHERE tenant_id=? AND id IN ({c})", [tenant_id, *contacts]),
            "consent_records": [
                json.loads(r["record"])
                for r in connection.execute(
                    f"SELECT record FROM consent_records WHERE tenant_id=? AND contact_id IN ({c}) ORDER BY consent_revision",
                    (tenant_id, *contacts),
                ).fetchall()
            ],
            "campaign_recipients": _rows(
                connection, f"SELECT * FROM campaign_recipients WHERE tenant_id=? AND contact_id IN ({c})", [tenant_id, *contacts]
            ),
            "calls": [],
            "call_events": [],
            "voice_sessions": [],
            "voice_session_events": [],
        }
        if calls:
            k = _marks(calls)
            data["calls"] = _rows(connection, f"SELECT * FROM calls WHERE tenant_id=? AND id IN ({k})", [tenant_id, *calls])
            data["call_events"] = _rows(
                connection, f"SELECT * FROM call_events WHERE tenant_id=? AND call_id IN ({k})", [tenant_id, *calls]
            )
        if sessions:
            s = _marks(sessions)
            data["voice_sessions"] = _rows(
                connection, f"SELECT * FROM voice_sessions WHERE tenant_id=? AND id IN ({s})", [tenant_id, *sessions]
            )
            data["voice_session_events"] = _rows(
                connection, f"SELECT * FROM voice_session_events WHERE tenant_id=? AND session_id IN ({s})", [tenant_id, *sessions]
            )
    return data


def _like(value: str) -> str:
    escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"


def erase(db: Database, tenant_id: str, task: Dict[str, Any], contacts: Sequence[str]) -> Dict[str, Any]:
    """Delete everything held about these contacts in one transaction and
    tombstone their phones and emails (and the task's own identifiers)."""
    identifiers = {k: str(v) for k, v in (task.get("identifiers") or {}).items()}
    request_id = str(task.get("request_id") or "")
    recordings: List[Dict[str, str]] = []
    with db._write() as connection:
        calls, sessions = _related(connection, tenant_id, contacts)
        people = []
        if contacts:
            people = connection.execute(
                f"SELECT phone, email, external_id FROM contacts WHERE tenant_id=? AND id IN ({_marks(contacts)})",
                (tenant_id, *contacts),
            ).fetchall()
        phones = {identifiers.get("phone", "")} | {r["phone"] for r in people}
        emails = {identifiers.get("email", "")} | {r["email"] for r in people}
        prints = {erasure_fingerprint(tenant_id, "phone", p) for p in phones}
        prints |= {erasure_fingerprint(tenant_id, "email", e) for e in emails}
        for fp in sorted(p for p in prints if p):
            connection.execute(
                "INSERT INTO erased_subjects (tenant_id, fingerprint, request_id, erased_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, fingerprint) DO NOTHING",
                (tenant_id, fp, request_id, iso()),
            )
        if sessions:
            s = _marks(sessions)
            for row in connection.execute(
                f"SELECT provider, recording_sid, recording_url FROM voice_sessions WHERE tenant_id=? AND id IN ({s})"
                " AND (recording_sid IS NOT NULL OR recording_url IS NOT NULL)",
                (tenant_id, *sessions),
            ).fetchall():
                recordings.append({"provider": row["provider"], "recording_sid": row["recording_sid"] or ""})
            from .recordings import enqueue

            enqueue(connection, tenant_id, recordings, request_id or None)
            for table in (
                "voice_session_events",
                "voice_session_instructions",
                "voice_session_deliveries",
                "voice_session_checkpoints",
            ):
                connection.execute(f"DELETE FROM {table} WHERE tenant_id=? AND session_id IN ({s})", (tenant_id, *sessions))
            connection.execute(f"DELETE FROM voice_sessions WHERE tenant_id=? AND id IN ({s})", (tenant_id, *sessions))
        if calls:
            k = _marks(calls)
            for table in ("call_events", "call_latency", "crm_call_reports"):
                connection.execute(f"DELETE FROM {table} WHERE tenant_id=? AND call_id IN ({k})", (tenant_id, *calls))
            connection.execute(f"DELETE FROM calls WHERE tenant_id=? AND id IN ({k})", (tenant_id, *calls))
        if contacts:
            c = _marks(contacts)
            for table in ("consent_records", "campaign_recipients"):
                connection.execute(f"DELETE FROM {table} WHERE tenant_id=? AND contact_id IN ({c})", (tenant_id, *contacts))
            connection.execute(f"DELETE FROM contacts WHERE tenant_id=? AND id IN ({c})", (tenant_id, *contacts))
        # The raw phone leaves the suppression list; its fingerprint keeps
        # the number blocked (is_suppressed checks both).
        raw_phones = sorted(p for p in phones if p)
        if raw_phones:
            connection.execute(
                f"DELETE FROM suppression_list WHERE tenant_id=? AND phone IN ({_marks(raw_phones)})",
                (tenant_id, *raw_phones),
            )
        # Inbound CRM webhook payloads that mention the person.
        needles = [v for v in phones | emails | {r["external_id"] for r in people} if v and len(v) >= 5]
        for needle in needles:
            connection.execute(
                "DELETE FROM webhook_events WHERE tenant_id=? AND payload LIKE ? ESCAPE '!'",
                (tenant_id, _like(needle)),
            )
    answer: Dict[str, Any]
    if recordings:
        answer = {
            "outcome": "pending",
            "detail": f"provider_recordings:{len(recordings)}",
            "provider_recordings": recordings,
        }
    elif contacts:
        answer = {"outcome": "done", "detail": f"contacts:{len(contacts)}"}
    else:
        answer = {"outcome": "not_found", "detail": "tombstoned"}
    return answer


def rectify(db: Database, tenant_id: str, contacts: Sequence[str], changes: Dict[str, Any]) -> Dict[str, Any]:
    fields = {k: v for k, v in (changes or {}).items() if k in RECTIFIABLE}
    if not fields or len(fields) != len(changes or {}):
        return {"outcome": "failed", "detail": "rectification_fields"}
    if "phone" in fields:
        from .models import normalize_phone

        try:
            fields["phone"] = normalize_phone(str(fields["phone"]))
        except ValueError:
            return {"outcome": "failed", "detail": "rectification_phone"}
    sets = ", ".join(f"{k}=?" for k in fields)
    with db._write() as connection:
        connection.execute(
            f"UPDATE contacts SET {sets}, updated_at=? WHERE tenant_id=? AND id IN ({_marks(contacts)})",
            (*[str(v) for v in fields.values()], iso(), tenant_id, *contacts),
        )
    return {"outcome": "done", "detail": f"fields:{len(fields)}"}


def suppress(db: Database, tenant_id: str, contacts: Sequence[str], reason: str) -> None:
    with db._write() as connection:
        connection.execute(
            f"UPDATE contacts SET suppressed=1, suppression_reason=?, updated_at=? WHERE tenant_id=? AND id IN ({_marks(contacts)})",
            (reason, iso(), tenant_id, *contacts),
        )
        phones = [
            r["phone"]
            for r in connection.execute(
                f"SELECT phone FROM contacts WHERE tenant_id=? AND id IN ({_marks(contacts)})", (tenant_id, *contacts)
            ).fetchall()
        ]
    for phone in sorted(set(phones)):
        db.add_suppression(tenant_id, phone, reason)


def handle(db: Database, tenant_id: str, task: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    contacts = find_contacts(db, tenant_id, task)
    kind = task.get("request_type")
    if kind == "erasure":
        return erase(db, tenant_id, task, contacts), len(contacts)
    if not contacts:
        return {"outcome": "not_found"}, 0
    if kind in ("access", "portability"):
        return {"outcome": "done", "data": export(db, tenant_id, contacts)}, len(contacts)
    if kind == "rectification":
        return rectify(db, tenant_id, contacts, task.get("rectification") or {}), len(contacts)
    if kind == "restriction":
        # The number goes on the suppression list too, so a CRM re-sync that
        # rewrites the contact's own flag cannot lift it. Lifting the
        # restriction is DELETE /api/v1/suppression/{phone}.
        suppress(db, tenant_id, contacts, "dsr_restriction")
        return {"outcome": "done", "detail": "restricted:calls"}, len(contacts)
    if kind == "objection":
        suppress(db, tenant_id, contacts, "dsr_objection")
        return {"outcome": "done", "detail": "objection:direct_marketing"}, len(contacts)
    if kind == "automated_decision_review":
        return {"outcome": "not_found", "detail": "no_automated_decisions"}, len(contacts)
    return {"outcome": "failed", "detail": "unsupported_request_type"}, len(contacts)


def log(db: Database, tenant_id: str, task: Dict[str, Any], answer: Dict[str, Any], contacts: int) -> None:
    with db._write() as connection:
        connection.execute(
            "INSERT INTO dsr_task_log (id, tenant_id, request_id, task_id, request_type, outcome, detail, contacts, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id("dsr"),
                tenant_id,
                str(task.get("request_id") or ""),
                str(task.get("task_id") or ""),
                str(task.get("request_type") or ""),
                answer["outcome"],
                answer.get("detail"),
                contacts,
                iso(),
            ),
        )
