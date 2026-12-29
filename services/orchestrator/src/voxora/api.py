"""Versioned HTTP API surface. All routes are tenant-scoped."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, OrderedDict, Tuple

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from . import __version__, consent_records, dsr
from .audio_assets import AudioFileStore, AudioGenerationError, generate_asset
from .audio_batches import (
    AudioBatchEngine,
    AudioBatchWorker,
    BatchCsvError,
    batch_report_csv,
    parse_batch_csv,
)
from .campaign import CampaignEngine, CampaignError
from .config import Settings, TenantPrincipal
from .contact_source import crm_source
from .crm import build_crm_adapter, provider_catalog
from .crm.call_reports import CrmReportEngine, CrmReportWorker, call_activity
from .crm.sync import sync_connection
from .db import AUDIENCE_REFUSAL, Database, DeletedInCrm, ErasedSubject, database_from_settings, iso
from .longform import RunInFlightError, generate_long_form, retry_long_form
from .models import (
    AgentCreate,
    AiDecideRequest,
    AudienceImport,
    AudioAssetGenerate,
    AudioBatchDefaults,
    CampaignCreate,
    CampaignSyncRequest,
    ConsentUpdate,
    ContactCreate,
    ContactImport,
    CrmConnectionCreate,
    CrmSyncRequest,
    LongFormGenerate,
    MappingsUpdate,
    RecipientAdd,
    SessionInstruction,
    SttDeltas,
    SuppressionCreate,
    TurnAgentEvent,
    TurnAudioFrame,
    TurnEngineCreate,
    TurnLidReport,
    TurnProviderFailure,
    TurnSemanticReport,
    TurnTranscript,
    VariantOpsRequest,
    VoiceBoostSettingsUpdate,
    VoiceSessionCreate,
)
from .observability import configure_logging
from .security import SecretBox, safe_equal
from .seed import seed_demo
from .state import InvalidTransition
from .telephony import build_telephony_adapters, telephony_provider_status
from .tts_generation import build_tts_provider
from .voice_turn_detection import (
    AGENT_EVENT_KINDS,
    ENDPOINT_PROFILES,
    SEMANTIC_VERDICTS,
    TURN_SCHEMA_VERSION,
    TurnDetectionEngine,
    TurnDetectionError,
)
from .voice_turn_detection import (
    engine_available as turn_engine_available,
)
from .voice_turn_detection import (
    extension_version as turn_extension_version,
)
from .worker import CampaignWorker

_TURN_EVENT_BUFFER_MAX = 512
TURN_STATES = (
    "idle", "listening", "speech_detected", "in_turn", "pending_end",
    "turn_complete", "ai_thinking", "ai_speaking", "interruption_candidate",
    "interrupted", "recovering", "ended",
)
TURN_EVENT_TYPES = (
    "speech_started", "speech_ended", "endpoint_candidate", "turn_completed",
    "turn_continued", "interruption_detected", "tts_cancelled",
    "transcription_finalized", "turn_state_changed", "turn_timeout",
    "provider_failed", "recovered", "rejected",
)

logger = logging.getLogger(__name__)
SUPPORTED_CANONICAL_FIELDS = {
    "first_name",
    "last_name",
    "email",
    "phone",
    "timezone",
    "locale",
    "consent_state",
    "suppression",
    "call_activity",
}


class ApiError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "api_error", details: Optional[Any] = None):
        self.status_code = status_code
        self.message = message
        self.code = code
        self.details = details
        super().__init__(message)


def _error_body(code: str, message: str, details: Any = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def _page(items: List[Dict[str, Any]], total: int, limit: int, offset: int) -> Dict[str, Any]:
    return {
        "data": items,
        "pageInfo": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "hasNextPage": offset + len(items) < total,
        },
    }


def now_iso() -> str:
    return iso()


_MOCK_DECISION_FALLBACK = {
    "next_action": "probe",
    "question_text": "Could you tell me a bit more about that?",
    "is_complete": False,
    "evidence_updates": [],
}


def _mock_llm_decision(system_prompt: str, user_prompt: str) -> Dict[str, Any]:
    """Deterministic development decision; declared as mock in the response."""
    digest = hashlib.sha256(f"{system_prompt}:{user_prompt}".encode("utf-8")).digest()
    action = ("probe", "clarify", "challenge", "move_on", "conclude")[digest[0] % 5]
    return {
        **_MOCK_DECISION_FALLBACK,
        "next_action": action,
        "is_complete": action == "conclude",
    }


_VOICE_SESSION_TERMINAL = {"completed", "busy", "no_answer", "failed", "terminated", "canceled"}


def _provider_adapter(app: FastAPI, provider: str) -> Any:
    """The running adapter for `provider`, or None when it is not enabled.

    Checks the default adapter first so tests (and callers) that swap
    `app.state.telephony` keep working.
    """
    default = getattr(app.state, "telephony", None)
    if default is not None and getattr(default, "provider", None) == provider:
        return default
    return (getattr(app.state, "telephony_adapters", None) or {}).get(provider)


def _telephony_capabilities(settings: Any, provider: Optional[str] = None) -> Dict[str, Any]:
    """Capability honesty for the provider selected at start-up.

    Contracts advertise what the CURRENT provider + transport can do; the
    instruction contract returns provider-labeled reasons on 409 instead of
    silently dropping instructions.
    """
    provider = provider or settings.telephony_provider
    if provider == "mock":
        return {
            "provider": provider,
            "simulated": True,
            "final_on_place": True,
            "transcript": True,
            "mid_call_instructions": False,
            "dtmf": False,
            "agent_handoff": False,
            "message": "Mock adapter completes synchronously and cannot accept mid-call instructions.",
        }
    if provider == "voice-runtime":
        return {
            "provider": provider,
            "simulated": True,
            "final_on_place": True,
            "transcript": True,
            "mid_call_instructions": True,
            "dtmf": True,
            "agent_handoff": True,
            "message": (
                "Media backend with the live turn loop (M7): mid-call instructions "
                "are spoken at the next stream boundary (bridge-mode sessions: as soon "
                "as they arrive, between caller turns); STT/TTS remain deterministic "
                "simulations the Rust MediaBridge mounts behind the MediaTransport seam."
            ),
        }
    if provider == "twilio" and settings.allow_live_calls:
        return {
            "provider": provider,
            "simulated": False,
            "final_on_place": False,
            "transcript": False,
            "mid_call_instructions": False,
            "dtmf": False,
            "agent_handoff": False,
            "message": "Twilio Live: statuses settle via callbacks; mid-call instructions need Twilio's speech modification API (not wired in this slice).",
        }
    if provider == "amazon-connect" and settings.allow_live_calls:
        return {
            "provider": provider,
            "simulated": False,
            "final_on_place": False,
            "transcript": False,
            "mid_call_instructions": False,
            "dtmf": False,
            "agent_handoff": False,
            "message": (
                "Amazon Connect Live: statuses settle via EventBridge contact events; the "
                "contact flow owns the audio until the Voxora media bridge is built."
            ),
        }
    label = "Amazon Connect" if provider == "amazon-connect" else "Twilio"
    return {
        "provider": provider,
        "simulated": True,
        "final_on_place": False,
        "transcript": False,
        "mid_call_instructions": False,
        "dtmf": False,
        "agent_handoff": False,
        "message": f"Dry-run {label} contract adapter.",
    }


def _voice_session_view(
    app: FastAPI, principal: TenantPrincipal, session: Dict[str, Any]
) -> Dict[str, Any]:
    if not session:
        raise ApiError(404, "Voice session not found", "unknown_session")
    db: Database = app.state.db
    call = db.get_call(principal.tenant_id, session["call_id"]) if session["call_id"] else None
    events = db.list_voice_session_events(principal.tenant_id, session["id"])
    from .voice_boost import resolve_voice_boost_settings

    resolved_boost = resolve_voice_boost_settings(db, principal.tenant_id, session.get("voice_boost") or None)
    return {
        "session_id": session["id"],
        "external_application": session["external_application"],
        "external_session_id": session["external_session_id"],
        "status": session["status"],
        "agent_id": session["agent_id"],
        "model_profile": session["model_profile"],
        "provider": session["provider"],
        "simulated": bool(session["simulated"]),
        "transcript_available": bool(session["transcript"] or []),
        "voice_boost": resolved_boost,
        "call_id": session["call_id"],
        "call_status": call["status"] if call else None,
        "events": [
            {
                "event_id": event["id"],
                "event_type": event["event_type"],
                "event_version": event.get("event_version", "1.0"),
                "occurred_at": event["occurred_at"],
            }
            for event in events
        ],
        "webhook_url": session["webhook_url"],
        "session_metadata": session.get("session_metadata") or {},
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    configure_logging(settings.log_level)
    app.state.started_at = datetime.now(timezone.utc)
    app.state.db.initialize()
    if settings.seed_demo:
        tenants = list(dict.fromkeys(principal.tenant_id for principal in settings.api_tokens.values()))
        app.state.seed = [seed_demo(app.state.db, tenant_id) for tenant_id in tenants]
    recovered = app.state.db.recover_inflight()
    if recovered:
        logger.info("recovered incomplete work after restart", extra={"recovered": recovered})
    app.state.telephony_adapters = build_telephony_adapters(settings)
    app.state.telephony = app.state.telephony_adapters[settings.telephony_provider]
    app.state.engine = CampaignEngine(
        db=app.state.db,
        telephony=app.state.telephony,
        adapters=app.state.telephony_adapters,
        from_number=settings.outbound_from_number,
        worker_threads=settings.worker_threads,
        global_concurrency=settings.global_concurrency,
        settings=settings,
    )
    app.state.worker = None
    if settings.worker_enabled:
        worker = CampaignWorker(app.state.engine, poll_seconds=settings.worker_poll_seconds)
        worker.start()
        app.state.worker = worker
    # Reports finished calls to the CRM from its own thread, so a slow or
    # unreachable CRM never holds up dialling.
    app.state.crm_reports = CrmReportEngine(app.state.db, lambda connection: app._adapter_for(connection))  # type: ignore[attr-defined]
    app.state.crm_report_worker = None
    if settings.worker_enabled:
        crm_worker = CrmReportWorker(app.state.crm_reports)
        crm_worker.start()
        app.state.crm_report_worker = crm_worker
    # Phase E: a SEPARATE daemon loop with its own bounded claim. It never
    # shares the campaign worker's queue, threads, or the live call path.
    app.state.audio_batch_engine = AudioBatchEngine(app.state.db, settings)
    app.state.audio_batch_worker = None
    if settings.worker_enabled:
        audio_worker = AudioBatchWorker(
            app.state.audio_batch_engine,
            poll_seconds=settings.audio_batch_poll_seconds,
        )
        audio_worker.start()
        app.state.audio_batch_worker = audio_worker
    try:
        yield
    finally:
        worker = app.state.worker
        if worker:
            worker.stop()
        if app.state.crm_report_worker:
            app.state.crm_report_worker.stop()
        audio_worker = app.state.audio_batch_worker
        if audio_worker:
            audio_worker.stop()


def _principal_from_request(request: Request) -> TenantPrincipal:
    settings: Settings = request.app.state.settings
    authorization = request.headers.get("authorization") or ""
    token = ""
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    token = request.headers.get("x-api-key") or token
    if not token:
        raise HTTPException(status_code=401, detail=_error_body("unauthorized", "Missing API token"))
    for candidate, principal in settings.api_tokens.items():
        if safe_equal(token, candidate):
            request.state.principal = principal
            return principal
    raise HTTPException(status_code=401, detail=_error_body("unauthorized", "Invalid API token"))


def _require_writer(principal: TenantPrincipal) -> TenantPrincipal:
    if not principal.can_write():
        raise HTTPException(status_code=403, detail=_error_body("forbidden", "This action requires the operator role"))
    return principal


def _connection_view(connection: Dict[str, Any]) -> Dict[str, Any]:
    view = dict(connection)
    view.pop("api_key_encrypted", None)
    view.pop("webhook_secret_encrypted", None)
    view["hasApiKey"] = bool(connection.get("api_key_encrypted"))
    view["hasWebhookSecret"] = bool(connection.get("webhook_secret_encrypted"))
    return view


def create_app_from_env() -> "FastAPI":
    """Uvicorn --factory entry point that builds the app from environment."""
    from .config import Settings

    settings = Settings.from_env()
    if not settings.api_tokens:
        raise RuntimeError(
            "Refusing to start without API tokens; set VOXORA_API_TOKENS "
            "as a JSON mapping of token -> {tenant_id, role, name}."
        )
    configure_logging(settings.log_level)
    return create_app(settings)


def _urlencoded(raw: bytes) -> Dict[str, str]:
    import urllib.parse

    return {key: value for key, value in urllib.parse.parse_qsl(raw.decode("utf-8"), keep_blank_values=True)}


def _twiml_text(agent: Dict[str, Any], call: Dict[str, Any]) -> str:
    prompt = (agent or {}).get("system_prompt") or ""
    prompt = prompt.strip().replace("\n", " ")
    if not prompt:
        name = str((call or {}).get("id") or "").strip()
        prompt = f"Hello, this is a simulated Voxora outbound call ({name}). Goodbye."
    return prompt[:400]


def create_app(
    settings: Optional[Settings] = None,
    adapter_factory: Optional[Callable[[Dict[str, Any], SecretBox], Any]] = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Voxora Studio", version=__version__, lifespan=lifespan)
    # Serialises the live-loop writers of one voice session (a /turns
    # request and an instruction spoken on arrival) so an instruction is
    # never drained twice or interleaved with a transcript write.
    session_locks: Dict[str, threading.Lock] = {}
    session_locks_guard = threading.Lock()

    def _session_lock(session_id: str) -> threading.Lock:
        with session_locks_guard:
            return session_locks.setdefault(session_id, threading.Lock())

    app.state.settings = settings
    app.state.db = database_from_settings(settings)
    app.state.secret_box = SecretBox(settings.secret_key)
    app.state.started_at = None
    app.state.seed = None
    app.state.worker = None
    # Turn-detection diagnostic engines (simulate-probe surface): FIFO
    # bounded by VOXORA_TURN_DIAGNOSTICS_ENGINES, tenant-scoped.
    app.state.turn_engines = OrderedDict()
    default_factory: Callable[[Dict[str, Any], SecretBox], Any] = (
        adapter_factory or (lambda connection, secret_box: build_crm_adapter(connection, secret_box))
    )
    app.state.default_adapter_factory = default_factory
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-correlation-id"],
    )

    @app.middleware("http")
    async def correlation_id(request: Request, call_next: Callable[[Request], Any]) -> Any:
        correlation = request.headers.get("x-correlation-id") or str(uuid.uuid4())
        request.state.correlation_id = correlation
        response = await call_next(request)
        response.headers["x-correlation-id"] = correlation
        return response

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, error: ApiError) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content=_error_body(error.code, error.message, error.details))

    @app.exception_handler(DeletedInCrm)
    async def deleted_in_crm_handler(request: Request, error: DeletedInCrm) -> JSONResponse:
        return JSONResponse(
            status_code=422, content=_error_body("deleted_in_crm", "The CRM deleted this contact")
        )

    @app.exception_handler(ErasedSubject)
    async def erased_subject_handler(request: Request, error: ErasedSubject) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content=_error_body("erased_subject", "This phone or email was erased by a data-subject request"),
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, error: HTTPException) -> JSONResponse:
        detail = error.detail
        if isinstance(detail, dict) and "error" in detail:
            body = detail
        else:
            body = _error_body("http_error", str(detail))
        return JSONResponse(status_code=error.status_code, content=body)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, error: RequestValidationError) -> JSONResponse:
        failures = [
            {"path": ".".join(str(part) for part in item["loc"][1:]), "message": item["msg"]}
            for item in error.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_error_body("validation_error", "Request validation failed", failures),
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, error: Exception) -> JSONResponse:
        logger.exception("unhandled API error")
        return JSONResponse(status_code=500, content=_error_body("internal_error", "Internal server error"))

    # ---------------------------------------------------------------- health
    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "mode": "simulation",
            "liveCallsEnabled": bool(app.state.settings.allow_live_calls),
            "time": now_iso(),
        }

    @app.get(
        "/metrics",
        response_class=Response,
        responses={200: {"content": {"text/plain; version=0.0.4; charset=utf-8": {}}}},
    )
    def prometheus_metrics(principal: TenantPrincipal = Depends(_principal_from_request)) -> Response:
        """Prometheus text exposition (roadmap M4c).

        Same bearer-token auth as every other route (scrapers send the
        standard Authorization header); cross-tenant aggregates — no
        per-caller scoping, metrics are an operator surface. Latency
        quantiles come from the same call_latency rows the JSON logs
        dashboards would use.
        """
        snapshot = app.state.db.metrics_snapshot()
        lines: List[str] = []

        def family(name: str, mtype: str, help_text: str) -> None:
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} {mtype}")

        def sample(name: str, labels: str, value: Any) -> None:
            lines.append(f"{name}{labels} {value}")

        family("voxora_up", "gauge", "Whether the orchestrator answered a scrape.")
        sample("voxora_up", "", 1)
        family(
            "voxora_campaigns_total",
            "gauge",
            "Campaigns by status (current rows, not a monotonic counter).",
        )
        for status, count in sorted(snapshot["campaigns"].items()):
            sample("voxora_campaigns_total", f'{{status="{status}"}}', count)
        family("voxora_calls_total", "gauge", "Calls by status (current rows, not a monotonic counter).")
        for status, count in sorted(snapshot["calls"].items()):
            sample("voxora_calls_total", f'{{status="{status}"}}', count)
        family(
            "voxora_voice_sessions_total",
            "gauge",
            "Voice sessions by status (current rows, not a monotonic counter).",
        )
        for status, count in sorted(snapshot["voice_sessions"].items()):
            sample("voxora_voice_sessions_total", f'{{status="{status}"}}', count)
        family("voxora_queue_depth", "gauge", "Campaign recipients waiting in the dial queue.")
        sample("voxora_queue_depth", "", snapshot["queue_depth"])
        family("voxora_active_calls", "gauge", "Calls currently queued or in progress.")
        sample("voxora_active_calls", "", snapshot["active_calls"])
        family(
            "voxora_call_latency_ms",
            "gauge",
            "Per-stage call latency quantiles in milliseconds (summary-style).",
        )
        for stage, data in sorted(snapshot["latency"].items()):
            for quantile, key in (("0.5", "p50"), ("0.95", "p95")):
                if data.get(key) is not None:
                    sample("voxora_call_latency_ms", f'{{stage="{stage}",quantile="{quantile}"}}', data[key])
        lines.append("")
        return Response(
            content="\n".join(lines),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/api/v1/ready")
    def ready() -> Dict[str, Any]:
        db_ok = False
        try:
            db_ok = app.state.db.ping()
        except Exception:
            logger.exception("readiness probe failed")
        worker = app.state.worker
        return {
            "ready": db_ok,
            "database": db_ok,
            "worker": {
                "enabled": bool(app.state.settings.worker_enabled),
                "running": bool(worker and worker.is_alive()),
            },
            "telephony": app.state.telephony.status() if hasattr(app.state, "telephony") else {"provider": "pending"},
            "time": now_iso(),
        }

    # ------------------------------------------------------------ overview
    @app.get("/api/v1/overview")
    def overview(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        data = app.state.db.overview(principal.tenant_id)
        data["telephony"] = app.state.telephony.status()
        data["providers"] = telephony_provider_status(app.state.settings)
        data["mode"] = {"liveCallsEnabled": bool(app.state.settings.allow_live_calls), "simulated": True}
        return data

    # -------------------------------------------------------------- agents
    @app.post("/api/v1/agents", status_code=201)
    def create_agent(
        payload: AgentCreate, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        _require_writer(principal)
        agent = app.state.db.create_agent(principal.tenant_id, payload.model_dump())
        app.state.db.audit(principal.tenant_id, principal.name, "agent.created", "agent", agent["id"])
        return agent

    @app.get("/api/v1/agents")
    def list_agents(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {"data": app.state.db.list_agents(principal.tenant_id)}

    # ----------------------------------------------------------- campaigns
    @app.post("/api/v1/campaigns", status_code=201)
    def create_campaign(
        payload: CampaignCreate, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        _require_writer(principal)
        if not app.state.db.get_agent(principal.tenant_id, payload.agent_id):
            raise ApiError(404, "Agent not found", "agent_not_found")
        if payload.crm_connection_id:
            connection = app.state.db.get_connection(principal.tenant_id, payload.crm_connection_id)
            if not connection:
                raise ApiError(404, "CRM connection not found", "connection_not_found")
        provider = payload.telephony_provider or app.state.settings.telephony_provider
        if provider not in app.state.settings.enabled_telephony_providers:
            raise ApiError(
                422,
                f"Telephony provider '{provider}' is not enabled in this deployment",
                "provider_unavailable",
            )
        schedule = payload.schedule_at.astimezone(timezone.utc).isoformat() if payload.schedule_at else None
        campaign = app.state.db.create_campaign(
            principal.tenant_id,
            {
                **payload.model_dump(),
                "crm_connection_id": payload.crm_connection_id,
                "schedule_at": schedule,
                "status": "draft",
                "telephony_provider": provider,
            },
        )
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "campaign.created",
            "campaign",
            campaign["id"],
            {
                "dryRun": payload.dry_run,
                "maxConcurrency": payload.max_concurrency,
                "telephonyProvider": provider,
            },
        )
        return _campaign_view(app.state.db, campaign)

    @app.get("/api/v1/campaigns")
    def list_campaigns(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        status: Optional[str] = Query(default=None),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        from .state import CAMPAIGN_STATUSES

        if status and status not in CAMPAIGN_STATUSES:
            raise ApiError(422, "Unknown campaign status", "invalid_status")
        items, total = app.state.db.list_campaigns(principal.tenant_id, limit, offset, status)
        return _page([_campaign_view(app.state.db, c) for c in items], total, limit, offset)

    @app.get("/api/v1/campaigns/{campaign_id}")
    def get_campaign(
        campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        campaign = app.state.db.get_campaign(principal.tenant_id, campaign_id)
        if not campaign:
            raise ApiError(404, "Campaign not found", "campaign_not_found")
        return _campaign_view(app.state.db, campaign)

    def _transition(campaign_id: str, action: str, principal: TenantPrincipal, engine_method: str) -> Dict[str, Any]:
        _require_writer(principal)
        try:
            result = getattr(app.state.engine, engine_method)(principal.tenant_id, campaign_id)
        except KeyError:
            raise ApiError(404, "Campaign not found", "campaign_not_found") from None
        except (CampaignError, InvalidTransition) as error:
            raise ApiError(409, str(error), "invalid_transition") from None
        return result

    @app.post("/api/v1/campaigns/{campaign_id}/start")
    def start_campaign(campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return _campaign_view(app.state.db, _transition(campaign_id, "start", principal, "start"))

    @app.post("/api/v1/campaigns/{campaign_id}/pause")
    def pause_campaign(campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return _campaign_view(app.state.db, _transition(campaign_id, "pause", principal, "pause"))

    @app.post("/api/v1/campaigns/{campaign_id}/resume")
    def resume_campaign(campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return _campaign_view(app.state.db, _transition(campaign_id, "resume", principal, "resume"))

    @app.post("/api/v1/campaigns/{campaign_id}/cancel")
    def cancel_campaign(campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return _campaign_view(app.state.db, _transition(campaign_id, "cancel", principal, "cancel"))

    @app.post("/api/v1/campaigns/{campaign_id}/schedule")
    def schedule_campaign(campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return _campaign_view(app.state.db, _transition(campaign_id, "schedule", principal, "schedule"))

    @app.get("/api/v1/campaigns/{campaign_id}/validate")
    def validate_campaign(
        campaign_id: str, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        try:
            return app.state.engine.validate_recipients(principal.tenant_id, campaign_id)
        except KeyError:
            raise ApiError(404, "Campaign not found", "campaign_not_found") from None

    @app.post("/api/v1/campaigns/import-audience", status_code=201)
    def import_audience(
        payload: AudienceImport,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Import a CRM audience as a new campaign (idempotent, fail-closed consent)."""
        _require_writer(principal)
        if not app.state.db.get_agent(principal.tenant_id, payload.agent_id):
            raise ApiError(404, "Agent not found", "agent_not_found")
        if payload.crm_connection_id and not app.state.db.get_connection(
            principal.tenant_id, payload.crm_connection_id
        ):
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        campaign = app.state.db.create_campaign(
            principal.tenant_id,
            {
                "crm_connection_id": payload.crm_connection_id,
                "name": payload.campaign_name,
                "agent_id": payload.agent_id,
                "status": "draft",
                "dry_run": payload.dry_run,
                "max_concurrency": payload.max_concurrency,
                "max_attempts": payload.max_attempts,
                "audience_source": payload.source,
                "audience_id": payload.audience_id,
                "audience_version": payload.audience_version,
            },
        )
        provider = payload.source if payload.source.startswith("audience-") else f"audience-{payload.source}"
        contact_ids: List[str] = []
        rejected: List[Dict[str, Any]] = []
        seen_external: set = set()
        for item in payload.contacts:
            if item.external_contact_id in seen_external:
                rejected.append({"external_contact_id": item.external_contact_id, "reason": "duplicate_external_id"})
                continue
            seen_external.add(item.external_contact_id)
            if app.state.db.is_suppressed(principal.tenant_id, item.phone):
                rejected.append({"external_contact_id": item.external_contact_id, "reason": "suppressed_phone"})
                continue
            if app.state.db.is_erased(principal.tenant_id, email=item.email or ""):
                rejected.append({"external_contact_id": item.external_contact_id, "reason": "erased_subject"})
                continue
            if app.state.db.is_deleted_in_crm(principal.tenant_id, provider, item.external_contact_id):
                rejected.append({"external_contact_id": item.external_contact_id, "reason": "deleted_in_crm"})
                continue
            consent_state = "unknown"
            suppressed = False
            suppression_reason: Optional[str] = None
            if item.consent is not None:
                if item.consent.voice_contact_allowed:
                    consent_state = "granted"
                else:
                    consent_state = "denied"
                    suppressed = True
                    suppression_reason = AUDIENCE_REFUSAL
            first_name, _, last_name = (item.name or "").partition(" ")
            meta = dict(item.metadata)
            meta.setdefault("audience_id", payload.audience_id)
            meta.setdefault("audience_version", payload.audience_version)
            contact = app.state.db.upsert_contact(
                principal.tenant_id,
                provider,
                item.external_contact_id,
                {
                    "first_name": first_name or item.external_contact_id,
                    "last_name": last_name,
                    "phone": item.phone,
                    "email": item.email or "",
                    "timezone": item.timezone or "UTC",
                    "consent_state": consent_state,
                    "consent_source": payload.source,
                    "suppressed": suppressed,
                    "suppression_reason": suppression_reason,
                    "custom_fields": meta,
                },
                preserve_consent=True,
            )
            if suppressed:
                # Imports keep the consent already held, so a refusal has to
                # replace it, or the next import would lift the suppression
                # and leave the older permission standing.
                app.state.db.update_contact_consent(principal.tenant_id, contact["id"], "denied", payload.source)
                app.state.db.suppress_contact(principal.tenant_id, contact["id"], AUDIENCE_REFUSAL)
            contact_ids.append(contact["id"])
        counts = app.state.db.campaign_counts(principal.tenant_id, campaign["id"])
        if counts.get("recipients", 0) + len(contact_ids) > app.state.settings.max_campaign_recipients:
            raise ApiError(422, "Campaign recipient limit exceeded", "recipient_limit")
        added = app.state.db.add_recipients(principal.tenant_id, campaign["id"], contact_ids)
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "campaign.audience_imported",
            "campaign",
            campaign["id"],
            {
                "source": payload.source,
                "audience_id": payload.audience_id,
                "audience_version": payload.audience_version,
                "imported": len(contact_ids),
                "added": added,
                "rejected": rejected,
            },
        )
        return {
            "campaign_id": campaign["id"],
            "campaign_name": campaign["name"],
            "audience_id": payload.audience_id,
            "audience_version": payload.audience_version,
            "imported": len(contact_ids),
            "added": added,
            "rejected": rejected,
        }

    @app.post("/api/v1/campaigns/{campaign_id}/recipients", status_code=201)
    def add_recipients(
        campaign_id: str,
        payload: RecipientAdd,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        campaign = app.state.db.get_campaign(principal.tenant_id, campaign_id)
        if not campaign:
            raise ApiError(404, "Campaign not found", "campaign_not_found")
        counts = app.state.db.campaign_counts(principal.tenant_id, campaign_id)
        if counts.get("recipients", 0) + len(payload.contact_ids) > app.state.settings.max_campaign_recipients:
            raise ApiError(422, "Campaign recipient limit exceeded", "recipient_limit")
        added = app.state.db.add_recipients(principal.tenant_id, campaign_id, payload.contact_ids)
        app.state.db.audit(principal.tenant_id, principal.name, "campaign.recipients_added", "campaign", campaign_id, {"added": added})
        return {"added": added}

    @app.post("/api/v1/campaigns/{campaign_id}/recipients/import", status_code=201)
    def import_recipients(
        campaign_id: str,
        payload: ContactImport,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        campaign = app.state.db.get_campaign(principal.tenant_id, campaign_id)
        if not campaign:
            raise ApiError(404, "Campaign not found", "campaign_not_found")
        contact_ids: List[str] = []
        for contact in payload.contacts:
            stored = app.state.db.upsert_contact(
                principal.tenant_id,
                "local",
                str(uuid.uuid4()),
                contact.model_dump(),
                preserve_consent=False,
            )
            contact_ids.append(stored["id"])
        added = app.state.db.add_recipients(principal.tenant_id, campaign_id, contact_ids)
        app.state.db.audit(principal.tenant_id, principal.name, "campaign.contacts_imported", "campaign", campaign_id, {"imported": len(contact_ids), "added": added})
        return {"imported": len(contact_ids), "added": added}

    @app.post("/api/v1/campaigns/{campaign_id}/recipients/sync")
    def sync_campaign_recipients(
        campaign_id: str,
        payload: CampaignSyncRequest,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        campaign = app.state.db.get_campaign(principal.tenant_id, campaign_id)
        if not campaign:
            raise ApiError(404, "Campaign not found", "campaign_not_found")
        connection_id = payload.connection_id or campaign.get("crm_connection_id")
        if not connection_id:
            raise ApiError(422, "Campaign has no CRM connection", "no_crm_connection")
        result = _run_sync(jobless=True, tenant_id=principal.tenant_id, connection_id=connection_id, limit=payload.limit, max_pages=payload.max_pages, principal=principal)
        added = app.state.db.add_recipients(principal.tenant_id, campaign_id, result["contactIds"])
        app.state.db.audit(principal.tenant_id, principal.name, "campaign.recipients_synced", "campaign", campaign_id, {"imported": result["imported"], "updated": result["updated"], "added": added})
        return {**result, "addedToCampaign": added}

    # ------------------------------------------- voice sessions (external)
    def _check_session_dial(payload: VoiceSessionCreate, tenant_id: str, held: Dict[str, Any]) -> None:
        """The checks a campaign makes before every dial, for a single call:
        consent that has expired or been withdrawn, deletion in the CRM, and
        calling hours (the deployment's and the request's, both must be open)."""
        from .eligibility import evaluate

        db, settings, now = app.state.db, app.state.settings, app.state.engine.now()
        if db.is_deleted_in_crm(tenant_id, "voice-session", payload.contact.external_contact_id):
            raise DeletedInCrm()
        block = db.consent_block_for_phone(tenant_id, payload.contact.phone, now)
        if block is not None:
            raise ApiError(422, f"Call refused: {block[1]}", block[0])
        contact = {**held, "timezone": payload.contact.timezone or held.get("timezone")}
        for start, end in (
            settings.session_calling_window or (None, None),
            (payload.calling_window_start, payload.calling_window_end),
        ):
            rules = {"tenant_id": tenant_id, "calling_window_start": start, "calling_window_end": end}
            decision = evaluate(db, rules, contact, now)
            if not decision.eligible:
                raise ApiError(
                    422,
                    f"Call refused: {decision.reason}",
                    decision.code,
                    details={"retry_at": decision.retry_at} if decision.retry_at else None,
                )

    @app.post("/api/v1/voice-sessions", status_code=201)
    def create_voice_session(
        payload: VoiceSessionCreate,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Idempotent session intake; consent/suppression gates are fail-closed."""
        _require_writer(principal)
        tenant_id = principal.tenant_id
        agent_row = app.state.db.get_agent(tenant_id, payload.agent.agent_id)
        if not agent_row:
            raise ApiError(404, "Agent not found", "agent_not_found")
        if app.state.db.is_suppressed(tenant_id, payload.contact.phone):
            raise ApiError(422, "Phone number is globally suppressed", "suppressed_phone")
        consent = app.state.db.get_contact_by_phone(payload.contact.phone, tenant_id)
        if consent is None:
            consent = app.state.db.create_local_contact(
                tenant_id,
                {
                    "first_name": (payload.contact.name or "").split(" ")[0]
                    or payload.contact.external_contact_id,
                    "last_name": " ".join((payload.contact.name or "").split(" ")[1:]),
                    "phone": payload.contact.phone,
                    "consent_state": "unknown",
                },
            )
        if consent["suppressed"] or consent["consent_state"] != "granted":
            raise ApiError(
                422,
                "Call refused: no granted consent record for this phone",
                "consent_required",
            )
        existing = app.state.db.get_voice_session_by_external(
            tenant_id, payload.external_application, payload.external_session_id
        )
        if existing is not None:
            return _voice_session_view(app, principal, existing)
        # Per-session carrier (e.g. a PyInterviewBot interview over a
        # customer's Amazon Connect); None = the deployment default.
        provider = payload.telephony_provider or app.state.settings.telephony_provider
        session_adapter = _provider_adapter(app, provider)
        if session_adapter is None:
            raise ApiError(
                422,
                f"Telephony provider '{provider}' is not enabled in this deployment",
                "provider_unavailable",
            )
        if payload.agent.bridge_mode:
            # Bridge mode speaks ONLY injected instructions (the opening
            # question included). On a provider that cannot accept them the
            # candidate would be dialled into a silent call, so refuse before
            # any session/call row exists or a carrier is contacted.
            bridge_capabilities = _telephony_capabilities(app.state.settings, provider)
            if not bridge_capabilities.get("mid_call_instructions"):
                raise ApiError(
                    422,
                    (
                        f"Bridge mode needs mid-call instructions, which provider "
                        f"'{provider}' does not support yet; use voice-runtime or "
                        "omit bridge_mode."
                    ),
                    "bridge_mode_unsupported",
                    details={"provider_capabilities": bridge_capabilities},
                )
        _check_session_dial(payload, tenant_id, consent)
        from .config import LIVE_TELEPHONY_PROVIDERS

        session_live = bool(app.state.settings.allow_live_calls) and provider in LIVE_TELEPHONY_PROVIDERS
        live_agent = None
        if provider == "voice-runtime":
            # Build the agent BEFORE any session/call rows exist: an
            # unconfigured LLM must 501 without leaving zombie intake state
            # (idempotent intake would otherwise return the stuck row).
            from .voice_turn_loop import build_agent

            try:
                live_agent = build_agent(
                    app.state.settings.llm_provider,
                    agent_row.get("system_prompt", ""),
                    bridge_mode=payload.agent.bridge_mode,
                )
            except ValueError as error:
                raise ApiError(501, str(error), "llm_provider_unconfigured") from None
            assert live_agent is not None  # build_agent returns None only on 501 paths
        first_name, _, last_name = (payload.contact.name or "").partition(" ")
        contact = app.state.db.upsert_contact(
            tenant_id,
            "voice-session",
            payload.contact.external_contact_id,
            {
                "first_name": first_name or payload.contact.external_contact_id,
                "last_name": last_name,
                "phone": payload.contact.phone,
                "timezone": payload.contact.timezone or consent.get("timezone") or "UTC",
                "consent_state": consent["consent_state"],
                "consent_source": consent["consent_source"],
                "custom_fields": {
                    "external_application": payload.external_application,
                    "session_metadata": payload.session_metadata,
                },
            },
            preserve_consent=True,
        )
        session_metadata = dict(payload.session_metadata)
        session_metadata.pop("bridge_mode", None)
        if payload.agent.bridge_mode:
            session_metadata["bridge_mode"] = True
        session = app.state.db.create_voice_session(
            tenant_id,
            {
                "external_application": payload.external_application,
                "external_session_id": payload.external_session_id,
                "agent_id": payload.agent.agent_id,
                "model_profile": payload.agent.model_profile,
                "contact_id": contact["id"],
                "status": "created",
                "webhook_url": payload.webhook_url,
                "session_metadata": session_metadata,
                "provider": provider,
                "simulated": not session_live,
                "voice_boost": (
                    payload.voice_boost.model_dump(exclude_unset=True)
                    if payload.voice_boost is not None
                    else {}
                ),
            },
        )
        app.state.db.record_voice_session_event(
            tenant_id, session["id"], "voice_session.created", {"status": "created"}
        )
        call = app.state.db.create_voice_call(
            tenant_id,
            session["id"],
            contact["id"],
            app.state.settings,
            payload.agent.agent_id,
            provider=provider,
        )
        session = app.state.db.update_voice_session(tenant_id, session["id"], call_id=call["id"], status="queued")
        app.state.db.record_voice_session_event(
            tenant_id, session["id"], "voice_session.queued", {"call_id": call["id"]}
        )
        from .voice_sessions import dispatch_pending_webhooks

        dispatch_pending_webhooks(app.state.db, app.state.settings, tenant_id, session["id"])
        if provider == "voice-runtime":
            # M7 live loop: the media backend owns the call; the session
            # opens with the agent's spoken line and STAYS in flight —
            # turns advance via POST /voice-sessions/{id}/turns.
            from .voice_turn_loop import LiveTurnEngine

            assert live_agent is not None  # build_agent ran above; 501 exits before any rows exist
            app.state.db.update_call(tenant_id, call["id"], target="dialing")
            app.state.db.update_call(tenant_id, call["id"], target="in_progress")
            engine = LiveTurnEngine(app.state.db, tenant_id, session["id"], live_agent, settings=app.state.settings)
            engine.start()
            session = app.state.db.update_voice_session(tenant_id, session["id"], status="in_flight")
            app.state.db.record_voice_session_event(
                tenant_id, session["id"], "voice_session.in_flight", {"call_id": call["id"]}
            )
            dispatch_pending_webhooks(app.state.db, app.state.settings, tenant_id, session["id"])
            session = app.state.db.get_voice_session(tenant_id, session["id"]) or session
            return _voice_session_view(app, principal, session)
        from .campaign import CampaignEngine

        engine = app.state.engine
        assert isinstance(engine, CampaignEngine)
        from .telephony.base import CallRequest

        app.state.db.update_call(
            tenant_id,
            call["id"],
            target="dialing",
        )
        request = CallRequest(
            call_id=call["id"],
            campaign_id=session["id"],
            to_number=payload.contact.phone,
            # The configured caller ID belongs to the default carrier; other
            # carriers fall back to their own configured number.
            from_number=app.state.settings.outbound_from_number
            if provider == app.state.settings.telephony_provider
            else None,
            idempotency_key=call["idempotency_key"],
            attempt=1,
            dry_run=bool(call["simulated"]),
            agent={"system_prompt": agent_row.get("system_prompt", "")},
            metadata={"voice_session_id": session["id"], "external_session_id": payload.external_session_id},
        )
        result = session_adapter.start_call(request)
        app.state.db.apply_voice_session_result(principal.tenant_id, call["id"], result)
        session = app.state.db.update_voice_session(
            tenant_id,
            session["id"],
            status="dialing",
            transcript=result.transcript or [],
        )
        from .voice_sessions import settle_voice_session

        if getattr(result, "final", True):
            settle_voice_session(
                app.state.db,
                {"tenant_id": tenant_id, "id": call["id"]},
                result.disposition,
                bool(result.ok),
                {"simulated": bool(result.simulated), "transcript_available": bool(result.transcript)},
                settings=app.state.settings,
            )
            voice_session = app.state.db.get_voice_session_by_call(tenant_id, call["id"])
            if voice_session is not None:
                from .voice_sessions import dispatch_pending_webhooks

                dispatch_pending_webhooks(
                    app.state.db, app.state.settings, tenant_id, voice_session["id"]
                )
            session = app.state.db.get_voice_session(tenant_id, session["id"]) or session
        else:
            session = app.state.db.update_voice_session(
                tenant_id, session["id"], status="dialing"
            )
        return _voice_session_view(app, principal, session)

    @app.get("/api/v1/voice-sessions/{session_id}")
    def get_voice_session(
        session_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        session = app.state.db.get_voice_session(principal.tenant_id, session_id)
        if not session:
            raise ApiError(404, "Voice session not found", "unknown_session")
        return _voice_session_view(app, principal, session)

    @app.post("/api/v1/voice-sessions/{session_id}/terminate")
    def terminate_voice_session(
        session_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        session = app.state.db.get_voice_session(principal.tenant_id, session_id)
        if not session:
            raise ApiError(404, "Voice session not found", "unknown_session")
        if session["status"] in {"completed", "busy", "no_answer", "failed", "terminated"}:
            return _voice_session_view(app, principal, session)
        call = app.state.db.get_call(principal.tenant_id, session["call_id"]) if session["call_id"] else None
        provider_call_id = call.get("provider_call_id") if call else None
        canceled_via_provider = False
        if provider_call_id and call is not None and call["simulated"] == 0:
            adapter = _provider_adapter(app, call.get("provider") or "") or app.state.telephony
            canceled_via_provider = adapter.cancel_call(provider_call_id)
        disposition = "canceled" if canceled_via_provider or call else "canceled"
        from .voice_sessions import settle_voice_session

        if call is not None:
            result = app.state.db.update_call(
                principal.tenant_id,
                call["id"],
                target="canceled",
                disposition=disposition,
                ended_at=iso(),
            )
            if result:
                app.state.db.add_call_event(
                    principal.tenant_id, call["id"], "canceled", data={"by": principal.name}
                )
        if call is not None:
            settle_voice_session(app.state.db, call, "canceled", True, settings=app.state.settings)
        updated = app.state.db.update_voice_session(principal.tenant_id, session_id, status="terminated")
        session = updated or session
        app.state.db.record_voice_session_event(
            principal.tenant_id,
            session_id,
            "voice_session.terminated",
            {"by": principal.name, "canceled_via_provider": canceled_via_provider},
        )
        from .voice_sessions import dispatch_pending_webhooks

        dispatch_pending_webhooks(
            app.state.db, app.state.settings, principal.tenant_id, session_id
        )
        return _voice_session_view(app, principal, session)

    @app.get("/api/v1/voice-sessions/{session_id}/transcript")
    def get_voice_session_transcript(
        session_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        session = app.state.db.get_voice_session(principal.tenant_id, session_id)
        if not session:
            raise ApiError(404, "Voice session not found", "unknown_session")
        transcript = session["transcript"] or []
        if not transcript:
            # Transcript records exist only where the provider returned a
            # real transcript; live providers record references once wired.
            return {"session_id": session_id, "transcript_available": False, "entries": []}
        return {
            "session_id": session_id,
            "transcript_available": True,
            "entries": transcript,
        }

    @app.post("/api/v1/voice-sessions/{session_id}/instructions")
    def post_session_instruction(
        session_id: str,
        payload: SessionInstruction,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Capability-honest mid-call instructions.

        Single signed endpoint, honest about the provider matrix: providers
        that cannot inject mid-call audio reject with 409 while still
        recording the instruction for operators, never silently dropping it.
        """
        _require_writer(principal)
        session = app.state.db.get_voice_session(principal.tenant_id, session_id)
        if not session:
            raise ApiError(404, "Voice session not found", "unknown_session")
        row = app.state.db.create_session_instruction(
            principal.tenant_id,
            session_id,
            {
                "instruction_id": payload.instruction_id,
                "type": payload.type,
                "text": payload.text,
                "priority": payload.priority,
            },
        )
        capabilities = _telephony_capabilities(app.state.settings, session.get("provider"))
        if not capabilities.get("mid_call_instructions"):
            raise ApiError(
                409,
                (
                    f"Provider '{session['provider']}' does not support mid-call instruction "
                    "injection in this slice; instruction recorded, capability documented."
                ),
                "instruction_unsupported",
                details={"instruction": row, "provider_capabilities": capabilities},
            )
        from .voice_sessions import record_and_dispatch_event

        record_and_dispatch_event(
            app.state.db,
            app.state.settings,
            principal.tenant_id,
            session_id,
            "voice_session.instruction_received",
            {"instruction_id": payload.instruction_id, "type": payload.type},
        )
        spoken_ids: List[str] = []
        escalated = False
        bridge_mode = bool((session.get("session_metadata") or {}).get("bridge_mode", False))
        if bridge_mode and session.get("status") == "in_flight":
            # Bridge mode: the agent is silent and the caller is waiting for
            # the bridge's reply, so speak it now. Queuing it for the next
            # stream boundary would play it only after the caller spoke again.
            from voxora_ai import engine as ai_engine

            from .voice_turn_loop import LiveTurnEngine, VoiceTurnLoopError

            with _session_lock(session_id):
                engine = LiveTurnEngine(
                    app.state.db,
                    principal.tenant_id,
                    session_id,
                    ai_engine.SilentBridgeAgent(),  # speaks nothing; no turn runs
                    settings=app.state.settings,
                    resumed=True,
                )
                try:
                    spoken_ids = engine.speak_pending_now()
                except VoiceTurnLoopError:
                    spoken_ids = []
                escalated = engine.escalated
            if spoken_ids:
                row = {**row, "status": "spoken"}
            if escalated:
                from .voice_sessions import dispatch_pending_webhooks

                dispatch_pending_webhooks(app.state.db, app.state.settings, principal.tenant_id, session_id)
        return {
            "instruction": row,
            "provider_capabilities": capabilities,
            # A repeated POST of an already-spoken instruction reports it applied.
            "applied": payload.instruction_id in spoken_ids or row.get("status") == "spoken",
            "spoken_instruction_ids": spoken_ids,
            "escalated": escalated,
            "recorded": True,
        }

    @app.post("/api/v1/voice-sessions/{session_id}/turns")
    def run_voice_session_turn(
        session_id: str,
        payload: SttDeltas,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """One live-loop turn: caller STT deltas in, server-spoken reply out.

        The media backend (voice-runtime) drives the session; caller deltas
        are transcript hypotheses only — spoken content comes exclusively
        from the agent or the instruction store (server-authoritative TTS).
        Mid-call instructions are drained at the stream boundary and spoken
        ahead of the agent reply.
        """
        _require_writer(principal)
        tenant_id = principal.tenant_id
        session = app.state.db.get_voice_session(tenant_id, session_id)
        if not session:
            raise ApiError(404, "Voice session not found", "unknown_session")
        session_provider = session.get("provider") or app.state.settings.telephony_provider
        if session_provider != "voice-runtime":
            raise ApiError(
                409,
                (
                    f"Provider '{session_provider}' does not drive the live "
                    "turn loop; only the media backend (voice-runtime) does."
                ),
                "turn_loop_unsupported",
                details={
                    "provider_capabilities": _telephony_capabilities(app.state.settings, session_provider)
                },
            )
        if session["status"] in {"completed", "busy", "no_answer", "failed", "terminated"}:
            raise ApiError(409, "The live session is no longer active", "session_not_active")
        agent_row = app.state.db.get_agent(tenant_id, session["agent_id"])
        if not agent_row:
            raise ApiError(404, "Agent not found", "agent_not_found")
        from .voice_turn_loop import (
            TURN_COMPLETED_EVENT,
            LiveTurnEngine,
            VoiceTurnLoopError,
            build_agent,
        )

        bridge_mode = bool((session.get("session_metadata") or {}).get("bridge_mode", False))
        try:
            live_agent = build_agent(
                app.state.settings.llm_provider,
                agent_row.get("system_prompt", ""),
                bridge_mode=bridge_mode,
            )
        except ValueError as error:
            raise ApiError(501, str(error), "llm_provider_unconfigured") from None
        completed_turns = sum(
            1
            for event in app.state.db.list_voice_session_events(tenant_id, session_id)
            if event["event_type"] == TURN_COMPLETED_EVENT
        )
        engine = LiveTurnEngine(
            app.state.db,
            tenant_id,
            session_id,
            live_agent,
            settings=app.state.settings,
            completed_turns=completed_turns,
            resumed=session["status"] == "in_flight",
            agent_state=(session.get("session_metadata") or {}).get("agent_state"),
        )
        with _session_lock(session_id):
            if session["status"] in {"created", "queued"}:
                engine.start()
            for delta in payload.deltas:
                engine.ingest_delta(delta)
            if payload.dtmf:
                engine.ingest_dtmf(payload.dtmf)
            try:
                result = engine.finish_stream()
            except VoiceTurnLoopError as error:
                raise ApiError(409, str(error), "session_not_active") from None
        if result.ended or result.terminated is not None:
            from .voice_sessions import dispatch_pending_webhooks

            dispatch_pending_webhooks(app.state.db, app.state.settings, tenant_id, session_id)
        session = app.state.db.get_voice_session(tenant_id, session_id) or session
        return {
            "turn": {
                "turn_index": result.turn_index,
                "user_text": result.user_text,
                "spoken_segments": result.spoken_segments,
                "instruction_ids": result.instruction_ids,
                "ended": result.ended,
                "terminated": result.terminated,
                "latency_ms": result.latency_ms,
                "dtmf": result.dtmf,
                "escalated": result.escalated,
            },
            "session": _voice_session_view(app, principal, session),
        }

    @app.get("/api/v1/voice/providers")
    def voice_provider_routing_status(
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """STT/TTS routing table status (roadmap M7/P7).

        Every (provider, modality, language) combination without a dated,
        provenanced verified-quirks entry is labeled UNVERIFIED and reports
        `attemptable: false` — unverified combinations are never silently
        attempted. The registry starts empty by design.
        """
        from .voice_providers import provider_status, routing_table_from_settings

        settings: Settings = app.state.settings
        configured = bool(settings.voice_provider_adapters or settings.voice_provider_chains)
        try:
            status = provider_status(routing_table_from_settings(settings))
        except ValueError as error:
            raise ApiError(500, f"voice provider routing config invalid: {error}", "routing_config_invalid") from None
        return {"configured": configured, **status}

    # ------------------------------------------- voice boost settings (M9)
    @app.get("/api/v1/voice/boost/settings")
    def get_voice_boost_settings(
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Resolved global Voice Boost defaults for the tenant.

        Seeds the builtin CLEAR/enabled row once for a fresh tenant. The DSP
        executes inside the Rust media engine; live-call application waits on
        the M7 media transport (no claim that live calls are enhanced today).
        """
        from .voice_boost import resolve_voice_boost_settings

        return resolve_voice_boost_settings(app.state.db, principal.tenant_id, None)

    @app.put("/api/v1/voice/boost/settings")
    def put_voice_boost_settings(
        payload: VoiceBoostSettingsUpdate,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        stored = app.state.db.put_voice_boost_settings(
            principal.tenant_id,
            payload.profile,
            payload.overrides.resolved(),
            enabled=payload.enabled,
        )
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "voice_boost.settings_updated",
            "voice_boost_settings",
            principal.tenant_id,
            {"profile": stored["profile"], "enabled": stored["enabled"]},
        )
        return {
            "profile": stored["profile"],
            "overrides": stored.get("config") or {},
            "enabled": bool(stored.get("enabled", True)),
        }

    # --------------------------------- audio generation assets (M10 Phase B)
    @app.post("/api/v1/audio-assets/generate", status_code=201)
    def generate_audio_asset(
        payload: AudioAssetGenerate,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Generate one audio asset (operator surface; never the call loop).

        Unconfigured provider → 501; provider refusal → 502 with a sanitized
        detail (provider messages never reach clients, keys never leak).
        """
        _require_writer(principal)
        try:
            asset = generate_asset(
                app.state.db,
                app.state.settings,
                principal.tenant_id,
                principal.name,
                payload.model_dump(),
            )
        except ValueError as error:
            raise ApiError(501, str(error), "audio_provider_unconfigured") from None
        except AudioGenerationError as error:
            raise ApiError(502, error.detail, "audio_provider_failed") from None
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "audio.asset_generated",
            "audio_asset",
            asset["id"],
            {"provider": asset["provider"], "voice": asset["voice"], "format": asset["format"]},
        )
        return asset

    @app.post("/api/v1/audio-assets/generate-long", status_code=201)
    def generate_audio_asset_long(
        payload: LongFormGenerate,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Long-form generation (M10 Phase D): chunked, assembled, honest.

        201 even on partial chunk failure — the body carries `processing`
        status and the failed chunk; retry-failed completes the run.
        """
        _require_writer(principal)
        try:
            # Build the provider at the edge: unconfigured → 501, matching
            # the single-request generate route's contract.
            provider = build_tts_provider(app.state.settings)
        except ValueError as error:
            raise ApiError(501, str(error), "audio_provider_unconfigured") from None
        try:
            asset = generate_long_form(
                app.state.db,
                app.state.settings,
                principal.tenant_id,
                principal.name,
                payload.model_dump(),
                provider=provider,
            )
        except ValueError as error:
            raise ApiError(422, str(error), "longform_invalid") from None
        return asset

    @app.post("/api/v1/audio-assets/{asset_id}/retry-failed")
    def retry_audio_asset_failed(
        asset_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Retry ONLY failed chunks of a long-form run (M10 Phase D)."""
        _require_writer(principal)
        asset = app.state.db.get_audio_asset(principal.tenant_id, asset_id)
        if asset is None:
            raise ApiError(404, "audio asset not found", "not_found")
        try:
            provider = build_tts_provider(app.state.settings)
        except ValueError as error:
            raise ApiError(501, str(error), "audio_provider_unconfigured") from None
        try:
            return retry_long_form(
                app.state.db,
                app.state.settings,
                principal.tenant_id,
                principal.name,
                asset,
                provider=provider,
            )
        except RunInFlightError as error:
            raise ApiError(409, str(error), "run_in_flight") from None
        except ValueError as error:
            raise ApiError(409, str(error), "longform_invalid") from None

    @app.get("/api/v1/audio-assets")
    def list_audio_assets(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        search: Optional[str] = Query(default=None, max_length=120),
        status: Optional[str] = Query(default=None, max_length=40),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        items, total = app.state.db.list_audio_assets(
            principal.tenant_id, limit, offset, search, status
        )
        return _page(items, total, limit, offset)

    @app.get("/api/v1/audio-assets/{asset_id}")
    def get_audio_asset(
        asset_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        asset = app.state.db.get_audio_asset(principal.tenant_id, asset_id)
        if asset is None:
            raise ApiError(404, "audio asset not found", "not_found")
        return asset

    @app.get("/api/v1/audio-assets/{asset_id}/download")
    def download_audio_asset(
        asset_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Response:
        asset = app.state.db.get_audio_asset(principal.tenant_id, asset_id)
        if asset is None:
            raise ApiError(404, "audio asset not found", "not_found")
        if asset["status"] == "processing":
            raise ApiError(409, "audio asset is still processing", "still_processing")
        store = AudioFileStore(app.state.settings.audio_storage_path)
        path = store.path_for(principal.tenant_id, asset_id, asset["format"])
        if not path.exists():
            raise ApiError(404, "audio asset file missing", "file_missing")
        content_type, disposition = store.download_headers(asset["title"], asset["format"])
        return Response(
            content=path.read_bytes(),
            media_type=content_type,
            headers={"Content-Disposition": disposition},
        )

    @app.delete("/api/v1/audio-assets/{asset_id}")
    def delete_audio_asset(
        asset_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        asset = app.state.db.get_audio_asset(principal.tenant_id, asset_id)
        if asset is None or not app.state.db.delete_audio_asset(
            principal.tenant_id, asset_id
        ):
            raise ApiError(404, "audio asset not found", "not_found")
        store = AudioFileStore(app.state.settings.audio_storage_path)
        store.delete(store.path_for(principal.tenant_id, asset_id, asset["format"]))
        for chunk_file in (store.root / principal.tenant_id).glob(f"{asset_id}_chunk_*"):
            store.delete(chunk_file)
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "audio.asset_deleted",
            "audio_asset",
            asset_id,
            {"title": asset["title"]},
        )
        return {"deleted": True, "id": asset_id}

    @app.post("/api/v1/audio-assets/{asset_id}/variants", status_code=201)
    def create_audio_variant(
        asset_id: str,
        payload: VariantOpsRequest,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Derive a non-destructive variant (M10 Phase C).

        ValueError from the engine → 422 `variant_invalid`; RuntimeError
        (engine unavailable) → 503 `audio_engine_unavailable`. The parent is
        only ever read.
        """
        _require_writer(principal)
        parent = app.state.db.get_audio_asset(principal.tenant_id, asset_id)
        if parent is None:
            raise ApiError(404, "audio asset not found", "not_found")
        if parent["status"] != "ready":
            raise ApiError(422, "asset is not ready for variant processing", "variant_invalid")
        from .variants import create_variant

        ops = [op.model_dump(exclude_none=True) for op in payload.ops]
        try:
            variant = create_variant(
                app.state.db,
                app.state.settings,
                principal.tenant_id,
                principal.name,
                parent,
                ops,
            )
        except ValueError as error:
            raise ApiError(422, str(error), "variant_invalid") from None
        except RuntimeError as error:
            raise ApiError(503, str(error), "audio_engine_unavailable") from None
        return variant

    @app.get("/api/v1/audio-assets/{asset_id}/variants")
    def list_audio_variants(
        asset_id: str,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        if app.state.db.get_audio_asset(principal.tenant_id, asset_id) is None:
            raise ApiError(404, "audio asset not found", "not_found")
        items = app.state.db.list_audio_asset_variants(principal.tenant_id, asset_id)
        total = len(items)
        window = items[offset : offset + limit]
        return _page(window, total, limit, offset)

    @app.get("/api/v1/audio/providers")
    def audio_provider_status(
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Capability-honest TTS provider status, mirroring voice_providers."""
        settings: Settings = app.state.settings
        try:
            provider = build_tts_provider(settings)
            status = provider.status()
        except ValueError as error:
            status = {
                "configured": False,
                "live": False,
                "simulated": False,
                "detail": str(error),
            }
        return {"configured_provider": settings.audio_tts_provider, **status}

    # --------------------------------------- audio CSV batches (M10 Phase E)
    def _batch_defaults(raw: str) -> Dict[str, Any]:
        try:
            return AudioBatchDefaults.model_validate_json(raw or "{}").model_dump()
        except ValidationError as error:
            raise ApiError(
                422,
                "invalid batch defaults",
                "batch_defaults_invalid",
                [str(item.get("msg", "invalid")) for item in error.errors()],
            ) from None

    def _require_audio_provider_configured() -> None:
        try:
            build_tts_provider(app.state.settings)
        except ValueError as error:
            raise ApiError(501, str(error), "audio_provider_unconfigured") from None

    @app.post("/api/v1/audio/batches/preview")
    async def preview_audio_batch(
        file: UploadFile = File(...),
        defaults: str = Form("{}"),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Validate a CSV and return a row-level preview without queuing work."""
        parsed = _batch_defaults(defaults)
        try:
            result = parse_batch_csv(
                await file.read(), parsed, settings.audio_batch_max_records
            )
        except BatchCsvError as error:
            raise ApiError(422, str(error), "batch_csv_invalid") from None
        return {
            "filename": file.filename or "batch.csv",
            "columns": result["columns"],
            "rowCount": result["rowCount"],
            "validCount": result["validCount"],
            "errors": result["errors"],
            "preview": result["preview"],
        }

    @app.post("/api/v1/audio/batches", status_code=201)
    async def create_audio_batch(
        file: UploadFile = File(...),
        defaults: str = Form("{}"),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Queue one CSV batch; the audio worker processes it in the background."""
        _require_writer(principal)
        _require_audio_provider_configured()
        parsed = _batch_defaults(defaults)
        try:
            result = parse_batch_csv(
                await file.read(), parsed, settings.audio_batch_max_records
            )
        except BatchCsvError as error:
            raise ApiError(422, str(error), "batch_csv_invalid") from None
        job = app.state.db.create_audio_batch(
            principal.tenant_id,
            file.filename or "batch.csv",
            parsed,
            result["records"],
        )
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "audio.batch_created",
            "audio_batch",
            job["id"],
            {"total": job["total"], "filename": job["filename"]},
        )
        return job

    @app.get("/api/v1/audio/batches")
    def list_audio_batches(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        items, total = app.state.db.list_audio_batches(principal.tenant_id, limit, offset)
        return _page(items, total, limit, offset)

    @app.get("/api/v1/audio/batches/{batch_id}")
    def get_audio_batch(
        batch_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        job = app.state.db.get_audio_batch(principal.tenant_id, batch_id)
        if job is None:
            raise ApiError(404, "audio batch not found", "not_found")
        return job

    @app.post("/api/v1/audio/batches/process")
    def process_audio_batch_now(
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Run ONE bounded claim cycle on demand (used by the Processing view).

        This uses the dedicated audio engine — never the campaign/call worker —
        and returns immediately after the bounded cycle, not after the batch.
        """
        _require_writer(principal)
        _require_audio_provider_configured()
        processed = app.state.audio_batch_engine.run_once()
        return {"processed": processed, "claimSize": settings.audio_batch_claim_size}

    @app.post("/api/v1/audio/batches/{batch_id}/retry-failed")
    def retry_audio_batch_failed(
        batch_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Requeue FAILED records only; ready records are never regenerated."""
        _require_writer(principal)
        _require_audio_provider_configured()
        retried = app.state.db.retry_failed_audio_batch_items(principal.tenant_id, batch_id)
        if retried is None:
            raise ApiError(404, "audio batch not found", "not_found")
        count, job = retried
        if count == 0:
            raise ApiError(409, "audio batch has no failed records", "batch_no_failed_items")
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "audio.batch_retried",
            "audio_batch",
            batch_id,
            {"retried": count},
        )
        return job

    @app.get("/api/v1/audio/batches/{batch_id}/report")
    def download_audio_batch_report(
        batch_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Response:
        job = app.state.db.get_audio_batch(principal.tenant_id, batch_id)
        if job is None:
            raise ApiError(404, "audio batch not found", "not_found")
        return Response(
            content=batch_report_csv(job),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="batch-{batch_id}.csv"'},
        )

    # ------------------------------------------------------------- contacts
    @app.get("/api/v1/contacts")
    def list_contacts(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        search: Optional[str] = Query(default=None, max_length=120),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        items, total = app.state.db.list_contacts(principal.tenant_id, limit, offset, search)
        return _page(items, total, limit, offset)

    @app.post("/api/v1/contacts", status_code=201)
    def create_contact(
        payload: ContactCreate, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        _require_writer(principal)
        contact = app.state.db.create_local_contact(principal.tenant_id, payload.model_dump())
        app.state.db.audit(principal.tenant_id, principal.name, "contact.created", "contact", contact["id"])
        return contact

    @app.get("/api/v1/contacts/{contact_id}")
    def get_contact(contact_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        contact = app.state.db.get_contact(principal.tenant_id, contact_id)
        if not contact:
            raise ApiError(404, "Contact not found", "contact_not_found")
        return contact

    @app.patch("/api/v1/contacts/{contact_id}/consent")
    def update_consent(
        contact_id: str,
        payload: ConsentUpdate,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        contact = app.state.db.update_contact_consent(principal.tenant_id, contact_id, payload.state, payload.source)
        if not contact:
            raise ApiError(404, "Contact not found", "contact_not_found")
        app.state.db.audit(principal.tenant_id, principal.name, "contact.consent_updated", "contact", contact_id, {"state": payload.state, "source": payload.source})
        return contact

    @app.post("/api/v1/contacts/{contact_id}/consent/records")
    def put_consent_record(
        contact_id: str,
        payload: Dict[str, Any],
        response: Response,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Store a consent.v1 record from the CMP. 201 applied, 200 duplicate,
        409 stale revision, 422 invalid record."""
        _require_writer(principal)
        if not app.state.db.get_contact(principal.tenant_id, contact_id):
            raise ApiError(404, "Contact not found", "contact_not_found")
        try:
            outcome = consent_records.apply_record(app.state.db, principal.tenant_id, contact_id, payload)
        except consent_records.InvalidConsentRecord as exc:
            raise ApiError(422, f"Invalid consent.v1 record: {exc}", "invalid_consent_record") from exc
        if outcome["result"] == "stale":
            raise ApiError(409, f"Stale consent revision; revision {outcome['consentRevision']} is held", "stale_consent_revision")
        app.state.db.audit(
            principal.tenant_id, principal.name, "contact.consent_record", "contact", contact_id,
            {"result": outcome["result"], "revision": outcome["consentRevision"], "state": outcome["consentState"]},
        )
        response.status_code = 201 if outcome["result"] == "applied" else 200
        return outcome

    @app.get("/api/v1/contacts/{contact_id}/consent/records")
    def list_consent_records(contact_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        if not app.state.db.get_contact(principal.tenant_id, contact_id):
            raise ApiError(404, "Contact not found", "contact_not_found")
        return {"data": app.state.db.consent_record_history(principal.tenant_id, contact_id)}

    # ------------------------------------------------- data-subject requests
    @app.post("/api/v1/dsr/tasks")
    async def dsr_task(request: Request, tenant_id: str) -> Dict[str, Any]:
        """One PyDSR dsr-task.v1 task, signed with VOXORA_DSR_SECRET. Not behind
        the API token: the signature is the authentication."""
        secret = app.state.settings.dsr_secret
        if not secret:
            raise ApiError(503, "VOXORA_DSR_SECRET is not set", "dsr_disabled")
        body = await request.body()
        if not dsr.verify_signature(secret.encode(), request.headers.get(dsr.SIGNATURE_HEADER, ""), body):
            raise ApiError(401, "Invalid or stale DSR signature", "dsr_signature")
        try:
            task = json.loads(body)
        except ValueError as exc:
            raise ApiError(422, "Body is not JSON", "invalid_dsr_task") from exc
        if not isinstance(task, dict) or task.get("schema") != "dsr-task.v1":
            raise ApiError(422, "Expected a dsr-task.v1 task", "invalid_dsr_task")
        if not app.state.db.tenant_exists(tenant_id):
            raise ApiError(404, "Tenant not found", "tenant_not_found")
        answer, contacts = await asyncio.to_thread(dsr.handle, app.state.db, tenant_id, task)
        dsr.log(app.state.db, tenant_id, task, answer, contacts)
        app.state.db.audit(
            tenant_id, "pydsr", "dsr.task", "dsr_request", str(task.get("request_id") or ""),
            {"type": task.get("request_type"), "outcome": answer["outcome"], "detail": answer.get("detail"), "contacts": contacts},
        )
        return answer

    # ---------------------------------------------------------- suppression
    @app.get("/api/v1/suppression")
    def list_suppression(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {"data": app.state.db.list_suppression(principal.tenant_id)}

    @app.post("/api/v1/suppression", status_code=201)
    def add_suppression(
        payload: SuppressionCreate, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        _require_writer(principal)
        row = app.state.db.add_suppression(principal.tenant_id, payload.phone, payload.reason)
        app.state.db.audit(principal.tenant_id, principal.name, "suppression.added", "suppression", row["id"], {"phone": payload.phone[:6] + "***"})
        return row

    @app.delete("/api/v1/suppression/{phone}")
    def delete_suppression(phone: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        _require_writer(principal)
        from .models import normalize_phone

        if not app.state.db.delete_suppression(principal.tenant_id, normalize_phone(phone)):
            raise ApiError(404, "Suppression entry not found", "suppression_not_found")
        app.state.db.audit(principal.tenant_id, principal.name, "suppression.removed", "suppression", None, {"phone": phone[:6] + "***"})
        return {"deleted": True}

    # ---------------------------------------------------------------- calls
    @app.get("/api/v1/calls")
    def list_calls(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        campaign_id: Optional[str] = Query(default=None),
        status: Optional[str] = Query(default=None, alias="status"),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        from .state import CALL_STATUSES

        if status and status not in CALL_STATUSES:
            raise ApiError(422, "Unknown call status", "invalid_status")
        items, total = app.state.db.list_calls(principal.tenant_id, limit, offset, campaign_id, status)
        return _page(items, total, limit, offset)

    @app.get("/api/v1/calls/{call_id}")
    def get_call(call_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        call = app.state.db.get_call_detail(principal.tenant_id, call_id)
        if not call:
            raise ApiError(404, "Call not found", "call_not_found")
        return call

    @app.post("/api/v1/calls/{call_id}/cancel")
    def cancel_call(call_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        _require_writer(principal)
        call = app.state.db.get_call(principal.tenant_id, call_id)
        if not call:
            raise ApiError(404, "Call not found", "call_not_found")
        try:
            app.state.db.update_call(principal.tenant_id, call_id, target="canceled", ended_at=now_iso())
        except InvalidTransition as error:
            raise ApiError(409, str(error), "invalid_transition") from None
        app.state.db.add_call_event(principal.tenant_id, call_id, "canceled", now_iso(), {"actor": principal.name})
        app.state.db.audit(principal.tenant_id, principal.name, "call.canceled", "call", call_id)
        return app.state.db.get_call_detail(principal.tenant_id, call_id)

    # -------------------------------------------------------- AI model router
    @app.post("/api/v1/ai/decide")
    def ai_decide(
        payload: AiDecideRequest,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """One-shot model decision through Voxora's LLM router.

        The calling application keeps its methodology; Voxora owns the
        OpenRouter key, model selection, routing, and usage/billing capture
        (honest zeros when the provider supplies no cost). 501 when the
        configured provider cannot serve text decisions.
        """
        _require_writer(principal)
        settings: Settings = app.state.settings
        from .model_profiles import (
            DEFAULT_MODEL_PROFILE,
            UnknownModelProfileError,
            resolve_model_profile,
        )

        profile_name = payload.model_profile or DEFAULT_MODEL_PROFILE
        try:
            resolved = resolve_model_profile(app.state.db, principal.tenant_id, profile_name, "analyze")
        except UnknownModelProfileError as error:
            raise ApiError(
                501,
                str(error),
                "model_profile_unknown",
                details={"configured": error.configured, "task": error.task},
            ) from None
        if settings.llm_provider == "openrouter":
            from voxora_ai.openrouter import OpenRouterError, OpenRouterLLM

            try:
                llm = OpenRouterLLM(model=resolved["model"])
                decision = llm.decide(payload.system_prompt, payload.user_prompt)
            except ValueError as error:
                raise ApiError(501, str(error), "llm_provider_unconfigured") from None
            except OpenRouterError as error:
                raise ApiError(503, str(error), "llm_unavailable") from None
        else:
            llm = None
            decision = _mock_llm_decision(payload.system_prompt, payload.user_prompt)
        recorded_usage = llm.usage_report() if llm is not None else {
            "prompt_tokens": 0.0,
            "completion_tokens": 0.0,
            "total_tokens": 0.0,
            "cost_usd": 0.0,
        }
        app.state.db.record_ai_usage(
            principal.tenant_id,
            profile=resolved["profile"],
            task="analyze",
            model=resolved["model"],
            provider=settings.llm_provider,
            prompt_tokens=float(recorded_usage.get("prompt_tokens") or 0.0),
            completion_tokens=float(recorded_usage.get("completion_tokens") or 0.0),
            total_tokens=float(recorded_usage.get("total_tokens") or 0.0),
            cost_usd=float(recorded_usage.get("cost_usd") or 0.0),
        )
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "ai.decide",
            "llm",
            None,
            {
                "provider": settings.llm_provider,
                "model_profile": resolved["profile"],
                "task": "analyze",
                "model": resolved["model"],
                "source": "voxora" if llm is not None else "mock-llm",
            },
        )
        response: Dict[str, Any] = {
            "decision": decision,
            "source": "openrouter" if llm is not None else "mock-llm",
            "profile": resolved["profile"],
            "task": "analyze",
            "model": resolved["model"],
            "recorded_usage": recorded_usage,
        }
        return response

    # -------------------------------------------------------- telephony info
    @app.get("/api/v1/telephony/providers")
    def telephony_providers(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {
            "data": telephony_provider_status(app.state.settings),
            "active": app.state.settings.telephony_provider,
            "default": app.state.settings.telephony_provider,
            "liveCallsEnabled": bool(app.state.settings.allow_live_calls),
        }

    # --------------------------------------------- turn detection diagnostics
    # Every feature of the Rust turn-detection engine (crates/voice-runtime
    # controller.rs) maps onto an endpoint here. The engines are
    # simulation probes: one per session, tenant-scoped, bounded by
    # VOXORA_TURN_DIAGNOSTICS_ENGINES; the event batches are the canonical
    # `td_events.rs` schema (snake_case) passed through verbatim.

    def turn_engine_registry() -> OrderedDict[str, Dict[str, Any]]:
        return app.state.turn_engines

    def _turn_engine_or_404(engine_id: str) -> Tuple[TurnDetectionEngine, Dict[str, Any]]:
        engine_record = turn_engine_registry().get(engine_id)
        if engine_record is None:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        return engine_record["engine"], engine_record

    def _turn_engine_for_tenant_or_404(engine_id: str, tenant_id: str) -> Tuple[TurnDetectionEngine, Dict[str, Any]]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        return engine, record

    def _turn_timestamp(payload_timestamp: Optional[int], record: Dict[str, Any]) -> int:
        # The engine never reads clocks: sessions start at 0 and callers
        # advance transport time. A null timestamp continues the session
        # clock at 20ms cadence per engine call.
        if payload_timestamp is not None:
            return int(payload_timestamp)
        record["auto_ts"] = int(record.get("auto_ts", 0)) + 20
        return int(record["auto_ts"])

    def _turn_events_response(
        record: Dict[str, Any], events: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        # Retain a bounded diagnostics window (newest last) for the replay
        # endpoint and the console turn timeline.
        buffer: List[Dict[str, Any]] = record["events"]
        if events:
            buffer.extend(events)
            del buffer[:-_TURN_EVENT_BUFFER_MAX]
        return {"events": events, "snapshot": record["engine"].snapshot()}

    @app.get("/api/v1/voice/turn/config")
    def turn_config(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        settings: Settings = app.state.settings
        return {
            "engineAvailable": turn_engine_available(),
            "engineVersion": turn_extension_version(),
            "profile": settings.turn_endpoint_profile,
            "semanticEnabled": settings.turn_semantic_enabled,
            "wordGateMinWords": settings.turn_word_gate_min_words,
            "schemaVersion": TURN_SCHEMA_VERSION,
            "states": list(TURN_STATES),
            "eventTypes": list(TURN_EVENT_TYPES),
            "profiles": list(ENDPOINT_PROFILES),
            "agentEventKinds": list(AGENT_EVENT_KINDS),
            "semanticVerdicts": list(SEMANTIC_VERDICTS),
            "activeEngines": len(turn_engine_registry()),
            "engineCapacity": settings.turn_diagnostics_engines,
        }

    @app.post("/api/v1/voice/turn/engines", status_code=201)
    def create_turn_engine(
        payload: TurnEngineCreate, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        _require_writer(principal)
        settings: Settings = app.state.settings
        if not turn_engine_available():
            raise ApiError(
                503,
                "voxora_voice_runtime is not installed; build it with "
                "`make py-voice` or `pip install -e crates/voice-runtime`.",
                "turn_engine_unavailable",
            )
        registry = turn_engine_registry()
        while len(registry) >= settings.turn_diagnostics_engines:
            # FIFO eviction: the oldest diagnostic engine is retired.
            _, evicted = next(iter(registry.items()))
            with suppress(TurnDetectionError):
                # Already ended evictions are inert and harmless.
                evicted["engine"].end_call(evicted.get("auto_ts", 0))
            registry.pop(next(iter(registry.keys())))
        profile = payload.profile or settings.turn_endpoint_profile
        try:
            engine: TurnDetectionEngine = TurnDetectionEngine(
                call_id=payload.call_id,
                profile=profile,
                semantic_enabled=(
                    payload.semantic_enabled
                    if payload.semantic_enabled is not None
                    else settings.turn_semantic_enabled
                ),
                word_gate_min_words=(
                    payload.word_gate_min_words
                    if payload.word_gate_min_words is not None
                    else settings.turn_word_gate_min_words
                ),
            )
        except TurnDetectionError as error:
            raise ApiError(400, str(error), "turn_engine_invalid") from None
        engine_id = str(uuid.uuid4())
        record: Dict[str, Any] = {
            "engine": engine,
            "engine_id": engine_id,
            "tenant_id": principal.tenant_id,
            "call_id": payload.call_id,
            "profile": profile,
            "created_at": now_iso(),
            "auto_ts": 0,
            "events": [],
        }
        registry[engine_id] = record
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "voice.turn_engine_created",
            "turn_engine",
            engine_id,
            {"profile": profile},
        )
        return {"id": engine_id, **record["engine"].snapshot(), "createdAt": record["created_at"]}

    @app.get("/api/v1/voice/turn/engines")
    def list_turn_engines(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        registry = turn_engine_registry()
        return {
            "data": [
                {
                    "id": engine_id,
                    "callId": record["call_id"],
                    "profile": record["profile"],
                    "createdAt": record["created_at"],
                    **record["engine"].snapshot(),
                }
                for engine_id, record in registry.items()
                if record["tenant_id"] == principal.tenant_id
            ]
        }

    @app.get("/api/v1/voice/turn/engines/{engine_id}")
    def get_turn_engine(engine_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        _, record = _turn_engine_for_tenant_or_404(engine_id, principal.tenant_id)
        return {
            "id": engine_id,
            "callId": record["call_id"],
            "profile": record["profile"],
            "createdAt": record["created_at"],
            **record["engine"].snapshot(),
        }

    @app.post("/api/v1/voice/turn/engines/{engine_id}/frames")
    def feed_turn_frame(
        engine_id: str,
        payload: TurnAudioFrame,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.feed_audio(
                _turn_timestamp(payload.timestamp_ms, record),
                payload.rms,
                payload.agent_playing,
                payload.tts_elapsed_ms,
                payload.since_agent_audio_ms,
            )
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.post("/api/v1/voice/turn/engines/{engine_id}/transcript")
    def feed_turn_transcript(
        engine_id: str,
        payload: TurnTranscript,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.feed_transcript(
                _turn_timestamp(payload.timestamp_ms, record), payload.text, payload.is_final
            )
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.post("/api/v1/voice/turn/engines/{engine_id}/semantic")
    def feed_turn_semantic(
        engine_id: str,
        payload: TurnSemanticReport,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.feed_semantic(
                _turn_timestamp(payload.timestamp_ms, record), payload.verdict, payload.confidence
            )
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.post("/api/v1/voice/turn/engines/{engine_id}/lid")
    def feed_turn_lid(
        engine_id: str,
        payload: TurnLidReport,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.feed_lid(
                _turn_timestamp(payload.timestamp_ms, record), payload.language, payload.switch
            )
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.post("/api/v1/voice/turn/engines/{engine_id}/agent-events")
    def feed_turn_agent_event(
        engine_id: str,
        payload: TurnAgentEvent,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.feed_agent_event(
                _turn_timestamp(payload.timestamp_ms, record), payload.kind, payload.generation
            )
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.post("/api/v1/voice/turn/engines/{engine_id}/provider-failure")
    def feed_turn_provider_failure(
        engine_id: str,
        payload: TurnProviderFailure,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.note_provider_failure(
                _turn_timestamp(payload.timestamp_ms, record), payload.hint
            )
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.post("/api/v1/voice/turn/engines/{engine_id}/provider-recovery")
    def feed_turn_provider_recovery(
        engine_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        engine, record = _turn_engine_or_404(engine_id)
        if record["tenant_id"] != principal.tenant_id:
            raise ApiError(404, "Turn-detection engine not found", "turn_engine_not_found")
        try:
            events = engine.note_provider_recovered(_turn_timestamp(None, record))
        except TurnDetectionError as error:
            raise ApiError(409, str(error), "turn_engine_rejected") from None
        return _turn_events_response(record, events)

    @app.get("/api/v1/voice/turn/engines/{engine_id}/events")
    def get_turn_engine_events(
        engine_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _, record = _turn_engine_for_tenant_or_404(engine_id, principal.tenant_id)
        return {"id": engine_id, "events": record["events"]}

    @app.delete("/api/v1/voice/turn/engines/{engine_id}", status_code=200)
    def delete_turn_engine(engine_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        _require_writer(principal)
        engine, record = _turn_engine_for_tenant_or_404(engine_id, principal.tenant_id)
        final_events: List[Dict[str, Any]] = []
        try:
            final_events = engine.end_call(_turn_timestamp(None, record))
        except TurnDetectionError as error:  # already ended: still evict
            logging.getLogger(__name__).debug("turn engine double-end: %s", error)
        response: Dict[str, Any] = {"ended": True, "snapshot": record["engine"].snapshot()}
        if final_events:
            response["events"] = final_events
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "voice.turn_engine_ended",
            "turn_engine",
            engine_id,
            {"turnsCompleted": record["engine"].snapshot().get("turnsCompleted", 0)},
        )
        turn_engine_registry().pop(engine_id, None)
        return response

    # ---------------------------------------------------------- CRM adapters
    @app.get("/api/v1/integrations/crm/providers")
    def crm_providers(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {"data": provider_catalog()}

    @app.post("/api/v1/integrations/crm/connections", status_code=201)
    def create_connection(
        payload: CrmConnectionCreate, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        _require_writer(principal)
        secret_box: SecretBox = app.state.secret_box
        connection = app.state.db.create_connection(
            principal.tenant_id,
            payload.provider,
            payload.name,
            payload.base_url,
            secret_box.encrypt(payload.api_key),
            secret_box.encrypt(payload.webhook_secret) if payload.webhook_secret else None,
            {},
        )
        app.state.db.audit(principal.tenant_id, principal.name, "crm.connection_created", "connection", connection["id"], {"provider": payload.provider})
        return _connection_view(connection)

    @app.get("/api/v1/integrations/crm/connections")
    def list_connections(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {"data": [_connection_view(c) for c in app.state.db.list_connections(principal.tenant_id)]}

    @app.get("/api/v1/integrations/crm/connections/{connection_id}")
    def get_connection(connection_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        connection = app.state.db.get_connection(principal.tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        return _connection_view(connection)

    @app.post("/api/v1/integrations/crm/connections/{connection_id}/test")
    def test_connection(connection_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        _require_writer(principal)
        connection = app.state.db.get_connection(principal.tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        adapter = app._adapter_for(connection)  # type: ignore[attr-defined]
        try:
            test = adapter.test_connection()
        except Exception as error:  # noqa: BLE001 - test must not raise 500
            test = type(adapter.test_connection())(False, str(error), {})
        status_value = "connected" if test.ok else "error"
        capabilities = adapter.capabilities().as_dict()
        app.state.db.update_connection_test(
            principal.tenant_id,
            connection_id,
            status_value,
            capabilities=capabilities,
            error=None if test.ok else test.message,
        )
        app.state.db.audit(principal.tenant_id, principal.name, "crm.connection_tested", "connection", connection_id, {"ok": test.ok})
        return {"ok": test.ok, "message": test.message, "details": {k: v for k, v in test.details.items() if k != "capabilities"}, "capabilities": capabilities}

    @app.get("/api/v1/integrations/crm/connections/{connection_id}/fields")
    def describe_fields(connection_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        connection = app.state.db.get_connection(principal.tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        adapter = app._adapter_for(connection)  # type: ignore[attr-defined]
        fields = [
            {"canonicalField": f.canonical_field, "externalField": f.external_field, "supported": f.supported, "required": f.required, "note": f.note}
            for f in adapter.describe_fields()
        ]
        return {"data": fields, "capabilities": adapter.capabilities().as_dict()}

    @app.put("/api/v1/integrations/crm/connections/{connection_id}/mappings")
    def put_mappings(
        connection_id: str,
        payload: MappingsUpdate,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        connection = app.state.db.get_connection(principal.tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        adapter = app._adapter_for(connection)  # type: ignore[attr-defined]
        available = {item.canonical_field: item for item in adapter.describe_fields()}
        for mapping in payload.mappings:
            info = available.get(mapping.canonical_field)
            if info is None:
                raise ApiError(422, f"Unknown canonical field: {mapping.canonical_field}", "unknown_field")
            if info.supported and mapping.external_field != info.external_field:
                raise ApiError(422, f"External field {mapping.external_field} does not match {mapping.canonical_field}", "invalid_mapping")
            if not info.supported:
                raise ApiError(422, f"{mapping.canonical_field} is not supported by this provider", "unsupported_field")
        mappings = app.state.db.replace_mappings(principal.tenant_id, connection_id, [m.model_dump() for m in payload.mappings])
        app.state.db.audit(principal.tenant_id, principal.name, "crm.mappings_updated", "connection", connection_id, {"count": len(mappings)})
        return {"data": mappings}

    @app.get("/api/v1/integrations/crm/connections/{connection_id}/mappings")
    def get_mappings(connection_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        connection = app.state.db.get_connection(principal.tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        return {"data": app.state.db.get_mappings(principal.tenant_id, connection_id)}

    def _run_sync(jobless: bool, tenant_id: str, connection_id: str, limit: int, max_pages: int, principal: TenantPrincipal) -> Dict[str, Any]:
        connection = app.state.db.get_connection(tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        adapter = app._adapter_for(connection)  # type: ignore[attr-defined]
        mappings = app.state.db.get_mappings(tenant_id, connection_id)
        adapter_with_mappings = app.state.default_adapter_factory(
            connection, app.state.secret_box
        ) if mappings else adapter
        job = app.state.db.create_sync_job(tenant_id, connection_id)
        app.state.db.update_sync_job(tenant_id, job["id"], status="running", started_at=now_iso())
        try:
            result = sync_connection(
                app.state.db,
                adapter_with_mappings,
                tenant_id,
                connection_id,
                limit,
                max_pages,
            )
            app.state.db.update_sync_job(
                tenant_id,
                job["id"],
                status="completed",
                imported=result["imported"],
                updated=result["updated"],
                failed=result["failed"],
                errors=result["errors"],
                cursor=result["cursor"],
                completed_at=now_iso(),
            )
        except Exception as error:  # noqa: BLE001 - job record must capture the failure
            app.state.db.update_sync_job(tenant_id, job["id"], status="failed", errors=[{"error": str(error)}], completed_at=now_iso())
            raise ApiError(502, f"Squid sync failed: {error}", "sync_failed") from None
        return result

    @app.post("/api/v1/integrations/crm/connections/{connection_id}/sync")
    def sync_connection_endpoint(
        connection_id: str,
        payload: CrmSyncRequest,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        _require_writer(principal)
        result = _run_sync(True, principal.tenant_id, connection_id, payload.limit, payload.max_pages, principal)
        app.state.db.audit(principal.tenant_id, principal.name, "crm.sync", "connection", connection_id, {"imported": result["imported"], "updated": result["updated"], "failed": result["failed"]})
        return result

    @app.post("/api/v1/integrations/crm/connections/{connection_id}/calls/{call_id}/activity")
    def write_call_activity(
        connection_id: str,
        call_id: str,
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        """Push one finished call's outcome to the CRM the contact came from.

        Idempotent per call: the adapter derives its write keys from the call
        id, so a retry replays instead of adding a second activity.
        """
        from .crm.base import CrmError, NotSupportedError

        _require_writer(principal)
        db = app.state.db
        connection = db.get_connection(principal.tenant_id, connection_id)
        if not connection:
            raise ApiError(404, "CRM connection not found", "connection_not_found")
        call = db.get_call(principal.tenant_id, call_id)
        if not call:
            raise ApiError(404, "Call not found", "call_not_found")
        if call["status"] in {"queued", "dialing", "ringing", "in_progress"}:
            raise ApiError(409, "Call has not finished", "call_in_flight")
        contact = db.get_contact(principal.tenant_id, call["contact_id"])
        if not contact or db.contact_crm_source(contact) != crm_source(connection["provider"]):
            raise ApiError(409, "The call's contact did not come from this CRM connection", "contact_not_from_connection")
        adapter = app._adapter_for(connection)  # type: ignore[attr-defined]
        if not adapter.capabilities().call_activity_write:
            raise ApiError(409, "This CRM does not accept call activity", "call_activity_unsupported")
        try:
            result = adapter.create_call_activity(contact["external_id"], call_activity(call))
        except NotSupportedError as error:
            raise ApiError(409, str(error), "call_activity_unsupported") from None
        except CrmError as error:
            raise ApiError(502, f"CRM rejected the call activity: {error}", "call_activity_failed") from None
        db.finish_crm_report(call_id, "sent", None, 1)
        db.audit(principal.tenant_id, principal.name, "crm.call_activity", "call", call_id, {"connectionId": connection_id, "provider": connection["provider"]})
        return {"callId": call_id, "connectionId": connection_id, **result}

    @app.get("/api/v1/integrations/crm/sync-jobs")
    def list_sync_jobs(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {"data": app.state.db.list_sync_jobs(principal.tenant_id)}

    @app.get("/api/v1/integrations/crm/sync-jobs/{job_id}")
    def get_sync_job(job_id: str, principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        job = app.state.db.get_sync_job(principal.tenant_id, job_id)
        if not job:
            raise ApiError(404, "Sync job not found", "sync_job_not_found")
        return job

    # -------------------------------------------------------------- webhooks
    @app.post("/api/v1/webhooks/squid-crm/{connection_id}")
    # Pre-rename URL, still registered in existing Squid-CRM webhook configs.
    @app.post("/api/v1/webhooks/squid/{connection_id}", include_in_schema=False)
    async def squid_crm_webhook(connection_id: str, request: Request) -> JSONResponse:
        from .crm.webhooks import process_squid_crm_event

        connection = app.state.db.get_connection_unscoped(connection_id)
        if not connection:
            raise HTTPException(status_code=404, detail=_error_body("connection_not_found", "Connection not found"))
        raw_body = await request.body()
        if len(raw_body) > 2_000_000:
            raise HTTPException(status_code=413, detail=_error_body("payload_too_large", "Webhook body exceeds 2 MiB"))
        webhook_secret_encrypted = connection.get("webhook_secret_encrypted")
        webhook_secret = app.state.secret_box.decrypt(webhook_secret_encrypted) if webhook_secret_encrypted else None
        if not webhook_secret:
            raise HTTPException(status_code=400, detail=_error_body("webhook_not_configured", "Connection has no webhook secret"))
        adapter = app.state.default_adapter_factory(connection, app.state.secret_box)
        verified = adapter.verify_webhook(
            raw_body,
            dict(request.headers),
            webhook_secret,
        )
        if not verified.ok:
            raise HTTPException(status_code=401, detail=_error_body("invalid_signature", verified.reason or "Invalid webhook signature"))
        is_new = app.state.db.record_webhook_event(
            connection["tenant_id"],
            connection_id,
            str(verified.event_id),
            str(verified.event_type),
            verified.payload or {},
        )
        if not is_new:
            return JSONResponse(status_code=200, content={"status": "duplicate"})
        try:
            outcome = process_squid_crm_event(
                app.state.db,
                adapter,
                connection["tenant_id"],
                connection_id,
                str(verified.event_type),
                verified.payload or {},
            )
            app.state.db.mark_webhook_processed(
                connection["tenant_id"], connection_id, str(verified.event_id), "processed", None
            )
        except Exception as error:  # noqa: BLE001 - keep webhook endpoint honest
            app.state.db.mark_webhook_processed(
                connection["tenant_id"], connection_id, str(verified.event_id), "failed", str(error)
            )
            logger.exception("webhook processing failed")
            outcome = {"status": "failed", "reason": str(error)}
        return JSONResponse(status_code=200, content=outcome)

    # ------------------------------------------------------------ twilio webhooks
    # Twilio calls these endpoints server-to-server: no API token, no tenant
    # principal (the callback carries none). Both verify X-Twilio-Signature
    # with the configured auth token; a missing/unconfigured token is an
    # honest 503, not a silent pass.

    @app.post("/api/v1/telephony/twilio/status")
    async def twilio_status_callback(request: Request) -> Response:
        settings = request.app.state.settings
        auth_token = settings.twilio_auth_token
        if _provider_adapter(request.app, "twilio") is None or not auth_token:
            raise HTTPException(status_code=503, detail=_error_body("twilio_not_configured", "Twilio callbacks require TWILIO_AUTH_TOKEN"))
        form = _urlencoded(await request.body())
        from .security import verify_twilio_signature

        if not verify_twilio_signature(auth_token, str(request.url), form, request.headers.get("x-twilio-signature")):
            raise HTTPException(status_code=403, detail=_error_body("invalid_signature", "Twilio signature verification failed"))
        call_sid = form.get("CallSid") or ""
        if not call_sid:
            raise HTTPException(status_code=400, detail=_error_body("missing_call_sid", "CallSid is required"))
        call = request.app.state.db.get_call_by_provider_call_id(call_sid)
        if call is None:
            raise HTTPException(status_code=404, detail=_error_body("call_not_found", "No call matches CallSid"))
        # Recording callback (roadmap M5/P2): Twilio posts recording status as
        # its own signed callback carrying RecordingUrl/RecordingSid. Store the
        # reference on the voice session and emit recording.ready; downstream
        # consumers read recordings via the outbound contract only.
        recording_url = form.get("RecordingUrl") or ""
        if recording_url:
            db = request.app.state.db
            voice_session = db.get_voice_session_by_call(call["tenant_id"], call["id"])
            if voice_session is not None:
                recording_sid = form.get("RecordingSid") or ""
                db.update_voice_session(
                    call["tenant_id"],
                    voice_session["id"],
                    recording_url=recording_url,
                    recording_sid=recording_sid,
                )
                db.record_voice_session_event(
                    call["tenant_id"],
                    voice_session["id"],
                    "recording.ready",
                    {"recording_url": recording_url, "recording_sid": recording_sid},
                )
                from .voice_sessions import dispatch_pending_webhooks

                dispatch_pending_webhooks(
                    db, request.app.state.settings, call["tenant_id"], voice_session["id"]
                )
            return Response(content="<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response/>", media_type="application/xml")
        from datetime import datetime, timezone

        adapter = _provider_adapter(request.app, "twilio")
        try:
            result = adapter.callback_result(form, received_at=datetime.now(timezone.utc).isoformat())
        except Exception as error:  # noqa: BLE001 - malformed provider data is data
            raise HTTPException(status_code=400, detail=_error_body("invalid_callback", str(error))) from error
        outcome = request.app.state.engine.settle_provider_call(call_sid, result)
        if outcome == "unknown_call":
            raise HTTPException(status_code=404, detail=_error_body("call_not_found", "No call matches CallSid"))
        return Response(content="<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response/>", media_type="application/xml")

    # ----------------------------------------------------- amazon connect
    # EventBridge forwards "Amazon Connect Contact Event"s through an API
    # destination. Its connection authenticates with an API-key header
    # (X-Voxora-Connect-Secret = AMAZON_CONNECT_EVENT_SECRET); events for any
    # other Connect instance are rejected. In-flight lifecycle events are
    # acknowledged; DISCONNECTED settles the call through the same engine
    # path as every other async provider.

    @app.post("/api/v1/telephony/amazon-connect/events")
    async def amazon_connect_event(request: Request) -> JSONResponse:
        settings = request.app.state.settings
        secret = settings.amazon_connect_event_secret
        adapter = _provider_adapter(request.app, "amazon-connect")
        if adapter is None or not secret:
            raise HTTPException(
                status_code=503,
                detail=_error_body(
                    "amazon_connect_not_configured",
                    "Amazon Connect events require AMAZON_CONNECT_EVENT_SECRET",
                ),
            )
        from .security import safe_equal

        if not safe_equal(secret, request.headers.get("x-voxora-connect-secret") or ""):
            raise HTTPException(status_code=403, detail=_error_body("invalid_secret", "Amazon Connect event secret mismatch"))
        from .telephony.amazon_connect import AmazonConnectError, unwrap_event

        try:
            detail = unwrap_event(json.loads((await request.body()) or b"null"))
        except (ValueError, AmazonConnectError) as error:
            raise HTTPException(status_code=400, detail=_error_body("invalid_event", str(error))) from error
        if not adapter.owns_instance(detail.get("instanceArn")):
            raise HTTPException(status_code=403, detail=_error_body("foreign_instance", "Event is not from the configured Connect instance"))
        contact_id = str(detail.get("contactId") or "")
        if not contact_id:
            raise HTTPException(status_code=400, detail=_error_body("missing_contact_id", "contactId is required"))
        db = request.app.state.db
        call = db.get_call_by_provider_call_id(contact_id, "amazon-connect")
        if call is None:
            # Contacts Voxora did not start (inbound, agent-initiated) share
            # the event bus; acknowledge so EventBridge does not retry them.
            return JSONResponse(status_code=202, content={"status": "ignored", "reason": "unknown_contact"})
        received_at = datetime.now(timezone.utc).isoformat()
        try:
            result = adapter.event_result(detail, received_at=received_at)
        except AmazonConnectError as error:
            raise HTTPException(status_code=400, detail=_error_body("invalid_event", str(error))) from error
        if result is None:
            event_type = str(detail.get("eventType") or "").lower()
            db.add_call_event(call["tenant_id"], call["id"], event_type, received_at, {"source": "amazon-connect-event"})
            return JSONResponse(status_code=202, content={"status": "in_flight", "eventType": event_type})
        outcome = request.app.state.engine.settle_provider_call(contact_id, result)
        return JSONResponse(status_code=200, content={"status": outcome, "callStatus": result.status})

    @app.post("/api/v1/telephony/providers/{provider}/test")
    def telephony_provider_test(
        provider: str, principal: TenantPrincipal = Depends(_principal_from_request)
    ) -> Dict[str, Any]:
        """Read-only credential/config check. Never places a call."""
        if principal.role != "admin":
            raise ApiError(403, "Testing the telephony connection requires the admin role", "forbidden")
        adapter = _provider_adapter(app, provider)
        if adapter is None:
            raise ApiError(409, f"Telephony provider '{provider}' is not enabled", "provider_inactive")
        tester = getattr(adapter, "test_connection", None)
        if tester is None:
            report = {
                "provider": provider,
                "ok": True,
                "simulated": True,
                "checks": [{"check": "simulation", "ok": True, "status": "no external service"}],
                "callsPlaced": 0,
            }
        else:
            report = tester()
        app.state.db.audit(
            principal.tenant_id,
            principal.name,
            "telephony.connection_tested",
            "telephony_provider",
            provider,
            {"ok": report["ok"]},
        )
        return report

    @app.post("/api/v1/telephony/amazon-connect/test")
    def amazon_connect_test(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        """Kept for existing callers; same as /telephony/providers/amazon-connect/test."""
        return telephony_provider_test("amazon-connect", principal)

    @app.post("/api/v1/telephony/twilio/twiml/{call_id}")
    async def twilio_twiml(call_id: str, request: Request) -> Response:
        settings = request.app.state.settings
        auth_token = settings.twilio_auth_token
        if _provider_adapter(request.app, "twilio") is None or not auth_token:
            raise HTTPException(status_code=503, detail=_error_body("twilio_not_configured", "Twilio TwiML requires TWILIO_AUTH_TOKEN"))
        form = _urlencoded(await request.body())
        from .security import verify_twilio_signature

        if not verify_twilio_signature(auth_token, str(request.url), form, request.headers.get("x-twilio-signature")):
            raise HTTPException(status_code=403, detail=_error_body("invalid_signature", "Twilio signature verification failed"))
        db = request.app.state.db
        call = db.get_call_by_provider_call_id(call_id)
        if call is None:
            raise HTTPException(status_code=404, detail=_error_body("call_not_found", "No call matches CallSid"))
        campaign = db.get_campaign(call["tenant_id"], call["campaign_id"])
        agent = db.get_agent(call["tenant_id"], (campaign or {}).get("agent_id", "")) if campaign else None
        text = _twiml_text(agent or {}, call)
        escaped = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response><Say voice=\"Alice\">"
            + escaped
            + "</Say><Hangup/></Response>"
        )
        return Response(content=xml, media_type="application/xml")

    # ----------------------------------------------------------------- audit
    @app.get("/api/v1/audit")
    def list_audit(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: TenantPrincipal = Depends(_principal_from_request),
    ) -> Dict[str, Any]:
        data = app.state.db.list_audit(principal.tenant_id, limit, offset)
        return {"data": data}

    def _adapter_for(connection: Dict[str, Any]) -> Any:
        return default_adapter_factory(connection, secret_box)

    def _campaign_view(db: Database, campaign: Dict[str, Any]) -> Dict[str, Any]:
        counts = db.campaign_counts(campaign["tenant_id"], campaign["id"])
        view = dict(campaign)
        view["dryRun"] = bool(campaign.get("dry_run"))
        # NULL rows predate per-campaign providers and use the default.
        view["telephony_provider"] = campaign.get("telephony_provider") or app.state.settings.telephony_provider
        view["recipients"] = counts
        return view

    # expose helpers for internal/test use
    def default_adapter_factory(connection: Dict[str, Any], secret_box: SecretBox) -> Any:
        return app.state.default_adapter_factory(connection, secret_box)

    secret_box = app.state.secret_box

    @app.get("/api/v1/system/info")
    def system_info(principal: TenantPrincipal = Depends(_principal_from_request)) -> Dict[str, Any]:
        return {
            "version": __version__,
            "startedAt": app.state.started_at.isoformat() if app.state.started_at else None,
            "seeded": app.state.seed,
            "settings": app.state.settings.public_summary(),
        }

    app._adapter_for = lambda connection: app.state.default_adapter_factory(connection, app.state.secret_box)  # type: ignore[attr-defined]
    return app
