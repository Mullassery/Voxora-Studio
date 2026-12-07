"""Amazon Connect adapter contract tests (documented API, fake transport).

Amazon Connect's live service is NOT part of this test scope: no AWS account
and no permission to dial. A fake transport records the SigV4-signed
requests we send so the documented request/response shapes are asserted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pytest

from voxora.campaign import CampaignEngine
from voxora.config import Settings
from voxora.crm.http import HttpResponse
from voxora.db import Database
from voxora.telephony.amazon_connect import (
    AmazonConnectError,
    AmazonConnectTelephonyAdapter,
    unwrap_event,
)
from voxora.telephony.base import CallRequest
from voxora.telephony.registry import build_telephony_adapter, telephony_provider_status
from voxora.telephony.sigv4 import (
    AwsCredentials,
    assume_role_credentials,
    sign_request,
    static_credentials,
)

INSTANCE = "11111111-2222-3333-4444-555555555555"
INSTANCE_ARN = f"arn:aws:connect:eu-west-2:123456789012:instance/{INSTANCE}"
FLOW = "flow-6789"
CONTACT_ID = "c0ffee00-1234-5678-9abc-def012345678"
_CREATED = json.dumps({"ContactId": CONTACT_ID}).encode()


@dataclass
class FakeAwsTransport:
    responses: List[tuple] = field(default_factory=list)
    requests: List[tuple] = field(default_factory=list)

    def request(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        body: Optional[bytes],
        timeout: float,
    ) -> HttpResponse:
        self.requests.append((method, url, headers, body))
        if not self.responses:
            raise ConnectionError("unscripted transport call")
        status, payload, headers_out = self.responses.pop(0)
        return HttpResponse(status, headers_out or {}, payload)


def _adapter(transport: FakeAwsTransport, live: bool = True, **extra: Any) -> AmazonConnectTelephonyAdapter:
    return AmazonConnectTelephonyAdapter(
        region="eu-west-2",
        instance_id=INSTANCE,
        contact_flow_id=FLOW,
        credentials=static_credentials("AKIDTEST", "secret-test", "session-tok"),
        source_phone_number="+442071234567",
        live_enabled=live,
        transport=transport,
        retry_backoff=0.0,
        **extra,
    )


def _request(dry_run: bool = False) -> CallRequest:
    return CallRequest(
        call_id="call_1",
        campaign_id="camp_1",
        to_number="+447700900123",
        from_number=None,
        idempotency_key="camp_1:contact_1:1",
        attempt=1,
        dry_run=dry_run,
        agent={},
        metadata={"contactName": "Geo"},
    )


# --------------------------------------------------------------- SigV4/STS
def test_sigv4_matches_aws_get_vanilla_vector() -> None:
    headers = sign_request(
        "GET",
        "https://example.amazonaws.com/",
        {},
        b"",
        AwsCredentials("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"),
        "us-east-1",
        "service",
        now=datetime(2015, 8, 30, 12, 36, tzinfo=timezone.utc),
    )
    assert headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        "SignedHeaders=host;x-amz-date, "
        "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"
    )


def test_assume_role_signs_sts_and_caches_until_expiry() -> None:
    expires = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = (
        '<AssumeRoleResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><AssumeRoleResult>'
        "<Credentials><AccessKeyId>ASIAROLE</AccessKeyId><SecretAccessKey>rolesecret</SecretAccessKey>"
        f"<SessionToken>roletoken</SessionToken><Expiration>{expires}</Expiration></Credentials>"
        "</AssumeRoleResult></AssumeRoleResponse>"
    ).encode()
    transport = FakeAwsTransport(responses=[(200, xml, {})])
    provider = assume_role_credentials(
        "arn:aws:iam::123456789012:role/VoxoraConnect",
        static_credentials("AKIDSOURCE", "sourcesecret"),
        "eu-west-2",
        external_id="tenant-a",
        transport=transport,
    )
    first = provider()
    second = provider()
    assert first == second == AwsCredentials("ASIAROLE", "rolesecret", "roletoken")
    assert len(transport.requests) == 1  # cached
    method, url, headers, body = transport.requests[0]
    assert method == "POST" and url == "https://sts.eu-west-2.amazonaws.com/"
    assert "/eu-west-2/sts/aws4_request" in headers["Authorization"]
    assert "Credential=AKIDSOURCE/" in headers["Authorization"]
    form = body.decode()
    assert "Action=AssumeRole" in form and "ExternalId=tenant-a" in form


def test_assume_role_failure_is_surfaced() -> None:
    transport = FakeAwsTransport(responses=[(403, b"<Error>AccessDenied</Error>", {})])
    provider = assume_role_credentials(
        "arn:aws:iam::1:role/x", static_credentials("a", "b"), "us-east-1", transport=transport
    )
    with pytest.raises(RuntimeError, match="403"):
        provider()


# ------------------------------------------------------------------- dial
def test_start_call_uses_documented_contract_and_sigv4() -> None:
    transport = FakeAwsTransport(responses=[(200, _CREATED, {})])
    result = _adapter(transport).start_call(_request())
    assert result.provider == "amazon-connect" and result.provider_call_id == CONTACT_ID
    assert result.final is False and result.simulated is False and result.status == "dialing"
    method, url, headers, body = transport.requests[0]
    assert method == "PUT"
    assert url == "https://connect.eu-west-2.amazonaws.com/contact/outbound-voice"
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDTEST/")
    assert "/eu-west-2/connect/aws4_request" in headers["Authorization"]
    assert headers["X-Amz-Security-Token"] == "session-tok"
    payload = json.loads(body)
    assert payload["InstanceId"] == INSTANCE
    assert payload["ContactFlowId"] == FLOW
    assert payload["DestinationPhoneNumber"] == "+447700900123"
    assert payload["SourcePhoneNumber"] == "+442071234567"
    assert payload["ClientToken"] == "camp_1:contact_1:1"
    assert payload["Attributes"]["voxoraCallId"] == "call_1"
    assert payload["Attributes"]["voxoraCampaignId"] == "camp_1"
    assert all(isinstance(value, str) for value in payload["Attributes"].values())
    assert "TrafficType" not in payload and "AnswerMachineDetectionConfig" not in payload


def test_campaign_traffic_enables_answer_machine_detection() -> None:
    transport = FakeAwsTransport(responses=[(200, _CREATED, {})])
    _adapter(
        transport,
        campaign_id="conn-camp-1",
        answer_machine_detection=True,
        await_answer_machine_prompt=True,
    ).start_call(_request())
    payload = json.loads(transport.requests[0][3])
    assert payload["TrafficType"] == "CAMPAIGN" and payload["CampaignId"] == "conn-camp-1"
    assert payload["AnswerMachineDetectionConfig"] == {
        "EnableAnswerMachineDetection": True,
        "AwaitAnswerMachinePrompt": True,
    }


def test_amd_without_campaign_is_refused() -> None:
    with pytest.raises(ValueError, match="campaign id"):
        _adapter(FakeAwsTransport(), answer_machine_detection=True)


def test_dry_run_never_contacts_aws() -> None:
    transport = FakeAwsTransport()
    result = _adapter(transport).start_call(_request(dry_run=True))
    assert result.simulated is True and result.status == "completed"
    assert transport.requests == []


def test_live_dialing_refused_without_explicit_flag() -> None:
    transport = FakeAwsTransport()
    with pytest.raises(AmazonConnectError, match="VOXORA_ALLOW_LIVE_CALLS"):
        _adapter(transport, live=False).start_call(_request())
    assert transport.requests == []


def test_start_call_idempotent_on_idempotency_key() -> None:
    transport = FakeAwsTransport(responses=[(200, _CREATED, {})])
    adapter = _adapter(transport)
    assert adapter.start_call(_request()) is adapter.start_call(_request())
    assert len(transport.requests) == 1


def test_throttling_retried_with_fresh_signature_then_success() -> None:
    throttled = (
        429,
        json.dumps({"message": "Rate exceeded"}).encode(),
        {"x-amzn-errortype": "ThrottlingException:http://internal.amazon.com/"},
    )
    transport = FakeAwsTransport(responses=[throttled, (200, _CREATED, {})])
    result = _adapter(transport).start_call(_request())
    assert result.provider_call_id == CONTACT_ID
    assert len(transport.requests) == 2


def test_permanent_error_surfaced_with_type() -> None:
    denied = (
        403,
        json.dumps({"message": "Destination not allowed"}).encode(),
        {"x-amzn-errortype": "DestinationNotAllowedException"},
    )
    transport = FakeAwsTransport(responses=[denied])
    with pytest.raises(AmazonConnectError) as caught:
        _adapter(transport).start_call(_request())
    assert caught.value.status == 403 and caught.value.retryable is False
    assert caught.value.error_type == "DestinationNotAllowedException"
    assert len(transport.requests) == 1


def test_cancel_posts_stop_contact_and_absorbs_not_found() -> None:
    transport = FakeAwsTransport(responses=[(200, b"{}", {})])
    adapter = _adapter(transport)
    assert adapter.cancel_call(CONTACT_ID) is True
    method, url, _, body = transport.requests[0]
    assert method == "POST" and url.endswith("/contact/stop")
    assert json.loads(body) == {"ContactId": CONTACT_ID, "InstanceId": INSTANCE}

    gone = FakeAwsTransport(responses=[(410, b'{"message":"gone"}', {"x-amzn-errortype": "ContactNotFoundException"})])
    assert _adapter(gone).cancel_call("other") is True
    broken = FakeAwsTransport(responses=[(400, b'{"message":"bad"}', {})])
    assert _adapter(broken).cancel_call("third") is False


def test_connection_test_reports_without_dialing() -> None:
    transport = FakeAwsTransport(
        responses=[
            (200, json.dumps({"Instance": {"InstanceStatus": "ACTIVE"}}).encode(), {}),
            (404, b'{"message":"flow not found"}', {"x-amzn-errortype": "ResourceNotFoundException"}),
        ]
    )
    report = _adapter(transport).test_connection()
    assert report["ok"] is False and report["callsPlaced"] == 0
    assert report["checks"][0] == {"check": "instance", "ok": True, "status": "ACTIVE"}
    assert report["checks"][1]["ok"] is False
    assert "ResourceNotFoundException" in report["checks"][1]["error"]
    assert [request[0] for request in transport.requests] == ["GET", "GET"]
    assert transport.requests[0][1].endswith(f"/instance/{INSTANCE}")
    assert transport.requests[1][1].endswith(f"/contact-flows/{INSTANCE}/{FLOW}")


# ------------------------------------------------------------- event mapping
def _detail(**fields: Any) -> Dict[str, Any]:
    base = {"eventType": "DISCONNECTED", "contactId": CONTACT_ID, "instanceArn": INSTANCE_ARN}
    base.update(fields)
    return base


@pytest.mark.parametrize(
    "fields, status, disposition, retryable",
    [
        (
            {
                "connectedToSystemTimestamp": "2026-12-07T10:00:00Z",
                "disconnectTimestamp": "2026-12-07T10:00:42Z",
                "disconnectReason": "CUSTOMER_DISCONNECT",
            },
            "completed",
            "answered",
            False,
        ),
        ({"disconnectReason": "TELECOM_PROBLEM"}, "failed", "carrier_failure", False),
        ({"disconnectReason": "API"}, "canceled", "canceled", False),
        ({"disconnectReason": "EXPIRED"}, "no_answer", "no_answer", True),
        ({"answeringMachineDetectionStatus": "SIT_TONE_BUSY"}, "busy", "busy", True),
        (
            {"answeringMachineDetectionStatus": "VOICEMAIL_BEEP", "connectedToSystemTimestamp": "2026-12-07T10:00:00Z"},
            "completed",
            "voicemail",
            False,
        ),
        ({"answeringMachineDetectionStatus": "SIT_TONE_INVALID_NUMBER"}, "failed", "invalid_number", False),
    ],
)
def test_disconnect_event_mapping(fields, status, disposition, retryable) -> None:
    result = _adapter(FakeAwsTransport()).event_result(_detail(**fields))
    assert result is not None and result.final is True
    assert (result.status, result.disposition, result.retryable) == (status, disposition, retryable)
    if status == "completed" and disposition == "answered":
        assert result.duration_ms == 42_000


def test_in_flight_events_settle_nothing_and_unknown_types_raise() -> None:
    adapter = _adapter(FakeAwsTransport())
    assert adapter.event_result(_detail(eventType="CONNECTED_TO_SYSTEM")) is None
    with pytest.raises(AmazonConnectError):
        adapter.event_result(_detail(eventType="SOMETHING_NEW"))


def test_unwrap_event_and_instance_ownership() -> None:
    envelope = {"detail-type": "Amazon Connect Contact Event", "source": "aws.connect", "detail": _detail()}
    assert unwrap_event(envelope)["contactId"] == CONTACT_ID
    assert unwrap_event(_detail())["contactId"] == CONTACT_ID
    with pytest.raises(AmazonConnectError):
        unwrap_event({"detail-type": "EC2 Instance State-change Notification", "detail": {}})
    adapter = _adapter(FakeAwsTransport())
    assert adapter.owns_instance(INSTANCE_ARN)
    assert not adapter.owns_instance("arn:aws:connect:eu-west-2:1:instance/other")
    assert not adapter.owns_instance(None)


# ---------------------------------------------------------- config/registry
def _connect_settings(**overrides: Any) -> Settings:
    values = dict(
        telephony_provider="amazon-connect",
        amazon_connect_region="eu-west-2",
        amazon_connect_instance_id=INSTANCE,
        amazon_connect_contact_flow_id=FLOW,
        amazon_connect_source_phone_number="+442071234567",
        amazon_connect_event_secret="evt-secret",
        aws_access_key_id="AKIDTEST",
        aws_secret_access_key="secret-test",
    )
    values.update(overrides)
    return Settings(**values)


def test_settings_validation_names_missing_connect_config() -> None:
    with pytest.raises(ValueError, match="AMAZON_CONNECT_CONTACT_FLOW_ID"):
        _connect_settings(amazon_connect_contact_flow_id=None).validate()
    with pytest.raises(ValueError, match="AMAZON_CONNECT_CAMPAIGN_ID"):
        _connect_settings(amazon_connect_answer_machine_detection=True).validate()
    with pytest.raises(ValueError, match="Unknown VOXORA_TELEPHONY_PROVIDER"):
        _connect_settings(telephony_provider="vonage").validate()


def test_registry_builds_adapter_and_reports_status() -> None:
    settings = _connect_settings(allow_live_calls=True)
    adapter = build_telephony_adapter(settings)
    assert isinstance(adapter, AmazonConnectTelephonyAdapter) and adapter.live_enabled
    assert settings.live_telephony is True
    assert settings.outbound_from_number == "+442071234567"
    status = {row["id"]: row for row in telephony_provider_status(settings)}
    connect = status["amazon-connect"]
    assert connect["configured"] and connect["live"]
    assert connect["authentication"] == "static-keys"
    assert connect["capabilities"]["liveMediaBridge"] is False


# ---------------------------------------------------------- engine settle
def _engine(tmp_path) -> tuple:
    db = Database(str(tmp_path / "connect.db"))
    db.initialize()
    db.ensure_tenant("t1", "Tenant")
    agent = db.create_agent("t1", {"name": "Agent"})
    contact = db.create_local_contact("t1", {"phone": "+447700900123", "consent_state": "granted"})
    campaign = db.create_campaign(
        "t1",
        {
            "name": "Connect live campaign",
            "agent_id": agent["id"],
            "dry_run": False,
            "max_concurrency": 1,
            "max_attempts": 2,
            "retry_backoff_seconds": 60,
        },
    )
    db.add_recipients("t1", campaign["id"], [contact["id"]])
    adapter = _adapter(FakeAwsTransport(responses=[(200, _CREATED, {})]))
    engine = CampaignEngine(db, adapter, worker_threads=1, global_concurrency=1)
    return db, campaign, adapter, engine


def test_outbound_campaign_settles_from_disconnect_event(tmp_path) -> None:
    db, campaign, adapter, engine = _engine(tmp_path)
    engine.start("t1", campaign["id"])
    assert engine.run_once() == 1
    call = db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")
    assert call["status"] == "dialing" and call["provider"] == "amazon-connect"
    # Twilio-scoped lookup must not see a Connect contact.
    assert db.get_call_by_provider_call_id(CONTACT_ID) is None

    result = adapter.event_result(
        _detail(
            connectedToSystemTimestamp="2026-12-07T10:00:00Z",
            disconnectTimestamp="2026-12-07T10:00:30Z",
        )
    )
    assert engine.settle_provider_call(CONTACT_ID, result) == "settled"
    call = db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")
    assert call["status"] == "completed" and call["duration_ms"] == 30_000
    assert db.get_campaign("t1", campaign["id"])["status"] == "completed"
    assert engine.settle_provider_call(CONTACT_ID, result) == "duplicate"


def test_busy_disconnect_requeues_for_retry(tmp_path) -> None:
    db, campaign, adapter, engine = _engine(tmp_path)
    engine.start("t1", campaign["id"])
    engine.run_once()
    busy = adapter.event_result(_detail(answeringMachineDetectionStatus="SIT_TONE_BUSY"))
    engine.settle_provider_call(CONTACT_ID, busy)
    recipients, _ = db.list_recipients("t1", campaign["id"])
    assert recipients[0]["status"] == "queued"  # max_attempts=2 -> retry scheduled
