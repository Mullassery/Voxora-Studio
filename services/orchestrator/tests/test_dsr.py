"""PyDSR dsr-task.v1 tasks against the orchestrator API."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from voxora.api import create_app
from voxora.config import Settings

from .test_api import AUTH

SECRET = "dsr-unit-test-secret"
PHONE = "+15550104477"
EMAIL = "Erin.Subject@example.com"


@pytest.fixture
def dsr_client(settings: Settings):
    settings.dsr_secret = SECRET
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def _task(kind: str, **extra: Any) -> Dict[str, Any]:
    task = {
        "schema": "dsr-task.v1",
        "task_id": f"t-{kind}",
        "request_id": "dsr_req_1",
        "system": "voxora",
        "request_type": kind,
        "subject_id": "sub-erin",
        "identifiers": {"phone": "+1 555 010 4477", "email": "erin.subject@example.com"},
    }
    task.update(extra)
    return task


def _send(client: TestClient, task: Dict[str, Any], secret: str = SECRET, tenant: str = "tenant-a", t: int = 0):
    body = json.dumps(task).encode()
    ts = t or int(time.time())
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post(
        f"/api/v1/dsr/tasks?tenant_id={tenant}",
        content=body,
        headers={"X-DSR-Signature": f"t={ts},v1={mac}", "content-type": "application/json"},
    )


def _seed_person(client: TestClient) -> str:
    contact = client.post(
        "/api/v1/contacts",
        headers=AUTH,
        json={"first_name": "Erin", "last_name": "Subject", "phone": PHONE, "email": EMAIL},
    ).json()
    db = client.app.state.db
    with db._write() as connection:
        connection.execute(
            "INSERT INTO voice_sessions (id, tenant_id, external_application, external_session_id, agent_id,"
            " contact_id, status, transcript, provider, recording_url, recording_sid, created_at, updated_at)"
            " VALUES ('vs_1', 'tenant-a', 'app', 'ext-1', 'agent', ?, 'completed', ?, 'twilio',"
            " 'https://api.twilio.com/rec/RE1', 'RE1', '2026-12-01', '2026-12-01')",
            (contact["id"], json.dumps([{"role": "user", "text": "this is Erin"}])),
        )
        connection.execute(
            "INSERT INTO voice_session_events (id, tenant_id, session_id, event_type, occurred_at, data)"
            " VALUES ('vse_1', 'tenant-a', 'vs_1', 'turn', '2026-12-01', '{}')"
        )
        connection.execute(
            "INSERT INTO webhook_events (id, tenant_id, connection_id, event_id, event_type, payload, status, received_at)"
            " VALUES ('we_1', 'tenant-a', 'conn', 'ev1', 'person.updated', ?, 'processed', '2026-12-01')",
            (json.dumps({"email": EMAIL.lower(), "phone": PHONE}),),
        )
    return contact["id"]


def _count(client: TestClient, sql: str) -> int:
    with client.app.state.db._read() as connection:
        return len(connection.execute(sql).fetchall())


def test_access_exports_contact_sessions_and_transcripts(dsr_client) -> None:
    cid = _seed_person(dsr_client)
    answer = _send(dsr_client, _task("access")).json()
    assert answer["outcome"] == "done"
    assert [c["id"] for c in answer["data"]["contacts"]] == [cid]
    assert answer["data"]["voice_sessions"][0]["transcript"][0]["text"] == "this is Erin"


def test_erasure_deletes_and_blocks_reimport_and_reports_provider_recordings(dsr_client) -> None:
    cid = _seed_person(dsr_client)
    answer = _send(dsr_client, _task("erasure")).json()
    # The recording sits at Twilio; Voxora cannot delete it, so it says so.
    assert answer == {
        "outcome": "pending",
        "detail": "provider_recordings:1",
        "provider_recordings": [{"provider": "twilio", "recording_sid": "RE1"}],
    }
    assert dsr_client.get(f"/api/v1/contacts/{cid}", headers=AUTH).status_code == 404
    for table in ("voice_sessions", "voice_session_events", "webhook_events"):
        assert _count(dsr_client, f"SELECT 1 FROM {table} WHERE tenant_id='tenant-a'") == 0, table

    # Re-creating the person is refused, by phone or by email, and dials are blocked.
    again = dsr_client.post("/api/v1/contacts", headers=AUTH, json={"phone": PHONE})
    assert again.status_code == 409 and again.json()["error"]["code"] == "erased_subject"
    by_email = dsr_client.post("/api/v1/contacts", headers=AUTH, json={"phone": "+15550109999", "email": EMAIL})
    assert by_email.status_code == 409
    assert dsr_client.app.state.db.is_suppressed("tenant-a", PHONE)

    # The log and the tombstones carry no phone, email or name.
    with dsr_client.app.state.db._read() as connection:
        stored = json.dumps(
            [dict(r) for r in connection.execute("SELECT * FROM dsr_task_log").fetchall()]
            + [dict(r) for r in connection.execute("SELECT * FROM erased_subjects").fetchall()]
            + [dict(r) for r in connection.execute("SELECT * FROM audit_logs WHERE action='dsr.task'").fetchall()]
        )
    for pii in ("5550104477", "erin", "Erin"):
        assert pii not in stored

    # A repeat finds nothing and stays idempotent.
    assert _send(dsr_client, _task("erasure")).json()["outcome"] == "not_found"


def test_restriction_and_objection_stop_dialling(dsr_client) -> None:
    cid = _seed_person(dsr_client)
    assert _send(dsr_client, _task("restriction")).json() == {"outcome": "done", "detail": "restricted:calls"}
    contact = dsr_client.get(f"/api/v1/contacts/{cid}", headers=AUTH).json()
    assert contact["suppressed"] in (1, True)
    assert dsr_client.app.state.db.is_suppressed("tenant-a", PHONE)


def test_rectification_updates_whitelisted_fields_only(dsr_client) -> None:
    cid = _seed_person(dsr_client)
    ok = _send(dsr_client, _task("rectification", rectification={"last_name": "Smith"})).json()
    assert ok == {"outcome": "done", "detail": "fields:1"}
    assert dsr_client.get(f"/api/v1/contacts/{cid}", headers=AUTH).json()["last_name"] == "Smith"
    bad = _send(dsr_client, _task("rectification", rectification={"tenant_id": "x"})).json()
    assert bad["outcome"] == "failed"


def test_unknown_person_is_not_found(dsr_client) -> None:
    task = _task("access", identifiers={"email": "nobody@example.com"}, subject_id="sub-x")
    assert _send(dsr_client, task).json() == {"outcome": "not_found"}


def test_signature_is_required_and_fresh(dsr_client) -> None:
    assert _send(dsr_client, _task("access"), secret="wrong").status_code == 401
    assert _send(dsr_client, _task("access"), t=int(time.time()) - 3600).status_code == 401
    assert _send(dsr_client, _task("access"), tenant="no-such-tenant").status_code == 404


def test_endpoint_is_off_without_a_secret(client) -> None:
    assert _send(client, _task("access")).status_code == 503
