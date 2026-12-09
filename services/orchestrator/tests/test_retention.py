"""Retention plans (PyPrivacyCore retention-plan.v1) applied to Voxora's data."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxora.retention import TARGETS, apply_plan

from .test_dsr import _count, _seed_person, dsr_client  # noqa: F401

TARGETS_FILE = Path(__file__).resolve().parents[3] / "privacy" / "retention-targets.yaml"


def _plan(*items):
    return {"schema": "retention-plan.v1", "repository": "Voxora-Studio", "items": list(items)}


def _seed_calls(db, cid: str) -> None:
    with db._write() as connection:
        for call_id, created in (("call_old", "2026-11-01T00:00:00+00:00"), ("call_new", "2026-12-08T00:00:00+00:00")):
            connection.execute(
                "INSERT INTO calls (id, tenant_id, campaign_id, recipient_id, contact_id, provider, status, attempt,"
                " idempotency_key, error_message, created_at, updated_at)"
                " VALUES (?, 'tenant-a', 'camp', 'rcp', ?, 'mock', 'completed', 1, ?, 'callee said their name', ?, ?)",
                (call_id, cid, f"idem-{call_id}", created, created),
            )
            connection.execute(
                "INSERT INTO call_events (id, tenant_id, call_id, event_type, at, data) VALUES (?, 'tenant-a', ?, 'turn', ?, '{}')",
                (f"ev-{call_id}", call_id, created),
            )


def test_targets_file_matches_the_implementation() -> None:
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(TARGETS_FILE.read_text())
    declared = {t["id"]: tuple(t["actions"]) for t in doc["targets"]}
    assert declared == {k: v[0] for k, v in TARGETS.items()}


def test_plan_deletes_anonymizes_and_logs_counts(dsr_client) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    cid = _seed_person(dsr_client)  # session and webhook event from 2026-12-01
    _seed_calls(db, cid)
    plan = _plan(
        {"target": "calls", "action": "DELETE", "rule_id": "calls-30d", "cutoff": "2026-11-09T00:00:00Z"},
        {"target": "voice_sessions", "action": "ANONYMIZE", "rule_id": "sessions-1w", "cutoff": "2026-12-02T00:00:00Z"},
        {"target": "webhook_events", "action": "DELETE", "rule_id": "hooks", "cutoff": "2026-12-02T00:00:00Z"},
        {"target": "audit_logs", "action": "REVIEW", "reason": "no_matching_rule"},
    )

    dry = apply_plan(db, plan, dry_run=True)
    assert [r["rows"] for r in dry["results"]] == [1, 1, 1, 0]
    assert _count(dsr_client, "SELECT id FROM calls") == 2  # nothing changed
    assert _count(dsr_client, "SELECT id FROM retention_runs") == 0

    report = apply_plan(db, plan)
    assert [r["rows"] for r in report["results"]] == [1, 1, 1, 0]
    assert report["provider_recordings"] == [{"provider": "twilio", "recording_sid": "RE1"}]
    assert _count(dsr_client, "SELECT id FROM calls") == 1
    assert _count(dsr_client, "SELECT id FROM call_events WHERE call_id='call_old'") == 0
    assert _count(dsr_client, "SELECT id FROM call_events WHERE call_id='call_new'") == 1
    assert _count(dsr_client, "SELECT id FROM webhook_events") == 0
    with db._read() as connection:
        session = connection.execute("SELECT contact_id, transcript, recording_sid FROM voice_sessions").fetchone()
        runs = connection.execute("SELECT target, action, rows_affected FROM retention_runs ORDER BY target").fetchall()
    assert (session["contact_id"], session["transcript"], session["recording_sid"]) == ("anonymized", "[]", None)
    assert _count(dsr_client, "SELECT id FROM voice_session_events") == 0
    assert [(r["target"], r["action"], r["rows_affected"]) for r in runs] == [
        ("calls", "DELETE", 1),
        ("voice_sessions", "ANONYMIZE", 1),
        ("webhook_events", "DELETE", 1),
    ]
    assert "Erin" not in json.dumps(report)


def test_calls_anonymize_keeps_outcome(dsr_client) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    cid = _seed_person(dsr_client)
    _seed_calls(db, cid)
    apply_plan(db, _plan({"target": "calls", "action": "ANONYMIZE", "cutoff": "2026-11-09T00:00:00Z"}))
    with db._read() as connection:
        old = connection.execute("SELECT contact_id, status, error_message FROM calls WHERE id='call_old'").fetchone()
        new = connection.execute("SELECT contact_id FROM calls WHERE id='call_new'").fetchone()
    assert (old["contact_id"], old["status"], old["error_message"]) == ("anonymized", "completed", None)
    assert new["contact_id"] == cid


def test_bad_plans_are_refused(dsr_client) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    with pytest.raises(ValueError, match="schema|retention-plan"):
        apply_plan(db, {"items": []})
    with pytest.raises(ValueError, match="not Voxora"):
        apply_plan(db, {"schema": "retention-plan.v1", "repository": "Squid-CRM", "items": []})
    with pytest.raises(ValueError, match="does not support"):
        apply_plan(db, _plan({"target": "webhook_events", "action": "ANONYMIZE", "cutoff": "2026-01-01T00:00:00Z"}))
    with pytest.raises(ValueError, match="unknown"):
        apply_plan(db, _plan({"target": "contacts", "action": "DELETE", "cutoff": "2026-01-01T00:00:00Z"}))


def test_plan_on_each_backend(database) -> None:
    """SQLite and (when reachable) Postgres: same cutoffs, same counts."""
    with database._write() as connection:
        for i, received in enumerate(("2026-10-01T00:00:00+00:00", "2026-12-08T09:30:00.123456+00:00")):
            connection.execute(
                "INSERT INTO webhook_events (id, tenant_id, connection_id, event_id, event_type, payload, status, received_at)"
                " VALUES (?, 'tenant-a', 'conn', ?, 'person.updated', '{}', 'processed', ?)",
                (f"we_{i}", f"ev{i}", received),
            )
            connection.execute(
                "INSERT INTO audit_logs (id, tenant_id, actor, action, target_type, metadata, created_at)"
                " VALUES (?, 'tenant-a', 'op', 'login', 'user', '{}', ?)",
                (f"al_{i}", received),
            )
    # A cutoff in the same second as the newer row, but earlier: the row stays.
    report = apply_plan(
        database,
        _plan(
            {"target": "webhook_events", "action": "DELETE", "cutoff": "2026-12-08T09:30:00Z"},
            {"target": "audit_logs", "action": "DELETE", "cutoff": "2026-12-08T09:30:01Z"},
        ),
    )
    assert [r["rows"] for r in report["results"]] == [1, 2]
    with database._read() as connection:
        left = connection.execute("SELECT id FROM webhook_events").fetchall()
        runs = connection.execute("SELECT COUNT(*) AS n FROM retention_runs").fetchone()
    assert [r["id"] for r in left] == ["we_1"]
    assert runs["n"] == 2
