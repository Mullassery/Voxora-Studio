"""Per-event webhook dispatch for live voice turns (Task 4)."""

from __future__ import annotations

import json
import typing

import pytest
from fastapi.testclient import TestClient

from voxora.voice_sessions import dispatch_pending_webhooks, record_and_dispatch_event

if typing.TYPE_CHECKING:  # pragma: no cover
    from typing import Any, Dict, List, Optional

HEADERS = {"Authorization": "Bearer admin-token"}
WEBHOOK_URL = "https://pyinterviewbot.example.com/api/v1/webhooks/voxora"


class FakeResponse:
    status = 200

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _seed_agent(client: TestClient) -> str:
    return client.post(
        "/api/v1/agents",
        json={"name": "Event Agent", "system_prompt": "Ask one question at a time."},
        headers=HEADERS,
    ).json()["id"]


def _grant_consent(client: TestClient, phone: str) -> None:
    contact = client.post(
        "/api/v1/contacts",
        json={"first_name": "Cand", "last_name": "A", "phone": phone},
        headers=HEADERS,
    )
    if contact.status_code == 201:
        client.patch(
            f"/api/v1/contacts/{contact.json()['id']}/consent",
            json={"state": "granted", "source": "report"},
            headers=HEADERS,
        )


def _session_payload(
    agent_id: str,
    external_session_id: str,
    webhook_url: "Optional[str]",
) -> "Dict[str, Any]":
    payload: "Dict[str, Any]" = {
        "external_application": "pyinterviewbot",
        "external_session_id": external_session_id,
        "contact": {
            "external_contact_id": "contact_event",
            "name": "Candidate Event",
            "phone": "+15557001111",
        },
        "agent": {"agent_id": agent_id, "model_profile": "default"},
        "session_metadata": {"candidate_id": "cand_event"},
    }
    if webhook_url is not None:
        payload["webhook_url"] = webhook_url
    return payload


def create_live_session(
    client: TestClient,
    external_session_id: str = "event_001",
    webhook_url: "Optional[str]" = WEBHOOK_URL,
) -> "Dict[str, Any]":
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15557001111")
    response = client.post(
        "/api/v1/voice-sessions",
        json=_session_payload(agent_id, external_session_id, webhook_url),
        headers=HEADERS,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _use_direct_transport(client: TestClient) -> None:
    client.app.state.settings.webhook_transport = "direct"


def test_turn_completed_is_delivered_before_call_ends(
    voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = create_live_session(voice_runtime_client, external_session_id="event_001")
    delivered: "List[str]" = []

    def fake_transport(request: "Any", timeout: "Any" = None) -> FakeResponse:
        delivered.append(request.data.decode())
        return FakeResponse()

    _use_direct_transport(voice_runtime_client)
    monkeypatch.setattr("voxora.voice_sessions.TRANSPORT", fake_transport)
    voice_runtime_client.post(
        f"/api/v1/voice-sessions/{body['session_id']}/turns",
        json={"deltas": ["yes"]},
        headers=HEADERS,
    )
    assert any(
        json.loads(payload)["event_type"] == "voice_session.turn_completed"
        for payload in delivered
    )


def test_no_webhook_url_means_no_dispatch(
    voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = create_live_session(
        voice_runtime_client, external_session_id="event_002", webhook_url=None
    )
    delivered: "List[Any]" = []

    def capture(request: "Any", timeout: "Any" = None) -> FakeResponse:
        delivered.append(request)
        return FakeResponse()

    _use_direct_transport(voice_runtime_client)
    monkeypatch.setattr("voxora.voice_sessions.TRANSPORT", capture)
    voice_runtime_client.post(
        f"/api/v1/voice-sessions/{body['session_id']}/turns",
        json={"deltas": ["yes"]},
        headers=HEADERS,
    )
    assert delivered == []


def test_delivery_failure_does_not_fail_turn(
    voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = create_live_session(voice_runtime_client, external_session_id="event_003")

    def broken(request: "Any", timeout: "Any" = None) -> FakeResponse:
        raise OSError("webhook down")

    _use_direct_transport(voice_runtime_client)
    monkeypatch.setattr("voxora.voice_sessions.TRANSPORT", broken)
    response = voice_runtime_client.post(
        f"/api/v1/voice-sessions/{body['session_id']}/turns",
        json={"deltas": ["yes"]},
        headers=HEADERS,
    )
    assert response.status_code == 200


def test_pyreverseetl_full_sweep_skips_already_delivered_event(
    voice_runtime_client: TestClient, fake_pyreverseetl_transport: "Any"
) -> None:
    body = create_live_session(voice_runtime_client, external_session_id="event_005")
    db = voice_runtime_client.app.state.db
    settings = voice_runtime_client.app.state.settings
    assert settings.webhook_transport == "pyreverseetl"

    first = record_and_dispatch_event(
        db, settings, "tenant-a", body["session_id"], "custom.first", {"n": 1}
    )
    second = record_and_dispatch_event(
        db, settings, "tenant-a", body["session_id"], "custom.second", {"n": 2}
    )
    dispatch_pending_webhooks(db, settings, "tenant-a", body["session_id"])

    delivered_ids = [
        json.loads(request["records"][0]["body"])["event_id"]
        for request in fake_pyreverseetl_transport.requests
    ]
    assert delivered_ids.count(first["event_id"]) == 1
    assert delivered_ids.count(second["event_id"]) == 1
    assert len(db.list_event_deliveries("tenant-a", first["event_id"])) == 1
    assert len(db.list_event_deliveries("tenant-a", second["event_id"])) == 1


def test_later_event_does_not_redeliver_earlier_event(
    voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = create_live_session(voice_runtime_client, external_session_id="event_004")
    db = voice_runtime_client.app.state.db
    settings = voice_runtime_client.app.state.settings
    delivered: "List[str]" = []

    def fake_transport(request: "Any", timeout: "Any" = None) -> FakeResponse:
        delivered.append(request.data.decode())
        return FakeResponse()

    _use_direct_transport(voice_runtime_client)
    monkeypatch.setattr("voxora.voice_sessions.TRANSPORT", fake_transport)
    first = record_and_dispatch_event(
        db, settings, "tenant-a", body["session_id"], "custom.first", {"n": 1}
    )
    second = record_and_dispatch_event(
        db, settings, "tenant-a", body["session_id"], "custom.second", {"n": 2}
    )
    delivered_ids = [json.loads(payload)["event_id"] for payload in delivered]
    assert delivered_ids == [first["event_id"], second["event_id"]]
    assert len(db.list_event_deliveries("tenant-a", first["event_id"])) == 1
    assert len(db.list_event_deliveries("tenant-a", second["event_id"])) == 1
