"""Operations: encrypted backups, YAML config export/import, GDPR check runs
and a scheduler that runs them.

    python -m voxora.ops backup --dir /backups [--keep-days 14]
    python -m voxora.ops restore /backups/voxora-20261209T020000Z.mbk --yes
    python -m voxora.ops config-export [--tenant t] [--out config.yaml]
    python -m voxora.ops config-import config.yaml [--dry-run]
    python -m voxora.ops privacy-check [--backup-dir /backups] [--plan plan.json]
    python -m voxora.ops recordings [--mark-deleted PROVIDER SID]
    python -m voxora.ops schedule schedule.yaml [--once | --run NAME]

Backups hold personal data, so they are encrypted (AES-256-GCM, ``MBK1``
format, key in ``VOXORA_BACKUP_KEY``) unless ``--unencrypted`` is passed.
Restoring an older backup brings back people erased since it was taken, so a
restore re-applies every erasure recorded in the live database before it was
replaced. Reports carry counts only, never identifiers or contents.

A check run reports what it measured. It does not make or certify anything
compliant.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any, Callable, Dict, List, Optional, Tuple

from .db import Database, erasure_fingerprint, iso, parse_iso
from .security import new_id

MAGIC = b"MBK1"
CHUNK = 1 << 20
BACKUP_SUFFIX = ".mbk"
PLAIN_SUFFIX = ".bak"
CONFIG_SCHEMA = "voxora-config.v1"
SCHEDULE_SCHEMA = "voxora-schedule.v1"

# ---------------------------------------------------------------- encryption


def load_backup_key(value: Optional[str] = None) -> bytes:
    """A 32-byte key, base64 (standard or url-safe) in VOXORA_BACKUP_KEY."""
    raw = value if value is not None else os.getenv("VOXORA_BACKUP_KEY", "")
    if not raw:
        raise ValueError("VOXORA_BACKUP_KEY is not set (32 bytes, base64); or pass --unencrypted")
    padded = raw.strip() + "=" * (-len(raw.strip()) % 4)
    try:
        key = base64.urlsafe_b64decode(padded.replace("+", "-").replace("/", "_"))
    except ValueError as exc:
        raise ValueError("VOXORA_BACKUP_KEY is not valid base64") from exc
    if len(key) != 32:
        raise ValueError("VOXORA_BACKUP_KEY must decode to 32 bytes")
    return key


def _aad(index: int, final: bool) -> bytes:
    return MAGIC + struct.pack(">QB", index, 1 if final else 0)


def encrypt_stream(src: IO[bytes], dst: IO[bytes], key: bytes) -> None:
    """Chunked AES-256-GCM. Each chunk is bound to its position and the last
    one is marked final, so reordering or truncation fails to decrypt."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    aead = AESGCM(key)
    dst.write(MAGIC)
    index = 0
    chunk = src.read(CHUNK)
    while True:
        following = src.read(CHUNK)
        final = not following
        nonce = os.urandom(12)
        sealed = aead.encrypt(nonce, chunk, _aad(index, final))
        dst.write(struct.pack(">I", len(sealed)) + nonce + sealed)
        if final:
            return
        chunk, index = following, index + 1


def decrypt_stream(src: IO[bytes], dst: IO[bytes], key: bytes) -> None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if src.read(4) != MAGIC:
        raise ValueError("not an MBK1 backup")
    aead = AESGCM(key)
    index = 0
    head = src.read(4)
    while True:
        if len(head) < 4:
            raise ValueError("backup is truncated")
        (size,) = struct.unpack(">I", head)
        nonce, sealed = src.read(12), src.read(size)
        if len(nonce) < 12 or len(sealed) < size:
            raise ValueError("backup is truncated")
        head = src.read(4)
        final = not head
        try:
            dst.write(aead.decrypt(nonce, sealed, _aad(index, final)))
        except InvalidTag as exc:
            raise ValueError("backup does not decrypt: wrong key, damaged or truncated file") from exc
        if final:
            return
        index += 1


# ------------------------------------------------------------------- backups


def _is_postgres(db: Database) -> bool:
    return hasattr(db, "url")


def _pg_env(url: str) -> Dict[str, str]:
    """Connection parameters as libpq environment variables, so the password
    is never on a command line."""
    from psycopg.conninfo import conninfo_to_dict

    names = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD", "dbname": "PGDATABASE"}
    env = dict(os.environ)
    for key, value in conninfo_to_dict(url).items():
        if key in names and value is not None:
            env[names[key]] = str(value)
        elif key == "sslmode" and value is not None:
            env["PGSSLMODE"] = str(value)
    return env


def _dump(db: Database, target: Path) -> None:
    if _is_postgres(db):
        tool = shutil.which("pg_dump")
        if not tool:
            raise RuntimeError("pg_dump is not installed; it is needed to back up Postgres")
        subprocess.run(
            [tool, "--format=custom", "--no-owner", "--file", str(target)],
            env=_pg_env(db.url),  # type: ignore[attr-defined]
            check=True,
            stdout=subprocess.DEVNULL,
        )
        return
    source = sqlite3.connect(db.path)
    try:
        out = sqlite3.connect(str(target))
        with out:
            source.backup(out)
        out.close()
    finally:
        source.close()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def backups_in(directory: Path) -> List[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.name.startswith("voxora-") and p.suffix in (BACKUP_SUFFIX, PLAIN_SUFFIX))


def _taken_at(path: Path) -> Optional[datetime]:
    stamp = path.stem.split("-", 1)[-1]
    try:
        return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def backup(
    db: Database,
    directory: str,
    *,
    key: Optional[bytes] = None,
    keep_days: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Write one backup into ``directory`` (mode 0600) and prune those older
    than ``keep_days``. ``key=None`` writes an unencrypted backup."""
    now = now or datetime.now(timezone.utc)
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"voxora-{now.strftime('%Y%m%dT%H%M%SZ')}{BACKUP_SUFFIX if key else PLAIN_SUFFIX}"
    final = out_dir / name
    with tempfile.TemporaryDirectory(dir=out_dir) as work:
        raw = Path(work) / "dump"
        _dump(db, raw)
        staged = Path(work) / name
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as dst, raw.open("rb") as src:
            if key:
                encrypt_stream(src, dst, key)
            else:
                shutil.copyfileobj(src, dst, CHUNK)
        os.replace(staged, final)
    pruned = prune_backups(out_dir, keep_days, now=now) if keep_days is not None else 0
    report = {
        "schema": "backup-run.v1",
        "system": "voxora",
        "storage": "postgres" if _is_postgres(db) else "sqlite",
        "file": final.name,
        "bytes": final.stat().st_size,
        "sha256": _sha256(final),
        "encrypted": bool(key),
        "pruned": pruned,
        "at": now.isoformat(),
    }
    _record(db, "backup", "done", f"bytes:{report['bytes']} pruned:{pruned}")
    return report


def prune_backups(directory: Path, keep_days: int, *, now: Optional[datetime] = None) -> int:
    """Delete backups older than ``keep_days``; the newest one always stays."""
    now = now or datetime.now(timezone.utc)
    files = backups_in(directory)
    cutoff = now - timedelta(days=keep_days)
    removed = 0
    for path in files[:-1]:
        taken = _taken_at(path)
        if taken is not None and taken < cutoff:
            path.unlink()
            removed += 1
    return removed


def _tombstones(db: Database) -> List[Dict[str, Any]]:
    with db._read() as connection:
        rows = connection.execute("SELECT tenant_id, fingerprint, request_id, erased_at FROM erased_subjects").fetchall()
    return [dict(row) for row in rows]


def _crm_deletions(db: Database) -> List[Dict[str, Any]]:
    with db._read() as connection:
        rows = connection.execute("SELECT tenant_id, fingerprint, reason, deleted_at FROM crm_deletions").fetchall()
    return [dict(row) for row in rows]


def replay_crm_deletions(db: Database, deletions: List[Dict[str, Any]]) -> int:
    """Block again everybody the CRM deleted since the backup was taken."""
    with db._write() as connection:
        for row in deletions:
            connection.execute(
                "INSERT INTO crm_deletions (tenant_id, fingerprint, reason, deleted_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, fingerprint) DO NOTHING",
                (row["tenant_id"], row["fingerprint"], row["reason"], row["deleted_at"]),
            )
    with db._read() as connection:
        contacts = connection.execute("SELECT tenant_id, provider, external_id FROM contacts WHERE suppressed=0").fetchall()
    blocked = 0
    for contact in contacts:
        if db.is_deleted_in_crm(contact["tenant_id"], contact["provider"], contact["external_id"]):
            blocked += len(
                db.record_crm_deletion(
                    contact["tenant_id"], contact["provider"], contact["external_id"], "deleted in the CRM (restored backup)"
                )
            )
    return blocked


def replay_erasures(db: Database, tombstones: List[Dict[str, Any]]) -> Dict[str, int]:
    """Put back every tombstone and erase anyone in the data who matches one."""
    from . import dsr

    with db._write() as connection:
        for row in tombstones:
            connection.execute(
                "INSERT INTO erased_subjects (tenant_id, fingerprint, request_id, erased_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, fingerprint) DO NOTHING",
                (row["tenant_id"], row["fingerprint"], row["request_id"], row["erased_at"]),
            )
    matches = resurfaced(db)
    erased = 0
    for tenant, contacts in matches.items():
        dsr.erase(db, tenant, {"request_id": "restore-replay"}, contacts)
        erased += len(contacts)
    return {"tombstones": len(tombstones), "contacts_erased": erased}


def resurfaced(db: Database) -> Dict[str, List[str]]:
    """Contacts whose phone or email matches an erasure tombstone."""
    found: Dict[str, List[str]] = {}
    with db._read() as connection:
        prints = {(r["tenant_id"], r["fingerprint"]) for r in connection.execute("SELECT tenant_id, fingerprint FROM erased_subjects")}
        if not prints:
            return found
        for row in connection.execute("SELECT id, tenant_id, phone, email FROM contacts"):
            tenant = row["tenant_id"]
            keys = (erasure_fingerprint(tenant, "phone", row["phone"] or ""), erasure_fingerprint(tenant, "email", row["email"] or ""))
            if any(k and (tenant, k) in prints for k in keys):
                found.setdefault(tenant, []).append(row["id"])
    return found


def restore(db: Database, path: str, *, key: Optional[bytes] = None) -> Dict[str, Any]:
    """Replace the database with a backup, then re-apply erasures."""
    source = Path(path)
    encrypted = source.suffix == BACKUP_SUFFIX
    if encrypted and key is None:
        key = load_backup_key()
    tombstones = _tombstones(db)
    deletions = _crm_deletions(db)
    with tempfile.TemporaryDirectory() as work:
        raw = Path(work) / "dump"
        with source.open("rb") as src, raw.open("wb") as dst:
            if encrypted:
                decrypt_stream(src, dst, key)  # type: ignore[arg-type]
            else:
                shutil.copyfileobj(src, dst, CHUNK)
        if _is_postgres(db):
            tool = shutil.which("pg_restore")
            if not tool:
                raise RuntimeError("pg_restore is not installed; it is needed to restore Postgres")
            env = _pg_env(db.url)  # type: ignore[attr-defined]
            subprocess.run(
                [tool, "--clean", "--if-exists", "--no-owner", "--single-transaction", "--dbname", env.get("PGDATABASE", ""), str(raw)],
                env=env,
                check=True,
                stdout=subprocess.DEVNULL,
            )
        else:
            backup_db = sqlite3.connect(str(raw))
            live = sqlite3.connect(db.path)
            try:
                with live:
                    backup_db.backup(live)
            finally:
                backup_db.close()
                live.close()
    db.initialize()  # an older backup may predate newer tables
    replay = replay_erasures(db, tombstones)
    replay_crm_deletions(db, deletions)
    _record(db, "restore", "done", f"tombstones:{replay['tombstones']} erased:{replay['contacts_erased']}")
    return {"schema": "restore-run.v1", "system": "voxora", "file": source.name, "encrypted": encrypted, **replay}


# ------------------------------------------------------------ configuration

# Columns exported per table. Credentials (``*_encrypted``) never leave.
CONFIG_TABLES: Dict[str, Tuple[str, ...]] = {
    "agents": ("id", "name", "system_prompt", "model", "voice", "stt_provider", "tts_provider", "max_turn_seconds"),
    "model_profiles": ("id", "profile", "task", "model"),
    "voice_boost_settings": ("id", "profile", "enabled", "config"),
    "crm_connections": ("id", "provider", "name", "base_url", "capabilities", "config"),
    "crm_field_mappings": ("id", "connection_id", "canonical_field", "external_field", "required"),
    "campaigns": (
        "id",
        "name",
        "agent_id",
        "crm_connection_id",
        "dry_run",
        "schedule_at",
        "calling_window_start",
        "calling_window_end",
        "timezone",
        "max_concurrency",
        "max_attempts",
        "retry_backoff_seconds",
        "audience_source",
        "audience_id",
        "audience_version",
        "telephony_provider",
    ),
}
JSON_COLUMNS = {"config", "capabilities"}
BOOL_COLUMNS = {"enabled", "dry_run", "required"}
# Import order respects references (campaigns name agents and connections).
IMPORT_ORDER = ("agents", "model_profiles", "voice_boost_settings", "crm_connections", "crm_field_mappings", "campaigns")


def _out_value(column: str, value: Any) -> Any:
    if column in JSON_COLUMNS and isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    if column in BOOL_COLUMNS and value is not None:
        return bool(value)
    return value


def config_export(db: Database, tenant: Optional[str] = None) -> Dict[str, Any]:
    with db._read() as connection:
        if tenant:
            tenants = connection.execute("SELECT id, name FROM tenants WHERE id=?", (tenant,)).fetchall()
        else:
            tenants = connection.execute("SELECT id, name FROM tenants ORDER BY id").fetchall()
        out = []
        for row in tenants:
            entry: Dict[str, Any] = {"id": row["id"], "name": row["name"]}
            for table, columns in CONFIG_TABLES.items():
                rows = connection.execute(
                    f"SELECT {', '.join(columns)} FROM {table} WHERE tenant_id=? ORDER BY id", (row["id"],)
                ).fetchall()
                entry[table] = [{c: _out_value(c, r[c]) for c in columns} for r in rows]
            out.append(entry)
    return {
        "schema": CONFIG_SCHEMA,
        "exported_at": iso(),
        "note": "Configuration only: no contacts, calls or credentials. Set CRM api keys with api_key_env on import.",
        "tenants": out,
    }


def _in_value(column: str, value: Any) -> Any:
    if column in JSON_COLUMNS and not isinstance(value, str):
        return json.dumps(value if value is not None else {}, sort_keys=True)
    if column in BOOL_COLUMNS and value is not None:
        return 1 if value else 0
    return value


def config_import(db: Database, doc: Dict[str, Any], *, secret_key: str = "", dry_run: bool = False) -> Dict[str, Any]:
    """Upsert configuration by id. A new CRM connection needs ``api_key_env``
    (and optionally ``webhook_secret_env``) naming environment variables; an
    existing one keeps its stored credentials."""
    if doc.get("schema") != CONFIG_SCHEMA:
        raise ValueError(f"expected schema {CONFIG_SCHEMA}")
    from .security import SecretBox

    box = SecretBox(secret_key) if secret_key else None
    counts: Dict[str, Dict[str, int]] = {t: {"created": 0, "updated": 0} for t in IMPORT_ORDER}
    now = iso()
    with db._write() as connection:
        for tenant in doc.get("tenants") or []:
            tid = str(tenant["id"])
            connection.execute(
                "INSERT INTO tenants (id, name, created_at) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
                (tid, tenant.get("name") or tid, now),
            )
            for table in IMPORT_ORDER:
                columns = CONFIG_TABLES[table]
                for item in tenant.get(table) or []:
                    if "id" not in item:
                        raise ValueError(f"{table}: every entry needs an id")
                    exists = connection.execute(
                        f"SELECT 1 FROM {table} WHERE id=? AND tenant_id=?", (item["id"], tid)
                    ).fetchone()
                    values = {c: _in_value(c, item.get(c)) for c in columns if c in item}
                    if exists:
                        sets = [c for c in values if c != "id"]
                        if sets:
                            connection.execute(
                                f"UPDATE {table} SET {', '.join(f'{c}=?' for c in sets)}, updated_at=? WHERE id=? AND tenant_id=?",
                                (*[values[c] for c in sets], now, item["id"], tid),
                            )
                        counts[table]["updated"] += 1
                        continue
                    extra = _create_defaults(table, item, now, box)
                    row = {"tenant_id": tid, **extra, **values}
                    connection.execute(
                        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                        tuple(row.values()),
                    )
                    counts[table]["created"] += 1
        if dry_run:
            raise _Rollback(counts)
    return {"schema": "config-import.v1", "dry_run": False, "tables": counts}


class _Rollback(Exception):
    def __init__(self, counts: Dict[str, Dict[str, int]]):
        super().__init__("dry run")
        self.counts = counts


def config_import_safe(db: Database, doc: Dict[str, Any], *, secret_key: str = "", dry_run: bool = False) -> Dict[str, Any]:
    try:
        return config_import(db, doc, secret_key=secret_key, dry_run=dry_run)
    except _Rollback as rollback:
        return {"schema": "config-import.v1", "dry_run": True, "tables": rollback.counts}


def _create_defaults(table: str, item: Dict[str, Any], now: str, box: Any) -> Dict[str, Any]:
    if table == "crm_field_mappings":
        return {"updated_at": now}
    base: Dict[str, Any] = {"updated_at": now}
    if table in ("agents", "model_profiles", "campaigns", "crm_connections"):
        base["created_at"] = now
    if table == "campaigns":
        base["status"] = "draft"
    if table == "crm_connections":
        env_name = item.get("api_key_env")
        if not env_name or not os.getenv(str(env_name)):
            raise ValueError(f"crm_connections {item['id']}: set api_key_env to an environment variable holding the key")
        if box is None:
            raise ValueError("VOXORA_SECRET_KEY is needed to store CRM credentials")
        base["api_key_encrypted"] = box.encrypt(os.environ[str(env_name)])
        hook = item.get("webhook_secret_env")
        if hook and os.getenv(str(hook)):
            base["webhook_secret_encrypted"] = box.encrypt(os.environ[str(hook)])
    return base


# ------------------------------------------------------------ privacy checks

DSR_DEADLINE_DAYS = 30


def privacy_check(
    db: Database,
    *,
    backup_dir: Optional[str] = None,
    backup_max_age_hours: int = 36,
    backup_keep_days: Optional[int] = None,
    plan: Optional[Dict[str, Any]] = None,
    secret_key: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Measure what the data shows. Each check is pass, warn or fail with a
    count; nothing names a person."""
    now = now or datetime.now(timezone.utc)
    checks: List[Dict[str, Any]] = []

    def add(check_id: str, status: str, count: int, detail: str) -> None:
        checks.append({"id": check_id, "status": status, "count": count, "detail": detail})

    back = resurfaced(db)
    n = sum(len(v) for v in back.values())
    add("erased_people_absent", "fail" if n else "pass", n, "contacts matching an erasure tombstone")

    with db._read() as connection:
        rows = connection.execute(
            "SELECT request_id, outcome, at FROM dsr_task_log ORDER BY at"
        ).fetchall()
    latest: Dict[str, Tuple[str, str]] = {}
    first: Dict[str, str] = {}
    for row in rows:
        latest[row["request_id"]] = (row["outcome"], row["at"])
        first.setdefault(row["request_id"], row["at"])
    overdue = 0
    for request, (outcome, _at) in latest.items():
        opened = parse_iso(first[request])
        if outcome == "pending" and opened and now - opened > timedelta(days=DSR_DEADLINE_DAYS):
            overdue += 1
    add("dsr_within_deadline", "fail" if overdue else "pass", overdue, f"requests pending longer than {DSR_DEADLINE_DAYS} days")

    if plan is not None:
        from .retention import apply_plan

        report = apply_plan(db, plan, dry_run=True)
        due = sum(int(r.get("rows", 0) or 0) for r in report.get("results", []))
        add("retention_applied", "warn" if due else "pass", due, "rows past their retention cutoff")
    else:
        add("retention_applied", "skip", 0, "no retention plan given")

    if backup_dir is not None:
        files = backups_in(Path(backup_dir))
        newest = _taken_at(files[-1]) if files else None
        if newest is None:
            add("backup_recent", "fail", 0, "no backups found")
        else:
            age = (now - newest).total_seconds() / 3600
            add("backup_recent", "pass" if age <= backup_max_age_hours else "fail", int(age), "hours since the newest backup")
        plain = sum(1 for f in files if f.suffix == PLAIN_SUFFIX)
        add("backup_encrypted", "fail" if plain else "pass", plain, "unencrypted backup files")
        if backup_keep_days is not None:
            cutoff = now - timedelta(days=backup_keep_days)
            stale = sum(1 for f in files[:-1] if (_taken_at(f) or now) < cutoff)
            add("backup_retention", "warn" if stale else "pass", stale, f"backups older than {backup_keep_days} days")
    else:
        add("backup_recent", "skip", 0, "no backup directory given")

    from .recordings import pending

    stuck = pending(db, older_than=iso(now - timedelta(days=7)))
    n = sum(stuck.values())
    add("provider_recordings_deleted", "warn" if n else "pass", n, "provider recordings queued for deletion over 7 days")

    if secret_key is not None:
        weak = secret_key.startswith("development-only") or len(secret_key) < 32
        add("secret_key_set", "fail" if weak else "pass", int(weak), "VOXORA_SECRET_KEY is the default or too short")

    status = "fail" if any(c["status"] == "fail" for c in checks) else "warn" if any(c["status"] == "warn" for c in checks) else "pass"
    _record(db, "privacy-check", status, " ".join(f"{c['id']}:{c['status']}" for c in checks))
    return {
        "schema": "privacy-check.v1",
        "system": "voxora",
        "status": status,
        "checks": checks,
        "at": now.isoformat(),
        "note": "Measurements of this deployment's data. Not a statement of GDPR compliance.",
    }


# ---------------------------------------------------------------- scheduler


def _record(db: Database, job: str, outcome: str, detail: str) -> None:
    with db._write() as connection:
        connection.execute(
            "INSERT INTO ops_runs (id, job, outcome, detail, at) VALUES (?, ?, ?, ?, ?)",
            (new_id("ops"), job, outcome, detail[:500], iso()),
        )


def parse_every(text: str) -> timedelta:
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    text = str(text).strip()
    if len(text) < 2 or text[-1] not in units or not text[:-1].isdigit() or int(text[:-1]) <= 0:
        raise ValueError(f"every: expected a positive number and s/m/h/d, got {text!r}")
    return timedelta(seconds=int(text[:-1]) * units[text[-1]])


def load_schedule(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    if doc.get("schema") != SCHEDULE_SCHEMA:
        raise ValueError(f"expected schema {SCHEDULE_SCHEMA}")
    jobs = []
    names = set()
    for job in doc.get("jobs") or []:
        name, kind = str(job.get("name") or ""), str(job.get("run") or "")
        if not name or name in names:
            raise ValueError("every job needs a unique name")
        if kind not in JOBS:
            raise ValueError(f"{name}: run must be one of {sorted(JOBS)}")
        every = parse_every(job.get("every", "24h"))
        at = job.get("at")
        if at is not None:
            hh, mm = (int(x) for x in str(at).split(":"))
            if not (0 <= hh < 24 and 0 <= mm < 60) or every.total_seconds() % 86400:
                raise ValueError(f"{name}: at needs HH:MM (UTC) and every in whole days")
        names.add(name)
        jobs.append({"name": name, "run": kind, "every": every, "at": at, "with": dict(job.get("with") or {})})
    return jobs


def next_due(job: Dict[str, Any], last: Optional[datetime], now: datetime) -> datetime:
    """When the job is next due. With ``at``, runs land on that UTC time of
    day; a job that has never run is due at once."""
    if last is None:
        return now
    due: datetime = last + job["every"]
    if job["at"]:
        hh, mm = (int(x) for x in str(job["at"]).split(":"))
        due = due.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return due


def _last_run(db: Database, name: str) -> Optional[datetime]:
    with db._read() as connection:
        row = connection.execute(
            "SELECT at FROM ops_runs WHERE job=? ORDER BY at DESC LIMIT 1", (f"schedule:{name}",)
        ).fetchone()
    return parse_iso(row["at"]) if row else None


def _job_backup(db: Database, settings: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    key = None if opts.get("unencrypted") else load_backup_key()
    return backup(db, str(opts.get("dir", "backups")), key=key, keep_days=opts.get("keep_days"))


def _plan_from(opts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if opts.get("plan"):
        with open(str(opts["plan"]), encoding="utf-8") as handle:
            loaded: Dict[str, Any] = json.load(handle)
            return loaded
    if opts.get("targets") and opts.get("policy"):
        done = subprocess.run(
            ["pyprivacycore", "retention-plan", str(opts["targets"]), "--retention", str(opts["policy"])],
            capture_output=True,
            text=True,
        )
        if done.returncode not in (0, 3):  # 3: some items need review
            raise RuntimeError(f"pyprivacycore retention-plan failed: {done.stderr.strip()[:200]}")
        loaded = json.loads(done.stdout)
        return loaded
    return None


def _job_retention(db: Database, settings: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    from .retention import apply_plan

    plan = _plan_from(opts)
    if plan is None:
        raise ValueError("retention: give plan, or targets and policy")
    return apply_plan(db, plan, dry_run=bool(opts.get("dry_run")))


def _job_config_export(db: Database, settings: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    import yaml

    doc = config_export(db, opts.get("tenant"))
    out = Path(str(opts.get("out", "voxora-config.yaml")))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return {"file": str(out), "tenants": len(doc["tenants"])}


def _job_privacy_check(db: Database, settings: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    return privacy_check(
        db,
        backup_dir=opts.get("backup_dir"),
        backup_max_age_hours=int(opts.get("backup_max_age_hours", 36)),
        backup_keep_days=opts.get("backup_keep_days"),
        plan=_plan_from(opts),
        secret_key=getattr(settings, "secret_key", None),
    )


def _job_recordings(db: Database, settings: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    from .recordings import process_queue
    from .telephony.registry import build_telephony_adapters

    return process_queue(db, build_telephony_adapters(settings))


def _job_command(db: Database, settings: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    """Run another tool, e.g. ``pyprivacycore breach check``. Its exit code
    is the outcome; its output is not stored."""
    argv = opts.get("argv")
    if not isinstance(argv, list) or not argv:
        raise ValueError("command: with.argv must be a non-empty list")
    done = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=int(opts.get("timeout", 3600)))
    if done.returncode != 0:
        raise RuntimeError(f"exit {done.returncode}")
    return {"exit": 0}


JOBS: Dict[str, Callable[[Database, Any, Dict[str, Any]], Dict[str, Any]]] = {
    "backup": _job_backup,
    "retention": _job_retention,
    "config-export": _job_config_export,
    "privacy-check": _job_privacy_check,
    "recordings": _job_recordings,
    "command": _job_command,
}


def run_job(db: Database, settings: Any, job: Dict[str, Any]) -> Dict[str, Any]:
    started = time.monotonic()
    try:
        result = JOBS[job["run"]](db, settings, job["with"])
        outcome = str(result.get("status", "done")) if job["run"] == "privacy-check" else "done"
        detail = f"seconds:{time.monotonic() - started:.1f}"
    except Exception as exc:  # a failing job must not stop the scheduler
        result, outcome, detail = {"error": type(exc).__name__}, "failed", f"{type(exc).__name__}: {str(exc)[:200]}"
    _record(db, f"schedule:{job['name']}", outcome, detail)
    return {"job": job["name"], "run": job["run"], "outcome": outcome, "result": result}


def run_due(db: Database, settings: Any, jobs: List[Dict[str, Any]], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    return [run_job(db, settings, job) for job in jobs if next_due(job, _last_run(db, job["name"]), now) <= now]


def schedule_forever(db: Database, settings: Any, jobs: List[Dict[str, Any]], tick: float = 30.0) -> None:  # pragma: no cover
    while True:
        for line in run_due(db, settings, jobs):
            print(json.dumps({"job": line["job"], "outcome": line["outcome"]}), file=sys.stderr, flush=True)
        time.sleep(tick)


# ---------------------------------------------------------------------- CLI


def _emit(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    import yaml

    from .config import Settings
    from .db import database_from_settings

    parser = argparse.ArgumentParser(prog="python -m voxora.ops", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("backup", help="write an encrypted backup")
    p.add_argument("--dir", default="backups")
    p.add_argument("--keep-days", type=int)
    p.add_argument("--unencrypted", action="store_true", help="write a plain backup (holds personal data in clear)")
    p = sub.add_parser("restore", help="replace the database with a backup and re-apply erasures")
    p.add_argument("file")
    p.add_argument("--yes", action="store_true", help="confirm that the current database is replaced")
    p = sub.add_parser("config-export", help="write configuration as YAML")
    p.add_argument("--tenant")
    p.add_argument("--out")
    p = sub.add_parser("config-import", help="upsert configuration from YAML")
    p.add_argument("file")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("privacy-check", help="run the GDPR data checks")
    p.add_argument("--backup-dir")
    p.add_argument("--backup-max-age-hours", type=int, default=36)
    p.add_argument("--backup-keep-days", type=int)
    p.add_argument("--plan", help="retention-plan.v1 JSON to measure overdue rows")
    p = sub.add_parser("recordings", help="delete provider call recordings queued by erasure or retention")
    p.add_argument("--mark-deleted", nargs=2, metavar=("PROVIDER", "SID"), help="record one deleted by hand")
    p = sub.add_parser("schedule", help="run jobs from a voxora-schedule.v1 YAML file")
    p.add_argument("file")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--once", action="store_true", help="run the jobs that are due, then exit")
    group.add_argument("--run", metavar="NAME", help="run one job now, then exit")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    db = database_from_settings(settings)
    db.initialize()
    try:
        if args.command == "backup":
            key = None if args.unencrypted else load_backup_key()
            _emit(backup(db, args.dir, key=key, keep_days=args.keep_days))
        elif args.command == "restore":
            if not args.yes:
                print("error: restore replaces the current database; pass --yes", file=sys.stderr)
                return 2
            _emit(restore(db, args.file))
        elif args.command == "config-export":
            text = yaml.safe_dump(config_export(db, args.tenant), sort_keys=False)
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
        elif args.command == "config-import":
            with open(args.file, encoding="utf-8") as handle:
                doc = yaml.safe_load(handle)
            _emit(config_import_safe(db, doc, secret_key=settings.secret_key, dry_run=args.dry_run))
        elif args.command == "privacy-check":
            plan = _plan_from({"plan": args.plan}) if args.plan else None
            report = privacy_check(
                db,
                backup_dir=args.backup_dir,
                backup_max_age_hours=args.backup_max_age_hours,
                backup_keep_days=args.backup_keep_days,
                plan=plan,
                secret_key=settings.secret_key,
            )
            _emit(report)
            return 1 if report["status"] == "fail" else 0
        elif args.command == "recordings":
            from .recordings import mark_deleted

            if args.mark_deleted:
                _emit({"marked": mark_deleted(db, *args.mark_deleted)})
            else:
                _emit(_job_recordings(db, settings, {}))
        elif args.command == "schedule":
            with open(args.file, encoding="utf-8") as handle:
                jobs = load_schedule(yaml.safe_load(handle))
            if args.run:
                picked = [j for j in jobs if j["name"] == args.run]
                if not picked:
                    print(f"error: no job named {args.run}", file=sys.stderr)
                    return 2
                _emit([run_job(db, settings, picked[0])])
            elif args.once:
                _emit(run_due(db, settings, jobs))
            else:
                schedule_forever(db, settings, jobs)
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
