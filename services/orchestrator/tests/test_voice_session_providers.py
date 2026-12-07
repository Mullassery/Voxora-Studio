"""Per-session telephony provider: PyInterviewBot-style interviews over Amazon Connect."""

from __future__ import annotations

import json

from tests.test_amazon_connect_adapter import (
    _CREATED,
    CONTACT_ID,
    INSTANCE_ARN,
    FakeAwsTransport,
    _adapter,
)
from tests.test_voice_sessions import HEADERS, _grant_consent, _seed_agent, _session_payload
from voxora.campaign import CampaignEngine


def _enable_connect(client, settings, live: bool, responses=None):
    settings.telephony_providers = ["amazon-connect"]
    settings.amazon_connect_region = "eu-west-2"
    settings.amazon_connect_instance_id = "11111111-2222-3333-4444-555555555555"
    settings.amazon_connect_contact_flow_id = "flow-6789"
    settings.amazon_connect_source_phone_number = "+442071234567"
    settings.amazon_connect_event_secret = "evt-secret"
    settings.allow_live_calls = live
    client.app.state.settings = settings
    adapter = _adapter(FakeAwsTransport(responses=responses or []), live=live)
    client.app.state.telephony_adapters["amazon-connect"] = adapter
    client.app.state.engine = CampaignEngine(
        db=client.app.state.db,
        telephony=client.app.state.telephony,
        adapters=client.app.state.telephony_adapters,
        worker_threads=1,
        global_concurrency=1,
        settings=settings,
    )
    return adapter


def test_session_defaults_to_deployment_provider(client) -> None:
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    body = client.post("/api/v1/voice-sessions", json=_session_payload(agent_id), headers=HEADERS).json()
    assert body["provider"] == "mock"


def test_session_rejects_provider_that_is_not_enabled(client) -> None:
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    response = client.post(
        "/api/v1/voice-sessions",
        json=_session_payload(agent_id, telephony_provider="amazon-connect"),
        headers=HEADERS,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "provider_unavailable"


def test_dry_run_interview_over_connect_never_contacts_aws(client, settings) -> None:
    adapter = _enable_connect(client, settings, live=False)
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    response = client.post(
        "/api/v1/voice-sessions",
        json=_session_payload(agent_id, telephony_provider="amazon-connect"),
        headers=HEADERS,
    )
    assert response.status_code in (200, 201)
    body = response.json()
    assert body["provider"] == "amazon-connect" and body["simulated"] is True
    assert adapter.transport.requests == []
    call = client.app.state.db.get_call("tenant-a", body["call_id"])
    assert call["provider"] == "amazon-connect" and call["simulated"] == 1


def test_live_interview_over_connect_settles_from_contact_event(client, settings) -> None:
    adapter = _enable_connect(client, settings, live=True, responses=[(200, _CREATED, {})])
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    body = client.post(
        "/api/v1/voice-sessions",
        json=_session_payload(agent_id, "interview_connect", telephony_provider="amazon-connect"),
        headers=HEADERS,
    ).json()
    assert body["provider"] == "amazon-connect" and body["simulated"] is False
    sent = json.loads(adapter.transport.requests[0][3])
    assert sent["Attributes"]["voxora_voice_session_id"] == body["session_id"]
    assert sent["SourcePhoneNumber"] == "+442071234567"
    db = client.app.state.db
    assert db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")["status"] == "dialing"

    event = {
        "detail-type": "Amazon Connect Contact Event",
        "detail": {
            "eventType": "DISCONNECTED",
            "contactId": CONTACT_ID,
            "instanceArn": INSTANCE_ARN,
            "connectedToSystemTimestamp": "2026-12-07T10:00:00Z",
            "disconnectTimestamp": "2026-12-07T10:12:00Z",
        },
    }
    settled = client.post(
        "/api/v1/telephony/amazon-connect/events",
        content=json.dumps(event),
        headers={"Content-Type": "application/json", "x-voxora-connect-secret": "evt-secret"},
    )
    assert settled.status_code == 200 and settled.json()["status"] == "settled"
    session = client.get(f"/api/v1/voice-sessions/{body['session_id']}", headers=HEADERS).json()
    assert session["status"] == "completed"
    assert session["call_status"] == "completed"
    call = db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")
    assert call["duration_ms"] == 720_000


def test_instruction_capabilities_follow_the_session_provider(client, settings) -> None:
    _enable_connect(client, settings, live=False)
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    body = client.post(
        "/api/v1/voice-sessions",
        json=_session_payload(agent_id, "interview_caps", telephony_provider="amazon-connect"),
        headers=HEADERS,
    ).json()
    response = client.post(
        f"/api/v1/voice-sessions/{body['session_id']}/instructions",
        json={"instruction_id": "i1", "type": "speak", "text": "Next question"},
        headers=HEADERS,
    )
    assert response.status_code == 409
    assert "amazon-connect" in response.json()["error"]["message"]


def _bridge_payload(agent_id: str, external_session_id: str, **kw):
    payload = _session_payload(agent_id, external_session_id, **kw)
    payload["agent"] = {**payload["agent"], "bridge_mode": True}
    return payload


def test_bridge_mode_on_connect_is_refused_before_dialing(client, settings) -> None:
    # Bridge mode speaks only injected instructions; Connect cannot take them
    # yet, so a live interview would ring the candidate into silence.
    adapter = _enable_connect(client, settings, live=True)
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    response = client.post(
        "/api/v1/voice-sessions",
        json=_bridge_payload(agent_id, "bridge_connect", telephony_provider="amazon-connect"),
        headers=HEADERS,
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "bridge_mode_unsupported"
    assert "amazon-connect" in error["message"]
    assert adapter.transport.requests == []  # AWS never contacted
    assert (
        client.app.state.db.get_voice_session_by_external("tenant-a", "pyinterviewbot", "bridge_connect")
        is None
    )


def test_bridge_mode_on_default_mock_provider_is_refused(client) -> None:
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    response = client.post(
        "/api/v1/voice-sessions", json=_bridge_payload(agent_id, "bridge_mock"), headers=HEADERS
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "bridge_mode_unsupported"


def test_non_bridge_session_on_connect_still_allowed(client, settings) -> None:
    _enable_connect(client, settings, live=False)
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15551234567")
    response = client.post(
        "/api/v1/voice-sessions",
        json=_session_payload(agent_id, "plain_connect", telephony_provider="amazon-connect"),
        headers=HEADERS,
    )
    assert response.status_code in (200, 201)
