"""Keypad (DTMF) input on turns and the escalate instruction (human handoff)."""

from __future__ import annotations

import json
import typing

import pytest
from fastapi.testclient import TestClient

from tests.test_bridge_agent import _MOCK_SCRIPT, HEADERS, capture, create_live_session

if typing.TYPE_CHECKING:  # pragma: no cover
    from typing import Any, Dict, List

TENANT = "tenant-a"


def _post_turn(client: TestClient, session_id: str, body: "Dict[str, Any]") -> "Any":
    return client.post(f"/api/v1/voice-sessions/{session_id}/turns", json=body, headers=HEADERS)


def _instruct(client: TestClient, session_id: str, instruction_id: str, text: str, type_: str) -> "Any":
    return client.post(
        f"/api/v1/voice-sessions/{session_id}/instructions",
        json={"instruction_id": instruction_id, "type": type_, "text": text},
        headers=HEADERS,
    )


def _transcript(client: TestClient, session_id: str) -> "List[Dict[str, Any]]":
    return client.get(f"/api/v1/voice-sessions/{session_id}/transcript", headers=HEADERS).json()[
        "entries"
    ]


def _events(client: TestClient, session_id: str) -> "List[Dict[str, Any]]":
    return client.app.state.db.list_voice_session_events(TENANT, session_id)


# ------------------------------------------------------------------ keypad
def test_keypad_only_turn_reaches_agent_transcript_and_event(voice_runtime_client: TestClient) -> None:
    session_id = create_live_session(voice_runtime_client, "keypad_only")["session_id"]
    response = _post_turn(voice_runtime_client, session_id, {"dtmf": "1"})
    assert response.status_code == 200, response.text
    turn = response.json()["turn"]
    assert turn["dtmf"] == "1" and turn["user_text"] == ""
    assert turn["spoken_segments"] == [_MOCK_SCRIPT[1]]  # the agent still answers
    user_entries = [e for e in _transcript(voice_runtime_client, session_id) if e["role"] == "user"]
    assert user_entries == [{"role": "user", "text": "", "dtmf": "1"}]
    completed = [e for e in _events(voice_runtime_client, session_id) if e["event_type"] == "voice_session.turn_completed"]
    assert completed[-1]["data"]["dtmf"] == "1"


def test_speech_and_keypad_in_one_turn(voice_runtime_client: TestClient) -> None:
    session_id = create_live_session(voice_runtime_client, "keypad_speech")["session_id"]
    turn = _post_turn(voice_runtime_client, session_id, {"deltas": ["yes"], "dtmf": "#"}).json()["turn"]
    assert turn["user_text"] == "yes" and turn["dtmf"] == "#"


def test_keypad_reaches_the_agent_as_marked_text(voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from voxora_ai import engine as ai_engine

    heard: "List[str]" = []
    original = ai_engine.MockAgent.respond

    def spy(self: "Any", user_text: str) -> "Any":
        heard.append(user_text)
        return original(self, user_text)

    monkeypatch.setattr(ai_engine.MockAgent, "respond", spy)
    session_id = create_live_session(voice_runtime_client, "keypad_agent")["session_id"]
    _post_turn(voice_runtime_client, session_id, {"deltas": ["confirm"], "dtmf": "1"})
    assert heard[-1] == "confirm [keypad: 1]"


@pytest.mark.parametrize("body", [{}, {"deltas": []}, {"dtmf": "12a"}, {"dtmf": ""}])
def test_turn_needs_valid_speech_or_keypad(voice_runtime_client: TestClient, body: "Dict[str, Any]") -> None:
    session_id = create_live_session(voice_runtime_client, f"keypad_bad_{len(json.dumps(body))}")["session_id"]
    assert _post_turn(voice_runtime_client, session_id, body).status_code == 422


# ----------------------------------------------------------------- handoff
def test_bridge_escalation_hands_off_on_arrival(
    voice_runtime_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    delivered: "List[str]" = []
    monkeypatch.setattr("voxora.voice_sessions.TRANSPORT", capture(delivered))
    session_id = create_live_session(
        voice_runtime_client, "handoff_bridge", agent_extra={"bridge_mode": True}
    )["session_id"]
    _instruct(voice_runtime_client, session_id, "q1", "Are you available Monday?", "speak")
    _post_turn(voice_runtime_client, session_id, {"dtmf": "0"})

    response = _instruct(
        voice_runtime_client, session_id, "handoff", "Connecting you to a recruiter now.", "escalate"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["escalated"] is True and body["applied"] is True

    session = voice_runtime_client.get(f"/api/v1/voice-sessions/{session_id}", headers=HEADERS).json()
    assert session["status"] == "completed"
    entries = _transcript(voice_runtime_client, session_id)
    assert entries[-1]["text"] == "Connecting you to a recruiter now."
    assert entries[-1]["instruction_id"] == "handoff"

    events = _events(voice_runtime_client, session_id)
    escalated = [e for e in events if e["event_type"] == "voice_session.escalated"]
    assert escalated and escalated[0]["data"]["instruction_id"] == "handoff"
    settled = [e for e in events if e["event_type"] == "voice_session.completed"]
    assert settled[-1]["data"]["disposition"] == "escalated"
    assert any('"voice_session.escalated"' in payload for payload in delivered)

    after = _post_turn(voice_runtime_client, session_id, {"deltas": ["hello?"]})
    assert after.status_code == 409


def test_escalation_waits_for_the_boundary_outside_bridge_mode(voice_runtime_client: TestClient) -> None:
    session_id = create_live_session(voice_runtime_client, "handoff_plain")["session_id"]
    body = _instruct(voice_runtime_client, session_id, "h1", "Let me get a person.", "escalate").json()
    assert body["escalated"] is False and body["applied"] is False
    turn = _post_turn(voice_runtime_client, session_id, {"deltas": ["I want a human"]}).json()
    # The handoff line replaces the agent's reply, and the call ends.
    assert turn["turn"]["spoken_segments"] == ["Let me get a person."]
    assert turn["turn"]["escalated"] is True and turn["turn"]["ended"] is True
    assert turn["session"]["status"] == "completed"


def test_instructions_queued_behind_an_escalation_are_not_spoken(voice_runtime_client: TestClient) -> None:
    session_id = create_live_session(voice_runtime_client, "handoff_queue")["session_id"]
    _instruct(voice_runtime_client, session_id, "s1", "One moment.", "speak")
    _instruct(voice_runtime_client, session_id, "h1", "Transferring you.", "escalate")
    _instruct(voice_runtime_client, session_id, "s2", "Never heard.", "speak")
    turn = _post_turn(voice_runtime_client, session_id, {"deltas": ["ok"]}).json()["turn"]
    assert turn["spoken_segments"] == ["One moment.", "Transferring you."]
    assert turn["instruction_ids"] == ["s1", "h1"]


def test_unknown_instruction_type_is_rejected(voice_runtime_client: TestClient) -> None:
    session_id = create_live_session(voice_runtime_client, "handoff_unknown")["session_id"]
    assert _instruct(voice_runtime_client, session_id, "x1", "hi", "transfer").status_code == 422


def test_capabilities_advertise_keypad_and_handoff(voice_runtime_client: TestClient) -> None:
    session_id = create_live_session(voice_runtime_client, "handoff_caps")["session_id"]
    capabilities = _instruct(voice_runtime_client, session_id, "c1", "hi", "speak").json()[
        "provider_capabilities"
    ]
    assert capabilities["dtmf"] is True and capabilities["agent_handoff"] is True
