"""Silent bridge agent: bridge mode speaks only injected instructions (Task 5)."""

from __future__ import annotations

import typing

import pytest
from fastapi.testclient import TestClient

from voxora.voice_turn_loop import build_agent

if typing.TYPE_CHECKING:  # pragma: no cover
    from typing import Any, Dict, List, Optional

HEADERS = {"Authorization": "Bearer admin-token"}
WEBHOOK_URL = "https://pyinterviewbot.example.com/api/v1/webhooks/voxora"

_MOCK_SCRIPT = [
    "Hello, this is a simulated call from Voxora Studio. Am I reaching you?",
    "Thanks for confirming. This call is a simulation; nothing is live.",
    "Understood. Ending the simulated call now. Goodbye.",
]


class FakeResponse:
    status = 200

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _seed_agent(client: TestClient) -> str:
    return client.post(
        "/api/v1/agents",
        json={"name": "Bridge Agent", "system_prompt": "Ask one question at a time."},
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


def create_live_session(
    client: TestClient,
    external_session_id: str = "bridge_001",
    agent_extra: "Optional[Dict[str, Any]]" = None,
    session_metadata: "Optional[Dict[str, Any]]" = None,
) -> "Dict[str, Any]":
    agent_id = _seed_agent(client)
    _grant_consent(client, "+15557001111")
    client.app.state.settings.webhook_transport = "direct"
    response = client.post(
        "/api/v1/voice-sessions",
        json={
            "external_application": "pyinterviewbot",
            "external_session_id": external_session_id,
            "contact": {
                "external_contact_id": "contact_bridge",
                "name": "Candidate Bridge",
                "phone": "+15557001111",
            },
            "agent": {
                "agent_id": agent_id,
                "model_profile": "default",
                **(agent_extra or {}),
            },
            "session_metadata": session_metadata
            if session_metadata is not None
            else {"candidate_id": "cand_bridge"},
            "webhook_url": WEBHOOK_URL,
        },
        headers=HEADERS,
    )
    assert response.status_code == 201, response.text
    return response.json()


def capture(delivered: "List[str]"):
    def _capture(request: "Any", timeout: "Any" = None) -> FakeResponse:
        delivered.append(request.data.decode())
        return FakeResponse()

    return _capture


def test_bridge_mode_speaks_only_instructions(
    voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    delivered: "List[str]" = []
    monkeypatch.setattr("voxora.voice_sessions.TRANSPORT", capture(delivered))
    body = create_live_session(voice_runtime_client, agent_extra={"bridge_mode": True})
    session_id = body["session_id"]
    voice_runtime_client.post(
        f"/api/v1/voice-sessions/{session_id}/instructions",
        json={"instruction_id": "i1", "type": "speak", "text": "Tell me about a hard bug"},
        headers=HEADERS,
    )
    turn = voice_runtime_client.post(
        f"/api/v1/voice-sessions/{session_id}/turns",
        json={"deltas": ["I debugged one"]},
        headers=HEADERS,
    ).json()["turn"]
    assert turn["spoken_segments"] == ["Tell me about a hard bug"]


def test_default_mode_still_speaks_mock_script(voice_runtime_client: TestClient) -> None:
    body = create_live_session(voice_runtime_client)
    assert body["status"] == "in_flight"
    turn = voice_runtime_client.post(
        f"/api/v1/voice-sessions/{body['session_id']}/turns",
        json={"deltas": ["yes"]},
        headers=HEADERS,
    ).json()["turn"]
    assert turn["spoken_segments"] == [_MOCK_SCRIPT[1]]


def test_caller_metadata_cannot_enable_bridge_mode(voice_runtime_client: TestClient) -> None:
    body = create_live_session(
        voice_runtime_client,
        external_session_id="bridge_metadata_spoof_off",
        session_metadata={"candidate_id": "cand_bridge", "bridge_mode": True},
    )
    session_id = body["session_id"]
    transcript = voice_runtime_client.get(
        f"/api/v1/voice-sessions/{session_id}/transcript", headers=HEADERS
    ).json()
    assert transcript["entries"][0]["text"] == _MOCK_SCRIPT[0]
    turn = voice_runtime_client.post(
        f"/api/v1/voice-sessions/{session_id}/turns",
        json={"deltas": ["yes"]},
        headers=HEADERS,
    ).json()["turn"]
    assert turn["spoken_segments"] == [_MOCK_SCRIPT[1]]
    assert "bridge_mode" not in body["session_metadata"]


def test_validated_bridge_mode_wins_over_conflicting_metadata(
    voice_runtime_client: TestClient,
) -> None:
    body = create_live_session(
        voice_runtime_client,
        external_session_id="bridge_metadata_spoof_on",
        agent_extra={"bridge_mode": True},
        session_metadata={"candidate_id": "cand_bridge", "bridge_mode": False},
    )
    assert body["session_metadata"]["bridge_mode"] is True
    session_id = body["session_id"]
    voice_runtime_client.post(
        f"/api/v1/voice-sessions/{session_id}/instructions",
        json={"instruction_id": "i-conflict", "type": "speak", "text": "Tell me about a hard bug"},
        headers=HEADERS,
    )
    turn = voice_runtime_client.post(
        f"/api/v1/voice-sessions/{session_id}/turns",
        json={"deltas": ["I debugged one"]},
        headers=HEADERS,
    ).json()["turn"]
    assert turn["spoken_segments"] == ["Tell me about a hard bug"]


def test_bridge_mode_never_ends_call_on_its_own(voice_runtime_client: TestClient) -> None:
    body = create_live_session(
        voice_runtime_client,
        external_session_id="bridge_never_ends",
        agent_extra={"bridge_mode": True},
    )
    session_id = body["session_id"]
    for deltas in (["yes"], ["goodbye"], ["end call"]):
        response = voice_runtime_client.post(
            f"/api/v1/voice-sessions/{session_id}/turns",
            json={"deltas": deltas},
            headers=HEADERS,
        )
        assert response.status_code == 200, response.text
        assert response.json()["turn"]["ended"] is False
        assert response.json()["session"]["status"] == "in_flight"
    terminated = voice_runtime_client.post(
        f"/api/v1/voice-sessions/{session_id}/terminate", headers=HEADERS
    )
    assert terminated.status_code == 200, terminated.text
    assert terminated.json()["status"] == "terminated"


def test_bridge_mode_with_openrouter_rejected() -> None:
    with pytest.raises(ValueError, match="bridge_mode"):
        build_agent("openrouter", "", bridge_mode=True)
