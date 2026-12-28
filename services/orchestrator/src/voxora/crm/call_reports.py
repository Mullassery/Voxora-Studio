"""Tell the CRM about finished calls, without holding up the calls.

The database queues a report in the same transaction that ends a call. This
engine sends them from its own thread: a CRM that is down delays its reports,
never a dial or a settle. Reports survive a restart and are keyed by call id,
so sending one twice changes nothing in the CRM.

Only real calls that were dialled are queued. Practice calls and people
blocked before the dial are not contact with anybody.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Dict, List, Optional

from ..contact_source import crm_source
from ..db import Database
from .base import CrmError, NotSupportedError

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 30  # about a day with the backoff in Database.finish_crm_report
_FINAL_STATUSES = {400, 404, 405, 409, 410, 422}


def call_activity(call: Dict[str, Any]) -> Dict[str, Any]:
    """What a CRM is told about a call: outcome and timing, no phone number,
    email or transcript."""
    return {
        "callId": call["id"],
        "status": call["status"],
        "disposition": call.get("disposition"),
        "startedAt": call.get("started_at"),
        "endedAt": call.get("ended_at"),
        "durationMs": call.get("duration_ms"),
        "direction": call.get("direction"),
        "campaignId": call.get("campaign_id"),
        "simulated": bool(call.get("simulated")),
    }


class CrmReportEngine:
    def __init__(self, db: Database, adapter_for: Callable[[Dict[str, Any]], Any]):
        self.db = db
        self._adapter_for = adapter_for

    def run_once(self, limit: int = 20) -> int:
        """Send up to ``limit`` due reports. Returns how many were tried."""
        done = 0
        while done < limit:
            report = self.db.claim_crm_report()
            if report is None:
                break
            done += 1
            status, error = self._send(report)
            self.db.finish_crm_report(report["call_id"], status, error, int(report["attempts"]))
        return done

    def _send(self, report: Dict[str, Any]) -> tuple[str, Optional[str]]:
        tenant_id = report["tenant_id"]
        call = self.db.get_call(tenant_id, report["call_id"])
        contact = self.db.get_contact(tenant_id, call["contact_id"]) if call else None
        if call is None or contact is None:
            return "skipped", "The call or its contact no longer exists"
        source = self.db.contact_crm_source(contact)
        if source is None:
            return "skipped", "The contact did not come from a CRM"
        connection, problem = self._connection(tenant_id, call, source)
        if connection is None:
            return "skipped", problem
        try:
            adapter = self._adapter_for(connection)
            if not adapter.capabilities().call_activity_write:
                return "skipped", "This CRM does not accept call activity"
            adapter.create_call_activity(contact["external_id"], call_activity(call))
        except NotSupportedError as error:
            return "skipped", str(error)
        except CrmError as error:
            final = error.status in _FINAL_STATUSES or int(report["attempts"]) >= MAX_ATTEMPTS
            return ("failed" if final else "pending"), str(error)
        except Exception as error:  # noqa: BLE001 - one bad report must not stop the others
            logger.exception("CRM call report failed", extra={"callId": report["call_id"]})
            return ("failed" if int(report["attempts"]) >= MAX_ATTEMPTS else "pending"), type(error).__name__
        self.db.audit(
            tenant_id,
            "crm-reports",
            "crm.call_activity",
            "call",
            call["id"],
            {"connectionId": connection["id"], "provider": connection["provider"]},
        )
        return "sent", None

    def _connection(
        self, tenant_id: str, call: Dict[str, Any], source: str
    ) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        matching: List[Dict[str, Any]] = [
            item for item in self.db.list_connections(tenant_id) if crm_source(item["provider"]) == source
        ]
        campaign = self.db.get_campaign(tenant_id, call["campaign_id"]) or {}
        chosen = campaign.get("crm_connection_id")
        if chosen:
            matching = [item for item in matching if item["id"] == chosen]
        if len(matching) == 1:
            return self.db.get_connection(tenant_id, matching[0]["id"]), None
        if not matching:
            return None, "No connection to the contact's CRM"
        return None, "Several connections to this CRM: set crm_connection_id on the campaign"


class CrmReportWorker(threading.Thread):
    def __init__(self, engine: CrmReportEngine, poll_seconds: float = 2.0):
        super().__init__(name="voxora-crm-reports", daemon=True)
        self.engine = engine
        self.poll_seconds = max(0.05, poll_seconds)
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                sent = self.engine.run_once()
            except Exception:  # noqa: BLE001 - the worker must survive a database hiccup
                logger.exception("CRM report loop error")
                sent = 0
            if not sent:
                self._stop_event.wait(self.poll_seconds)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=timeout)
