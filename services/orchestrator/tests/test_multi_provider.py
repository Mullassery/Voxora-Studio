"""Per-campaign telephony provider selection: Twilio and Amazon Connect side by side."""

from __future__ import annotations

from typing import Any

import pytest

from tests.test_amazon_connect_adapter import _CREATED, CONTACT_ID, FakeAwsTransport, _adapter
from tests.test_twilio_adapter import _XML_CALL_CREATED, FakeTwilioTransport
from voxora.campaign import CampaignEngine, CampaignError
from voxora.config import Settings
from voxora.telephony.mock import MockTelephonyAdapter
from voxora.telephony.registry import build_telephony_adapters, telephony_provider_status
from voxora.telephony.twilio import TwilioTelephonyAdapter

AUTH = {"Authorization": "Bearer admin-token"}


def _twilio(responses=None) -> TwilioTelephonyAdapter:
    return TwilioTelephonyAdapter(
        account_sid="AC918273",
        auth_token="unit-auth-token",
        twiml_url="https://operator.example.com/twiml",
        from_number="+15558880000",
        live_enabled=True,
        transport=FakeTwilioTransport(responses=responses or []),
    )


def _both_settings(**overrides: Any) -> Settings:
    values = dict(
        telephony_provider="twilio",
        telephony_providers=["amazon-connect"],
        twilio_account_sid="AC918273",
        twilio_auth_token="unit-auth-token",
        twilio_from_number="+15558880000",
        twilio_twiml_url="https://operator.example.com/twiml",
        twilio_status_callback_url="https://operator.example.com/status",
        amazon_connect_region="eu-west-2",
        amazon_connect_instance_id="inst-1",
        amazon_connect_contact_flow_id="flow-1",
        amazon_connect_source_phone_number="+442071234567",
        amazon_connect_event_secret="evt-secret",
        aws_access_key_id="AKID",
        aws_secret_access_key="secret",
    )
    values.update(overrides)
    return Settings(**values)


# ------------------------------------------------------------------ settings
def test_enabled_providers_default_first_and_simulators_always() -> None:
    settings = _both_settings()
    settings.validate()
    assert settings.enabled_telephony_providers == ["twilio", "amazon-connect", "mock", "voice-runtime"]
    adapters = build_telephony_adapters(settings)
    assert list(adapters) == ["twilio", "amazon-connect", "mock", "voice-runtime"]


def test_extra_provider_config_is_validated() -> None:
    with pytest.raises(ValueError, match="'amazon-connect' requires: AMAZON_CONNECT_CONTACT_FLOW_ID"):
        _both_settings(amazon_connect_contact_flow_id=None).validate()
    with pytest.raises(ValueError, match="Unknown telephony provider"):
        _both_settings(telephony_providers=["vonage"]).validate()


def test_live_calls_allowed_when_any_carrier_enabled() -> None:
    _both_settings(telephony_provider="mock", allow_live_calls=True).validate()
    with pytest.raises(ValueError, match="requires a real telephony provider"):
        Settings(telephony_provider="mock", allow_live_calls=True).validate()


def test_provider_status_reports_enabled_default_and_no_secrets() -> None:
    rows = {row["id"]: row for row in telephony_provider_status(_both_settings())}
    assert rows["twilio"]["default"] and rows["twilio"]["enabled"]
    assert rows["amazon-connect"]["enabled"] and not rows["amazon-connect"]["default"]
    assert rows["twilio"]["settings"]["accountSid"].endswith("8273")
    assert "AC918273" not in str(rows) and "unit-auth-token" not in str(rows)
    assert "evt-secret" not in str(rows) and "'secret'" not in str(rows)
    assert rows["amazon-connect"]["settings"]["hasStaticKeys"] is True
    only_twilio = {row["id"]: row for row in telephony_provider_status(_both_settings(telephony_providers=[]))}
    assert only_twilio["amazon-connect"]["enabled"] is False


# -------------------------------------------------------------------- engine
def _campaign(db, provider):
    agent = db.create_agent("t1", {"name": "Agent"})
    contact = db.create_local_contact("t1", {"phone": "+447700900123", "consent_state": "granted"})
    campaign = db.create_campaign(
        "t1",
        {
            "name": f"{provider} campaign",
            "agent_id": agent["id"],
            "dry_run": False,
            "max_concurrency": 1,
            "max_attempts": 1,
            "telephony_provider": provider,
        },
    )
    db.add_recipients("t1", campaign["id"], [contact["id"]])
    return campaign


def test_engine_dials_each_campaign_through_its_own_provider(tmp_path) -> None:
    from voxora.db import Database

    db = Database(str(tmp_path / "multi.db"))
    db.initialize()
    db.ensure_tenant("t1", "Tenant")
    second_sid = b'{"sid": "CA-legacy", "status": "queued"}'
    twilio = _twilio([(201, _XML_CALL_CREATED, ""), (201, second_sid, "")])
    connect = _adapter(FakeAwsTransport(responses=[(200, _CREATED, {})]))
    engine = CampaignEngine(
        db, twilio, adapters={"amazon-connect": connect}, from_number="+15558880000",
        worker_threads=1, global_concurrency=1,
    )
    via_twilio = _campaign(db, "twilio")
    via_connect = _campaign(db, "amazon-connect")
    legacy = _campaign(db, None)  # NULL -> default provider
    for campaign in (via_twilio, via_connect, legacy):
        engine.start("t1", campaign["id"])

    engine.run_until_idle()
    twilio_campaigns = {
        db.get_call_by_provider_call_id(sid, "twilio")["campaign_id"] for sid in ("CA7f7c", "CA-legacy")
    }
    assert twilio_campaigns == {via_twilio["id"], legacy["id"]}
    assert db.get_call_by_provider_call_id(CONTACT_ID, "amazon-connect")["campaign_id"] == via_connect["id"]
    # The default provider's caller ID never leaks to another carrier.
    import json

    connect_body = json.loads(connect.transport.requests[0][3])
    assert connect_body["SourcePhoneNumber"] == "+442071234567"
    twilio_form = twilio.transport.requests[0][3].decode()
    assert "From=%2B15558880000" in twilio_form


def test_campaign_with_disabled_provider_cannot_start(tmp_path) -> None:
    from voxora.db import Database

    db = Database(str(tmp_path / "off.db"))
    db.initialize()
    db.ensure_tenant("t1", "Tenant")
    engine = CampaignEngine(db, MockTelephonyAdapter(delay_seconds=0), worker_threads=1, global_concurrency=1)
    campaign = _campaign(db, "amazon-connect")
    with pytest.raises(CampaignError, match="not enabled"):
        engine.start("t1", campaign["id"])


# ----------------------------------------------------------------------- API
def test_campaign_api_accepts_enabled_provider_and_rejects_others(client) -> None:
    agent = client.post("/api/v1/agents", headers=AUTH, json={"name": "Agent"}).json()
    base = {"name": "Picked", "agent_id": agent["id"]}
    default = client.post("/api/v1/campaigns", headers=AUTH, json=base)
    assert default.status_code == 201 and default.json()["telephony_provider"] == "mock"
    simulated = client.post("/api/v1/campaigns", headers=AUTH, json={**base, "telephony_provider": "voice-runtime"})
    assert simulated.status_code == 201 and simulated.json()["telephony_provider"] == "voice-runtime"
    disabled = client.post("/api/v1/campaigns", headers=AUTH, json={**base, "telephony_provider": "amazon-connect"})
    assert disabled.status_code == 422 and disabled.json()["error"]["code"] == "provider_unavailable"
    bogus = client.post("/api/v1/campaigns", headers=AUTH, json={**base, "telephony_provider": "vonage"})
    assert bogus.status_code == 422


def test_providers_endpoint_and_generic_connection_test(client) -> None:
    body = client.get("/api/v1/telephony/providers", headers=AUTH).json()
    assert body["default"] == "mock"
    enabled = {row["id"] for row in body["data"] if row["enabled"]}
    assert enabled == {"mock", "voice-runtime"}
    report = client.post("/api/v1/telephony/providers/mock/test", headers=AUTH)
    assert report.status_code == 200 and report.json()["simulated"] is True
    assert client.post("/api/v1/telephony/providers/twilio/test", headers=AUTH).status_code == 409


def test_twilio_connection_test_reads_account_without_dialing() -> None:
    import json

    adapter = _twilio([(200, json.dumps({"status": "active"}).encode(), {})])
    report = adapter.test_connection()
    assert report["ok"] is True and report["checks"][0]["status"] == "active"
    method, url, _, body = adapter.transport.requests[0]
    assert method == "GET" and url.endswith("/Accounts/AC918273.json") and body is None
    failing = _twilio([(401, json.dumps({"message": "Authenticate"}).encode(), {})])
    assert failing.test_connection()["ok"] is False
