"""A person deleted in the CRM is never dialled, however they got here.

Runs through the public routes on SQLite and PostgreSQL: import an audience,
receive Squid-CRM's signed webhook, start the campaign, look at who was dialled.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List

import pytest
from fastapi.testclient import TestClient

from voxora.api import create_app
from voxora.telephony.base import CallRequest, TelephonyResult

from .conftest import _PG_TABLES, _PG_URL, _pg_reachable

AUTH = {"Authorization": "Bearer admin-token"}
SECRET = "whsec_deleted_contacts_test"
PHONE = "+15551234567"


class Dialler:
    """Stands in for a live carrier: records who was called."""

    provider = "mock"

    def __init__(self) -> None:
        self.dialled: List[str] = []

    def start_call(self, request: CallRequest) -> TelephonyResult:
        self.dialled.append(request.to_number)
        return TelephonyResult(
            ok=True,
            provider="mock",
            provider_call_id=f"live_{request.call_id}",
            status="completed",
            disposition="answered",
            simulated=False,
            duration_ms=61000,
            started_at="2026-12-28T10:00:00+00:00",
            answered_at="2026-12-28T10:00:05+00:00",
            ended_at="2026-12-28T10:01:06+00:00",
        )


@pytest.fixture(params=["sqlite", "postgres"])
def live(request, settings) -> Iterator[TestClient]:
    settings = dataclasses.replace(settings, seed_demo=False)
    if request.param == "postgres":
        if not _pg_reachable():
            pytest.skip("PostgreSQL test server not reachable")
        settings = dataclasses.replace(settings, storage="postgres", database_url=_PG_URL)
    app = create_app(settings)
    app.state.db.initialize()
    if request.param == "postgres":
        with app.state.db._write() as connection:
            connection.execute("TRUNCATE " + ", ".join(_PG_TABLES))
    with TestClient(app) as client:
        for tenant in ("tenant-a", "tenant-b"):
            app.state.db.ensure_tenant(tenant, tenant)
        dialler = Dialler()
        app.state.dialler = dialler
        app.state.telephony = app.state.engine.telephony = dialler
        app.state.engine.adapters["mock"] = dialler
        app.state.telephony_adapters["mock"] = dialler
        yield client


def connect(client: TestClient, provider: str = "squid-crm") -> str:
    created = client.post(
        "/api/v1/integrations/crm/connections",
        headers=AUTH,
        json={
            "provider": provider,
            "name": "CRM",
            "base_url": "http://127.0.0.1:3000",
            "api_key": "api_key_for_tests",
            "webhook_secret": SECRET,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def event(client: TestClient, connection: str, name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    raw = json.dumps({"schemaVersion": "1.0", "event": name, "data": data}).encode()
    response = client.post(
        f"/api/v1/webhooks/squid-crm/{connection}",
        content=raw,
        headers={
            "x-squid-crm-signature": "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest(),
            "x-squid-crm-event": name,
            "x-squid-crm-event-id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def audience(client: TestClient, *contacts: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    agent = client.post("/api/v1/agents", headers=AUTH, json={"name": "A", "system_prompt": "Hi"}).json()["id"]
    response = client.post(
        "/api/v1/campaigns/import-audience",
        headers=AUTH,
        json={
            "source": "squid-crm",
            "audience_id": "aud_1",
            "campaign_name": "C",
            "agent_id": agent,
            "dry_run": False,
            "contacts": list(contacts),
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def person(external_id: str, phone: str = PHONE) -> Dict[str, Any]:
    return {"external_contact_id": external_id, "phone": phone, "consent": {"voice_contact_allowed": True}}


def run(client: TestClient, campaign_id: str) -> List[str]:
    started = client.post(f"/api/v1/campaigns/{campaign_id}/start", headers=AUTH)
    assert started.status_code in {200, 409}, started.text
    client.app.state.engine.run_until_idle()
    return client.app.state.dialler.dialled


@pytest.mark.parametrize("source", ["squid-crm", "squid", "audience-squid-crm", "Squid-CRM"])
@pytest.mark.parametrize("name", ["person.deleted", "person.soft_deleted"])
def test_an_audience_contact_deleted_in_the_crm_is_not_called(live: TestClient, source: str, name: str) -> None:
    connection, gone, stays = connect(live), str(uuid.uuid4()), str(uuid.uuid4())
    campaign = audience(live, person(gone), person(stays, "+15551234568"), source=source)
    assert event(live, connection, name, {"id": gone})["status"] == "revoked"
    assert run(live, campaign["campaign_id"]) == ["+15551234568"]


def test_a_deletion_that_comes_first_blocks_a_later_import(live: TestClient) -> None:
    connection, gone, stays = connect(live), str(uuid.uuid4()), str(uuid.uuid4())
    event(live, connection, "person.deleted", {"id": gone})
    imported = audience(live, person(gone), person(stays, "+15551234568"))
    assert imported["rejected"] == [{"external_contact_id": gone, "reason": "deleted_in_crm"}]
    assert run(live, imported["campaign_id"]) == ["+15551234568"]


def test_neither_a_new_audience_nor_a_late_update_brings_somebody_back(live: TestClient) -> None:
    connection, gone = connect(live), str(uuid.uuid4())
    campaign = audience(live, person(gone))
    event(live, connection, "person.deleted", {"id": gone})
    late = {"id": gone, "name": {"firstName": "A"}, "phones": {"primaryPhoneNumber": "5551234567", "primaryPhoneCallingCode": "+1"}}
    assert event(live, connection, "person.updated", late)["reason"] == "deleted_in_crm"
    assert audience(live, person(gone))["imported"] == 0
    assert run(live, campaign["campaign_id"]) == []


def test_a_restored_person_needs_consent_again(live: TestClient) -> None:
    connection, back = connect(live), str(uuid.uuid4())
    campaign = audience(live, person(back))
    event(live, connection, "person.soft_deleted", {"id": back})
    event(live, connection, "person.restored", {"id": back})
    again = audience(live, person(back))
    assert again["imported"] == 1
    assert run(live, campaign["campaign_id"]) == []
    contact = live.app.state.db.get_contact_by_external("tenant-a", "audience-squid-crm", back)
    live.patch(f"/api/v1/contacts/{contact['id']}/consent", headers=AUTH, json={"state": "granted", "source": "asked again"})
    assert run(live, again["campaign_id"]) == [PHONE]


def test_only_the_same_crm_and_tenant_are_affected(live: TestClient) -> None:
    db, shared = live.app.state.db, str(uuid.uuid4())
    connection = connect(live)
    values = {"phone": PHONE, "consent_state": "granted"}
    other_tenant = db.upsert_contact("tenant-b", "audience-squid-crm", shared, values)
    other_crm = db.upsert_contact("tenant-a", "audience-leadconnector", shared, values)
    own = db.upsert_contact("tenant-a", "local", shared, values)
    session = db.upsert_contact("tenant-a", "voice-session", shared, values)
    event(live, connection, "person.deleted", {"id": shared})
    for contact in (other_tenant, other_crm, own):
        assert db.get_contact(contact["tenant_id"], contact["id"])["suppressed"] == 0
    assert db.get_contact("tenant-a", session["id"])["suppressed"] == 1


def test_deletions_received_before_the_upgrade_are_applied_once(live: TestClient) -> None:
    db, connection = live.app.state.db, connect(live)
    by_event, by_reason, restored = (str(uuid.uuid4()) for _ in range(3))
    campaign = audience(live, person(by_event), person(by_reason, "+15551234568"), person(restored, "+15551234569"))
    # The database as the old version left it.
    for number, (name, record) in enumerate(
        [("person.deleted", by_event), ("person.soft_deleted", restored), ("person.restored", restored)]
    ):
        db.record_webhook_event("tenant-a", connection, f"old-{number}", name, {"data": {"id": record}})
    db.upsert_contact(
        "tenant-a",
        "squid",
        by_reason,
        {"phone": "+15551234568", "suppressed": True, "suppression_reason": "deleted in Squid-CRM (person.deleted)"},
    )
    with db._write() as raw:
        raw.execute("DELETE FROM crm_deletions")
    db.initialize()
    with db._read() as raw:
        rows = raw.execute("SELECT fingerprint, reason FROM crm_deletions").fetchall()
    assert len(rows) == 3  # two people and the marker
    assert not any(by_event in row["fingerprint"] + row["reason"] for row in rows)
    db.clear_crm_deletion("tenant-a", "squid-crm", by_event)
    db.initialize()
    assert not db.is_deleted_in_crm("tenant-a", "squid-crm", by_event)  # not applied twice
    assert run(live, campaign["campaign_id"]) == ["+15551234569"]


def test_a_contact_stored_while_the_deletion_arrived_is_caught_at_the_dial(live: TestClient) -> None:
    db, gone = live.app.state.db, str(uuid.uuid4())
    campaign = audience(live, person(gone))
    db.record_crm_deletion("tenant-a", "squid-crm", gone, "deleted")
    with db._write() as raw:
        raw.execute("UPDATE contacts SET suppressed=0, consent_state='granted'")
    assert run(live, campaign["campaign_id"]) == []


def test_restoring_a_backup_does_not_forget_deletions(live: TestClient) -> None:
    from voxora import ops

    db, gone = live.app.state.db, str(uuid.uuid4())
    audience(live, person(gone))
    db.record_crm_deletion("tenant-a", "squid-crm", gone, "deleted")
    kept = ops._crm_deletions(db)
    with db._write() as raw:  # the backup predates the deletion
        raw.execute("DELETE FROM crm_deletions")
        raw.execute("UPDATE contacts SET suppressed=0, consent_state='granted'")
    assert ops.replay_crm_deletions(db, kept) == 1
    assert db.get_contact_by_external("tenant-a", "audience-squid-crm", gone)["suppressed"] == 1


@pytest.mark.parametrize("later", [None, {"voice_contact_allowed": True}])
def test_a_refusal_lasts_until_consent_is_recorded(live: TestClient, later: Any) -> None:
    db, who = live.app.state.db, {"external_contact_id": "x", "phone": PHONE}
    campaign = audience(live, {**who, "consent": {"voice_contact_allowed": True}})
    audience(live, {**who, "consent": {"voice_contact_allowed": False}})
    again = audience(live, {**who, "consent": later} if later else who)
    assert run(live, campaign["campaign_id"]) == run(live, again["campaign_id"]) == []
    contact = db.get_contact_by_external("tenant-a", "audience-squid-crm", "x")
    live.patch(f"/api/v1/contacts/{contact['id']}/consent", headers=AUTH, json={"state": "granted", "source": "asked again"})
    assert run(live, audience(live, who)["campaign_id"]) == [PHONE]


def test_new_consent_ends_a_refusal_but_no_other_suppression(live: TestClient) -> None:
    db, who = live.app.state.db, {"external_contact_id": "x", "phone": PHONE}
    audience(live, {**who, "consent": {"voice_contact_allowed": False}})
    contact = db.get_contact_by_external("tenant-a", "audience-squid-crm", "x")
    assert (contact["consent_state"], contact["suppressed"]) == ("denied", 1)
    assert db.update_contact_consent("tenant-a", contact["id"], "granted", "asked again")["suppressed"] == 0
    db.suppress_contact("tenant-a", contact["id"], "do not call")
    assert db.update_contact_consent("tenant-a", contact["id"], "granted", "asked again")["suppressed"] == 1


def test_refusals_from_before_the_upgrade_last_too(live: TestClient) -> None:
    db, who = live.app.state.db, {"external_contact_id": "x", "phone": PHONE}
    campaign = audience(live, {**who, "consent": {"voice_contact_allowed": True}})
    contact = db.get_contact_by_external("tenant-a", "audience-squid-crm", "x")
    db.suppress_contact("tenant-a", contact["id"], "audience_voice_consent_denied")  # as the old version left it
    with db._write() as raw:
        raw.execute("DELETE FROM crm_deletions")
    db.initialize()
    audience(live, who)
    assert run(live, campaign["campaign_id"]) == []


# ------------------------------------------------------------- single calls
def session(client: TestClient, external_id: str = "customer-1", **extra: Any) -> Any:
    agent = client.post("/api/v1/agents", headers=AUTH, json={"name": "A", "system_prompt": "Hi"}).json()["id"]
    contact = {"external_contact_id": external_id, "phone": PHONE, **extra.pop("contact", {})}
    return client.post(
        "/api/v1/voice-sessions",
        headers=AUTH,
        json={
            "external_application": "journeys",
            "external_session_id": extra.pop("session_id", "s-1"),
            "contact": contact,
            "agent": {"agent_id": agent},
            **extra,
        },
    )


def grant(client: TestClient) -> Dict[str, Any]:
    return client.app.state.db.create_local_contact("tenant-a", {"phone": PHONE, "consent_state": "granted"})


def at(client: TestClient, hour: int) -> None:
    client.app.state.engine._clock = lambda: datetime(2026, 12, 28, hour, 0, tzinfo=timezone.utc)


def refused(response: Any, code: str, client: TestClient) -> Dict[str, Any]:
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == code
    assert client.app.state.dialler.dialled == []
    return response.json()["error"]


def test_a_single_call_to_a_deleted_person_is_refused(live: TestClient) -> None:
    grant(live)  # the number is allowed under another contact
    gone = str(uuid.uuid4())
    event(live, connect(live), "person.deleted", {"id": gone})
    refused(session(live, gone), "deleted_in_crm", live)


def test_expired_consent_refuses_a_single_call_even_after_an_earlier_one(live: TestClient) -> None:
    contact = grant(live)
    record = {
        "schema": "consent.v1",
        "consent_id": "cns-1",
        "subject_id": "sub-1",
        "source": "cmp",
        "policy_version": "2026.1",
        "consent_revision": 1,
        "jurisdiction": "IN",
        "status": "active",
        "purposes": {"marketing_calls": "granted"},
        "collected_at": "2026-12-01T00:00:00Z",
        "effective_at": "2026-12-01T00:00:00Z",
        "expires_at": "2026-12-28T12:00:00Z",
    }
    stored = live.post(f"/api/v1/contacts/{contact['id']}/consent/records", headers=AUTH, json=record)
    assert stored.status_code == 201, stored.text
    live.app.state.db.update_contact_consent("tenant-a", contact["id"], "granted", "test")
    at(live, 11)
    assert session(live).status_code == 201
    assert live.app.state.dialler.dialled == [PHONE]
    # The first call left its own copy of the contact, without the record.
    live.app.state.dialler.dialled.clear()
    at(live, 13)
    refused(session(live, session_id="s-2"), "consent_expired", live)


def test_a_single_call_keeps_to_the_hours_where_the_person_is(live: TestClient) -> None:
    grant(live)
    hours = {"calling_window_start": "09:00", "calling_window_end": "20:00"}
    at(live, 16)  # 21:30 in Kolkata, 11:00 in New York
    night = refused(session(live, contact={"timezone": "Asia/Kolkata"}, **hours), "outside_calling_window", live)
    assert night["details"]["retry_at"].startswith("2026-12-29T03:30")
    refused(session(live, contact={"timezone": "Mars/Olympus"}, **hours), "invalid_timezone", live)
    # Nothing was stored for the refused call, so the same id works later.
    assert session(live, contact={"timezone": "America/New_York"}, **hours).status_code == 201
    at(live, 3)
    assert session(live, contact={"timezone": "America/New_York"}, **hours).status_code == 201  # a resend, not a call
    assert live.app.state.dialler.dialled == [PHONE]
    assert session(live, calling_window_start="09:00").status_code == 422


def test_a_request_cannot_widen_the_deployments_hours(live: TestClient) -> None:
    grant(live)
    live.app.state.settings = dataclasses.replace(live.app.state.settings, session_calling_window=("09:00", "20:00"))
    at(live, 22)
    refused(session(live, calling_window_start="00:00", calling_window_end="23:59"), "outside_calling_window", live)
    refused(session(live), "outside_calling_window", live)
    at(live, 10)
    assert session(live).status_code == 201


def test_a_mistyped_calling_window_stops_the_start() -> None:
    from voxora.config import _window

    assert _window("09:00-20:00") == ("09:00", "20:00")
    assert _window("") is None
    for typo in ("9-20", "09:00", "25:00-26:00", "09:00-20:00 UTC"):
        with pytest.raises(ValueError):
            _window(typo)
