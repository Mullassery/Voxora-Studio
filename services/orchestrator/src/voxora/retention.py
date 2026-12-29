"""Apply a PyPrivacyCore retention plan to Voxora's own data.

The deployment decides how long Voxora keeps call records; Voxora only
knows what it stores. ``privacy/retention-targets.yaml`` lists the stores
below. A scheduler runs::

    pyprivacycore retention-plan privacy/retention-targets.yaml \\
        --retention /etc/voxora/retention.yaml | python -m voxora.retention

Each ``DELETE`` or ``ANONYMIZE`` item is applied to rows whose clock is at
or before the plan's cutoff, across every tenant. ``REVIEW`` items change
nothing. Each applied item is logged in ``retention_runs`` with counts only.

Recordings held by the telephony provider are outside this database: they
are listed (provider and recording id) in the report for deletion there.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .db import Database, iso, parse_iso
from .security import new_id

PLAN_SCHEMA = "retention-plan.v1"
ANONYMIZED = "anonymized"


def _marks(values: Sequence[Any]) -> str:
    return ",".join("?" for _ in values)


def _due(column: str, postgres: bool) -> str:
    """``column`` at or before the cutoff, compared as times.

    Timestamps are ISO-8601 text. Comparing the text directly depends on the
    database collation (``en_US`` orders ``.`` and ``+`` differently from C),
    so both sides are parsed first."""
    if postgres:
        return f"CAST({column} AS timestamptz) <= CAST(? AS timestamptz)"
    return f"julianday({column}) <= julianday(?)"


def _ids(connection: Any, sql: str, params: Sequence[Any]) -> List[str]:
    return [row["id"] for row in connection.execute(sql, tuple(params)).fetchall()]


def _calls(connection: Any, cutoff: str, action: str, report: Dict[str, Any]) -> int:
    ids = _ids(connection, f"SELECT id FROM calls WHERE {_due('created_at', report['_pg'])}", (cutoff,))
    if not ids:
        return 0
    k = _marks(ids)
    # Call events can carry transcript fragments and provider payloads.
    connection.execute(f"DELETE FROM call_events WHERE call_id IN ({k})", tuple(ids))
    connection.execute(f"DELETE FROM crm_call_reports WHERE call_id IN ({k})", tuple(ids))
    if action == "DELETE":
        connection.execute(f"DELETE FROM call_latency WHERE call_id IN ({k})", tuple(ids))
        connection.execute(f"DELETE FROM calls WHERE id IN ({k})", tuple(ids))
    else:
        # Keep outcome, timing and latency for reporting; drop the link to
        # the person and free-text fields.
        connection.execute(
            f"UPDATE calls SET contact_id=?, recipient_id=?, provider_call_id=NULL, error_message=NULL"
            f" WHERE id IN ({k})",
            (ANONYMIZED, ANONYMIZED, *ids),
        )
    return len(ids)


def _voice_sessions(connection: Any, cutoff: str, action: str, report: Dict[str, Any]) -> int:
    ids = _ids(connection, f"SELECT id FROM voice_sessions WHERE {_due('created_at', report['_pg'])}", (cutoff,))
    if not ids:
        return 0
    s = _marks(ids)
    from .recordings import enqueue

    for row in connection.execute(
        f"SELECT tenant_id, provider, recording_sid FROM voice_sessions WHERE id IN ({s}) AND recording_sid IS NOT NULL",
        tuple(ids),
    ).fetchall():
        report["provider_recordings"].append({"provider": row["provider"], "recording_sid": row["recording_sid"]})
        enqueue(connection, row["tenant_id"], [dict(row)], "retention")
    for table in ("voice_session_events", "voice_session_instructions", "voice_session_checkpoints"):
        connection.execute(f"DELETE FROM {table} WHERE session_id IN ({s})", tuple(ids))
    if action == "DELETE":
        connection.execute(f"DELETE FROM voice_session_deliveries WHERE session_id IN ({s})", tuple(ids))
        connection.execute(f"DELETE FROM voice_sessions WHERE id IN ({s})", tuple(ids))
    else:
        connection.execute(
            "UPDATE voice_sessions SET contact_id=?, transcript='[]', session_metadata='{}',"
            f" webhook_url=NULL, recording_url=NULL, recording_sid=NULL WHERE id IN ({s})",
            (ANONYMIZED, *ids),
        )
    return len(ids)


def _webhook_events(connection: Any, cutoff: str, action: str, report: Dict[str, Any]) -> int:
    sql = f"DELETE FROM webhook_events WHERE {_due('received_at', report['_pg'])}"
    return connection.execute(sql, (cutoff,)).rowcount or 0


def _audit_logs(connection: Any, cutoff: str, action: str, report: Dict[str, Any]) -> int:
    sql = f"DELETE FROM audit_logs WHERE {_due('created_at', report['_pg'])}"
    return connection.execute(sql, (cutoff,)).rowcount or 0


# target id -> (supported actions, handler). Must match
# privacy/retention-targets.yaml (tests/test_retention.py checks it).
TARGETS: Dict[str, Tuple[Tuple[str, ...], Callable[[Any, str, str, Dict[str, Any]], int]]] = {
    "calls": (("DELETE", "ANONYMIZE"), _calls),
    "voice_sessions": (("DELETE", "ANONYMIZE"), _voice_sessions),
    "webhook_events": (("DELETE",), _webhook_events),
    "audit_logs": (("DELETE",), _audit_logs),
}


def apply_plan(db: Database, plan: Dict[str, Any], *, dry_run: bool = False) -> Dict[str, Any]:
    """Apply a ``retention-plan.v1`` document. Returns counts per target;
    with ``dry_run`` nothing is changed and nothing is logged."""
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"expected a {PLAN_SCHEMA} document")
    if plan.get("repository") not in (None, "Voxora-Studio"):
        raise ValueError(f"plan is for {plan.get('repository')!r}, not Voxora-Studio")
    results: List[Dict[str, Any]] = []
    postgres = type(db).__name__ == "PostgresDatabase"
    report: Dict[str, Any] = {"_pg": postgres, "schema": "retention-run.v1", "repository": "Voxora-Studio", "dry_run": dry_run, "results": results, "provider_recordings": []}
    for item in plan.get("items") or []:
        target, action = item.get("target"), item.get("action")
        if target not in TARGETS:
            raise ValueError(f"unknown retention target {target!r}")
        actions, handler = TARGETS[target]
        if action == "REVIEW":
            results.append({"target": target, "action": action, "rows": 0, "reason": item.get("reason")})
            continue
        if action not in actions:
            raise ValueError(f"target {target} does not support {action}")
        cutoff_dt = parse_iso(str(item.get("cutoff") or "").replace("Z", "+00:00"))
        if cutoff_dt is None:
            raise ValueError(f"target {target}: {action} needs a cutoff")
        cutoff = iso(cutoff_dt)
        with db._write() as connection:
            rows = handler(connection, cutoff, action, report)
            if dry_run:
                connection.rollback()
            else:
                connection.execute(
                    "INSERT INTO retention_runs (id, target, action, rule_id, cutoff, rows_affected, at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (new_id("ret"), target, action, item.get("rule_id"), cutoff, rows, iso()),
                )
        results.append({"target": target, "action": action, "rule_id": item.get("rule_id"), "cutoff": cutoff, "rows": rows})
    report.pop("_pg")
    return report


def main(argv: Optional[List[str]] = None) -> int:
    """``python -m voxora.retention [--dry-run] [plan.json]`` (stdin by default)."""
    import argparse

    from .config import Settings
    from .db import database_from_settings

    parser = argparse.ArgumentParser(prog="python -m voxora.retention", description=__doc__.split("\n\n")[0])
    parser.add_argument("plan", nargs="?", help="retention-plan.v1 JSON file; stdin if omitted")
    parser.add_argument("--dry-run", action="store_true", help="count rows without changing anything")
    args = parser.parse_args(argv)
    if args.plan:
        with open(args.plan, encoding="utf-8") as handle:
            text = handle.read()
    else:
        text = sys.stdin.read()
    db = database_from_settings(Settings.from_env())
    db.initialize()  # idempotent; adds retention_runs on an older database
    try:
        report = apply_plan(db, json.loads(text), dry_run=args.dry_run)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    report["at"] = datetime.now(timezone.utc).isoformat()
    json.dump(report, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
