"""Deleting call recordings that the telephony provider holds.

An erasure or a retention run removes Voxora's own copy of a session at once
and queues the provider's recording here. ``process_queue`` asks each
provider to delete them and retries failures on the next run. A provider
Voxora cannot reach for deletion (Amazon Connect keeps recordings in the
customer's own S3 bucket) leaves the entry ``unsupported``, to be deleted
there by hand and closed with ``mark_deleted``.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping, Optional

from .db import Database, iso
from .security import new_id

MAX_ATTEMPTS = 10


def enqueue(connection: Any, tenant_id: str, rows: Iterable[Mapping[str, Any]], request_id: Optional[str]) -> int:
    """Queue provider recordings inside the caller's transaction."""
    now, added = iso(), 0
    for row in rows:
        sid = row.get("recording_sid")
        if not sid:
            continue
        connection.execute(
            "INSERT INTO recording_deletions (id, tenant_id, provider, recording_sid, request_id, status, attempts,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'queued', 0, ?, ?)"
            " ON CONFLICT(provider, recording_sid) DO NOTHING",
            (new_id("rec"), tenant_id, str(row.get("provider") or ""), str(sid), request_id, now, now),
        )
        added += 1
    return added


def process_queue(db: Database, adapters: Mapping[str, Any], limit: int = 500) -> Dict[str, int]:
    """Try every queued or failed deletion once. Returns counts per outcome."""
    with db._read() as connection:
        rows = [
            dict(r)
            for r in connection.execute(
                "SELECT id, tenant_id, provider, recording_sid, request_id, attempts FROM recording_deletions"
                " WHERE status IN ('queued', 'failed', 'dry_run') AND attempts < ? ORDER BY created_at LIMIT ?",
                (MAX_ATTEMPTS, limit),
            ).fetchall()
        ]
    counts = {"deleted": 0, "dry_run": 0, "unsupported": 0, "failed": 0}
    for row in rows:
        adapter = adapters.get(row["provider"])
        error = None
        if adapter is None:
            status = "unsupported" if row["provider"] not in ("twilio",) else "failed"
            error = "provider not configured"
        else:
            try:
                status = adapter.delete_recording(row["recording_sid"])
            except Exception as exc:  # retried on the next run
                status, error = "failed", f"{type(exc).__name__}: {str(exc)[:200]}"
        counts[status] = counts.get(status, 0) + 1
        with db._write() as connection:
            connection.execute(
                "UPDATE recording_deletions SET status=?, attempts=attempts+1, last_error=?, updated_at=? WHERE id=?",
                (status, error, iso(), row["id"]),
            )
    _close_requests(db, {r["request_id"] for r in rows if r["request_id"]})
    return counts


def mark_deleted(db: Database, provider: str, recording_sid: str) -> bool:
    """Record a recording deleted outside Voxora (e.g. in the S3 bucket)."""
    with db._write() as connection:
        cursor = connection.execute(
            "UPDATE recording_deletions SET status='deleted', last_error=NULL, updated_at=? WHERE provider=? AND recording_sid=?",
            (iso(), provider, recording_sid),
        )
        changed = bool(getattr(cursor, "rowcount", 0))
        row = connection.execute(
            "SELECT request_id FROM recording_deletions WHERE provider=? AND recording_sid=?", (provider, recording_sid)
        ).fetchone()
    if row and row["request_id"]:
        _close_requests(db, {row["request_id"]})
    return changed


def _close_requests(db: Database, request_ids: Iterable[str]) -> None:
    """When an erasure's recordings are all gone, log the request as done."""
    for request_id in request_ids:
        if request_id in ("", "retention", "restore-replay"):
            continue
        with db._write() as connection:
            left = connection.execute(
                "SELECT COUNT(*) AS n FROM recording_deletions WHERE request_id=? AND status <> 'deleted'", (request_id,)
            ).fetchone()
            if left["n"]:
                continue
            task = connection.execute(
                "SELECT tenant_id, task_id, request_type, outcome FROM dsr_task_log WHERE request_id=? ORDER BY at DESC LIMIT 1",
                (request_id,),
            ).fetchone()
            if not task or task["outcome"] != "pending":
                continue
            connection.execute(
                "INSERT INTO dsr_task_log (id, tenant_id, request_id, task_id, request_type, outcome, detail, contacts, at)"
                " VALUES (?, ?, ?, ?, ?, 'done', 'provider_recordings_deleted', 0, ?)",
                (new_id("dsrlog"), task["tenant_id"], request_id, task["task_id"], task["request_type"], iso()),
            )


def pending(db: Database, older_than: Optional[str] = None) -> Dict[str, int]:
    """Counts of recordings not yet deleted, by status."""
    sql = "SELECT status, COUNT(*) AS n FROM recording_deletions WHERE status <> 'deleted'"
    params: tuple = ()
    if older_than:
        sql += " AND created_at < ?"
        params = (older_than,)
    with db._read() as connection:
        return {r["status"]: int(r["n"]) for r in connection.execute(sql + " GROUP BY status", params).fetchall()}
