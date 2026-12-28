"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Carrier adapters that can place real calls; everything else is simulation.
LIVE_TELEPHONY_PROVIDERS = frozenset({"twilio", "amazon-connect"})
KNOWN_TELEPHONY_PROVIDERS = frozenset({"mock", "voice-runtime"}) | LIVE_TELEPHONY_PROVIDERS


def is_live_telephony(settings: Any) -> bool:
    """Duck-typed `Settings.live_telephony` for callers handed settings-like objects."""
    return bool(getattr(settings, "allow_live_calls", False)) and (
        getattr(settings, "telephony_provider", "mock") in LIVE_TELEPHONY_PROVIDERS
    )


def _bool(value: Optional[str], default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(value: Optional[str], default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _window(value: Optional[str]) -> Optional[Tuple[str, str]]:
    """``09:00-20:00``. A typo must fail: ignoring it would allow night calls."""
    if value is None or not value.strip():
        return None
    match = re.fullmatch(r"((?:[01]\d|2[0-3]):[0-5]\d)-((?:[01]\d|2[0-3]):[0-5]\d)", value.strip())
    if not match:
        raise ValueError("VOXORA_SESSION_CALLING_WINDOW must be HH:MM-HH:MM, e.g. 09:00-20:00")
    return match.group(1), match.group(2)


def _float(value: Optional[str], default: float) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _json_object_env(name: str) -> Dict[str, Any]:
    """Parse one JSON-object environment variable; unset/empty means off."""
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} must be a JSON object")
    return parsed


@dataclass(frozen=True)
class TenantPrincipal:
    tenant_id: str
    role: str
    name: str

    def can_write(self) -> bool:
        return self.role in {"admin", "operator"}


DEFAULT_TOKENS = {
    "dev-operator-token": TenantPrincipal(
        tenant_id="tenant-demo", role="admin", name="Local operator"
    )
}


@dataclass
class Settings:
    env: str = "development"
    database_path: str = "./data/voxora.db"
    storage: str = "sqlite"
    database_url: Optional[str] = None
    secret_key: str = "development-only-secret-key-change-me"
    outbound_webhook_secret: str = "development-only-outbound-webhook-secret-0123456"
    # PyDSR task signing secret; unset means the DSR endpoint answers 503.
    dsr_secret: Optional[str] = None
    webhook_transport: str = "direct"
    webhook_dead_letter_path: Optional[str] = None
    webhook_max_attempts: int = 3
    webhook_timeout_secs: float = 10.0
    api_tokens: Dict[str, TenantPrincipal] = field(default_factory=lambda: dict(DEFAULT_TOKENS))
    cors_origins: List[str] = field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    seed_demo: bool = True
    worker_enabled: bool = True
    worker_poll_seconds: float = 0.5
    # (start, end) as HH:MM in the contact's timezone; None = no hours for
    # single calls (campaigns set their own).
    session_calling_window: Optional[Tuple[str, str]] = None
    simulated_call_delay_seconds: float = 0.35
    worker_threads: int = 4
    global_concurrency: int = 5
    telephony_provider: str = "mock"
    # Extra carriers enabled alongside the default, so campaigns can choose
    # per campaign (VOXORA_TELEPHONY_PROVIDERS=twilio,amazon-connect).
    telephony_providers: List[str] = field(default_factory=list)
    llm_provider: str = "mock"
    allow_live_calls: bool = False
    twilio_account_sid: Optional[str] = None
    twilio_auth_token: Optional[str] = None
    twilio_from_number: Optional[str] = None
    twilio_twiml_url: Optional[str] = None
    twilio_status_callback_url: Optional[str] = None
    amazon_connect_region: Optional[str] = None
    amazon_connect_instance_id: Optional[str] = None
    amazon_connect_contact_flow_id: Optional[str] = None
    amazon_connect_source_phone_number: Optional[str] = None
    amazon_connect_queue_id: Optional[str] = None
    amazon_connect_campaign_id: Optional[str] = None
    amazon_connect_answer_machine_detection: bool = False
    amazon_connect_await_answer_machine_prompt: bool = False
    amazon_connect_role_arn: Optional[str] = None
    amazon_connect_external_id: Optional[str] = None
    amazon_connect_event_secret: Optional[str] = None
    aws_access_key_id: Optional[str] = None
    aws_secret_access_key: Optional[str] = None
    aws_session_token: Optional[str] = None
    max_campaign_recipients: int = 10000
    max_import_pages: int = 20
    heartbeat_interval_seconds: float = 8.0
    transcript_checkpoint_interval_seconds: float = 20.0
    transcript_checkpoint_queue_size: int = 8
    voice_session_max_duration_seconds: int = 1200
    voice_session_max_turns: int = 80
    voice_session_token_budget: int = 60000
    turn_endpoint_profile: str = "normal"
    turn_semantic_enabled: bool = True
    turn_word_gate_min_words: int = 3
    turn_diagnostics_engines: int = 64
    voice_provider_adapters: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    voice_provider_chains: Dict[str, List[str]] = field(default_factory=dict)
    audio_tts_provider: str = "mock"
    audio_storage_path: str = "data/audio_assets"
    audio_batch_max_records: int = 200
    audio_batch_claim_size: int = 5
    audio_batch_rate_per_minute: int = 60
    audio_batch_rate_limit_backoff_seconds: float = 5.0
    audio_batch_poll_seconds: float = 0.5
    openai_api_key: Optional[str] = None
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        raw_tokens = os.getenv("VOXORA_API_TOKENS")
        tokens = dict(DEFAULT_TOKENS)
        if raw_tokens:
            parsed = json.loads(raw_tokens)
            tokens = {
                token: TenantPrincipal(
                    tenant_id=str(value["tenant_id"]),
                    role=str(value.get("role", "operator")),
                    name=str(value.get("name", "Operator")),
                )
                for token, value in parsed.items()
            }
        origins = [
            value.strip()
            for value in os.getenv(
                "VOXORA_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",")
            if value.strip()
        ]
        settings = cls(
            env=os.getenv("VOXORA_ENV", "development"),
            database_path=os.getenv("VOXORA_DATABASE_PATH", "./data/voxora.db"),
            storage=os.getenv("VOXORA_STORAGE", "sqlite").strip().lower(),
            database_url=os.getenv("VOXORA_DATABASE_URL") or None,
            secret_key=os.getenv(
                "VOXORA_SECRET_KEY", "development-only-secret-key-change-me"
            ),
            outbound_webhook_secret=os.getenv(
                "VOXORA_OUTBOUND_WEBHOOK_SECRET",
                "development-only-outbound-webhook-secret-0123456",
            ),
            dsr_secret=os.getenv("VOXORA_DSR_SECRET") or None,
            webhook_transport=os.getenv("VOXORA_WEBHOOK_TRANSPORT", "direct").strip().lower(),
            audio_tts_provider=os.getenv("VOXORA_AUDIO_TTS_PROVIDER", "mock").strip().lower(),
            audio_storage_path=os.getenv("VOXORA_AUDIO_STORAGE_PATH", "data/audio_assets"),
            audio_batch_max_records=_int(os.getenv("VOXORA_AUDIO_BATCH_MAX_RECORDS"), 200),
            audio_batch_claim_size=_int(os.getenv("VOXORA_AUDIO_BATCH_CLAIM_SIZE"), 5),
            audio_batch_rate_per_minute=_int(os.getenv("VOXORA_AUDIO_BATCH_RATE_PER_MINUTE"), 60),
            audio_batch_rate_limit_backoff_seconds=_float(
                os.getenv("VOXORA_AUDIO_BATCH_RATE_LIMIT_BACKOFF_SECONDS"), 5.0
            ),
            audio_batch_poll_seconds=_float(os.getenv("VOXORA_AUDIO_BATCH_POLL_SECONDS"), 0.5),
            openai_api_key=os.getenv("OPENAI_API_KEY") or None,
            webhook_dead_letter_path=os.getenv("VOXORA_WEBHOOK_DEAD_LETTER_PATH") or None,
            webhook_max_attempts=_int(os.getenv("VOXORA_WEBHOOK_MAX_ATTEMPTS"), 3),
            webhook_timeout_secs=_float(os.getenv("VOXORA_WEBHOOK_TIMEOUT_SECS"), 10.0),
            api_tokens=tokens,
            cors_origins=origins,
            seed_demo=_bool(os.getenv("VOXORA_SEED_DEMO"), True),
            worker_enabled=_bool(os.getenv("VOXORA_WORKER_ENABLED"), True),
            worker_poll_seconds=_float(os.getenv("VOXORA_WORKER_POLL_SECONDS"), 0.5),
            session_calling_window=_window(os.getenv("VOXORA_SESSION_CALLING_WINDOW")),
            simulated_call_delay_seconds=_float(
                os.getenv("VOXORA_SIMULATED_CALL_DELAY_SECONDS"), 0.35
            ),
            worker_threads=_int(os.getenv("VOXORA_WORKER_THREADS"), 4),
            global_concurrency=_int(os.getenv("VOXORA_GLOBAL_CONCURRENCY"), 5),
            telephony_provider=os.getenv("VOXORA_TELEPHONY_PROVIDER", "mock"),
            telephony_providers=[
                name.strip()
                for name in (os.getenv("VOXORA_TELEPHONY_PROVIDERS") or "").split(",")
                if name.strip()
            ],
            llm_provider=os.getenv("VOXORA_LLM_PROVIDER", "mock"),
            allow_live_calls=_bool(os.getenv("VOXORA_ALLOW_LIVE_CALLS"), False),
            twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID") or None,
            twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN") or None,
            twilio_from_number=os.getenv("TWILIO_FROM_NUMBER") or None,
            twilio_twiml_url=os.getenv("TWILIO_TWIML_URL") or None,
            twilio_status_callback_url=os.getenv("TWILIO_STATUS_CALLBACK_URL") or None,
            amazon_connect_region=os.getenv("AMAZON_CONNECT_REGION")
            or os.getenv("AWS_REGION")
            or None,
            amazon_connect_instance_id=os.getenv("AMAZON_CONNECT_INSTANCE_ID") or None,
            amazon_connect_contact_flow_id=os.getenv("AMAZON_CONNECT_CONTACT_FLOW_ID") or None,
            amazon_connect_source_phone_number=os.getenv("AMAZON_CONNECT_SOURCE_PHONE_NUMBER")
            or None,
            amazon_connect_queue_id=os.getenv("AMAZON_CONNECT_QUEUE_ID") or None,
            amazon_connect_campaign_id=os.getenv("AMAZON_CONNECT_CAMPAIGN_ID") or None,
            amazon_connect_answer_machine_detection=_bool(
                os.getenv("AMAZON_CONNECT_ANSWER_MACHINE_DETECTION"), False
            ),
            amazon_connect_await_answer_machine_prompt=_bool(
                os.getenv("AMAZON_CONNECT_AWAIT_ANSWER_MACHINE_PROMPT"), False
            ),
            amazon_connect_role_arn=os.getenv("AMAZON_CONNECT_ROLE_ARN") or None,
            amazon_connect_external_id=os.getenv("AMAZON_CONNECT_EXTERNAL_ID") or None,
            amazon_connect_event_secret=os.getenv("AMAZON_CONNECT_EVENT_SECRET") or None,
            aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID") or None,
            aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY") or None,
            aws_session_token=os.getenv("AWS_SESSION_TOKEN") or None,
            max_campaign_recipients=_int(os.getenv("VOXORA_MAX_CAMPAIGN_RECIPIENTS"), 10000),
            max_import_pages=_int(os.getenv("VOXORA_MAX_IMPORT_PAGES"), 20),
            heartbeat_interval_seconds=_float(os.getenv("VOXORA_HEARTBEAT_INTERVAL_SECONDS"), 8.0),
            transcript_checkpoint_interval_seconds=_float(
                os.getenv("VOXORA_TRANSCRIPT_CHECKPOINT_INTERVAL_SECONDS"), 20.0
            ),
            transcript_checkpoint_queue_size=_int(
                os.getenv("VOXORA_TRANSCRIPT_CHECKPOINT_QUEUE_SIZE"), 8
            ),
            turn_endpoint_profile=os.getenv("VOXORA_TURN_ENDPOINT_PROFILE", "normal")
            .strip()
            .lower(),
            turn_semantic_enabled=_bool(os.getenv("VOXORA_TURN_SEMANTIC_ENABLED"), True),
            turn_word_gate_min_words=_int(os.getenv("VOXORA_TURN_WORD_GATE_MIN_WORDS"), 3),
            turn_diagnostics_engines=_int(os.getenv("VOXORA_TURN_DIAGNOSTICS_ENGINES"), 64),
            voice_provider_adapters=_json_object_env("VOXORA_VOICE_PROVIDER_ADAPTERS"),
            voice_provider_chains=_json_object_env("VOXORA_VOICE_PROVIDER_CHAINS"),
            log_level=os.getenv("VOXORA_LOG_LEVEL", "INFO"),
        )
        settings.validate()
        return settings

    def validate_storage(self) -> None:
        if self.storage == "sqlite":
            return
        if self.storage != "postgres":
            raise ValueError("VOXORA_STORAGE must be 'sqlite' or 'postgres'")
        if not self.database_url:
            raise ValueError("VOXORA_STORAGE=postgres requires VOXORA_DATABASE_URL")

    def validate(self) -> None:
        if self.turn_endpoint_profile not in ("fast", "normal", "deliberate"):
            raise ValueError(
                "VOXORA_TURN_ENDPOINT_PROFILE must be fast|normal|deliberate,"
                f" got {self.turn_endpoint_profile!r}"
            )
        if self.turn_word_gate_min_words < 1:
            raise ValueError(
                "VOXORA_TURN_WORD_GATE_MIN_WORDS must be >= 1,"
                f" got {self.turn_word_gate_min_words}"
            )
        if self.turn_diagnostics_engines < 0:
            raise ValueError(
                "VOXORA_TURN_DIAGNOSTICS_ENGINES must be >= 0,"
                f" got {self.turn_diagnostics_engines}"
            )
        if len(self.secret_key) < 32:
            raise ValueError("VOXORA_SECRET_KEY must be at least 32 characters")
        if self.env == "production" and "development-only" in self.secret_key:
            raise ValueError("Refusing to start production with the development secret key")
        if self.env == "production" and "development-only" in self.outbound_webhook_secret:
            raise ValueError(
                "Refusing to start production with the development outbound webhook secret"
            )
        if len(self.outbound_webhook_secret) < 32:
            raise ValueError("VOXORA_OUTBOUND_WEBHOOK_SECRET must be at least 32 characters")
        if self.webhook_transport not in ("direct", "pyreverseetl"):
            raise ValueError(
                "VOXORA_WEBHOOK_TRANSPORT must be 'direct' or 'pyreverseetl',"
                f" got {self.webhook_transport!r}"
            )
        if self.webhook_transport == "pyreverseetl":
            try:
                # Availability check, fail closed at startup. Older pyreverseetl
                # releases import fine but lack the webhook connector, so check
                # for the names dispatch actually uses.
                from pyreverseetl.connectors import (  # noqa: F401
                    WebhookConnector,
                    run_with_connector,
                )
            except ImportError as error:
                raise ValueError(
                    "VOXORA_WEBHOOK_TRANSPORT=pyreverseetl requires pyreverseetl>=3.6.0"
                    ' (pip install "voxora-orchestrator[reverse-etl]")'
                ) from error
            if not self.webhook_dead_letter_path:
                raise ValueError(
                    "VOXORA_WEBHOOK_TRANSPORT=pyreverseetl requires"
                    " VOXORA_WEBHOOK_DEAD_LETTER_PATH (dead-lettering is the point)"
                )
        if self.webhook_max_attempts < 1:
            raise ValueError("VOXORA_WEBHOOK_MAX_ATTEMPTS must be >= 1")
        if min(
            self.voice_session_max_duration_seconds,
            self.voice_session_max_turns,
            self.voice_session_token_budget,
        ) <= 0:
            raise ValueError("Voice-session budget ceilings must be positive")
        enabled = self.enabled_telephony_providers
        unknown = [name for name in enabled if name not in KNOWN_TELEPHONY_PROVIDERS]
        if unknown:
            raise ValueError(
                f"Unknown telephony provider(s) {', '.join(repr(name) for name in unknown)}"
                " in VOXORA_TELEPHONY_PROVIDER/VOXORA_TELEPHONY_PROVIDERS"
                f" (expected one of: {', '.join(sorted(KNOWN_TELEPHONY_PROVIDERS))})"
            )
        if "twilio" in enabled:
            missing = [
                name
                for name, value in {
                    "TWILIO_ACCOUNT_SID": self.twilio_account_sid,
                    "TWILIO_AUTH_TOKEN": self.twilio_auth_token,
                    "TWILIO_FROM_NUMBER": self.twilio_from_number,
                    "TWILIO_TWIML_URL": self.twilio_twiml_url,
                    "TWILIO_STATUS_CALLBACK_URL": self.twilio_status_callback_url,
                }.items()
                if not value
            ]
            if missing:
                raise ValueError(
                    "Telephony provider 'twilio' requires: " + ", ".join(missing)
                )
        if "amazon-connect" in enabled:
            missing = [
                name
                for name, value in {
                    "AMAZON_CONNECT_REGION": self.amazon_connect_region,
                    "AMAZON_CONNECT_INSTANCE_ID": self.amazon_connect_instance_id,
                    "AMAZON_CONNECT_CONTACT_FLOW_ID": self.amazon_connect_contact_flow_id,
                    "AMAZON_CONNECT_EVENT_SECRET": self.amazon_connect_event_secret,
                }.items()
                if not value
            ]
            if not (self.amazon_connect_source_phone_number or self.amazon_connect_queue_id):
                missing.append("AMAZON_CONNECT_SOURCE_PHONE_NUMBER or AMAZON_CONNECT_QUEUE_ID")
            if bool(self.aws_access_key_id) != bool(self.aws_secret_access_key):
                missing.append("AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY together")
            if missing:
                raise ValueError(
                    "Telephony provider 'amazon-connect' requires: " + ", ".join(missing)
                )
            if self.amazon_connect_answer_machine_detection and not self.amazon_connect_campaign_id:
                raise ValueError(
                    "AMAZON_CONNECT_ANSWER_MACHINE_DETECTION requires AMAZON_CONNECT_CAMPAIGN_ID"
                    " (Connect only applies AMD to TrafficType=CAMPAIGN contacts)"
                )
        if self.allow_live_calls and not LIVE_TELEPHONY_PROVIDERS.intersection(enabled):
            raise ValueError(
                "VOXORA_ALLOW_LIVE_CALLS requires a real telephony provider; "
                f"'{self.telephony_provider}' is simulation-only"
            )
        for principal in self.api_tokens.values():
            if principal.role not in {"admin", "operator", "viewer"}:
                raise ValueError("API token roles must be admin, operator, or viewer")
        if self.heartbeat_interval_seconds <= 0:
            raise ValueError("VOXORA_HEARTBEAT_INTERVAL_SECONDS must be > 0")
        if self.transcript_checkpoint_interval_seconds <= 0:
            raise ValueError("VOXORA_TRANSCRIPT_CHECKPOINT_INTERVAL_SECONDS must be > 0")
        if self.transcript_checkpoint_queue_size < 1:
            raise ValueError("VOXORA_TRANSCRIPT_CHECKPOINT_QUEUE_SIZE must be >= 1")
        if self.audio_batch_max_records < 1:
            raise ValueError("VOXORA_AUDIO_BATCH_MAX_RECORDS must be >= 1")
        if self.audio_batch_claim_size < 1:
            raise ValueError("VOXORA_AUDIO_BATCH_CLAIM_SIZE must be >= 1")
        if self.audio_batch_rate_per_minute < 0:
            raise ValueError("VOXORA_AUDIO_BATCH_RATE_PER_MINUTE must be >= 0 (0 disables)")
        if self.audio_batch_rate_limit_backoff_seconds < 0:
            raise ValueError("VOXORA_AUDIO_BATCH_RATE_LIMIT_BACKOFF_SECONDS must be >= 0")
        if self.audio_batch_poll_seconds <= 0:
            raise ValueError("VOXORA_AUDIO_BATCH_POLL_SECONDS must be > 0")
        if self.voice_provider_adapters or self.voice_provider_chains:
            # Deferred import: voice_providers imports Settings from here;
            # the pyreverseetl availability check above is the same pattern.
            from .voice_providers import validate_routing_config

            validate_routing_config(self.voice_provider_adapters, self.voice_provider_chains)

    @property
    def enabled_telephony_providers(self) -> List[str]:
        """Default provider first, then extra carriers; simulators always available."""
        names = [self.telephony_provider, *self.telephony_providers, "mock", "voice-runtime"]
        return list(dict.fromkeys(names))

    @property
    def live_telephony(self) -> bool:
        """True when calls really dial: a carrier provider with live calls on."""
        return is_live_telephony(self)

    @property
    def outbound_from_number(self) -> Optional[str]:
        """Caller ID for live calls on the active provider (None = adapter default)."""
        if not self.allow_live_calls:
            return None
        if self.telephony_provider == "twilio":
            return self.twilio_from_number
        if self.telephony_provider == "amazon-connect":
            return self.amazon_connect_source_phone_number
        return None

    def public_summary(self) -> Dict[str, object]:
        return {
            "env": self.env,
            "telephonyProvider": self.telephony_provider,
            "telephonyProviders": self.enabled_telephony_providers,
            "liveCallsEnabled": self.allow_live_calls,
            "workerEnabled": self.worker_enabled,
            "seedDemo": self.seed_demo,
            "audio_provider": self.audio_tts_provider,
            "audio_storage_path": self.audio_storage_path,
            "audio_batch_max_records": self.audio_batch_max_records,
            "audio_batch_claim_size": self.audio_batch_claim_size,
            "audio_batch_rate_per_minute": self.audio_batch_rate_per_minute,
            "audio_batch_rate_limit_backoff_seconds": self.audio_batch_rate_limit_backoff_seconds,
            "audio_batch_poll_seconds": self.audio_batch_poll_seconds,
        }
