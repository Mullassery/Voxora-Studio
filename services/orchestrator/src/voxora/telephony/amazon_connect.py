"""Amazon Connect outbound voice adapter (live-capable, honesty-gated).

Implemented against Amazon Connect's *documented* REST contract:

- `PUT /contact/outbound-voice` (StartOutboundVoiceContact) with a JSON body:
  `InstanceId`, `ContactFlowId`, `DestinationPhoneNumber`,
  `SourcePhoneNumber` or `QueueId`, `ClientToken` (idempotency), and
  `Attributes` (string map available to the contact flow). Returns
  `{"ContactId": ...}`.
- `POST /contact/stop` (StopContact) with `ContactId` + `InstanceId`.
- Requests are SigV4-signed for service `connect` in the instance's region.
- Contact lifecycle arrives through EventBridge "Amazon Connect Contact
  Event"s (`INITIATED`, `CONNECTED_TO_SYSTEM`, `DISCONNECTED`, ...), which an
  EventBridge API destination forwards to
  `POST /api/v1/telephony/amazon-connect/events` — see `event_result`.

Honesty rules (same as the Twilio adapter):
- `simulated` is False on real calls.
- Live dialing requires `VOXORA_ALLOW_LIVE_CALLS`; the adapter raises
  instead of silently refusing.
- `dry_run` requests never contact AWS.
- Live-server behavior is NOT verified in this slice; contract fidelity is
  against the Amazon Connect API reference and the AWS SigV4 test suite.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from ..crm.http import HttpResponse, HttpTransport, UrllibTransport
from .base import CallRequest, TelephonyAdapter, TelephonyEvent, TelephonyResult
from .sigv4 import CredentialsProvider, sign_request

SERVICE = "connect"
PROVIDER_ID = "amazon-connect"

_RETRYABLE = {429, 500, 502, 503, 504}
# Error types AWS documents as transient for these operations.
_RETRYABLE_TYPES = {"ThrottlingException", "LimitExceededException", "InternalServiceException"}

# Contact events that mean the call is still in flight (acknowledged, not settled).
IN_FLIGHT_EVENTS = {
    "INITIATED",
    "CONNECTED_TO_SYSTEM",
    "QUEUED",
    "CONNECTED_TO_AGENT",
    "CONTACT_DATA_UPDATED",
}

# DISCONNECTED without ever reaching CONNECTED_TO_SYSTEM: the callee never
# answered. disconnectReason -> (call target state, disposition, retryable)
UNANSWERED_REASON_MAP: Dict[str, tuple] = {
    "TELECOM_PROBLEM": ("failed", "carrier_failure", False),
    "API": ("canceled", "canceled", False),
}
_UNANSWERED_DEFAULT = ("no_answer", "no_answer", True)

# answeringMachineDetectionStatus (outbound campaign traffic with AMD on)
# -> (call target state, disposition, retryable). Statuses not listed here
# (HUMAN_ANSWERED, AMD_UNRESOLVED, AMD_NOT_APPLICABLE, AMD_ERROR) fall back to
# the connected/disconnectReason mapping.
AMD_STATUS_MAP: Dict[str, tuple] = {
    "VOICEMAIL_BEEP": ("completed", "voicemail", False),
    "VOICEMAIL_NO_BEEP": ("completed", "voicemail", False),
    "AMD_UNANSWERED": ("no_answer", "no_answer", True),
    "SIT_TONE_BUSY": ("busy", "busy", True),
    "SIT_TONE_INVALID_NUMBER": ("failed", "invalid_number", False),
    "SIT_TONE_DETECTED": ("failed", "carrier_failure", False),
    "FAX_MACHINE_DETECTED": ("failed", "fax_machine", False),
}


class AmazonConnectError(RuntimeError):
    def __init__(
        self,
        message: str,
        status: Optional[int] = None,
        retryable: bool = False,
        error_type: Optional[str] = None,
    ):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.error_type = error_type


class AmazonConnectTelephonyAdapter(TelephonyAdapter):
    provider = PROVIDER_ID

    def __init__(
        self,
        region: str,
        instance_id: str,
        contact_flow_id: str,
        credentials: CredentialsProvider,
        source_phone_number: Optional[str] = None,
        queue_id: Optional[str] = None,
        live_enabled: bool = False,
        transport: Optional[HttpTransport] = None,
        endpoint: Optional[str] = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        retry_backoff: float = 0.25,
        campaign_id: Optional[str] = None,
        answer_machine_detection: bool = False,
        await_answer_machine_prompt: bool = False,
    ):
        if answer_machine_detection and not campaign_id:
            # Connect only honours AnswerMachineDetectionConfig on
            # TrafficType=CAMPAIGN contacts, which require a CampaignId.
            raise ValueError("Amazon Connect answering-machine detection requires a campaign id")
        if not (source_phone_number or queue_id):
            raise ValueError("Amazon Connect needs a source phone number or a queue id")
        self.region = region
        self.instance_id = instance_id
        self.contact_flow_id = contact_flow_id
        self.credentials = credentials
        self.source_phone_number = source_phone_number
        self.queue_id = queue_id
        self.live_enabled = live_enabled
        self.transport = transport or UrllibTransport()
        self.endpoint = (endpoint or f"https://connect.{region}.amazonaws.com").rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.retry_backoff = max(0.0, retry_backoff)
        self.campaign_id = campaign_id
        self.answer_machine_detection = answer_machine_detection
        self.await_answer_machine_prompt = await_answer_machine_prompt
        self._results: Dict[str, TelephonyResult] = {}
        self.cancelled: set = set()

    # ---------------------------------------------------------- connectivity
    def test_connection(self) -> Dict[str, Any]:
        """DescribeInstance + DescribeContactFlow: proves credentials, region,
        instance and flow without placing a call. Never raises."""
        checks = []
        for name, path in (
            ("instance", f"/instance/{self.instance_id}"),
            ("contactFlow", f"/contact-flows/{self.instance_id}/{self.contact_flow_id}"),
        ):
            try:
                response = self._request("GET", path, None)
                body = response.json() or {}
                detail = body.get("Instance") or body.get("ContactFlow") or {}
                checks.append(
                    {
                        "check": name,
                        "ok": True,
                        "status": detail.get("InstanceStatus") or detail.get("State"),
                    }
                )
            except Exception as error:  # noqa: BLE001 - reported, not raised
                checks.append({"check": name, "ok": False, "error": str(error)[:300]})
        return {
            "provider": self.provider,
            "region": self.region,
            "ok": all(check["ok"] for check in checks),
            "checks": checks,
            "callsPlaced": 0,
        }

    # ------------------------------------------------------------------ dial
    def start_call(self, request: CallRequest) -> TelephonyResult:
        cached = self._results.get(request.idempotency_key)
        if cached is not None:
            return cached
        if request.dry_run:
            return self._dry_run_result(request)
        if not self.live_enabled:
            raise AmazonConnectError(
                "Live Amazon Connect dialing is disabled: set VOXORA_ALLOW_LIVE_CALLS=true "
                "(with real AWS credentials) to enable outbound calls"
            )
        payload: Dict[str, Any] = {
            "InstanceId": self.instance_id,
            "ContactFlowId": self.contact_flow_id,
            "DestinationPhoneNumber": request.to_number,
            # Connect keeps ClientToken idempotent for 7 days (max 500 chars).
            "ClientToken": request.idempotency_key[:500],
            "Attributes": _attributes(request),
        }
        source = request.from_number or self.source_phone_number
        if source:
            payload["SourcePhoneNumber"] = source
        if self.queue_id:
            payload["QueueId"] = self.queue_id
        if self.campaign_id:
            payload["CampaignId"] = self.campaign_id
            payload["TrafficType"] = "CAMPAIGN"
            if self.answer_machine_detection:
                payload["AnswerMachineDetectionConfig"] = {
                    "EnableAnswerMachineDetection": True,
                    "AwaitAnswerMachinePrompt": self.await_answer_machine_prompt,
                }
        response = self._request("PUT", "/contact/outbound-voice", payload)
        body = response.json() or {}
        contact_id = str(body.get("ContactId") or "")
        if not contact_id:
            raise AmazonConnectError(
                "Amazon Connect response is missing ContactId", status=response.status
            )
        result = TelephonyResult(
            ok=True,
            provider=self.provider,
            provider_call_id=contact_id,
            status="dialing",  # engine already moved the call to dialing
            disposition="dialed",
            simulated=False,
            retryable=False,
            final=False,
            duration_ms=0,
            events=[TelephonyEvent("dialing", _iso(), {"contactId": contact_id})],
            started_at=_iso(),
        )
        self._results[request.idempotency_key] = result
        return result

    def _dry_run_result(self, request: CallRequest) -> TelephonyResult:
        name = (request.metadata.get("contactName") or "there").strip() or "there"
        now = _iso()
        result = TelephonyResult(
            ok=True,
            provider=self.provider,
            provider_call_id=None,
            status="completed",
            disposition="answered",
            simulated=True,  # dry-run: AWS never contacted
            retryable=False,
            duration_ms=2_000,
            latency_ms={"turn_completed": 1020.0},
            transcript=[
                {
                    "role": "assistant",
                    "text": f"Hello {name}, this call would have been a live Amazon Connect call.",
                }
            ],
            started_at=now,
            answered_at=now,
            ended_at=now,
        )
        self._results[request.idempotency_key] = result
        return result

    # ---------------------------------------------------------------- cancel
    def cancel_call(self, provider_call_id: str) -> bool:
        if provider_call_id in self.cancelled:
            return True
        try:
            self._request(
                "POST",
                "/contact/stop",
                {"ContactId": provider_call_id, "InstanceId": self.instance_id},
            )
        except AmazonConnectError as error:
            # ContactNotFoundException (410) / ResourceNotFound (404): the
            # contact is already terminal — treat as cancelled.
            if error.status in {404, 410}:
                self.cancelled.add(provider_call_id)
                return True
            return False
        self.cancelled.add(provider_call_id)
        return True

    # ---------------------------------------------------------------- status
    def status(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "available": True,
            "simulated": False,
            "liveCallsEnabled": self.live_enabled,
            "region": self.region,
            "message": (
                "Live Amazon Connect adapter implemented against the documented API "
                "(StartOutboundVoiceContact/StopContact, SigV4). Live-server behavior "
                "is not verified in this slice."
            )
            if self.live_enabled
            else "Amazon Connect adapter ready; live dialing disabled (VOXORA_ALLOW_LIVE_CALLS).",
        }

    # ---------------------------------------------------------------- events
    def owns_instance(self, instance_arn: Optional[str]) -> bool:
        """True when an event's instanceArn names the configured instance."""
        if not instance_arn:
            return False
        return instance_arn == self.instance_id or instance_arn.endswith(f"instance/{self.instance_id}")

    def event_result(
        self, detail: Dict[str, Any], received_at: Optional[str] = None
    ) -> Optional[TelephonyResult]:
        """Map an EventBridge contact-event `detail` to a final result.

        Returns None for in-flight lifecycle events (they are acknowledged
        but settle nothing). Raises for event types it does not understand.
        """
        event_type = str(detail.get("eventType") or "").strip().upper()
        if event_type in IN_FLIGHT_EVENTS:
            return None
        if event_type != "DISCONNECTED":
            raise AmazonConnectError(f"Unknown Amazon Connect eventType: {event_type!r}")
        contact_id = str(detail.get("contactId") or "")
        reason = str(detail.get("disconnectReason") or "").strip().upper()
        connected_at = detail.get("connectedToSystemTimestamp")
        ended_at = detail.get("disconnectTimestamp") or received_at or _iso()
        amd = str(detail.get("answeringMachineDetectionStatus") or "").strip().upper()
        if amd in AMD_STATUS_MAP:
            target, disposition, retryable = AMD_STATUS_MAP[amd]
        elif connected_at:
            target, disposition, retryable = "completed", "answered", False
        else:
            target, disposition, retryable = UNANSWERED_REASON_MAP.get(reason, _UNANSWERED_DEFAULT)
        duration_ms = _duration_ms(connected_at, ended_at) if connected_at else 0
        ok = target == "completed"
        if not ok:
            duration_ms = 0
        return TelephonyResult(
            ok=ok,
            provider=self.provider,
            provider_call_id=contact_id,
            status=target,
            disposition=disposition,
            simulated=False,
            retryable=retryable,
            final=True,
            duration_ms=duration_ms,
            error_code=None if ok else (reason.lower() or target),
            error_message=None if ok else f"Amazon Connect disconnect: {reason or 'unanswered'}",
            events=[
                TelephonyEvent(
                    "disconnected",
                    received_at or _iso(),
                    {
                        "source": "amazon-connect-event",
                        "disconnectReason": reason or None,
                        "answeringMachineDetectionStatus": amd or None,
                    },
                )
            ],
            answered_at=str(connected_at) if connected_at else None,
            ended_at=str(ended_at),
        )

    # -------------------------------------------------------------------- IO
    def _request(
        self, method: str, path: str, payload: Optional[Dict[str, Any]]
    ) -> HttpResponse:
        url = f"{self.endpoint}{path}"
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
        attempts = 1 + self.max_retries
        last_error: Optional[AmazonConnectError] = None
        for attempt in range(attempts):
            # Re-sign every attempt: X-Amz-Date must be fresh and role
            # credentials may have rotated.
            headers = sign_request(
                method,
                url,
                {"Accept": "application/json"}
                if payload is None
                else {"Content-Type": "application/json", "Accept": "application/json"},
                body,
                self.credentials(),
                self.region,
                SERVICE,
            )
            try:
                response = self.transport.request(
                    method, url, headers, body if payload is not None else None, self.timeout
                )
            except ConnectionError as connection_error:
                last_error = AmazonConnectError(str(connection_error), retryable=True)
                if attempt + 1 < attempts:
                    time.sleep(self._retry_delay(attempt))
                    continue
                raise last_error from connection_error
            if 200 <= response.status < 300:
                return response
            error = self._error(response)
            if error.retryable and attempt + 1 < attempts:
                time.sleep(self._retry_delay(attempt))
                continue
            raise error
        raise last_error or AmazonConnectError("Amazon Connect request failed after retries", retryable=True)

    @staticmethod
    def _error(response: HttpResponse) -> AmazonConnectError:
        try:
            body = response.json()
        except Exception:
            body = response.body.decode("utf-8", errors="replace")
        error_type = (response.headers.get("x-amzn-errortype") or "").split(":", 1)[0] or None
        message = "Amazon Connect request failed"
        if isinstance(body, dict):
            message = str(body.get("message") or body.get("Message") or message)
            error_type = error_type or (str(body.get("__type") or "").split("#")[-1] or None)
        elif body:
            message = str(body)[:200]
        if error_type:
            message = f"{error_type}: {message}"
        return AmazonConnectError(
            message,
            status=response.status,
            retryable=response.status in _RETRYABLE or (error_type in _RETRYABLE_TYPES),
            error_type=error_type,
        )

    def _retry_delay(self, attempt: int) -> float:
        return min(self.retry_backoff * (2**attempt), 5.0)


def unwrap_event(payload: Any) -> Dict[str, Any]:
    """Accept a full EventBridge envelope or a bare `detail` (input transformer)."""
    if not isinstance(payload, dict):
        raise AmazonConnectError("Amazon Connect event must be a JSON object")
    if isinstance(payload.get("detail"), dict):
        detail_type = payload.get("detail-type")
        if detail_type and detail_type != "Amazon Connect Contact Event":
            raise AmazonConnectError(f"Unsupported EventBridge detail-type: {detail_type!r}")
        return payload["detail"]
    return payload


def _attributes(request: CallRequest) -> Dict[str, str]:
    """Contact attributes the flow (and later events) can read. Strings only."""
    attributes = {
        "voxoraCallId": request.call_id,
        "voxoraCampaignId": request.campaign_id,
        "voxoraAttempt": str(request.attempt),
    }
    for key in ("contactName", "voice_session_id", "external_session_id"):
        value = request.metadata.get(key)
        if value:
            attributes[f"voxora_{key}"] = str(value)[:32768]
    return attributes


def _duration_ms(start: Any, end: Any) -> int:
    try:
        started = _parse_ts(str(start))
        ended = _parse_ts(str(end))
    except ValueError:
        return 0
    return max(0, int((ended - started).total_seconds() * 1000))


def _parse_ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()
