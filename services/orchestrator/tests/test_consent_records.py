from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from voxora.db import Database
from voxora.eligibility import evaluate

from .test_api import AUTH, OPERATOR, _create_campaign


def _record(contact: str, revision: int, status: str = "active", calls: str = "granted", **extra: Any) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "schema": "consent.v1",
        "consent_id": f"cns-{contact}",
        "subject_id": f"sub-{contact}",
        "source": "cmp",
        "policy_version": "2026.1",
        "consent_revision": revision,
        "jurisdiction": "IN",
        "status": status,
        "purposes": {"marketing_calls": calls},
        "collected_at": "2026-12-01T00:00:00Z",
        "effective_at": "2026-12-01T00:00:00Z",
    }
    if status == "withdrawn":
        record["withdrawn_at"] = "2026-12-02T00:00:00Z"
    record.update(extra)
    return record


def _put(client, contact_id: str, record: Dict[str, Any]):
    return client.post(f"/api/v1/contacts/{contact_id}/consent/records", headers=AUTH, json=record)


def test_records_are_revision_ordered_and_set_consent_state(client) -> None:
    contact = client.get("/api/v1/contacts?limit=1", headers=AUTH).json()["data"][0]
    cid = contact["id"]

    applied = _put(client, cid, _record(cid, 2))
    assert applied.status_code == 201
    assert applied.json() == {"result": "applied", "consentRevision": 2, "consentState": "granted"}
    assert client.get(f"/api/v1/contacts/{cid}", headers=AUTH).json()["consent_state"] == "granted"

    assert _put(client, cid, _record(cid, 2)).status_code == 200  # identical resend
    assert _put(client, cid, _record(cid, 1)).status_code == 409  # older
    assert _put(client, cid, _record(cid, 2, calls="denied")).status_code == 409  # conflicting
    assert _put(client, cid, {"schema": "consent.v2"}).status_code == 422

    withdrawn = _put(client, cid, _record(cid, 3, status="withdrawn"))
    assert withdrawn.json()["consentState"] == "revoked"
    after = client.get(f"/api/v1/contacts/{cid}", headers=AUTH).json()
    assert after["consent_state"] == "revoked"
    assert after["suppressed"] in (1, True)

    history = client.get(f"/api/v1/contacts/{cid}/consent/records", headers=AUTH).json()["data"]
    assert [h["consentRevision"] for h in history] == [2, 3]


def test_withdrawal_after_start_stops_the_queued_dial(client) -> None:
    contacts: List[Dict[str, Any]] = client.get("/api/v1/contacts?limit=2", headers=AUTH).json()["data"]
    ids = [c["id"] for c in contacts]
    for cid in ids:
        assert _put(client, cid, _record(cid, 1)).status_code == 201
    campaign_id = _create_campaign(client, ids)
    assert client.get(f"/api/v1/campaigns/{campaign_id}/validate", headers=AUTH).json()["eligible"] == 2
    assert client.post(f"/api/v1/campaigns/{campaign_id}/start", headers=OPERATOR).status_code == 200

    # Withdrawn after the campaign queued the call, before the dial.
    assert _put(client, ids[1], _record(ids[1], 2, status="withdrawn")).status_code == 201
    client.app.state.engine.run_until_idle()

    calls = client.get(f"/api/v1/calls?campaign_id={campaign_id}", headers=AUTH).json()["data"]
    dialed = {call["contact_id"] for call in calls if call["status"] not in ("queued", "failed", "canceled")}
    assert dialed == {ids[0]}
    with client.app.state.db._read() as connection:
        rows = connection.execute(
            "SELECT contact_id, status, eligibility_code FROM campaign_recipients WHERE campaign_id=?",
            (campaign_id,),
        ).fetchall()
    by_contact = {row["contact_id"]: (row["status"], row["eligibility_code"]) for row in rows}
    assert by_contact[ids[1]][0] == "suppressed"
    assert by_contact[ids[0]][0] == "completed"


def test_expired_record_blocks_even_if_state_says_granted(tmp_path) -> None:
    db = Database(str(tmp_path / "c.db"))
    db.initialize()
    db.put_consent_record(
        "t1", "c1", _record("c1", 1, expires_at="2026-12-05T00:00:00Z"), 1, "active"
    )
    decision = evaluate(
        db,
        {"tenant_id": "t1", "calling_window_start": None, "calling_window_end": None},
        {"id": "c1", "phone": "+15551230001", "consent_state": "granted", "suppressed": 0},
        now=datetime(2026, 12, 7, tzinfo=timezone.utc),
    )
    assert decision.eligible is False
    assert decision.code == "consent_expired"


def test_contacts_without_records_keep_the_existing_rule(tmp_path) -> None:
    db = Database(str(tmp_path / "c.db"))
    db.initialize()
    campaign = {"tenant_id": "t1", "calling_window_start": None, "calling_window_end": None}
    granted = {"id": "c9", "phone": "+15551230009", "consent_state": "granted", "suppressed": 0}
    assert evaluate(db, campaign, granted).eligible is True
    assert evaluate(db, campaign, {**granted, "consent_state": "unknown"}).code == "consent_required"
