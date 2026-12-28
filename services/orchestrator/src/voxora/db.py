"""Durable SQLite persistence for campaigns, calls, contacts, and CRM state.

SQLite is intentional for the first single-node slice: it gives atomic claims,
WAL reads while the worker writes, and restart recovery without extra
infrastructure. All access goes through this module so a PostgreSQL adapter can
replace the storage layer without changing HTTP or campaign code.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from .contact_source import CRM_PROVIDERS, VOICE_SESSION, crm_source
from .security import new_id
from .state import (
    CALL_TRANSITIONS,
    CAMPAIGN_TRANSITIONS,
    RECIPIENT_TRANSITIONS,
    assert_transition,
)

JSON_COLUMNS = {
    "capabilities",
    "config",
    "custom_fields",
    "metadata",
    "data",
    "errors",
    "payload",
    "latency",
    "session_metadata",
    "transcript",
    "voice_boost",
    "processing_history",
    "defaults",
    "settings",
}

MODEL_PROFILE_TASKS = ("turn", "analyze")
DEFAULT_MODEL_PROFILE = "default"


def builtin_model_profiles() -> Dict[str, Dict[str, str]]:
    """Config-in-db seed source for model profiles.

    `VOXORA_MODEL_PROFILES` (JSON `{profile: {task: model}}`) seeds extra
    named profiles; otherwise the built-in `default` profile routes the
    interview turn to `OPENROUTER_MODEL` (or `mock-llm`) and the
    summarize/analyze task to `OPENROUTER_ANALYZE_MODEL` (or the turn
    model). Read at seed time so tests and operators can set env before
    the first tenant is ensured; once seeded, the DB rows are the source
    of truth (config-in-db).
    """
    raw = os.environ.get("VOXORA_MODEL_PROFILES")
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            seeded = {
                str(name): {str(task): str(model) for task, model in models.items()}
                for name, models in parsed.items()
                if isinstance(models, dict) and models
            }
            if seeded:
                return seeded
    turn = os.environ.get("OPENROUTER_MODEL") or "mock-llm"
    analyze = os.environ.get("OPENROUTER_ANALYZE_MODEL") or turn
    return {DEFAULT_MODEL_PROFILE: {"turn": turn, "analyze": analyze}}


def database_from_settings(settings: Any) -> Database:
    """Build the storage backend requested by settings (sqlite | postgres)."""
    storage = getattr(settings, "storage", "sqlite")
    if storage == "postgres":
        from .pg import PostgresDatabase

        url = getattr(settings, "database_url", None) or ""
        return PostgresDatabase(url)
    return Database(settings.database_path)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: Optional[datetime] = None) -> str:
    return (value or utcnow()).astimezone(timezone.utc).isoformat()


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    system_prompt TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL,
    voice TEXT NOT NULL,
    stt_provider TEXT NOT NULL,
    tts_provider TEXT NOT NULL,
    max_turn_seconds INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agents_tenant ON agents(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    external_id TEXT NOT NULL,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT 'UTC',
    locale TEXT NOT NULL DEFAULT 'en-US',
    consent_state TEXT NOT NULL DEFAULT 'unknown',
    consent_source TEXT NOT NULL DEFAULT '',
    consent_updated_at TEXT,
    suppressed INTEGER NOT NULL DEFAULT 0,
    suppression_reason TEXT,
    custom_fields TEXT NOT NULL DEFAULT '{}',
    source_updated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, provider, external_id)
);
CREATE INDEX IF NOT EXISTS idx_contacts_tenant ON contacts(tenant_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_contacts_phone ON contacts(tenant_id, phone);

-- Canonical consent.v1 records from the CMP, append-only, one row per
-- revision. The latest revision is re-evaluated before every dial.
CREATE TABLE IF NOT EXISTS consent_records (
    tenant_id TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    consent_revision INTEGER NOT NULL,
    status TEXT NOT NULL,
    record TEXT NOT NULL,
    received_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, contact_id, consent_revision)
);

CREATE TABLE IF NOT EXISTS suppression_list (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, phone)
);

CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    crm_connection_id TEXT,
    status TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 1,
    schedule_at TEXT,
    calling_window_start TEXT,
    calling_window_end TEXT,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    max_concurrency INTEGER NOT NULL DEFAULT 2,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    retry_backoff_seconds INTEGER NOT NULL DEFAULT 30,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    paused_at TEXT,
    last_error TEXT,
    audience_source TEXT,
    audience_id TEXT,
    audience_version TEXT,
    telephony_provider TEXT
);
CREATE INDEX IF NOT EXISTS idx_campaigns_tenant ON campaigns(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS campaign_recipients (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_error TEXT,
    eligibility_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(campaign_id, contact_id)
);
CREATE INDEX IF NOT EXISTS idx_recipients_claim ON campaign_recipients(campaign_id, status, next_attempt_at);

CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_call_id TEXT,
    status TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'outbound',
    simulated INTEGER NOT NULL DEFAULT 1,
    attempt INTEGER NOT NULL,
    idempotency_key TEXT NOT NULL,
    started_at TEXT,
    answered_at TEXT,
    ended_at TEXT,
    duration_ms INTEGER,
    disposition TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_calls_tenant ON calls(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_calls_campaign ON calls(campaign_id, status);

CREATE TABLE IF NOT EXISTS call_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    at TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_call_events_call ON call_events(call_id, at);

CREATE TABLE IF NOT EXISTS call_latency (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    simulated INTEGER NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_latency_tenant ON call_latency(tenant_id, stage, simulated);

CREATE TABLE IF NOT EXISTS voice_sessions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    external_application TEXT NOT NULL,
    external_session_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    model_profile TEXT,
    contact_id TEXT NOT NULL,
    call_id TEXT,
    status TEXT NOT NULL,
    webhook_url TEXT,
    session_metadata TEXT NOT NULL DEFAULT '{}',
    transcript TEXT NOT NULL DEFAULT '[]',
    provider TEXT NOT NULL DEFAULT 'mock',
    simulated INTEGER NOT NULL DEFAULT 1,
    recording_url TEXT,
    recording_sid TEXT,
    voice_boost TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, external_application, external_session_id)
);
CREATE INDEX IF NOT EXISTS idx_voice_sessions_tenant ON voice_sessions(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS voice_session_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_version TEXT NOT NULL DEFAULT '1.0',
    occurred_at TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_voice_session_events_session ON voice_session_events(session_id, occurred_at);

CREATE TABLE IF NOT EXISTS voice_session_instructions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    instruction_id TEXT NOT NULL,
    type TEXT NOT NULL,
    text TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'received',
    created_at TEXT NOT NULL,
    UNIQUE(session_id, instruction_id)
);

CREATE TABLE IF NOT EXISTS voice_session_deliveries (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    ok INTEGER NOT NULL DEFAULT 0,
    detail TEXT,
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_session_checkpoints (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    transcript TEXT NOT NULL DEFAULT '[]',
    flushed_at TEXT NOT NULL,
    UNIQUE(tenant_id, session_id)
);

CREATE TABLE IF NOT EXISTS crm_connections (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    api_key_encrypted TEXT NOT NULL,
    webhook_secret_encrypted TEXT,
    status TEXT NOT NULL DEFAULT 'untested',
    capabilities TEXT NOT NULL DEFAULT '{}',
    config TEXT NOT NULL DEFAULT '{}',
    last_tested_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_crm_connections_tenant ON crm_connections(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS crm_field_mappings (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    canonical_field TEXT NOT NULL,
    external_field TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(connection_id, canonical_field)
);

CREATE TABLE IF NOT EXISTS crm_sync_jobs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    status TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'inbound',
    cursor TEXT,
    imported INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    errors TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_jobs_tenant ON crm_sync_jobs(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS webhook_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    received_at TEXT NOT NULL,
    processed_at TEXT,
    error TEXT,
    UNIQUE(tenant_id, connection_id, event_id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_tenant ON audit_logs(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS model_profiles (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    profile TEXT NOT NULL,
    task TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, profile, task)
);
CREATE INDEX IF NOT EXISTS idx_model_profiles_tenant ON model_profiles(tenant_id, profile);

CREATE TABLE IF NOT EXISTS voice_boost_settings (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL UNIQUE,
    profile TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    config TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audio_assets (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    title TEXT NOT NULL,
    script TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    voice TEXT NOT NULL,
    language TEXT,
    speed REAL NOT NULL DEFAULT 1.0,
    format TEXT NOT NULL,
    duration_seconds REAL,
    file_size INTEGER NOT NULL,
    status TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    parent_asset_id TEXT,
    processing_history TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audio_assets_tenant ON audio_assets(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS audio_batch_jobs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    status TEXT NOT NULL,
    defaults TEXT NOT NULL DEFAULT '{}',
    total INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    rate_limited INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_audio_batch_jobs_tenant ON audio_batch_jobs(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS audio_batch_items (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    row_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    script TEXT NOT NULL,
    voice TEXT NOT NULL,
    language TEXT,
    status TEXT NOT NULL,
    asset_id TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    rate_limited INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    settings TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(batch_id, row_number)
);
CREATE INDEX IF NOT EXISTS idx_audio_batch_items_tenant ON audio_batch_items(tenant_id, batch_id, row_number);
CREATE INDEX IF NOT EXISTS idx_audio_batch_items_claim ON audio_batch_items(status, next_attempt_at, created_at);

CREATE TABLE IF NOT EXISTS ai_usage (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    profile TEXT,
    task TEXT NOT NULL DEFAULT 'turn',
    model TEXT NOT NULL,
    provider TEXT NOT NULL,
    prompt_tokens REAL NOT NULL DEFAULT 0,
    completion_tokens REAL NOT NULL DEFAULT 0,
    total_tokens REAL NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_tenant ON ai_usage(tenant_id, created_at);

-- Data-subject requests (PyDSR dsr-task.v1). Erased people leave only a
-- keyed fingerprint of their phone or email, so they are never re-imported
-- or re-dialled. The log holds request ids and outcome codes, never PII.
CREATE TABLE IF NOT EXISTS erased_subjects (
    tenant_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    request_id TEXT NOT NULL,
    erased_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, fingerprint)
);

-- Records deleted in the CRM, as keyed fingerprints of their ids, so a later
-- audience import cannot bring somebody back to be called.
CREATE TABLE IF NOT EXISTS crm_deletions (
    tenant_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, fingerprint)
);

-- Finished calls waiting to be told to the CRM (see crm/call_reports.py).
CREATE TABLE IF NOT EXISTS crm_call_reports (
    call_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_crm_call_reports_due ON crm_call_reports(status, next_attempt_at);

CREATE TABLE IF NOT EXISTS dsr_task_log (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    request_type TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    contacts INTEGER NOT NULL DEFAULT 0,
    at TEXT NOT NULL
);

-- Jobs run by voxora.ops (backup, restore, config, privacy-check, schedule).
-- Counts and outcome codes only.
CREATE TABLE IF NOT EXISTS ops_runs (
    id TEXT PRIMARY KEY,
    job TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ops_runs_job ON ops_runs(job, at);

-- Call recordings held by the telephony provider, queued for deletion after
-- an erasure or a retention run. The recording sid is the provider's id.
CREATE TABLE IF NOT EXISTS recording_deletions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    recording_sid TEXT NOT NULL,
    request_id TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(provider, recording_sid)
);

-- Retention plans applied (voxora.retention). Counts only.
CREATE TABLE IF NOT EXISTS retention_runs (
    id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    action TEXT NOT NULL,
    rule_id TEXT,
    cutoff TEXT NOT NULL,
    rows_affected INTEGER NOT NULL,
    at TEXT NOT NULL
);
"""


# Suppression reason of a contact whose audience said "do not call".
AUDIENCE_REFUSAL = "audience_voice_consent_denied"
_ENDED_CALLS = {"completed", "busy", "no_answer", "canceled", "failed"}


class ErasedSubject(ValueError):
    """The phone or email belongs to someone erased by a data-subject request."""

    def __init__(self) -> None:
        super().__init__("erased_subject")


class DeletedInCrm(ValueError):
    """The CRM deleted this record, so it is not stored or called again."""

    def __init__(self) -> None:
        super().__init__("deleted_in_crm")


def crm_deletion_fingerprint(tenant_id: str, source: str, external_id: str) -> str:
    import hashlib

    return hashlib.sha256(f"voxora-crm-deletion:{tenant_id}:{source}:{external_id}".encode()).hexdigest()


def erasure_fingerprint(tenant_id: str, kind: str, value: str) -> Optional[str]:
    """Tombstone key for an erased phone or email. Phones keep a leading +
    and digits only; emails are trimmed and lowercased."""
    import hashlib
    import re

    raw = (value or "").strip()
    if kind == "phone":
        digits = re.sub(r"\D", "", raw)
        normalised = ("+" if raw.startswith("+") else "") + digits if digits else ""
    elif kind == "email":
        normalised = raw.lower()
    else:
        return None
    if not normalised:
        return None
    return hashlib.sha256(f"voxora-erasure:{tenant_id}:{kind}:{normalised}".encode()).hexdigest()


class Database:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.close()

    @staticmethod
    def _decode(row: sqlite3.Row) -> Dict[str, Any]:
        result = dict(row)
        for key in list(result):
            if key in JSON_COLUMNS and isinstance(result[key], str):
                with suppress(json.JSONDecodeError):
                    result[key] = json.loads(result[key])
        return result

    def initialize(self) -> None:
        with self._write() as connection:
            connection.executescript(SCHEMA)
            self._migrate_campaigns(connection)
            self._migrate_voice_sessions(connection)
            self._migrate_voice_boost_settings(connection)
            self._migrate_crm_connections(connection)
        self._backfill_crm_deletions()

    @staticmethod
    def _migrate_crm_connections(connection: sqlite3.Connection) -> None:
        """Idempotent column addition for databases created before provider config."""
        existing = {
            row[1]
            for row in connection.execute("PRAGMA table_info(crm_connections)").fetchall()
        }
        if "config" not in existing:
            connection.execute("ALTER TABLE crm_connections ADD COLUMN config TEXT NOT NULL DEFAULT '{}'")

    @staticmethod
    def _migrate_voice_sessions(connection: sqlite3.Connection) -> None:
        """Idempotent column additions for databases created before recordings."""
        existing = {
            row[1]
            for row in connection.execute("PRAGMA table_info(voice_sessions)").fetchall()
        }
        for column in ("recording_url", "recording_sid"):
            if column not in existing:
                connection.execute(f"ALTER TABLE voice_sessions ADD COLUMN {column} TEXT")
        if "voice_boost" not in existing:
            connection.execute(
                "ALTER TABLE voice_sessions ADD COLUMN voice_boost TEXT NOT NULL DEFAULT '{}'"
            )

    @staticmethod
    def _migrate_voice_boost_settings(connection: sqlite3.Connection) -> None:
        """Idempotent column additions for databases created before the master switch."""
        existing = {
            row[1]
            for row in connection.execute("PRAGMA table_info(voice_boost_settings)").fetchall()
        }
        if existing and "enabled" not in existing:
            connection.execute(
                "ALTER TABLE voice_boost_settings ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1"
            )

    @staticmethod
    def _migrate_campaigns(connection: sqlite3.Connection) -> None:
        """Idempotent column additions for databases created before audience imports."""
        existing = {
            row[1]
            for row in connection.execute("PRAGMA table_info(campaigns)").fetchall()
        }
        for column, definition in (
            ("audience_source", "TEXT"),
            ("audience_id", "TEXT"),
            ("audience_version", "TEXT"),
            # NULL = the deployment's default provider (pre-multi-provider rows).
            ("telephony_provider", "TEXT"),
        ):
            if column not in existing:
                connection.execute(
                    f"ALTER TABLE campaigns ADD COLUMN {column} {definition}"  # noqa: S608 - fixed internal names
                )

    def _backfill_crm_deletions(self) -> None:
        """Once per database: apply deletions received before audience contacts
        were matched to their CRM, and make refusals still in force lasting.
        The marker row makes it run only once."""
        marker = ("", "backfill-v1")
        with self._read() as connection:
            if connection.execute(
                "SELECT 1 FROM crm_deletions WHERE tenant_id=? AND fingerprint=?", marker
            ).fetchone():
                return
            events = connection.execute(
                "SELECT w.tenant_id, w.event_type, w.payload, c.provider FROM webhook_events w"
                " JOIN crm_connections c ON c.id=w.connection_id WHERE w.event_type IN"
                " ('person.deleted','person.soft_deleted','person.destroyed','person.restored')"
                " ORDER BY w.received_at"
            ).fetchall()
            # Webhook payloads may have been cleaned up; the revoked contact stays.
            revoked = connection.execute(
                "SELECT tenant_id, provider, external_id, suppression_reason FROM contacts"
                " WHERE suppressed=1 AND suppression_reason LIKE ?",
                ("deleted in Squid-CRM%",),
            ).fetchall()
        gone: Dict[Tuple[str, str, str], str] = {}
        for row in revoked:
            source = crm_source(row["provider"])
            if source:
                gone[(row["tenant_id"], source, row["external_id"])] = row["suppression_reason"]
        for row in events:
            source = crm_source(row["provider"])
            try:
                external_id = str(json.loads(row["payload"])["data"]["id"]).strip()
            except (KeyError, TypeError, ValueError):
                continue
            if not source or not external_id:
                continue
            key = (row["tenant_id"], source, external_id)
            if row["event_type"] == "person.restored":
                gone.pop(key, None)
            else:
                gone[key] = f"deleted in Squid-CRM ({row['event_type']})"
        for (tenant_id, source, external_id), reason in gone.items():
            self.record_crm_deletion(tenant_id, source, external_id, reason)
        with self._write() as connection:
            connection.execute(
                "UPDATE contacts SET consent_state='denied' WHERE suppressed=1 AND suppression_reason=?",
                (AUDIENCE_REFUSAL,),
            )
            connection.execute(
                "INSERT INTO crm_deletions (tenant_id, fingerprint, reason, deleted_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, fingerprint) DO NOTHING",
                (*marker, "applied", iso()),
            )

    def ping(self) -> bool:
        with self._read() as connection:
            connection.execute("SELECT 1").fetchone()
        return True

    # ------------------------------------------------------------------ audit
    def audit(
        self,
        tenant_id: str,
        actor: str,
        action: str,
        target_type: str,
        target_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO audit_logs (id, tenant_id, actor, action, target_type, target_id, metadata, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("audit"),
                    tenant_id,
                    actor,
                    action,
                    target_type,
                    target_id,
                    json.dumps(metadata or {}),
                    iso(),
                ),
            )

    def list_audit(self, tenant_id: str, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_logs WHERE tenant_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (tenant_id, limit, offset),
            ).fetchall()
        return [self._decode(row) for row in rows]

    # --------------------------------------------------------- model profiles
    def seed_model_profiles(self, tenant_id: str, profiles: Dict[str, Dict[str, str]]) -> None:
        """Idempotent config-in-db seed of `{profile: {task: model}}` rows."""
        now = iso()
        with self._write() as connection:
            for profile, tasks in profiles.items():
                for task, model in tasks.items():
                    connection.execute(
                        "INSERT OR IGNORE INTO model_profiles"
                        " (id, tenant_id, profile, task, model, created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (new_id("mp"), tenant_id, profile, task, model, now, now),
                    )

    def list_model_profiles(self, tenant_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT profile, task, model FROM model_profiles WHERE tenant_id=? ORDER BY profile, task",
                (tenant_id,),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def get_model_profile(self, tenant_id: str, profile: str, task: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT profile, task, model FROM model_profiles"
                " WHERE tenant_id=? AND profile=? AND task=?",
                (tenant_id, profile, task),
            ).fetchone()
        return self._decode(row) if row else None

    # --------------------------------------------------- voice boost settings
    def seed_voice_boost_settings(
        self, tenant_id: str, profile: str, config: Dict[str, Any], enabled: bool = True
    ) -> None:
        """Idempotent config-in-db seed of the tenant's global Boost row."""
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO voice_boost_settings"
                " (id, tenant_id, profile, enabled, config, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (new_id("vbs"), tenant_id, profile, int(enabled), json.dumps(config), now),
            )

    def get_voice_boost_settings(self, tenant_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT profile, enabled, config, updated_at FROM voice_boost_settings"
                " WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()
        decoded = self._decode(row) if row else None
        if decoded is not None:
            decoded["enabled"] = bool(decoded.get("enabled", 1))
        return decoded

    def put_voice_boost_settings(
        self, tenant_id: str, profile: str, config: Dict[str, Any], enabled: bool = True
    ) -> Dict[str, Any]:
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO voice_boost_settings"
                " (id, tenant_id, profile, enabled, config, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(tenant_id) DO UPDATE SET"
                " profile=?, enabled=?, config=?, updated_at=?",
                (
                    new_id("vbs"),
                    tenant_id,
                    profile,
                    int(enabled),
                    json.dumps(config),
                    now,
                    profile,
                    int(enabled),
                    json.dumps(config),
                    now,
                ),
            )
        stored = self.get_voice_boost_settings(tenant_id)
        assert stored is not None
        return stored

    # ------------------------------------------------------------ audio assets
    def create_audio_asset(self, tenant_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        now = iso()
        asset_id = values.get("id") or new_id("aud")
        with self._write() as connection:
            connection.execute(
                "INSERT INTO audio_assets"
                " (id, tenant_id, title, script, provider, model, voice, language,"
                "  speed, format, duration_seconds, file_size, status, storage_path,"
                "  parent_asset_id, processing_history, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    asset_id,
                    tenant_id,
                    values["title"],
                    values["script"],
                    values["provider"],
                    values["model"],
                    values["voice"],
                    values.get("language"),
                    values.get("speed", 1.0),
                    values["format"],
                    values.get("duration_seconds"),
                    values["file_size"],
                    values.get("status", "ready"),
                    values["storage_path"],
                    values.get("parent_asset_id"),
                    json.dumps(values.get("processing_history", [])),
                    now,
                    now,
                ),
            )
        asset = self.get_audio_asset(tenant_id, asset_id)
        assert asset is not None
        return asset

    def get_audio_asset(self, tenant_id: str, asset_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM audio_assets WHERE tenant_id=? AND id=?",
                (tenant_id, asset_id),
            ).fetchone()
        return self._decode(row) if row else None

    def list_audio_assets(
        self,
        tenant_id: str,
        limit: int = 50,
        offset: int = 0,
        search: Optional[str] = None,
        status: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        clauses = ["tenant_id=?"]
        params: List[Any] = [tenant_id]
        if search:
            clauses.append("LOWER(title) LIKE LOWER(?)")
            params.append(f"%{search}%")
        if status:
            clauses.append("status=?")
            params.append(status)
        if provider:
            clauses.append("provider=?")
            params.append(provider)
        where = " WHERE " + " AND ".join(clauses)
        with self._read() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS n FROM audio_assets{where}", params
            ).fetchone()
            count = total["n"]
            rows = connection.execute(
                f"SELECT * FROM audio_assets{where} ORDER BY created_at DESC, id LIMIT ? OFFSET ?",  # noqa: S608 - internal clause from fixed fragments
                [*params, limit, offset],
            ).fetchall()
        items = [self._decode(row) for row in rows]
        return items, int(count)

    def update_audio_asset(
        self, tenant_id: str, asset_id: str, **fields: Any
    ) -> Optional[Dict[str, Any]]:
        allowed = {"title", "status", "duration_seconds", "file_size", "processing_history"}
        updates = [(key, value) for key, value in fields.items() if key in allowed]
        if not updates:
            return self.get_audio_asset(tenant_id, asset_id)
        setters = ", ".join(f"{key}=?" for key, _ in updates)
        params: List[Any] = []
        for key, value in updates:
            params.append(
                json.dumps(value) if key == "processing_history" else value
            )
        params += [iso(), tenant_id, asset_id]
        with self._write() as connection:
            connection.execute(
                f"UPDATE audio_assets SET {setters}, updated_at=? WHERE tenant_id=? AND id=?",  # noqa: S608 - setters from hardcoded allowlist
                params,
            )
        return self.get_audio_asset(tenant_id, asset_id)

    def list_audio_asset_variants(
        self, tenant_id: str, parent_asset_id: str
    ) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM audio_assets"
                " WHERE tenant_id=? AND parent_asset_id=? ORDER BY created_at ASC",
                (tenant_id, parent_asset_id),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def delete_audio_asset(self, tenant_id: str, asset_id: str) -> bool:
        with self._write() as connection:
            cursor = connection.execute(
                "DELETE FROM audio_assets WHERE tenant_id=? AND id=?",
                (tenant_id, asset_id),
            )
        return cursor.rowcount == 1

    def count_audio_assets_by_status(self, tenant_id: str) -> Dict[str, int]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS n FROM audio_assets WHERE tenant_id=? GROUP BY status",
                (tenant_id,),
            ).fetchall()
        return {row["status"]: int(row["n"]) for row in rows}

    # ------------------------------------------------------- audio batch jobs
    def create_audio_batch(
        self,
        tenant_id: str,
        filename: str,
        defaults: Dict[str, Any],
        records: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Create a job and all its CSV rows in one tenant-scoped transaction."""
        now = iso()
        batch_id = new_id("abt")
        with self._write() as connection:
            connection.execute(
                "INSERT INTO audio_batch_jobs (id, tenant_id, filename, status, defaults,"
                " total, created_at, updated_at) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?)",
                (batch_id, tenant_id, filename, json.dumps(defaults), len(records), now, now),
            )
            for record in records:
                connection.execute(
                    "INSERT INTO audio_batch_items (id, tenant_id, batch_id, row_number, title,"
                    " script, voice, language, status, settings, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
                    (
                        new_id("abi"),
                        tenant_id,
                        batch_id,
                        int(record["row_number"]),
                        record["title"],
                        record["script"],
                        record["voice"],
                        record.get("language"),
                        json.dumps(record.get("settings", {})),
                        now,
                        now,
                    ),
                )
        return self.get_audio_batch(tenant_id, batch_id)  # type: ignore[return-value]

    def get_audio_batch(
        self, tenant_id: str, batch_id: str
    ) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM audio_batch_jobs WHERE tenant_id=? AND id=?",
                (tenant_id, batch_id),
            ).fetchone()
        if row is None:
            return None
        job = self._decode(row)
        job["items"] = self.list_audio_batch_items(tenant_id, batch_id)
        return job

    def list_audio_batches(
        self, tenant_id: str, limit: int = 50, offset: int = 0
    ) -> Tuple[List[Dict[str, Any]], int]:
        with self._read() as connection:
            total = connection.execute(
                "SELECT COUNT(*) AS n FROM audio_batch_jobs WHERE tenant_id=?", (tenant_id,)
            ).fetchone()["n"]
            rows = connection.execute(
                "SELECT * FROM audio_batch_jobs WHERE tenant_id=?"
                " ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                (tenant_id, limit, offset),
            ).fetchall()
        return [self._decode(row) for row in rows], int(total)

    def list_audio_batch_items(
        self, tenant_id: str, batch_id: str
    ) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM audio_batch_items WHERE tenant_id=? AND batch_id=?"
                " ORDER BY row_number ASC",
                (tenant_id, batch_id),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def claim_audio_batch_items(self, limit: int) -> List[Dict[str, Any]]:
        """Atomically claim queued items from live jobs (never call work)."""
        now = iso()
        claimed: List[Dict[str, Any]] = []
        with self._write() as connection:
            self._claim_prelude(connection)
            rows = connection.execute(
                "SELECT i.*, j.defaults FROM audio_batch_items i"
                " JOIN audio_batch_jobs j ON j.id=i.batch_id"
                " WHERE i.status='queued' AND j.status IN ('queued','processing')"
                " AND (i.next_attempt_at IS NULL OR i.next_attempt_at <= ?)"
                " ORDER BY i.created_at ASC, i.row_number ASC LIMIT ?"
                + self._claim_row_lock(),
                (now, limit),
            ).fetchall()
            for row in rows:
                update = connection.execute(
                    "UPDATE audio_batch_items SET status='processing', attempts=attempts+1,"
                    " updated_at=? WHERE id=? AND status='queued'",
                    (now, row["id"]),
                )
                if getattr(update, "rowcount", 1) != 1:
                    continue
                connection.execute(
                    "UPDATE audio_batch_jobs SET status='processing',"
                    " started_at=COALESCE(started_at, ?), updated_at=?"
                    " WHERE id=? AND tenant_id=? AND status IN ('queued','processing')",
                    (now, now, row["batch_id"], row["tenant_id"]),
                )
                item = self._decode(row)
                item["attempts"] = int(row["attempts"]) + 1
                claimed.append(item)
        return claimed

    def complete_audio_batch_item(
        self,
        tenant_id: str,
        batch_id: str,
        item_id: str,
        *,
        status: str,
        asset_id: Optional[str] = None,
        error: Optional[str] = None,
        rate_limited: bool = False,
        next_attempt_at: Optional[str] = None,
    ) -> None:
        """Finish one item and recompute its job counters in one transaction."""
        now = iso()
        with self._write() as connection:
            update = connection.execute(
                "UPDATE audio_batch_items SET status=?, asset_id=?, error=?, rate_limited=?,"
                " next_attempt_at=?, updated_at=?"
                " WHERE tenant_id=? AND batch_id=? AND id=?",
                (
                    status,
                    asset_id,
                    error,
                    int(bool(rate_limited)),
                    next_attempt_at,
                    now,
                    tenant_id,
                    batch_id,
                    item_id,
                ),
            )
            if getattr(update, "rowcount", 1) != 1:
                return
            rows = connection.execute(
                "SELECT status, rate_limited FROM audio_batch_items WHERE batch_id=?",
                (batch_id,),
            ).fetchall()
            completed = sum(1 for row in rows if row["status"] == "ready")
            failed = sum(1 for row in rows if row["status"] == "failed")
            throttled = sum(int(bool(row["rate_limited"])) for row in rows)
            pending = any(row["status"] in ("queued", "processing") for row in rows)
            connection.execute(
                "UPDATE audio_batch_jobs SET completed=?, failed=?, rate_limited=?, status=?,"
                " completed_at=?, updated_at=? WHERE tenant_id=? AND id=?",
                (
                    completed,
                    failed,
                    throttled,
                    "processing" if pending else "completed",
                    None if pending else now,
                    now,
                    tenant_id,
                    batch_id,
                ),
            )

    def retry_failed_audio_batch_items(
        self, tenant_id: str, batch_id: str
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Requeue FAILED items only; ready items are never regenerated."""
        now = iso()
        with self._write() as connection:
            job = connection.execute(
                "SELECT * FROM audio_batch_jobs WHERE tenant_id=? AND id=?",
                (tenant_id, batch_id),
            ).fetchone()
            if job is None:
                return None
            cursor = connection.execute(
                "UPDATE audio_batch_items SET status='queued', error=NULL,"
                " rate_limited=0, next_attempt_at=NULL, updated_at=?"
                " WHERE tenant_id=? AND batch_id=? AND status='failed'",
                (now, tenant_id, batch_id),
            )
            count = int(getattr(cursor, "rowcount", 0))
            connection.execute(
                "UPDATE audio_batch_jobs SET status=?, error=NULL, completed_at=NULL,"
                " updated_at=? WHERE tenant_id=? AND id=?",
                (job["status"] if count == 0 else "queued", now, tenant_id, batch_id),
            )
        refreshed = self.get_audio_batch(tenant_id, batch_id)
        assert refreshed is not None
        return count, refreshed

    # --------------------------------------------------------------- ai usage
    def record_ai_usage(
        self,
        tenant_id: str,
        *,
        profile: Optional[str],
        task: str,
        model: str,
        provider: str,
        prompt_tokens: float = 0.0,
        completion_tokens: float = 0.0,
        total_tokens: float = 0.0,
        cost_usd: float = 0.0,
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO ai_usage"
                " (id, tenant_id, profile, task, model, provider, prompt_tokens,"
                "  completion_tokens, total_tokens, cost_usd, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("aiu"),
                    tenant_id,
                    profile,
                    task,
                    model,
                    provider,
                    float(prompt_tokens),
                    float(completion_tokens),
                    float(total_tokens),
                    float(cost_usd),
                    iso(),
                ),
            )

    def list_ai_usage(self, tenant_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM ai_usage WHERE tenant_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                (tenant_id, limit),
            ).fetchall()
        return [self._decode(row) for row in rows]

    # ----------------------------------------------------------------- tenant
    def ensure_tenant(self, tenant_id: str, name: str) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO tenants (id, name, created_at) VALUES (?, ?, ?)",
                (tenant_id, name, iso()),
            )

    # ----------------------------------------------------------------- agents
    def create_agent(self, tenant_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        agent_id = new_id("agent")
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO agents (id, tenant_id, name, system_prompt, model, voice, stt_provider,"
                " tts_provider, max_turn_seconds, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    agent_id,
                    tenant_id,
                    values["name"],
                    values.get("system_prompt", ""),
                    values.get("model", "mock-llm"),
                    values.get("voice", "mock-voice"),
                    values.get("stt_provider", "mock-stt"),
                    values.get("tts_provider", "mock-tts"),
                    int(values.get("max_turn_seconds", 30)),
                    now,
                    now,
                ),
            )
        return self.get_agent(tenant_id, agent_id)  # type: ignore[return-value]

    def get_agent(self, tenant_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM agents WHERE tenant_id=? AND id=?", (tenant_id, agent_id)
            ).fetchone()
        return self._decode(row) if row else None

    def list_agents(self, tenant_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM agents WHERE tenant_id=? ORDER BY created_at ASC", (tenant_id,)
            ).fetchall()
        return [self._decode(row) for row in rows]

    # --------------------------------------------------------------- contacts
    def upsert_contact(
        self,
        tenant_id: str,
        provider: str,
        external_id: str,
        values: Dict[str, Any],
        preserve_consent: bool = False,
    ) -> Dict[str, Any]:
        now = iso()
        contact_id = new_id("contact")
        if self.is_erased(tenant_id, phone=values.get("phone", ""), email=values.get("email", "")):
            raise ErasedSubject()
        if self.is_deleted_in_crm(tenant_id, provider, external_id):
            raise DeletedInCrm()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO contacts (id, tenant_id, provider, external_id, first_name, last_name,"
                " phone, email, timezone, locale, consent_state, consent_source, consent_updated_at,"
                " suppressed, suppression_reason, custom_fields, source_updated_at, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, provider, external_id) DO UPDATE SET"
                " first_name=excluded.first_name, last_name=excluded.last_name, phone=excluded.phone,"
                " email=excluded.email, timezone=excluded.timezone, locale=excluded.locale,"
                " consent_state=CASE WHEN ? THEN contacts.consent_state ELSE excluded.consent_state END,"
                " consent_source=CASE WHEN ? THEN contacts.consent_source ELSE excluded.consent_source END,"
                " consent_updated_at=CASE WHEN ? THEN contacts.consent_updated_at ELSE excluded.consent_updated_at END,"
                " suppressed=excluded.suppressed, suppression_reason=excluded.suppression_reason,"
                " custom_fields=excluded.custom_fields, source_updated_at=excluded.source_updated_at,"
                " updated_at=excluded.updated_at",
                (
                    contact_id,
                    tenant_id,
                    provider,
                    external_id,
                    values.get("first_name", ""),
                    values.get("last_name", ""),
                    values["phone"],
                    values.get("email", ""),
                    values.get("timezone", "UTC"),
                    values.get("locale", "en-US"),
                    values.get("consent_state", "unknown"),
                    values.get("consent_source", ""),
                    values.get("consent_updated_at") or now,
                    int(bool(values.get("suppressed", False))),
                    values.get("suppression_reason"),
                    json.dumps(values.get("custom_fields", {})),
                    values.get("source_updated_at"),
                    now,
                    now,
                    bool(preserve_consent),
                    bool(preserve_consent),
                    bool(preserve_consent),
                ),
            )
            row = connection.execute(
                "SELECT * FROM contacts WHERE tenant_id=? AND provider=? AND external_id=?",
                (tenant_id, provider, external_id),
            ).fetchone()
        return self._decode(row)  # type: ignore[arg-type]

    def create_local_contact(self, tenant_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        values = dict(values)
        values.setdefault("consent_source", "operator")
        return self.upsert_contact(
            tenant_id, "local", uuid.uuid4().hex, values, preserve_consent=False
        )

    def get_contact(self, tenant_id: str, contact_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM contacts WHERE tenant_id=? AND id=?", (tenant_id, contact_id)
            ).fetchone()
        return self._decode(row) if row else None

    def get_contact_by_external(
        self, tenant_id: str, provider: str, external_id: str
    ) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM contacts WHERE tenant_id=? AND provider=? AND external_id=?",
                (tenant_id, provider, external_id),
            ).fetchone()
        return self._decode(row) if row else None

    def list_contacts(
        self, tenant_id: str, limit: int = 50, offset: int = 0, search: Optional[str] = None
    ) -> Tuple[List[Dict[str, Any]], int]:
        where = "tenant_id=?"
        params: List[Any] = [tenant_id]
        if search:
            where += " AND (first_name LIKE ? OR last_name LIKE ? OR phone LIKE ? OR email LIKE ?)"
            pattern = f"%{search}%"
            params.extend([pattern, pattern, pattern, pattern])
        with self._read() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS n FROM contacts WHERE {where}", params
            ).fetchone()["n"]
            rows = connection.execute(
                f"SELECT * FROM contacts WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return [self._decode(row) for row in rows], int(total)

    def update_contact_consent(
        self, tenant_id: str, contact_id: str, state: str, source: str
    ) -> Optional[Dict[str, Any]]:
        with self._write() as connection:
            connection.execute(
                "UPDATE contacts SET consent_state=?, consent_source=?, consent_updated_at=?,"
                # New consent ends an audience refusal; other suppressions stay.
                " suppressed=CASE WHEN ?='revoked' THEN 1"
                " WHEN ?='granted' AND suppression_reason=? THEN 0 ELSE suppressed END,"
                " suppression_reason=CASE WHEN ?='revoked' THEN ?"
                " WHEN ?='granted' AND suppression_reason=? THEN NULL ELSE suppression_reason END,"
                " updated_at=? WHERE tenant_id=? AND id=?",
                (
                    state,
                    source,
                    iso(),
                    state,
                    state,
                    AUDIENCE_REFUSAL,
                    state,
                    source,
                    state,
                    AUDIENCE_REFUSAL,
                    iso(),
                    tenant_id,
                    contact_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM contacts WHERE tenant_id=? AND id=?", (tenant_id, contact_id)
            ).fetchone()
        return self._decode(row) if row else None

    def latest_consent_record(self, tenant_id: str, contact_id: str) -> Optional[Dict[str, Any]]:
        """The newest consent.v1 record held for a contact, or None."""
        with self._read() as connection:
            row = connection.execute(
                "SELECT record FROM consent_records WHERE tenant_id=? AND contact_id=?"
                " ORDER BY consent_revision DESC LIMIT 1",
                (tenant_id, contact_id),
            ).fetchone()
        if not row:
            return None
        raw = row["record"] if hasattr(row, "keys") else row[0]
        return json.loads(raw)

    def consent_record_history(self, tenant_id: str, contact_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT consent_revision, status, received_at, record FROM consent_records"
                " WHERE tenant_id=? AND contact_id=? ORDER BY consent_revision",
                (tenant_id, contact_id),
            ).fetchall()
        return [
            {
                "consentRevision": row["consent_revision"],
                "status": row["status"],
                "receivedAt": row["received_at"],
                "record": json.loads(row["record"]),
            }
            for row in rows
        ]

    def put_consent_record(
        self, tenant_id: str, contact_id: str, record: Dict[str, Any], revision: int, status: str
    ) -> tuple[str, int]:
        """Append a validated record. Returns ("applied" | "duplicate" | "stale",
        held revision). Older revisions, or the same revision with other
        content, are "stale" and not stored."""
        body = json.dumps(record, sort_keys=True, separators=(",", ":"))
        with self._write() as connection:
            row = connection.execute(
                "SELECT consent_revision, record FROM consent_records WHERE tenant_id=? AND contact_id=?"
                " ORDER BY consent_revision DESC LIMIT 1",
                (tenant_id, contact_id),
            ).fetchone()
            if row:
                held = int(row["consent_revision"])
                if revision < held:
                    return "stale", held
                if revision == held:
                    same = json.loads(row["record"]) == record
                    return ("duplicate" if same else "stale"), held
            connection.execute(
                "INSERT INTO consent_records (tenant_id, contact_id, consent_revision, status, record, received_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (tenant_id, contact_id, revision, status, body, iso()),
            )
        return "applied", revision

    def suppress_contact(
        self, tenant_id: str, contact_id: str, reason: str
    ) -> Optional[Dict[str, Any]]:
        with self._write() as connection:
            connection.execute(
                "UPDATE contacts SET suppressed=1, suppression_reason=?, updated_at=?"
                " WHERE tenant_id=? AND id=?",
                (reason, iso(), tenant_id, contact_id),
            )
            row = connection.execute(
                "SELECT * FROM contacts WHERE tenant_id=? AND id=?", (tenant_id, contact_id)
            ).fetchone()
        return self._decode(row) if row else None

    def record_crm_deletion(
        self, tenant_id: str, provider: str, external_id: str, reason: str
    ) -> List[str]:
        """Block a record the CRM deleted: every contact with its id, whether
        it came by sync, audience or voice session, now and in later imports.
        Returns the ids of the contacts blocked."""
        source = crm_source(provider)
        if source is None or not external_id:
            return []
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO crm_deletions (tenant_id, fingerprint, reason, deleted_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, fingerprint) DO NOTHING",
                (tenant_id, crm_deletion_fingerprint(tenant_id, source, external_id), reason, now),
            )
            rows = connection.execute(
                "SELECT id, provider FROM contacts WHERE tenant_id=? AND external_id=?",
                (tenant_id, external_id),
            ).fetchall()
            blocked = [
                row["id"] for row in rows if row["provider"] == VOICE_SESSION or crm_source(row["provider"]) == source
            ]
            for contact_id in blocked:
                connection.execute(
                    "UPDATE contacts SET consent_state='revoked', suppressed=1, suppression_reason=?,"
                    " consent_source=?, consent_updated_at=?, updated_at=? WHERE tenant_id=? AND id=?",
                    (reason, source, now, now, tenant_id, contact_id),
                )
        return blocked

    def clear_crm_deletion(self, tenant_id: str, provider: str, external_id: str) -> None:
        """The CRM restored the record. It may be stored again; consent does
        not come back with it, so it is not called until consent is recorded."""
        source = crm_source(provider)
        if source is None:
            return
        with self._write() as connection:
            connection.execute(
                "DELETE FROM crm_deletions WHERE tenant_id=? AND fingerprint=?",
                (tenant_id, crm_deletion_fingerprint(tenant_id, source, external_id)),
            )

    def is_deleted_in_crm(self, tenant_id: str, provider: str, external_id: str) -> bool:
        source = crm_source(provider)
        sources = CRM_PROVIDERS if provider == VOICE_SESSION else ((source,) if source else ())
        if not sources or not external_id:
            return False
        prints = [crm_deletion_fingerprint(tenant_id, item, external_id) for item in sources]
        marks = ",".join("?" for _ in prints)
        with self._read() as connection:
            row = connection.execute(
                f"SELECT 1 FROM crm_deletions WHERE tenant_id=? AND fingerprint IN ({marks}) LIMIT 1",
                (tenant_id, *prints),
            ).fetchone()
        return row is not None

    def contact_crm_source(self, contact: Dict[str, Any]) -> Optional[str]:
        """The CRM that knows this contact's external id, or None. A voice
        session's contact counts when the CRM's own contact has the same id."""
        if contact["provider"] != VOICE_SESSION:
            return crm_source(contact["provider"])
        with self._read() as connection:
            rows = connection.execute(
                "SELECT provider FROM contacts WHERE tenant_id=? AND external_id=?",
                (contact["tenant_id"], contact["external_id"]),
            ).fetchall()
        found = {crm_source(row["provider"]) for row in rows} - {None}
        return found.pop() if len(found) == 1 else None

    # ------------------------------------------------------- CRM call reports
    @staticmethod
    def _queue_crm_report(connection: Any, call_id: str) -> None:
        """Queue a finished call for the CRM, in the transaction that ends it.
        Practice calls, calls that were never dialled and tenants without a
        CRM have nothing to report."""
        now = iso()
        connection.execute(
            "INSERT INTO crm_call_reports (call_id, tenant_id, next_attempt_at, created_at, updated_at)"
            " SELECT id, tenant_id, ?, ?, ? FROM calls WHERE id=? AND simulated=0 AND started_at IS NOT NULL"
            " AND EXISTS (SELECT 1 FROM crm_connections WHERE crm_connections.tenant_id=calls.tenant_id)"
            " ON CONFLICT(call_id) DO NOTHING",
            (now, now, now, call_id),
        )

    def claim_crm_report(self) -> Optional[Dict[str, Any]]:
        """Take the oldest due report. The claim is a lease: if the process
        dies while sending, the report is due again after it."""
        now = utcnow()
        lease = iso(now + timedelta(minutes=5))
        with self._write() as connection:
            row = connection.execute(
                "SELECT * FROM crm_call_reports WHERE status='pending' AND next_attempt_at<=?"
                " ORDER BY next_attempt_at LIMIT 1" + self._claim_row_lock(),
                (iso(now),),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "UPDATE crm_call_reports SET attempts=attempts+1, next_attempt_at=?, updated_at=? WHERE call_id=?",
                (lease, iso(now), row["call_id"]),
            )
        report = dict(row)
        report["attempts"] = int(report["attempts"]) + 1
        return report

    def finish_crm_report(self, call_id: str, status: str, error: Optional[str], attempts: int) -> None:
        """Record the outcome; ``pending`` tries again, up to an hour later."""
        now = utcnow()
        delay = min(30 * 2 ** min(max(0, attempts - 1), 10), 3600)
        with self._write() as connection:
            connection.execute(
                "UPDATE crm_call_reports SET status=?, last_error=?, next_attempt_at=?, updated_at=? WHERE call_id=?",
                (status, (error or "")[:300] or None, iso(now + timedelta(seconds=delay)), iso(now), call_id),
            )

    def get_crm_report(self, tenant_id: str, call_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT status, attempts, last_error, updated_at FROM crm_call_reports"
                " WHERE tenant_id=? AND call_id=?",
                (tenant_id, call_id),
            ).fetchone()
        return dict(row) if row else None

    def consent_block_for_phone(self, tenant_id: str, phone: str, now: datetime) -> Optional[Tuple[str, str]]:
        """The first consent record held for this number, under any contact,
        that does not permit a call now. The strictest answer wins."""
        from .consent_records import dial_check

        with self._read() as connection:
            rows = connection.execute(
                "SELECT id FROM contacts WHERE tenant_id=? AND phone=?", (tenant_id, phone)
            ).fetchall()
        for row in rows:
            block = dial_check(self, tenant_id, row["id"], now)
            if block is not None:
                return block
        return None

    # ------------------------------------------------------------- suppression
    def add_suppression(self, tenant_id: str, phone: str, reason: str) -> Dict[str, Any]:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO suppression_list (id, tenant_id, phone, reason, created_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT(tenant_id, phone) DO UPDATE SET reason=excluded.reason",
                (new_id("sup"), tenant_id, phone, reason, iso()),
            )
            row = connection.execute(
                "SELECT * FROM suppression_list WHERE tenant_id=? AND phone=?", (tenant_id, phone)
            ).fetchone()
        return self._decode(row)  # type: ignore[arg-type]

    def is_suppressed(self, tenant_id: str, phone: str) -> bool:
        with self._read() as connection:
            row = connection.execute(
                "SELECT 1 FROM suppression_list WHERE tenant_id=? AND phone=? LIMIT 1",
                (tenant_id, phone),
            ).fetchone()
        return row is not None or self.is_erased(tenant_id, phone=phone)

    def tenant_exists(self, tenant_id: str) -> bool:
        with self._read() as connection:
            row = connection.execute("SELECT 1 FROM tenants WHERE id=?", (tenant_id,)).fetchone()
        return row is not None

    def is_erased(self, tenant_id: str, phone: str = "", email: str = "") -> bool:
        prints = [
            fp
            for fp in (
                erasure_fingerprint(tenant_id, "phone", phone),
                erasure_fingerprint(tenant_id, "email", email),
            )
            if fp
        ]
        if not prints:
            return False
        marks = ",".join("?" for _ in prints)
        with self._read() as connection:
            row = connection.execute(
                f"SELECT 1 FROM erased_subjects WHERE tenant_id=? AND fingerprint IN ({marks}) LIMIT 1",
                (tenant_id, *prints),
            ).fetchone()
        return row is not None

    def list_suppression(self, tenant_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM suppression_list WHERE tenant_id=? ORDER BY created_at DESC",
                (tenant_id,),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def delete_suppression(self, tenant_id: str, phone: str) -> bool:
        with self._write() as connection:
            cursor = connection.execute(
                "DELETE FROM suppression_list WHERE tenant_id=? AND phone=?", (tenant_id, phone)
            )
            return cursor.rowcount > 0

    # ------------------------------------------------------- voice sessions
    def create_voice_session(self, tenant_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        """Idempotent session creation on (tenant, external_application, external_session_id)."""
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO voice_sessions (id, tenant_id, external_application,"
                " external_session_id, agent_id, model_profile, contact_id, call_id, status,"
                " webhook_url, session_metadata, transcript, provider, simulated,"
                " voice_boost, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, external_application, external_session_id) DO NOTHING",
                (
                    values.get("id") or new_id("vxs"),
                    tenant_id,
                    values["external_application"],
                    values["external_session_id"],
                    values["agent_id"],
                    values.get("model_profile"),
                    values["contact_id"],
                    values.get("call_id"),
                    values.get("status", "created"),
                    values.get("webhook_url"),
                    json.dumps(values.get("session_metadata", {})),
                    json.dumps(values.get("transcript", [])),
                    values.get("provider", "mock"),
                    int(bool(values.get("simulated", True))),
                    json.dumps(values.get("voice_boost", {})),
                    now,
                    now,
                ),
            )
        # RETURNING-equivalent read keeps sqlite/postgres symmetry.
        session_id = values.get("id") or ""
        session = self.get_voice_session(tenant_id, session_id) or self.get_voice_session_by_external(
            tenant_id, values["external_application"], values["external_session_id"]
        )
        if session is None:  # contract: the row exists directly after the upsert
            raise RuntimeError("voice session row vanished after upsert")
        return session

    def get_voice_session(self, tenant_id: str, session_id: str) -> Optional[Dict[str, Any]]:
        if not session_id:
            return None
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM voice_sessions WHERE tenant_id=? AND id=?",
                (tenant_id, session_id),
            ).fetchone()
        return self._decode(row) if row else None

    def get_voice_session_by_external(
        self, tenant_id: str, external_application: str, external_session_id: str
    ) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM voice_sessions WHERE tenant_id=? AND external_application=?"
                " AND external_session_id=?",
                (tenant_id, external_application, external_session_id),
            ).fetchone()
        return self._decode(row) if row else None

    def get_voice_session_by_call(self, tenant_id: str, call_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM voice_sessions WHERE tenant_id=? AND call_id=?",
                (tenant_id, call_id),
            ).fetchone()
        return self._decode(row) if row else None

    def update_voice_session(
        self, tenant_id: str, session_id: str, **fields: Any
    ) -> Optional[Dict[str, Any]]:
        allowed = {
            "status",
            "call_id",
            "transcript",
            "provider",
            "simulated",
            "webhook_url",
            "recording_url",
            "recording_sid",
            "voice_boost",
        }
        updates = [(key, value) for key, value in fields.items() if key in allowed]
        if not updates:
            return self.get_voice_session(tenant_id, session_id)
        setters = ", ".join(f"{key}=?" for key, _ in updates)
        params: List[Any] = []
        for key, value in updates:
            params.append(json.dumps(value) if key in ("transcript", "voice_boost") else value)
        params += [iso(), tenant_id, session_id]
        with self._write() as connection:
            connection.execute(
                f"UPDATE voice_sessions SET {setters}, updated_at=? WHERE tenant_id=? AND id=?",
                params,
            )
        return self.get_voice_session(tenant_id, session_id)

    def update_voice_session_metadata(
        self, tenant_id: str, session_id: str, patch: Dict[str, Any]
    ) -> Dict[str, Any]:
        """JSON-merge a patch into `session_metadata` under the write lock."""
        with self._write() as connection:
            row = connection.execute(
                "SELECT session_metadata FROM voice_sessions WHERE tenant_id=? AND id=?",
                (tenant_id, session_id),
            ).fetchone()
            if row is None:
                raise LookupError("voice session not found")
            # Row shapes differ per backend: dict rows (Postgres) vs tuple rows (SQLite).
            raw = row.get("session_metadata") if isinstance(row, dict) else row[0]
            merged = {**(json.loads(raw or "{}")), **patch}
            connection.execute(
                "UPDATE voice_sessions SET session_metadata=?, updated_at=? WHERE tenant_id=? AND id=?",
                (json.dumps(merged), iso(), tenant_id, session_id),
            )
        return merged

    def record_voice_session_event(
        self,
        tenant_id: str,
        session_id: str,
        event_type: str,
        data: Optional[Dict[str, Any]] = None,
        occurred_at: Optional[str] = None,
        event_version: str = "1.0",
    ) -> Dict[str, Any]:
        event_id = new_id("vxe")
        occurred = occurred_at or iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO voice_session_events (id, tenant_id, session_id, event_type,"
                " event_version, occurred_at, data)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (event_id, tenant_id, session_id, event_type, event_version, occurred, json.dumps(data or {})),
            )
        return {
            "event_id": event_id,
            "event_type": event_type,
            "event_version": event_version,
            "occurred_at": occurred,
            "session_id": session_id,
            "data": data or {},
        }

    def list_voice_session_events(self, tenant_id: str, session_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM voice_session_events WHERE tenant_id=? AND session_id=?"
                " ORDER BY occurred_at ASC",
                (tenant_id, session_id),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def create_session_instruction(
        self, tenant_id: str, session_id: str, values: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Idempotent instruction intake; returns the row (created or existing)."""
        with self._write() as connection:
            cursor = connection.execute(
                "INSERT INTO voice_session_instructions (id, tenant_id, session_id,"
                " instruction_id, type, text, priority, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'received', ?)"
                " ON CONFLICT(session_id, instruction_id) DO NOTHING",
                (
                    new_id("vxi"),
                    tenant_id,
                    session_id,
                    values["instruction_id"],
                    values["type"],
                    values["text"],
                    values.get("priority", "normal"),
                    iso(),
                ),
            )
            if cursor.rowcount == 0:
                with self._read() as connection:
                    row = connection.execute(
                        "SELECT * FROM voice_session_instructions WHERE session_id=? AND instruction_id=?",
                        (session_id, values["instruction_id"]),
                    ).fetchone()
                return self._decode(row) if row else None
            row = connection.execute(
                "SELECT * FROM voice_session_instructions WHERE session_id=? AND instruction_id=?",
                (session_id, values["instruction_id"]),
            ).fetchone()
        return self._decode(row) if row else None

    def list_session_instructions(self, tenant_id: str, session_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM voice_session_instructions WHERE tenant_id=? AND session_id=?"
                " ORDER BY created_at ASC",
                (tenant_id, session_id),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def mark_session_instruction_spoken(self, tenant_id: str, session_id: str, instruction_id: str) -> None:
        """Durably mark an instruction spoken so a fresh engine never re-drains it."""
        with self._write() as connection:
            connection.execute(
                "UPDATE voice_session_instructions SET status='spoken'"
                " WHERE tenant_id=? AND session_id=? AND instruction_id=? AND status='received'",
                (tenant_id, session_id, instruction_id),
            )

    def record_event_delivery(
        self,
        tenant_id: str,
        event_id: str,
        session_id: str,
        attempt: int,
        ok: bool,
        detail: Optional[str],
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO voice_session_deliveries (id, tenant_id, event_id, session_id,"
                " attempt, ok, detail, at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id("vxd"), tenant_id, event_id, session_id, attempt, int(ok), detail, iso()),
            )

    def list_event_deliveries(self, tenant_id: str, event_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM voice_session_deliveries WHERE tenant_id=? AND event_id=?"
                " ORDER BY attempt ASC",
                (tenant_id, event_id),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def upsert_voice_session_checkpoint(
        self,
        tenant_id: str,
        session_id: str,
        transcript: Any,
        flushed_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Durable verbatim transcript checkpoint, one row per (tenant, session)."""
        at = flushed_at or iso()
        payload = json.dumps(transcript)
        with self._write() as connection:
            connection.execute(
                "INSERT INTO voice_session_checkpoints (id, tenant_id, session_id,"
                " transcript, flushed_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, session_id) DO UPDATE SET transcript=?,"
                " flushed_at=?",
                (new_id("vxc"), tenant_id, session_id, payload, at, payload, at),
            )
        # RETURNING-equivalent read keeps sqlite/postgres symmetry.
        checkpoint = self.get_voice_session_checkpoint(tenant_id, session_id)
        if checkpoint is None:  # contract: the row exists directly after the upsert
            raise RuntimeError("voice session checkpoint row vanished after upsert")
        return checkpoint

    def get_voice_session_checkpoint(
        self, tenant_id: str, session_id: str
    ) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM voice_session_checkpoints WHERE tenant_id=? AND session_id=?",
                (tenant_id, session_id),
            ).fetchone()
        return self._decode(row) if row else None

    # --------------------------------------------------------------- campaigns
    def create_campaign(self, tenant_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        campaign_id = new_id("campaign")
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO campaigns (id, tenant_id, name, agent_id, crm_connection_id, status,"
                " dry_run, schedule_at, calling_window_start, calling_window_end, timezone,"
                " max_concurrency, max_attempts, retry_backoff_seconds, created_at, updated_at,"
                " audience_source, audience_id, audience_version, telephony_provider)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    campaign_id,
                    tenant_id,
                    values["name"],
                    values["agent_id"],
                    values.get("crm_connection_id"),
                    values.get("status", "draft"),
                    int(bool(values.get("dry_run", True))),
                    values.get("schedule_at"),
                    values.get("calling_window_start"),
                    values.get("calling_window_end"),
                    values.get("timezone", "UTC"),
                    int(values.get("max_concurrency", 2)),
                    int(values.get("max_attempts", 2)),
                    int(values.get("retry_backoff_seconds", 30)),
                    now,
                    now,
                    values.get("audience_source"),
                    values.get("audience_id"),
                    values.get("audience_version"),
                    values.get("telephony_provider"),
                ),
            )
        return self.get_campaign(tenant_id, campaign_id)  # type: ignore[return-value]

    def get_campaign(self, tenant_id: str, campaign_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM campaigns WHERE tenant_id=? AND id=?", (tenant_id, campaign_id)
            ).fetchone()
        return self._decode(row) if row else None

    def get_campaign_unscoped(self, campaign_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM campaigns WHERE id=?", (campaign_id,)
            ).fetchone()
        return self._decode(row) if row else None

    def list_campaigns(
        self, tenant_id: str, limit: int = 50, offset: int = 0, status: Optional[str] = None
    ) -> Tuple[List[Dict[str, Any]], int]:
        where = "tenant_id=?"
        params: List[Any] = [tenant_id]
        if status:
            where += " AND status=?"
            params.append(status)
        with self._read() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS n FROM campaigns WHERE {where}", params
            ).fetchone()["n"]
            rows = connection.execute(
                f"SELECT * FROM campaigns WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            campaigns = [self._decode(row) for row in rows]
            for campaign in campaigns:
                campaign.update(self._campaign_counts(connection, campaign["id"]))
        return campaigns, int(total)

    def _campaign_counts(
        self, connection: sqlite3.Connection, campaign_id: str
    ) -> Dict[str, int]:
        counts = {
            "recipients": 0,
            "completed": 0,
            "failed": 0,
            "queued": 0,
            "active": 0,
        }
        row = connection.execute(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed,"
            " SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,"
            " SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END) AS queued,"
            " SUM(CASE WHEN status IN ('dialing') THEN 1 ELSE 0 END) AS active"
            " FROM campaign_recipients WHERE campaign_id=?",
            (campaign_id,),
        ).fetchone()
        if row:
            counts = {
                "recipients": int(row["total"] or 0),
                "completed": int(row["completed"] or 0),
                "failed": int(row["failed"] or 0),
                "queued": int(row["queued"] or 0),
                "active": int(row["active"] or 0),
            }
        return counts

    def campaign_counts(self, tenant_id: str, campaign_id: str) -> Dict[str, int]:
        with self._read() as connection:
            campaign = connection.execute(
                "SELECT id FROM campaigns WHERE tenant_id=? AND id=?", (tenant_id, campaign_id)
            ).fetchone()
            if not campaign:
                return {}
            return self._campaign_counts(connection, campaign_id)

    def update_campaign_status(
        self, tenant_id: str, campaign_id: str, target: str, **extra: Any
    ) -> Dict[str, Any]:
        with self._write() as connection:
            row = connection.execute(
                "SELECT * FROM campaigns WHERE tenant_id=? AND id=?", (tenant_id, campaign_id)
            ).fetchone()
            if not row:
                raise KeyError("campaign not found")
            current = row["status"]
            assert_transition(CAMPAIGN_TRANSITIONS, current, target)
            fields = ["status=?", "updated_at=?"]
            params: List[Any] = [target, iso()]
            for key, value in extra.items():
                if key in {"started_at", "completed_at", "paused_at", "last_error", "schedule_at"}:
                    fields.append(f"{key}=?")
                    params.append(value)
            params.extend([tenant_id, campaign_id])
            connection.execute(
                f"UPDATE campaigns SET {', '.join(fields)} WHERE tenant_id=? AND id=?", params
            )
        return self.get_campaign(tenant_id, campaign_id)  # type: ignore[return-value]

    def add_recipients(self, tenant_id: str, campaign_id: str, contact_ids: Sequence[str]) -> int:
        now = iso()
        added = 0
        with self._write() as connection:
            for contact_id in contact_ids:
                contact = connection.execute(
                    "SELECT id FROM contacts WHERE tenant_id=? AND id=?", (tenant_id, contact_id)
                ).fetchone()
                if not contact:
                    continue
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO campaign_recipients"
                    " (id, tenant_id, campaign_id, contact_id, status, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                    (new_id("recipient"), tenant_id, campaign_id, contact_id, now, now),
                )
                added += cursor.rowcount
        return added

    def list_recipients(
        self,
        tenant_id: str,
        campaign_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        with self._read() as connection:
            total = connection.execute(
                "SELECT COUNT(*) AS n FROM campaign_recipients WHERE tenant_id=? AND campaign_id=?",
                (tenant_id, campaign_id),
            ).fetchone()["n"]
            rows = connection.execute(
                "SELECT r.*, c.first_name, c.last_name, c.phone, c.email, c.timezone,"
                " c.consent_state, c.suppressed"
                " FROM campaign_recipients r JOIN contacts c ON c.id=r.contact_id"
                " WHERE r.tenant_id=? AND r.campaign_id=?"
                " ORDER BY r.created_at ASC LIMIT ? OFFSET ?",
                (tenant_id, campaign_id, limit, offset),
            ).fetchall()
        return [self._decode(row) for row in rows], int(total)

    def promote_due_campaigns(self) -> List[Dict[str, str]]:
        """Flip 'scheduled' campaigns to 'running' once their schedule_at passes.

        Called by the worker loop before claiming so time-based scheduling is
        autonomous. Returns {"tenantId", "campaignId"} rows for auditing.
        """
        now = iso()
        promoted: List[Dict[str, str]] = []
        with self._write() as connection:
            due = connection.execute(
                "SELECT id, tenant_id, status FROM campaigns"
                " WHERE status='scheduled' AND schedule_at IS NOT NULL AND schedule_at <= ?",
                (now,),
            ).fetchall()
            for row in due:
                assert_transition(CAMPAIGN_TRANSITIONS, row["status"], "running")
                connection.execute(
                    "UPDATE campaigns SET status='running', started_at=?, updated_at=?"
                    " WHERE id=? AND status='scheduled'",
                    (dict(row).get("started_at") or now, now, row["id"]),
                )
                promoted.append({"tenantId": row["tenant_id"], "campaignId": row["id"]})
        return promoted

    def claim_recipients(self, limit: int) -> List[Dict[str, Any]]:
        """Atomically claim queued recipients and create idempotent call rows."""
        now = iso()
        claimed: List[Dict[str, Any]] = []
        with self._write() as connection:
            self._claim_prelude(connection)
            campaigns = connection.execute(
                "SELECT * FROM campaigns WHERE status='running'"
                " AND (schedule_at IS NULL OR schedule_at <= ?) ORDER BY created_at ASC"
                + self._claim_row_lock(),
                (now,),
            ).fetchall()
            for campaign in campaigns:
                if len(claimed) >= limit:
                    break
                active = connection.execute(
                    "SELECT COUNT(*) AS n FROM calls WHERE campaign_id=?"
                    " AND status IN ('queued','dialing','ringing','in_progress')",
                    (campaign["id"],),
                ).fetchone()["n"]
                slots = min(int(campaign["max_concurrency"]) - int(active), limit - len(claimed))
                if slots <= 0:
                    continue
                recipients = connection.execute(
                    "SELECT r.*, c.phone, c.first_name, c.last_name, c.email, c.timezone,"
                    " c.consent_state, c.suppressed"
                    " FROM campaign_recipients r JOIN contacts c ON c.id=r.contact_id"
                    " WHERE r.campaign_id=? AND r.status='queued'"
                    " AND (r.next_attempt_at IS NULL OR r.next_attempt_at <= ?)"
                    " ORDER BY r.created_at ASC LIMIT ?"
                    + self._claim_row_lock(),
                    (campaign["id"], now, slots),
                ).fetchall()
                for recipient in recipients:
                    attempt = int(recipient["attempts"]) + 1
                    idempotency_key = f"{campaign['id']}:{recipient['contact_id']}:{attempt}"
                    call_id = new_id("call")
                    claim_update = connection.execute(
                        "UPDATE campaign_recipients SET status='dialing', attempts=?, updated_at=?"
                        " WHERE id=? AND status='queued'",
                        (attempt, now, recipient["id"]),
                    )
                    # rowcount guard (roadmap M4a): another worker may have
                    # claimed this recipient between our SELECT and UPDATE
                    # (READ COMMITTED on Postgres has no writer
                    # serialization; SQLite's BEGIN IMMEDIATE usually
                    # serializes us, this is defense in depth there). A
                    # 0-row update means we lost the race — skip without
                    # touching calls/call_events.
                    if getattr(claim_update, "rowcount", 1) != 1:
                        continue
                    connection.execute(
                        "INSERT INTO calls (id, tenant_id, campaign_id, recipient_id, contact_id,"
                        " provider, status, direction, simulated, attempt, idempotency_key,"
                        " created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?, 'mock', 'queued', 'outbound', ?, ?, ?, ?, ?)",
                        (
                            call_id,
                            campaign["tenant_id"],
                            campaign["id"],
                            recipient["id"],
                            recipient["contact_id"],
                            int(bool(campaign["dry_run"])),
                            attempt,
                            idempotency_key,
                            now,
                            now,
                        ),
                    )
                    connection.execute(
                        "INSERT INTO call_events (id, tenant_id, call_id, event_type, at, data)"
                        " VALUES (?, ?, ?, 'queued', ?, ?)",
                        (
                            new_id("evt"),
                            campaign["tenant_id"],
                            call_id,
                            now,
                            json.dumps({"idempotencyKey": idempotency_key}),
                        ),
                    )
                    item = self._decode(recipient)
                    item["attempts"] = attempt
                    item["call_id"] = call_id
                    item["idempotency_key"] = idempotency_key
                    item["campaign"] = self._decode(campaign)
                    claimed.append(item)
        return claimed

    # Multi-worker claiming hooks (roadmap M4a): SQLite serializes writers
    # with BEGIN IMMEDIATE, so the defaults are no-ops; Postgres overrides
    # both — an advisory transaction lock to serialize slot accounting and
    # FOR UPDATE SKIP LOCKED so concurrent workers never block on rows
    # another worker is claiming.
    def _claim_prelude(self, connection: sqlite3.Connection) -> None:
        return None

    def _claim_row_lock(self) -> str:
        return ""

    def get_recipient(self, tenant_id: str, recipient_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM campaign_recipients WHERE tenant_id=? AND id=?",
                (tenant_id, recipient_id),
            ).fetchone()
        return self._decode(row) if row else None

    def mark_recipient(
        self,
        tenant_id: str,
        recipient_id: str,
        status: str,
        last_error: Optional[str] = None,
        next_attempt_at: Optional[str] = None,
        eligibility_code: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._write() as connection:
            row = connection.execute(
                "SELECT * FROM campaign_recipients WHERE tenant_id=? AND id=?",
                (tenant_id, recipient_id),
            ).fetchone()
            if not row:
                return None
            if row["status"] != status:
                assert_transition(RECIPIENT_TRANSITIONS, row["status"], status)
            connection.execute(
                "UPDATE campaign_recipients SET status=?, last_error=?, next_attempt_at=?,"
                " eligibility_code=?, updated_at=? WHERE tenant_id=? AND id=?",
                (status, last_error, next_attempt_at, eligibility_code, iso(), tenant_id, recipient_id),
            )
        return self.get_recipient(tenant_id, recipient_id)

    def complete_campaign_if_done(self, tenant_id: str, campaign_id: str) -> Optional[str]:
        with self._read() as connection:
            campaign = connection.execute(
                "SELECT status FROM campaigns WHERE tenant_id=? AND id=?", (tenant_id, campaign_id)
            ).fetchone()
            if not campaign or campaign["status"] != "running":
                return campaign["status"] if campaign else None
            remaining = connection.execute(
                "SELECT COUNT(*) AS n FROM campaign_recipients WHERE campaign_id=?"
                " AND status IN ('pending','queued','dialing')",
                (campaign_id,),
            ).fetchone()["n"]
        if int(remaining) == 0:
            self.update_campaign_status(
                tenant_id, campaign_id, "completed", completed_at=iso()
            )
            return "completed"
        return "running"

    def cancel_campaign(self, tenant_id: str, campaign_id: str) -> Dict[str, Any]:
        now = iso()
        with self._write() as connection:
            campaign = connection.execute(
                "SELECT * FROM campaigns WHERE tenant_id=? AND id=?", (tenant_id, campaign_id)
            ).fetchone()
            if not campaign:
                raise KeyError("campaign not found")
            assert_transition(CAMPAIGN_TRANSITIONS, campaign["status"], "canceled")
            connection.execute(
                "UPDATE campaign_recipients SET status='canceled', updated_at=?"
                " WHERE campaign_id=? AND status IN ('pending','queued','dialing')",
                (now, campaign_id),
            )
            ending = connection.execute(
                "SELECT id FROM calls WHERE campaign_id=? AND status IN ('queued','dialing','ringing','in_progress')",
                (campaign_id,),
            ).fetchall()
            connection.execute(
                "UPDATE calls SET status='canceled', ended_at=?, updated_at=?"
                " WHERE campaign_id=? AND status IN ('queued','dialing','ringing','in_progress')",
                (now, now, campaign_id),
            )
            for row in ending:
                self._queue_crm_report(connection, row["id"])
            connection.execute(
                "UPDATE campaigns SET status='canceled', updated_at=? WHERE tenant_id=? AND id=?",
                (now, tenant_id, campaign_id),
            )
        return self.get_campaign(tenant_id, campaign_id)  # type: ignore[return-value]

    def recover_inflight(self) -> int:
        """Requeue or fail work left behind by an unclean restart."""
        now = iso()
        recovered = 0
        with self._write() as connection:
            calls = connection.execute(
                "SELECT * FROM calls WHERE status IN ('queued','dialing','ringing','in_progress')"
            ).fetchall()
            for call in calls:
                campaign = connection.execute(
                    "SELECT max_attempts FROM campaigns WHERE id=?", (call["campaign_id"],)
                ).fetchone()
                recipient = connection.execute(
                    "SELECT * FROM campaign_recipients WHERE id=?", (call["recipient_id"],)
                ).fetchone()
                connection.execute(
                    "UPDATE calls SET status='failed', error_code='worker_restart',"
                    " error_message='Recovered after worker restart', ended_at=?, updated_at=?"
                    " WHERE id=?",
                    (now, now, call["id"]),
                )
                self._queue_crm_report(connection, call["id"])
                connection.execute(
                    "INSERT INTO call_events (id, tenant_id, call_id, event_type, at, data)"
                    " VALUES (?, ?, ?, 'failed', ?, ?)",
                    (
                        new_id("evt"),
                        call["tenant_id"],
                        call["id"],
                        now,
                        json.dumps({"reason": "worker_restart"}),
                    ),
                )
                if recipient and recipient["status"] == "dialing" and campaign:
                    if int(recipient["attempts"]) < int(campaign["max_attempts"]):
                        connection.execute(
                            "UPDATE campaign_recipients SET status='queued', next_attempt_at=?,"
                            " last_error=?, updated_at=? WHERE id=?",
                            (
                                now,
                                "Recovered after worker restart",
                                now,
                                recipient["id"],
                            ),
                        )
                    else:
                        connection.execute(
                            "UPDATE campaign_recipients SET status='failed', last_error=?, updated_at=? WHERE id=?",
                            ("Recovered after worker restart", now, recipient["id"]),
                        )
                # Voice-session calls: the session row must follow the call
                # — an in-flight live session whose call is force-failed at
                # restart terminates with a versioned event (sole-writer
                # consistency), it never stays in_flight on a dead call.
                voice_session = connection.execute(
                    "SELECT id, status FROM voice_sessions WHERE tenant_id=? AND call_id=?",
                    (call["tenant_id"], call["id"]),
                ).fetchone()
                if voice_session is not None:
                    session_status = (
                        voice_session["status"]
                        if isinstance(voice_session, dict)
                        else voice_session[1]
                    )
                    if session_status not in ("completed", "failed", "terminated", "busy", "no_answer"):
                        session_id = (
                            voice_session["id"]
                            if isinstance(voice_session, dict)
                            else voice_session[0]
                        )
                        connection.execute(
                            "UPDATE voice_sessions SET status='failed', updated_at=? WHERE id=?",
                            (now, session_id),
                        )
                        connection.execute(
                            "INSERT INTO voice_session_events (id, tenant_id, session_id,"
                            " event_type, event_version, occurred_at, data)"
                            " VALUES (?, ?, ?, 'voice_session.failed', '1.0', ?, ?)",
                            (
                                new_id("vxe"),
                                call["tenant_id"],
                                session_id,
                                now,
                                json.dumps({"reason": "worker_restart"}),
                            ),
                        )
                recovered += 1
            # A recipient can be marked dialing without a call row if the process
            # died between the two writes. Requeue those as well.
            orphans = connection.execute(
                "SELECT r.*, c.max_attempts FROM campaign_recipients r"
                " JOIN campaigns c ON c.id=r.campaign_id"
                " LEFT JOIN calls ca ON ca.recipient_id=r.id"
                " WHERE r.status='dialing' AND ca.id IS NULL"
            ).fetchall()
            for orphan in orphans:
                target = (
                    "queued" if int(orphan["attempts"]) < int(orphan["max_attempts"]) else "failed"
                )
                connection.execute(
                    "UPDATE campaign_recipients SET status=?, next_attempt_at=?, last_error=?,"
                    " updated_at=? WHERE id=?",
                    (target, now, "Recovered after worker restart", now, orphan["id"]),
                )
                recovered += 1
            # Batch items claimed by a dead worker are retryable: the item's
            # provider call may never have reached the provider, so the job
            # returns to `queued` with only those items requeued.
            stranded = connection.execute(
                "SELECT id FROM audio_batch_items WHERE status='processing'"
            ).fetchall()
            for item in stranded:
                connection.execute(
                    "UPDATE audio_batch_items SET status='queued', next_attempt_at=?, error=?,"
                    " updated_at=? WHERE id=?",
                    (now, "Recovered after worker restart", now, item["id"]),
                )
                recovered += 1
            connection.execute(
                "UPDATE audio_batch_jobs SET status='queued', updated_at=?"
                " WHERE status='processing' AND EXISTS (SELECT 1 FROM audio_batch_items i"
                " WHERE i.batch_id=audio_batch_jobs.id AND i.status='queued')",
                (now,),
            )
        return recovered

    # ------------------------------------------------------------------- calls
    def get_contact_by_phone(self, phone: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        """Consent lives with the phone, not the provider namespace."""
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM contacts WHERE tenant_id=? AND phone=? ORDER BY updated_at DESC",
                (tenant_id, phone),
            ).fetchone()
        return self._decode(row) if row else None

    def create_voice_call(
        self,
        tenant_id: str,
        session_id: str,
        contact_id: str,
        settings: Any,
        agent_id: str,
        provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Session-sourced call row (campaign column carries the session id).

        `provider` is the session's carrier; None = the deployment default.
        """
        call_id = new_id("call")
        idempotency_key = f"vxs:{session_id}:1"
        from .config import LIVE_TELEPHONY_PROVIDERS

        provider = provider or getattr(settings, "telephony_provider", "mock")
        simulated = not (
            bool(getattr(settings, "allow_live_calls", False)) and provider in LIVE_TELEPHONY_PROVIDERS
        )
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO calls (id, tenant_id, campaign_id, recipient_id, contact_id,"
                " provider, status, direction, simulated, attempt, idempotency_key,"
                " created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'queued', 'outbound', ?, 1, ?, ?, ?)",
                (
                    call_id,
                    tenant_id,
                    session_id,
                    contact_id,
                    contact_id,
                    provider,
                    int(bool(simulated)),
                    idempotency_key,
                    now,
                    now,
                ),
            )
        self.add_call_event(tenant_id, call_id, "queued", data={"idempotencyKey": idempotency_key})
        call = self.get_call(tenant_id, call_id)
        if call is None:  # caller contract: the row exists right after insert
            raise RuntimeError("voice call row vanished after insert")
        return call

    def apply_voice_session_result(self, tenant_id: str, call_id: str, result: Any) -> None:
        """Apply a telephony result to a session call row (no recipient fans-out)."""
        for event in result.events:
            self.add_call_event(tenant_id, call_id, event.event_type, event.at, event.data)
        # Mirror provider progress events onto the session envelope honestly.
        session = self.get_voice_session_by_call(tenant_id, call_id)
        if session is not None:
            mirrored = {
                "dialing": "voice_session.ringing",
                "ringing": "voice_session.ringing",
                "in_progress": "voice_session.in_progress",
                "answered": "voice_session.answered",
            }
            for event in result.events:
                session_event = mirrored.get(event.event_type)
                if session_event:
                    self.record_voice_session_event(
                        tenant_id, session["id"], session_event, dict(event.data)
                    )
        if not getattr(result, "final", True):
            self.update_call(
                tenant_id,
                call_id,
                target="dialing",
                provider=result.provider,
                provider_call_id=result.provider_call_id,
                started_at=result.started_at,
            )
            return
        for stage, duration in result.latency_ms.items():
            self.add_latency(tenant_id, call_id, stage, duration, result.simulated)
        fields: Dict[str, Any] = {
            "provider": result.provider,
            "provider_call_id": result.provider_call_id,
            "ended_at": result.ended_at,
            "disposition": result.disposition,
        }
        if result.ok and result.status == "completed":
            fields.update(answered_at=result.answered_at, duration_ms=result.duration_ms)
            self.update_call(tenant_id, call_id, target="completed", **fields)
            return
        target_map = {
            "no_answer": "no_answer",
            "busy": "busy",
        }
        target = target_map.get(result.status, "failed")
        if result.error_code:
            fields["error_code"] = result.error_code
        fields["error_message"] = result.error_message
        self.update_call(tenant_id, call_id, target=target, **fields)

    def get_call(self, tenant_id: str, call_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM calls WHERE tenant_id=? AND id=?", (tenant_id, call_id)
            ).fetchone()
        return self._decode(row) if row else None

    def get_call_by_provider_call_id(
        self, provider_call_id: str, provider: str = "twilio"
    ) -> Optional[Dict[str, Any]]:
        """Provider callbacks carry only their call id (Twilio CallSid, Connect
        ContactId); lookup is scoped by provider, not tenant."""
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM calls WHERE provider=? AND provider_call_id=?",
                (provider, provider_call_id),
            ).fetchone()
        return self._decode(row) if row else None

    def update_call(
        self, tenant_id: str, call_id: str, target: Optional[str] = None, **fields: Any
    ) -> Optional[Dict[str, Any]]:
        allowed = {
            "provider",
            "provider_call_id",
            "started_at",
            "answered_at",
            "ended_at",
            "duration_ms",
            "disposition",
            "error_code",
            "error_message",
            "simulated",
            "status",
        }
        with self._write() as connection:
            row = connection.execute(
                "SELECT * FROM calls WHERE tenant_id=? AND id=?", (tenant_id, call_id)
            ).fetchone()
            if not row:
                return None
            if target and target != row["status"]:
                assert_transition(CALL_TRANSITIONS, row["status"], target)
                fields["status"] = target
            updates = [(key, value) for key, value in fields.items() if key in allowed]
            if not updates:
                return self._decode(row)
            setters = ", ".join(f"{key}=?" for key, _ in updates)
            params = [value for _, value in updates] + [iso(), tenant_id, call_id]
            connection.execute(
                f"UPDATE calls SET {setters}, updated_at=? WHERE tenant_id=? AND id=?", params
            )
            if fields.get("status") in _ENDED_CALLS:
                self._queue_crm_report(connection, call_id)
        return self.get_call(tenant_id, call_id)

    def add_call_event(
        self,
        tenant_id: str,
        call_id: str,
        event_type: str,
        at: Optional[str] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO call_events (id, tenant_id, call_id, event_type, at, data)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (new_id("evt"), tenant_id, call_id, event_type, at or iso(), json.dumps(data or {})),
            )

    def add_latency(
        self,
        tenant_id: str,
        call_id: str,
        stage: str,
        duration_ms: float,
        simulated: bool,
        at: Optional[str] = None,
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO call_latency (id, tenant_id, call_id, stage, duration_ms, simulated, at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("lat"),
                    tenant_id,
                    call_id,
                    stage,
                    float(duration_ms),
                    int(simulated),
                    at or iso(),
                ),
            )

    def list_calls(
        self,
        tenant_id: str,
        limit: int = 50,
        offset: int = 0,
        campaign_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        where = "ca.tenant_id=?"
        params: List[Any] = [tenant_id]
        if campaign_id:
            where += " AND ca.campaign_id=?"
            params.append(campaign_id)
        if status:
            where += " AND ca.status=?"
            params.append(status)
        with self._read() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS n FROM calls ca WHERE {where}", params
            ).fetchone()["n"]
            rows = connection.execute(
                "SELECT ca.*, c.first_name, c.last_name, c.phone, c.timezone,"
                " cp.name AS campaign_name, cp.dry_run"
                " FROM calls ca JOIN contacts c ON c.id=ca.contact_id"
                " JOIN campaigns cp ON cp.id=ca.campaign_id"
                f" WHERE {where} ORDER BY ca.created_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return [self._decode(row) for row in rows], int(total)

    def get_call_detail(self, tenant_id: str, call_id: str) -> Optional[Dict[str, Any]]:
        call = self.get_call(tenant_id, call_id)
        if not call:
            return None
        with self._read() as connection:
            contact = connection.execute(
                "SELECT id, first_name, last_name, phone, email, timezone, consent_state"
                " FROM contacts WHERE tenant_id=? AND id=?",
                (tenant_id, call["contact_id"]),
            ).fetchone()
            campaign = connection.execute(
                "SELECT id, name, dry_run, status FROM campaigns WHERE tenant_id=? AND id=?",
                (tenant_id, call["campaign_id"]),
            ).fetchone()
            events = connection.execute(
                "SELECT * FROM call_events WHERE call_id=? ORDER BY at ASC", (call_id,)
            ).fetchall()
            latency = connection.execute(
                "SELECT stage, duration_ms, simulated, at FROM call_latency WHERE call_id=?"
                " ORDER BY at ASC",
                (call_id,),
            ).fetchall()
        call["contact"] = self._decode(contact) if contact else None
        call["campaign"] = self._decode(campaign) if campaign else None
        call["events"] = [self._decode(row) for row in events]
        call["latency"] = [self._decode(row) for row in latency]
        call["crm_report"] = self.get_crm_report(tenant_id, call_id)
        return call

    def latency_summary(self, tenant_id: str, simulated: Optional[bool] = None) -> Dict[str, Any]:
        where = "tenant_id=?"
        params: List[Any] = [tenant_id]
        if simulated is not None:
            where += " AND simulated=?"
            params.append(int(simulated))
        with self._read() as connection:
            rows = connection.execute(
                f"SELECT stage, duration_ms FROM call_latency WHERE {where}", params
            ).fetchall()
        grouped: Dict[str, List[float]] = {}
        for row in rows:
            grouped.setdefault(row["stage"], []).append(float(row["duration_ms"]))
        summary: Dict[str, Any] = {}
        for stage, values in grouped.items():
            values.sort()
            summary[stage] = {
                "count": len(values),
                "p50": _percentile(values, 50),
                "p95": _percentile(values, 95),
                "p99": _percentile(values, 99),
                "simulated": simulated if simulated is not None else True,
            }
        return summary

    def metrics_snapshot(self) -> Dict[str, Any]:
        """Cross-tenant aggregates for the Prometheus /metrics endpoint (M4c).

        Read-only and tenant-agnostic: scrape-time aggregates over all
        rows, not a tenant view. Latency quantiles are computed in Python
        so SQLite and Postgres behave identically.
        """
        with self._read() as connection:
            campaigns = connection.execute(
                "SELECT status, COUNT(*) AS n FROM campaigns GROUP BY status"
            ).fetchall()
            calls = connection.execute(
                "SELECT status, COUNT(*) AS n FROM calls GROUP BY status"
            ).fetchall()
            sessions = connection.execute(
                "SELECT status, COUNT(*) AS n FROM voice_sessions GROUP BY status"
            ).fetchall()
            queue_depth = connection.execute(
                "SELECT COUNT(*) AS n FROM campaign_recipients WHERE status='queued'"
            ).fetchone()["n"]
            active_calls = connection.execute(
                "SELECT COUNT(*) AS n FROM calls"
                " WHERE status IN ('queued','dialing','ringing','in_progress')"
            ).fetchone()["n"]
            latency_rows = connection.execute(
                "SELECT stage, duration_ms FROM call_latency"
            ).fetchall()
        grouped: Dict[str, List[float]] = {}
        for row in latency_rows:
            grouped.setdefault(row["stage"], []).append(float(row["duration_ms"]))
        latency: Dict[str, Dict[str, Any]] = {}
        for stage, values in grouped.items():
            values.sort()
            latency[stage] = {
                "count": len(values),
                "p50": _percentile(values, 50),
                "p95": _percentile(values, 95),
            }
        return {
            "campaigns": {row["status"]: int(row["n"]) for row in campaigns},
            "calls": {row["status"]: int(row["n"]) for row in calls},
            "voice_sessions": {row["status"]: int(row["n"]) for row in sessions},
            "queue_depth": int(queue_depth),
            "active_calls": int(active_calls),
            "latency": latency,
        }

    def overview(self, tenant_id: str) -> Dict[str, Any]:
        with self._read() as connection:
            campaigns = connection.execute(
                "SELECT status, COUNT(*) AS n FROM campaigns WHERE tenant_id=? GROUP BY status",
                (tenant_id,),
            ).fetchall()
            calls = connection.execute(
                "SELECT status, COUNT(*) AS n FROM calls WHERE tenant_id=? GROUP BY status",
                (tenant_id,),
            ).fetchall()
            queue_depth = connection.execute(
                "SELECT COUNT(*) AS n FROM campaign_recipients WHERE tenant_id=? AND status='queued'",
                (tenant_id,),
            ).fetchone()["n"]
            active_calls = connection.execute(
                "SELECT COUNT(*) AS n FROM calls WHERE tenant_id=?"
                " AND status IN ('queued','dialing','ringing','in_progress')",
                (tenant_id,),
            ).fetchone()["n"]
            recent_errors = connection.execute(
                "SELECT ca.id, ca.status, ca.error_code, ca.error_message, ca.updated_at,"
                " c.first_name, c.last_name, cp.name AS campaign_name"
                " FROM calls ca JOIN contacts c ON c.id=ca.contact_id"
                " JOIN campaigns cp ON cp.id=ca.campaign_id"
                " WHERE ca.tenant_id=? AND ca.status IN ('failed','no_answer','busy')"
                " ORDER BY ca.updated_at DESC LIMIT 10",
                (tenant_id,),
            ).fetchall()
        campaign_counts = {row["status"]: int(row["n"]) for row in campaigns}
        call_counts = {row["status"]: int(row["n"]) for row in calls}
        return {
            "campaigns": {
                "total": sum(campaign_counts.values()),
                "byStatus": campaign_counts,
            },
            "calls": {"total": sum(call_counts.values()), "byStatus": call_counts},
            "queueDepth": int(queue_depth),
            "activeCalls": int(active_calls),
            "recentErrors": [self._decode(row) for row in recent_errors],
            "latency": self.latency_summary(tenant_id, simulated=True),
        }

    # -------------------------------------------------------------------- CRM
    def create_connection(
        self,
        tenant_id: str,
        provider: str,
        name: str,
        base_url: str,
        api_key_encrypted: str,
        webhook_secret_encrypted: Optional[str],
        capabilities: Dict[str, Any],
        config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        connection_id = new_id("crm")
        now = iso()
        with self._write() as connection:
            connection.execute(
                "INSERT INTO crm_connections (id, tenant_id, provider, name, base_url,"
                " api_key_encrypted, webhook_secret_encrypted, status, capabilities, config, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'untested', ?, ?, ?, ?)",
                (
                    connection_id,
                    tenant_id,
                    provider,
                    name,
                    base_url,
                    api_key_encrypted,
                    webhook_secret_encrypted,
                    json.dumps(capabilities),
                    json.dumps(config or {}),
                    now,
                    now,
                ),
            )
        return self.get_connection(tenant_id, connection_id)  # type: ignore[return-value]

    def get_connection(self, tenant_id: str, connection_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM crm_connections WHERE tenant_id=? AND id=?",
                (tenant_id, connection_id),
            ).fetchone()
        return self._decode(row) if row else None

    def get_connection_unscoped(self, connection_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM crm_connections WHERE id=?", (connection_id,)
            ).fetchone()
        return self._decode(row) if row else None

    def list_connections(self, tenant_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM crm_connections WHERE tenant_id=? ORDER BY created_at DESC",
                (tenant_id,),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def update_connection_test(
        self,
        tenant_id: str,
        connection_id: str,
        status: str,
        capabilities: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._write() as connection:
            if capabilities is not None:
                connection.execute(
                    "UPDATE crm_connections SET status=?, last_tested_at=?, last_error=?,"
                    " capabilities=?, updated_at=? WHERE tenant_id=? AND id=?",
                    (status, iso(), error, json.dumps(capabilities), iso(), tenant_id, connection_id),
                )
            else:
                connection.execute(
                    "UPDATE crm_connections SET status=?, last_tested_at=?, last_error=?,"
                    " updated_at=? WHERE tenant_id=? AND id=?",
                    (status, iso(), error, iso(), tenant_id, connection_id),
                )
        return self.get_connection(tenant_id, connection_id)

    def replace_mappings(
        self, tenant_id: str, connection_id: str, mappings: Sequence[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        with self._write() as connection:
            connection.execute(
                "DELETE FROM crm_field_mappings WHERE tenant_id=? AND connection_id=?",
                (tenant_id, connection_id),
            )
            for mapping in mappings:
                connection.execute(
                    "INSERT INTO crm_field_mappings (id, tenant_id, connection_id, canonical_field,"
                    " external_field, required, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id("map"),
                        tenant_id,
                        connection_id,
                        mapping["canonical_field"],
                        mapping["external_field"],
                        int(bool(mapping.get("required", False))),
                        iso(),
                    ),
                )
        return self.get_mappings(tenant_id, connection_id)

    def get_mappings(self, tenant_id: str, connection_id: str) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM crm_field_mappings WHERE tenant_id=? AND connection_id=?"
                " ORDER BY canonical_field",
                (tenant_id, connection_id),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def create_sync_job(self, tenant_id: str, connection_id: str) -> Dict[str, Any]:
        job_id = new_id("sync")
        with self._write() as connection:
            connection.execute(
                "INSERT INTO crm_sync_jobs (id, tenant_id, connection_id, status, created_at)"
                " VALUES (?, ?, ?, 'queued', ?)",
                (job_id, tenant_id, connection_id, iso()),
            )
        return self.get_sync_job(tenant_id, job_id)  # type: ignore[return-value]

    def update_sync_job(
        self, tenant_id: str, job_id: str, **fields: Any
    ) -> Optional[Dict[str, Any]]:
        allowed = {
            "status",
            "cursor",
            "imported",
            "updated",
            "failed",
            "errors",
            "started_at",
            "completed_at",
        }
        updates = [(key, value) for key, value in fields.items() if key in allowed]
        if not updates:
            return self.get_sync_job(tenant_id, job_id)
        if "errors" in fields and not isinstance(fields["errors"], str):
            fields["errors"] = json.dumps(fields["errors"])
            updates = [(key, fields[key] if key == "errors" else value) for key, value in updates]
        with self._write() as connection:
            setters = ", ".join(f"{key}=?" for key, _ in updates)
            params = [value for _, value in updates] + [tenant_id, job_id]
            connection.execute(
                f"UPDATE crm_sync_jobs SET {setters} WHERE tenant_id=? AND id=?", params
            )
        return self.get_sync_job(tenant_id, job_id)

    def get_sync_job(self, tenant_id: str, job_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM crm_sync_jobs WHERE tenant_id=? AND id=?", (tenant_id, job_id)
            ).fetchone()
        return self._decode(row) if row else None

    def list_sync_jobs(self, tenant_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM crm_sync_jobs WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                (tenant_id, limit),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def record_webhook_event(
        self,
        tenant_id: str,
        connection_id: str,
        event_id: str,
        event_type: str,
        payload: Dict[str, Any],
    ) -> bool:
        with self._write() as connection:
            cursor = connection.execute(
                "INSERT INTO webhook_events (id, tenant_id, connection_id, event_id, event_type,"
                " payload, status, received_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'received', ?)"
                " ON CONFLICT (tenant_id, connection_id, event_id) DO NOTHING",
                (
                    new_id("wh"),
                    tenant_id,
                    connection_id,
                    event_id,
                    event_type,
                    json.dumps(payload),
                    iso(),
                ),
            )
            return cursor.rowcount > 0

    def mark_webhook_processed(
        self, tenant_id: str, connection_id: str, event_id: str, status: str, error: Optional[str]
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "UPDATE webhook_events SET status=?, processed_at=?, error=?"
                " WHERE tenant_id=? AND connection_id=? AND event_id=?",
                (status, iso(), error, tenant_id, connection_id, event_id),
            )


def _percentile(sorted_values: List[float], percentile: int) -> Optional[float]:
    if not sorted_values:
        return None
    index = max(0, min(len(sorted_values) - 1, int(round((percentile / 100) * (len(sorted_values) - 1)))))
    return round(sorted_values[index], 2)
