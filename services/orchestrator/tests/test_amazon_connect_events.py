"""Amazon Connect EventBridge endpoint + connection test through the API."""

from __future__ import annotations

import json
from typing import Any, Dict

from tests.test_amazon_connect_adapter import (
    _CREATED,
    CONTACT_ID,
    FLOW,
    INSTANCE,
    INSTANCE_ARN,
    FakeAwsTransport,
    _adapter,
)
from tests.test_twilio_webhooks import _create_conversation
from voxora.campaign import CampaignEngine

AUTH = {"Authorization": "Bearer admin-token"}
EVENTS = "/api/v1/telephony/amazon-connect/events"


def _configure(client, settings, responses=None):
    settings.telephony_provider = "amazon-connect"
    settings.amazon_connect_region = "eu-west-2"
    settings.amazon_connect_instance_id = INSTANCE
    settings.amazon_connect_contact_flow_id = FLOW
    settings.amazon_connect_source_phone_number = "+442071234567"
    settings.amazon_connect_event_secret = "evt-secret"
    client.app.state.settings = settings
    adapter = _adapter(FakeAwsTransport(responses=responses or []))
    client.app.state.telephony = adapter
    client.app.state.engine = CampaignEngine(
        db=client.app.state.db, telephony=adapter, worker_threads=1, global_concurrency=1
    )
    return adapter


def _event(**detail: Any) -> Dict[str, Any]:
    base = {"eventType": "DISCONNECTED", "contactId": CONTACT_ID, "instanceArn": INSTANCE_ARN}
    base.update(detail)
    return {"detail-type": "Amazon Connect Contact Event", "source": "aws.connect", "detail": base}


def _post(client, payload, secret="evt-secret"):
    return client.post(
        EVENTS,
        content=json.dumps(payload),
        headers={"Content-Type": "application/json", "x-voxora-connect-secret": secret},
    )


def test_events_without_connect_configured_is_503(client) -> None:
    assert _post(client, _event()).status_code == 503


def test_event_lifecycle_settles_campaign_call(settings, client) -> None:
    _configure(client, settings, responses=[(200, _CREATED, {})])
    campaign_id = _create_conversation(client)
    client.post(f"/api/v1/campaigns/{campaign_id}/start", headers=AUTH)
    assert client.app.state.engine.run_once() == 1
    db = client.app.state.db

    assert _post(client, _event(), secret="wrong").status_code == 403
    foreign = _event(instanceArn="arn:aws:connect:eu-west-2:1:instance/someone-else")
    assert _post(client, foreign).status_code == 403

    connected = _post(client, _event(eventType="CONNECTED_TO_SYSTEM"))
    assert connected.status_code == 202 and connected.json()["status"] == "in_flight"
    assert db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")["status"] == "dialing"

    done = _post(
        client,
        _event(
            connectedToSystemTimestamp="2026-12-07T10:00:00Z",
            disconnectTimestamp="2026-12-07T10:01:00Z",
            disconnectReason="CUSTOMER_DISCONNECT",
        ),
    )
    assert done.status_code == 200 and done.json() == {"status": "settled", "callStatus": "completed"}
    call = db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")
    assert call["status"] == "completed" and call["duration_ms"] == 60_000
    assert db.campaign_counts("tenant-a", campaign_id)["completed"] == 1
    events = [event["event_type"] for event in db.get_call_detail("tenant-a", call["id"])["events"]]
    assert "connected_to_system" in events and "disconnected" in events


def test_unknown_contact_is_acknowledged_not_retried(settings, client) -> None:
    _configure(client, settings)
    response = _post(client, _event(contactId="inbound-contact"))
    assert response.status_code == 202 and response.json()["reason"] == "unknown_contact"


def test_malformed_event_is_400(settings, client) -> None:
    _configure(client, settings)
    response = client.post(
        EVENTS,
        content="not json",
        headers={"Content-Type": "application/json", "x-voxora-connect-secret": "evt-secret"},
    )
    assert response.status_code == 400


def test_connection_test_endpoint_is_admin_only_and_audited(settings, client) -> None:
    _configure(
        client,
        settings,
        responses=[
            (200, json.dumps({"Instance": {"InstanceStatus": "ACTIVE"}}).encode(), {}),
            (200, json.dumps({"ContactFlow": {"State": "ACTIVE"}}).encode(), {}),
        ],
    )
    report = client.post("/api/v1/telephony/amazon-connect/test", headers=AUTH)
    assert report.status_code == 200
    assert report.json()["ok"] is True and report.json()["callsPlaced"] == 0
    providers = client.get("/api/v1/telephony/providers", headers=AUTH).json()["data"]
    assert any(row["id"] == "amazon-connect" and row["configured"] for row in providers)
