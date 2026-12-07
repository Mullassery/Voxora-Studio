"""Telephony adapter construction and honest provider status."""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..config import Settings
from .base import TelephonyAdapter
from .mock import MockTelephonyAdapter
from .voice_runtime import VoiceRuntimeTelephonyAdapter


def build_telephony_adapters(settings: Settings) -> Dict[str, TelephonyAdapter]:
    """One adapter per enabled provider, default provider first.

    Campaigns pick from these by id; providers that are not enabled are
    simply absent (never silently substituted).
    """
    return {
        name: build_telephony_adapter(settings, name)
        for name in settings.enabled_telephony_providers
    }


def build_telephony_adapter(settings: Settings, provider: Optional[str] = None) -> TelephonyAdapter:
    provider = provider or settings.telephony_provider
    if provider == "twilio":
        from .twilio import TwilioTelephonyAdapter

        return TwilioTelephonyAdapter(
            account_sid=settings.twilio_account_sid or "",
            auth_token=settings.twilio_auth_token or "",
            twiml_url=settings.twilio_twiml_url or "",
            from_number=settings.twilio_from_number or "",
            live_enabled=settings.allow_live_calls,
            status_callback=settings.twilio_status_callback_url,
        )
    if provider == "amazon-connect":
        from .amazon_connect import AmazonConnectTelephonyAdapter

        return AmazonConnectTelephonyAdapter(
            region=settings.amazon_connect_region or "",
            instance_id=settings.amazon_connect_instance_id or "",
            contact_flow_id=settings.amazon_connect_contact_flow_id or "",
            credentials=amazon_connect_credentials(settings),
            source_phone_number=settings.amazon_connect_source_phone_number,
            queue_id=settings.amazon_connect_queue_id,
            live_enabled=settings.allow_live_calls,
            campaign_id=settings.amazon_connect_campaign_id,
            answer_machine_detection=settings.amazon_connect_answer_machine_detection,
            await_answer_machine_prompt=settings.amazon_connect_await_answer_machine_prompt,
        )
    if provider == "voice-runtime":
        # Constructing the adapter does not import the extension; the first
        # call surfaces an honest error naming the maturin build command.
        return VoiceRuntimeTelephonyAdapter()
    if provider != "mock":
        raise ValueError(f"Telephony provider '{provider}' is not implemented in this slice")
    return MockTelephonyAdapter(delay_seconds=settings.simulated_call_delay_seconds)


def amazon_connect_credentials(settings: Settings):
    """Static keys if set, else the botocore chain; wrapped in STS AssumeRole
    when AMAZON_CONNECT_ROLE_ARN is configured (the recommended setup)."""
    from .sigv4 import assume_role_credentials, botocore_credentials, static_credentials

    if settings.aws_access_key_id and settings.aws_secret_access_key:
        source = static_credentials(
            settings.aws_access_key_id, settings.aws_secret_access_key, settings.aws_session_token
        )
    else:
        source = botocore_credentials()
    if settings.amazon_connect_role_arn:
        return assume_role_credentials(
            settings.amazon_connect_role_arn,
            source,
            settings.amazon_connect_region or "us-east-1",
            external_id=settings.amazon_connect_external_id,
        )
    return source


def telephony_provider_status(settings: Settings) -> list:
    """Every known provider with honest flags for the console.

    `enabled` = campaigns may select it; `default` = used when a campaign
    names none; `settings` holds non-secret configuration only (credentials
    and webhook secrets are reported as booleans, never values).
    """
    enabled = settings.enabled_telephony_providers
    rows = _provider_rows(settings)
    for row in rows:
        row["enabled"] = row["id"] in enabled
        row["default"] = row["id"] == settings.telephony_provider
        row["live"] = bool(row["live"] and row["enabled"])
        row["settings"] = _public_settings(settings, row["id"])
    return rows


def _mask(value: Optional[str], keep: int = 4) -> Optional[str]:
    if not value:
        return None
    return "•" * max(0, min(len(value) - keep, 8)) + value[-keep:]


def _public_settings(settings: Settings, provider: str) -> Dict[str, Any]:
    if provider == "twilio":
        return {
            "accountSid": _mask(settings.twilio_account_sid),
            "fromNumber": settings.twilio_from_number,
            "twimlUrl": settings.twilio_twiml_url,
            "statusCallbackUrl": settings.twilio_status_callback_url,
            "hasAuthToken": bool(settings.twilio_auth_token),
        }
    if provider == "amazon-connect":
        return {
            "region": settings.amazon_connect_region,
            "instanceId": settings.amazon_connect_instance_id,
            "contactFlowId": settings.amazon_connect_contact_flow_id,
            "queueId": settings.amazon_connect_queue_id,
            "sourcePhoneNumber": settings.amazon_connect_source_phone_number,
            "campaignId": settings.amazon_connect_campaign_id,
            "roleArn": settings.amazon_connect_role_arn,
            "hasStaticKeys": bool(settings.aws_access_key_id),
            "hasEventSecret": bool(settings.amazon_connect_event_secret),
        }
    return {}


def _provider_rows(settings: Settings) -> list:
    return [
        {
            "id": "mock",
            "name": "Deterministic mock",
            "implemented": True,
            "configured": True,
            "live": False,
            "simulated": True,
            "message": "Default for development and CI. Never places calls.",
        },
        {
            "id": "voice-runtime",
            "name": "Rust voice bridge (scripted)",
            "implemented": True,
            "configured": True,
            "live": False,
            "simulated": True,
            "message": (
                "Deterministic Rust bridge via PyO3; simulation only, needs `make py-voice`."
            ),
        },
        {
            "id": "twilio",
            "name": "Twilio Programmable Voice",
            "implemented": True,
            "configured": bool(
                settings.twilio_account_sid
                and settings.twilio_auth_token
                and settings.twilio_from_number
                and settings.twilio_twiml_url
            ),
            "live": bool(settings.allow_live_calls
                         and settings.twilio_account_sid
                         and settings.twilio_auth_token
                         and settings.twilio_twiml_url),
            "simulated": False,
            "message": (
                "Live adapter (REST contract per Twilio docs; live-server behavior not verified in this slice). "
                "Dials only with VOXORA_ALLOW_LIVE_CALLS."
            ),
        },
        {
            "id": "amazon-connect",
            "name": "Amazon Connect (outbound voice)",
            "implemented": True,
            "configured": bool(
                settings.amazon_connect_region
                and settings.amazon_connect_instance_id
                and settings.amazon_connect_contact_flow_id
                and (settings.amazon_connect_source_phone_number or settings.amazon_connect_queue_id)
                and settings.amazon_connect_event_secret
            ),
            "live": bool(settings.allow_live_calls and settings.amazon_connect_instance_id),
            "simulated": False,
            "authentication": (
                "sts-assume-role"
                if settings.amazon_connect_role_arn
                else "static-keys"
                if settings.aws_access_key_id
                else "aws-credential-chain"
            ),
            "answerMachineDetection": bool(settings.amazon_connect_answer_machine_detection),
            "capabilities": {
                "outbound": True,
                "lifecycleEvents": True,
                "inbound": False,
                "liveMediaBridge": False,
                "agentHandoff": False,
                "recording": False,
            },
            "message": (
                "Live adapter (StartOutboundVoiceContact/StopContact, SigV4, EventBridge contact "
                "events; live-server behavior not verified in this slice). Dials only with "
                "VOXORA_ALLOW_LIVE_CALLS. Audio is handled by the Connect contact flow; the "
                "AI media bridge is not built yet."
            ),
        },
    ]
