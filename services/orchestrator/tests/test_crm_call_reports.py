"""Finished calls reach the CRM by themselves, and a CRM that is down costs
nothing but time. SQLite and PostgreSQL, with a stand-in for Squid-CRM's HTTP."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from voxora.crm.call_reports import MAX_ATTEMPTS, CrmReportWorker
from voxora.crm.http import HttpResponse
from voxora.crm.squid_crm import SquidCrmAdapter
from voxora.telephony.base import TelephonyResult

from .test_crm_deleted_contacts import (  # noqa: F401
    AUTH,
    PHONE,
    audience,
    connect,
    grant,
    live,
    person,
    run,
    session,
)


class Squid:
    """Squid-CRM's call route: knows some people and leads, or is unwell."""

    def __init__(self) -> None:
        self.people: List[str] = []
        self.leads: List[str] = []
        self.calls: List[Dict[str, Any]] = []
        self.requests: List[str] = []
        self.status: Optional[int] = None
        self.old = False

    def request(self, method: str, url: str, headers: Any, body: Any, timeout: float) -> HttpResponse:
        self.requests.append(url)
        if self.status == 0:
            raise ConnectionError("connection refused")
        if self.status:
            return HttpResponse(self.status, {}, b"{}")
        sent = json.loads(body)
        if url.endswith("/rest/notes") and self.old:
            return HttpResponse(201, {}, json.dumps({"data": {"createNote": {"id": "n"}}}).encode())
        if url.endswith("/rest/noteTargets") and self.old:
            return HttpResponse(201, {}, json.dumps({"data": {"createNoteTarget": {"id": "t"}}}).encode())
        if self.old or not url.endswith("/rest/crm/ingest/voxora/calls"):
            return HttpResponse(404, {}, b"{}")
        counts = dict.fromkeys(("applied", "updated", "unmatched", "ignored"), 0)
        if sent.get("simulated"):
            counts["ignored"] = 1
        elif sent.get("personId") in self.people or sent.get("leadId") in self.leads:
            self.calls.append(sent)
            counts["applied"] = 1
        else:
            counts["unmatched"] = 1
        return HttpResponse(200, {}, json.dumps(counts).encode())


@pytest.fixture
def squid(live: TestClient) -> Squid:  # noqa: F811
    crm = Squid()
    live.app._adapter_for = lambda connection: SquidCrmAdapter(  # type: ignore[attr-defined]
        base_url="http://127.0.0.1:3000", api_key="k", transport=crm, max_retries=0
    )
    return crm


def calls(client: TestClient) -> List[Dict[str, Any]]:
    listed = client.get("/api/v1/calls", headers=AUTH).json()["data"]
    return [client.get(f"/api/v1/calls/{item['id']}", headers=AUTH).json() for item in listed]


def due(client: TestClient) -> None:
    with client.app.state.db._write() as raw:
        raw.execute("UPDATE crm_call_reports SET next_attempt_at='2020-01-01T00:00:00+00:00' WHERE status='pending'")


def test_a_call_from_an_audience_reaches_the_crm_by_itself(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    who = str(uuid.uuid4())
    squid.people.append(who)
    run(live, audience(live, person(who))["campaign_id"])
    assert squid.requests == []  # nothing is sent while dialling
    assert live.app.state.crm_reports.run_once() == 1
    (call,) = calls(live)
    assert squid.calls == [
        {
            "callId": call["id"],
            "personId": who,
            "status": "completed",
            "disposition": "answered",
            "startedAt": call["started_at"],
            "endedAt": "2026-12-28T10:01:06+00:00",
            "durationMs": 61000,
            "direction": "outbound",
            "campaignId": call["campaign_id"],
            "simulated": False,
        }
    ]
    assert PHONE not in json.dumps(squid.calls)
    assert call["crm_report"]["status"] == "sent"
    assert live.app.state.crm_reports.run_once() == 0


def test_a_lead_is_found_by_its_id(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    lead = str(uuid.uuid4())
    squid.leads.append(lead)
    run(live, audience(live, person(lead))["campaign_id"])
    live.app.state.crm_reports.run_once()
    assert [item.get("leadId") for item in squid.calls] == [lead]


@pytest.mark.parametrize("status", [0, 401, 429, 503])
def test_a_crm_that_is_down_delays_the_report_only(live: TestClient, squid: Squid, status: int) -> None:  # noqa: F811
    connect(live)
    who = str(uuid.uuid4())
    squid.people.append(who)
    squid.status = status
    assert run(live, audience(live, person(who))["campaign_id"]) == [PHONE]
    live.app.state.crm_reports.run_once()
    (call,) = calls(live)
    assert call["status"] == "completed"
    assert (call["crm_report"]["status"], call["crm_report"]["attempts"]) == ("pending", 1)
    assert live.app.state.crm_reports.run_once() == 0  # not hammered: it waits first
    squid.status = None
    due(live)
    live.app.state.crm_reports.run_once()
    assert [item["callId"] for item in squid.calls] == [call["id"]]


def test_a_report_is_given_up_in_the_end_and_says_why(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    squid.status = 503
    run(live, audience(live, person(str(uuid.uuid4())))["campaign_id"])
    with live.app.state.db._write() as raw:
        raw.execute("UPDATE crm_call_reports SET attempts=?", (MAX_ATTEMPTS - 1,))
    live.app.state.crm_reports.run_once()
    report = calls(live)[0]["crm_report"]
    assert report["status"] == "failed" and report["last_error"]


def test_a_record_the_crm_does_not_know_is_not_retried(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    run(live, audience(live, person(str(uuid.uuid4())))["campaign_id"])
    live.app.state.crm_reports.run_once()
    assert calls(live)[0]["crm_report"]["status"] == "failed"
    assert squid.calls == []


def test_an_older_squid_crm_gets_a_note(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    squid.old = True
    run(live, audience(live, person(str(uuid.uuid4())))["campaign_id"])
    live.app.state.crm_reports.run_once()
    assert [url.rsplit("/", 1)[1] for url in squid.requests] == ["calls", "notes", "noteTargets"]
    assert calls(live)[0]["crm_report"]["status"] == "sent"


def test_practice_and_blocked_calls_are_never_reported(live: TestClient, squid: Squid) -> None:  # noqa: F811
    from voxora.telephony.mock import MockTelephonyAdapter

    connect(live)
    who, unasked = str(uuid.uuid4()), str(uuid.uuid4())
    squid.people += [who, unasked]
    mock = MockTelephonyAdapter()
    live.app.state.engine.telephony = live.app.state.engine.adapters["mock"] = mock
    # Not a dry run, but the practice carrier cannot place a call.
    imported = audience(live, person(who), {"external_contact_id": unasked, "phone": "+15551234568"})
    run(live, imported["campaign_id"])
    assert len(calls(live)) == 2
    assert all(item["crm_report"] is None for item in calls(live))
    assert {item["contact"]["phone"]: bool(item["simulated"]) for item in calls(live)}[PHONE] is True
    live.app.state.crm_reports.run_once()
    assert squid.requests == []


def test_an_unanswered_call_and_a_cancelled_one_are_reported(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    who = [str(uuid.uuid4()) for _ in range(2)]
    squid.people += who
    waiting = TelephonyResult(True, "mock", "live_x", "dialing", "", False, final=False)
    live.app.state.dialler.start_call = lambda request: TelephonyResult(
        **{**waiting.__dict__, "provider_call_id": f"live_{request.to_number}"}
    )
    campaign = audience(live, person(who[0]), person(who[1], "+15551234568"))["campaign_id"]
    run(live, campaign)
    live.app.state.crm_reports.run_once()
    assert squid.calls == []  # still ringing
    done = TelephonyResult(False, "mock", f"live_{PHONE}", "no_answer", "no_answer", False, ended_at="2026-12-28T10:00:30+00:00")
    assert live.app.state.engine.settle_provider_call(f"live_{PHONE}", done) == "settled"
    assert live.post(f"/api/v1/campaigns/{campaign}/cancel", headers=AUTH).status_code == 200
    live.app.state.crm_reports.run_once()
    assert sorted((item["personId"], item["status"]) for item in squid.calls) == sorted(
        [(who[0], "no_answer"), (who[1], "canceled")]
    )


def test_a_single_call_to_a_crm_person_is_reported(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    who = str(uuid.uuid4())
    squid.people.append(who)
    db = live.app.state.db
    db.upsert_contact("tenant-a", "squid-crm", who, {"phone": PHONE, "consent_state": "granted"})
    live.app.state.dialler.start_call = lambda request: TelephonyResult(
        True, "mock", "live_s", "dialing", "", False, final=False, started_at="2026-12-28T10:00:00+00:00"
    )
    created = session(live, who)
    assert created.status_code == 201
    db.update_call("tenant-a", created.json()["call_id"], simulated=0)  # the stand-in counts as practice
    done = TelephonyResult(True, "mock", "live_s", "completed", "answered", False, duration_ms=5000)
    live.app.state.engine.settle_provider_call("live_s", done)
    live.app.state.crm_reports.run_once()
    assert [(item["personId"], item["status"]) for item in squid.calls] == [(who, "completed")]


def test_with_two_connections_the_campaign_says_which(live: TestClient, squid: Squid) -> None:  # noqa: F811
    first, _ = connect(live), connect(live)
    who = str(uuid.uuid4())
    squid.people.append(who)
    run(live, audience(live, person(who))["campaign_id"])
    live.app.state.crm_reports.run_once()
    report = calls(live)[0]["crm_report"]
    assert report["status"] == "skipped" and "crm_connection_id" in report["last_error"]
    run(live, audience(live, person(who), crm_connection_id=first)["campaign_id"])
    live.app.state.crm_reports.run_once()
    assert len(squid.calls) == 1


def test_the_manual_route_accepts_audience_contacts(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connection, who = connect(live), str(uuid.uuid4())
    squid.people.append(who)
    run(live, audience(live, person(who))["campaign_id"])
    call = calls(live)[0]["id"]
    sent = live.post(f"/api/v1/integrations/crm/connections/{connection}/calls/{call}/activity", headers=AUTH)
    assert sent.status_code == 200, sent.text
    assert sent.json()["recorded"] is True
    assert live.app.state.crm_reports.run_once() == 0  # not sent a second time


def test_a_report_survives_a_restart_and_a_dead_sender(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    who = str(uuid.uuid4())
    squid.people.append(who)
    db = live.app.state.db
    live.app.state.dialler.start_call = lambda request: TelephonyResult(True, "mock", "x", "dialing", "", False, final=False)
    run(live, audience(live, person(who))["campaign_id"])
    db.recover_inflight()  # the process died during the call
    assert db.claim_crm_report() is not None  # and again while reporting it
    assert live.app.state.crm_reports.run_once() == 0
    due(live)
    live.app.state.crm_reports.run_once()
    assert [item["status"] for item in squid.calls] == ["failed"]


def test_recovery_fails_only_the_recipient_that_ran_out_of_attempts(live: TestClient) -> None:  # noqa: F811
    db = live.app.state.db
    live.app.state.dialler.start_call = lambda request: TelephonyResult(True, "mock", request.call_id, "dialing", "", False, final=False)
    imported = audience(live, person("a"), person("b", "+15551234568"), max_attempts=1, max_concurrency=1)
    live.post(f"/api/v1/campaigns/{imported['campaign_id']}/start", headers=AUTH)
    live.app.state.engine.run_once()
    db.recover_inflight()
    rows, _ = db.list_recipients("tenant-a", imported["campaign_id"], limit=10)
    assert sorted(row["status"] for row in rows) == ["failed", "queued"]


def test_erasure_removes_the_report(live: TestClient, squid: Squid) -> None:  # noqa: F811
    from voxora import dsr

    connect(live)
    run(live, audience(live, person(str(uuid.uuid4())))["campaign_id"])
    db = live.app.state.db
    task = {"request_id": "r", "identifiers": {"phone": PHONE}}
    dsr.erase(db, "tenant-a", task, dsr.find_contacts(db, "tenant-a", task))
    with db._read() as raw:
        assert raw.execute("SELECT * FROM crm_call_reports").fetchall() == []
    live.app.state.crm_reports.run_once()
    assert squid.requests == []


def test_the_worker_sends_on_its_own(live: TestClient, squid: Squid) -> None:  # noqa: F811
    connect(live)
    who = str(uuid.uuid4())
    squid.people.append(who)
    worker = CrmReportWorker(live.app.state.crm_reports, poll_seconds=0.05)
    worker.start()
    try:
        run(live, audience(live, person(who))["campaign_id"])
        deadline = time.time() + 10
        while not squid.calls and time.time() < deadline:
            time.sleep(0.05)
    finally:
        worker.stop()
    assert len(squid.calls) == 1 and not worker.is_alive()
