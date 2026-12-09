"""voxora.ops: encrypted backups, restore with erasure replay, YAML config,
privacy check runs, provider recording deletion and the scheduler."""

from __future__ import annotations

import base64
import io
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from voxora import ops
from voxora.db import iso
from voxora.recordings import enqueue, mark_deleted, process_queue
from voxora.telephony.twilio import TwilioTelephonyAdapter

from .test_dsr import _count, _seed_person, _send, _task, dsr_client  # noqa: F401

KEY = os.urandom(32)
NOW = datetime(2026, 12, 9, 2, 0, tzinfo=timezone.utc)


def _roundtrip(data: bytes, key: bytes = KEY) -> bytes:
    sealed = io.BytesIO()
    ops.encrypt_stream(io.BytesIO(data), sealed, key)
    out = io.BytesIO()
    ops.decrypt_stream(io.BytesIO(sealed.getvalue()), out, key)
    return out.getvalue()


def test_encryption_round_trips_and_rejects_tampering(monkeypatch) -> None:
    monkeypatch.setattr(ops, "CHUNK", 16)
    for data in (b"", b"x" * 16, os.urandom(100)):
        assert _roundtrip(data) == data
    sealed = io.BytesIO()
    ops.encrypt_stream(io.BytesIO(os.urandom(100)), sealed, KEY)
    raw = sealed.getvalue()
    for bad in (raw[:-40], raw[:30] + bytes([raw[30] ^ 1]) + raw[31:]):
        with pytest.raises(ValueError):
            ops.decrypt_stream(io.BytesIO(bad), io.BytesIO(), KEY)
    with pytest.raises(ValueError):
        ops.decrypt_stream(io.BytesIO(raw), io.BytesIO(), os.urandom(32))


def test_backup_key_must_be_32_bytes(monkeypatch) -> None:
    monkeypatch.setenv("VOXORA_BACKUP_KEY", base64.b64encode(KEY).decode())
    assert ops.load_backup_key() == KEY
    monkeypatch.setenv("VOXORA_BACKUP_KEY", base64.b64encode(b"short").decode())
    with pytest.raises(ValueError):
        ops.load_backup_key()
    monkeypatch.delenv("VOXORA_BACKUP_KEY")
    with pytest.raises(ValueError):
        ops.load_backup_key()


def test_restore_reapplies_erasures_made_after_the_backup(dsr_client, tmp_path: Path) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    cid = _seed_person(dsr_client)
    mine = f"SELECT id FROM contacts WHERE id='{cid}'"
    report = ops.backup(db, str(tmp_path), key=KEY, now=NOW)
    assert report["encrypted"] and report["file"].endswith(".mbk")
    assert oct(os.stat(tmp_path / report["file"]).st_mode & 0o777) == "0o600"
    assert b"Erin" not in (tmp_path / report["file"]).read_bytes()

    _send(dsr_client, _task("erasure"))
    assert _count(dsr_client, mine) == 0

    restored = ops.restore(db, str(tmp_path / report["file"]), key=KEY)
    # The backup still held Erin; the replay erased her again.
    assert restored["contacts_erased"] == 1 and restored["tombstones"] >= 1
    assert _count(dsr_client, mine) == 0
    assert _count(dsr_client, "SELECT id FROM voice_sessions WHERE id='vs_1'") == 0
    assert ops.resurfaced(db) == {}


def test_backup_prunes_old_files_but_keeps_the_newest(dsr_client, tmp_path: Path) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    for days in (30, 20, 1):
        ops.backup(db, str(tmp_path), key=KEY, now=NOW - timedelta(days=days))
    report = ops.backup(db, str(tmp_path), key=KEY, keep_days=14, now=NOW)
    assert report["pruned"] == 2
    assert len(ops.backups_in(tmp_path)) == 2


@pytest.mark.skipif(not shutil.which("pg_dump"), reason="pg_dump not installed")
def test_postgres_backup_and_restore(database, tmp_path: Path) -> None:
    if not ops._is_postgres(database):
        pytest.skip("postgres only")
    with database._write() as connection:
        connection.execute("INSERT INTO tenants (id, name, created_at) VALUES ('t-pg', 'PG', ?)", (iso(),))
    report = ops.backup(database, str(tmp_path), key=KEY, now=NOW)
    with database._write() as connection:
        connection.execute("DELETE FROM tenants WHERE id='t-pg'")
    ops.restore(database, str(tmp_path / report["file"]), key=KEY)
    with database._read() as connection:
        assert connection.execute("SELECT name FROM tenants WHERE id='t-pg'").fetchone()["name"] == "PG"


def _seed_config(db) -> None:
    now = iso()
    with db._write() as connection:
        connection.execute("INSERT INTO tenants (id, name, created_at) VALUES ('tenant-c', 'Acme', ?)", (now,))
        connection.execute(
            "INSERT INTO agents (id, tenant_id, name, system_prompt, model, voice, stt_provider, tts_provider,"
            " max_turn_seconds, created_at, updated_at) VALUES ('ag1', 'tenant-c', 'Front desk', 'Be brief', 'm', 'v',"
            " 'stt', 'tts', 30, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO crm_connections (id, tenant_id, provider, name, base_url, api_key_encrypted, config,"
            " created_at, updated_at) VALUES ('crm1', 'tenant-c', 'squid', 'Squid', 'https://crm', 'v1:SECRET',"
            " '{\"region\": \"eu\"}', ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO campaigns (id, tenant_id, name, agent_id, crm_connection_id, status, created_at, updated_at)"
            " VALUES ('cp1', 'tenant-c', 'Renewals', 'ag1', 'crm1', 'running', ?, ?)",
            (now, now),
        )


def test_config_export_import_round_trip(database, monkeypatch) -> None:
    yaml = pytest.importorskip("yaml")
    _seed_config(database)
    text = yaml.safe_dump(ops.config_export(database, "tenant-c"))
    assert "SECRET" not in text and "api_key" not in text.split("note:")[0]
    doc = yaml.safe_load(text)
    assert doc["tenants"][0]["crm_connections"][0]["config"] == {"region": "eu"}

    doc["tenants"][0]["agents"][0]["name"] = "Reception"
    doc["tenants"][0]["agents"].append(dict(doc["tenants"][0]["agents"][0], id="ag2"))
    dry = ops.config_import_safe(database, doc, secret_key="k" * 32, dry_run=True)
    assert dry["dry_run"] and dry["tables"]["agents"] == {"created": 1, "updated": 1}
    assert _names(database) == ["Front desk"]

    ops.config_import_safe(database, doc, secret_key="k" * 32)
    assert _names(database) == ["Reception", "Reception"]
    with database._read() as connection:
        crm = connection.execute("SELECT api_key_encrypted FROM crm_connections WHERE id='crm1'").fetchone()
    assert crm["api_key_encrypted"] == "v1:SECRET"  # existing credentials kept

    doc["tenants"][0]["crm_connections"].append({"id": "crm2", "provider": "ghl", "name": "GHL", "base_url": "https://g"})
    with pytest.raises(ValueError, match="api_key_env"):
        ops.config_import_safe(database, doc, secret_key="k" * 32)
    monkeypatch.setenv("GHL_KEY", "abc")
    doc["tenants"][0]["crm_connections"][-1]["api_key_env"] = "GHL_KEY"
    result = ops.config_import_safe(database, doc, secret_key="k" * 32)
    assert result["tables"]["crm_connections"]["created"] == 1
    with database._read() as connection:
        status = connection.execute("SELECT status FROM campaigns WHERE id='cp1'").fetchone()["status"]
    assert status == "running"  # import does not touch run state


def _names(db) -> list:
    with db._read() as connection:
        return [r["name"] for r in connection.execute("SELECT name FROM agents WHERE tenant_id='tenant-c' ORDER BY id")]


def test_privacy_check_reports_counts(dsr_client, tmp_path: Path) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    _seed_person(dsr_client)
    _send(dsr_client, _task("erasure"))  # pending: the Twilio recording
    # Someone re-inserts the erased person directly, bypassing the API checks.
    with db._write() as connection:
        connection.execute(
            "INSERT INTO contacts (id, tenant_id, provider, external_id, phone, created_at, updated_at)"
            " VALUES ('c_back', 'tenant-a', 'csv', 'x1', '+15550104477', ?, ?)",
            (iso(), iso()),
        )
    later = datetime.now(timezone.utc) + timedelta(days=40)
    ops.backup(db, str(tmp_path), key=None, now=later - timedelta(hours=1))
    report = ops.privacy_check(db, backup_dir=str(tmp_path), plan=None, secret_key="development-only-x", now=later)
    by_id = {c["id"]: c for c in report["checks"]}
    assert report["status"] == "fail"
    assert by_id["erased_people_absent"] == {"id": "erased_people_absent", "status": "fail", "count": 1, "detail": by_id["erased_people_absent"]["detail"]}
    assert by_id["dsr_within_deadline"]["count"] == 1
    assert by_id["backup_recent"]["status"] == "pass"
    assert by_id["backup_encrypted"]["status"] == "fail"
    assert by_id["provider_recordings_deleted"]["count"] == 1
    assert by_id["secret_key_set"]["status"] == "fail"
    assert "+1555" not in str(report)


class _Adapter:
    def __init__(self, outcome: str = "deleted"):
        self.outcome, self.calls = outcome, []

    def delete_recording(self, sid: str) -> str:
        self.calls.append(sid)
        if self.outcome == "boom":
            raise RuntimeError("provider down")
        return self.outcome


def test_erasure_queues_recording_and_queue_closes_the_request(dsr_client) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    _seed_person(dsr_client)
    assert _send(dsr_client, _task("erasure")).json()["outcome"] == "pending"

    assert process_queue(db, {"twilio": _Adapter("boom")}) == {"deleted": 0, "dry_run": 0, "unsupported": 0, "failed": 1}
    adapter = _Adapter()
    assert process_queue(db, {"twilio": adapter})["deleted"] == 1
    assert adapter.calls == ["RE1"]
    assert process_queue(db, {"twilio": adapter})["deleted"] == 0  # nothing left
    with db._read() as connection:
        last = connection.execute("SELECT outcome FROM dsr_task_log WHERE request_id='dsr_req_1' ORDER BY at DESC LIMIT 1").fetchone()
    assert last["outcome"] == "done"


def test_unsupported_provider_can_be_marked_deleted_by_hand(database) -> None:
    with database._write() as connection:
        enqueue(connection, "t", [{"provider": "amazon_connect", "recording_sid": "s3-key-1"}], None)
    assert process_queue(database, {})["unsupported"] == 1
    assert mark_deleted(database, "amazon_connect", "s3-key-1")
    assert process_queue(database, {}) == {"deleted": 0, "dry_run": 0, "unsupported": 0, "failed": 0}


class _Transport:
    def __init__(self, status: int):
        self.status, self.seen = status, []

    def request(self, method, url, headers, body, timeout):
        from voxora.crm.http import HttpResponse

        self.seen.append((method, url))
        return HttpResponse(status=self.status, headers={}, body=b"{}")


def test_twilio_deletes_recordings_only_when_live() -> None:
    transport = _Transport(204)
    adapter = TwilioTelephonyAdapter("AC1", "tok", "https://x", "+1", live_enabled=False, transport=transport)
    assert adapter.delete_recording("RE123") == "dry_run" and transport.seen == []
    adapter.live_enabled = True
    assert adapter.delete_recording("RE123") == "deleted"
    assert transport.seen == [("DELETE", "https://api.twilio.com/2010-04-01/Accounts/AC1/Recordings/RE123.json")]
    gone = TwilioTelephonyAdapter("AC1", "tok", "https://x", "+1", live_enabled=True, transport=_Transport(404), max_retries=0)
    assert gone.delete_recording("RE123") == "deleted"
    with pytest.raises(ValueError):
        adapter.delete_recording("../Calls")


def test_schedule_validation_and_due_times() -> None:
    jobs = ops.load_schedule(
        {
            "schema": ops.SCHEDULE_SCHEMA,
            "jobs": [
                {"name": "nightly", "run": "backup", "every": "1d", "at": "02:00", "with": {"dir": "/b"}},
                {"name": "hourly", "run": "privacy-check", "every": "1h"},
            ],
        }
    )
    nightly, hourly = jobs
    assert ops.next_due(nightly, None, NOW) == NOW
    assert ops.next_due(nightly, NOW.replace(hour=5), NOW) == datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)
    assert ops.next_due(hourly, NOW, NOW) == NOW + timedelta(hours=1)
    for bad in (
        {"name": "x", "run": "rm -rf"},
        {"name": "x", "run": "backup", "every": "5"},
        {"name": "x", "run": "backup", "every": "1h", "at": "02:00"},
    ):
        with pytest.raises(ValueError):
            ops.load_schedule({"schema": ops.SCHEDULE_SCHEMA, "jobs": [bad]})


def test_run_due_runs_each_job_once_and_survives_failures(dsr_client, tmp_path: Path) -> None:  # noqa: F811
    db = dsr_client.app.state.db
    settings = dsr_client.app.state.settings if hasattr(dsr_client.app.state, "settings") else None
    jobs = ops.load_schedule(
        {
            "schema": ops.SCHEDULE_SCHEMA,
            "jobs": [
                {"name": "snap", "run": "config-export", "every": "1h", "with": {"out": str(tmp_path / "c.yaml")}},
                {"name": "broken", "run": "retention", "every": "1h"},
            ],
        }
    )
    first = ops.run_due(db, settings, jobs)
    assert [(r["job"], r["outcome"]) for r in first] == [("snap", "done"), ("broken", "failed")]
    assert (tmp_path / "c.yaml").exists()
    assert ops.run_due(db, settings, jobs) == []  # neither is due again yet
