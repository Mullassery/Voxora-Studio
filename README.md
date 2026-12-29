# Voxora Studio

<!-- badges:start -->
[![PyPI Version](https://img.shields.io/pypi/v/voxora-orchestrator?logo=pypi&logoColor=white)](https://pypi.org/project/voxora-orchestrator/)
[![PyPI Downloads](https://img.shields.io/pypi/dm/voxora-orchestrator?label=downloads%2Fmonth&logo=pypi&logoColor=white)](https://pypistats.org/packages/voxora-orchestrator)
[![Python Versions](https://img.shields.io/badge/python-3.9%2B-blue?logo=python&logoColor=white)](https://pypi.org/project/voxora-orchestrator/)
[![PyPI voxora-ai-runtime](https://img.shields.io/pypi/v/voxora-ai-runtime?logo=pypi&logoColor=white&label=voxora-ai-runtime)](https://pypi.org/project/voxora-ai-runtime/)
[![PyPI voxora-voice-runtime](https://img.shields.io/pypi/v/voxora-voice-runtime?logo=pypi&logoColor=white&label=voxora-voice-runtime)](https://pypi.org/project/voxora-voice-runtime/)
[![License](https://img.shields.io/badge/license-MIT-blue)](https://github.com/Mullassery/Voxora-Studio#license)

[![CI](https://github.com/Mullassery/Voxora-Studio/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Mullassery/Voxora-Studio/actions/workflows/ci.yml)
[![Rust](https://img.shields.io/badge/rust-stable-orange.svg)](https://www.rust-lang.org/)

[![GitHub Stars](https://img.shields.io/github/stars/Mullassery/Voxora-Studio?style=social)](https://github.com/Mullassery/Voxora-Studio/stargazers)
[![GitHub Forks](https://img.shields.io/github/forks/Mullassery/Voxora-Studio?style=social)](https://github.com/Mullassery/Voxora-Studio/forks)
[![Last Commit](https://img.shields.io/github/last-commit/Mullassery/Voxora-Studio)](https://github.com/Mullassery/Voxora-Studio/commits/main)
[![Open Issues](https://img.shields.io/github/issues/Mullassery/Voxora-Studio)](https://github.com/Mullassery/Voxora-Studio/issues)
<!-- badges:end -->

Open-source AI voice telephony and outbound campaign platform: a FastAPI control plane for consented calling, a deterministic Rust voice bridge (PyO3), a Squid-CRM adapter, an audio generation studio, and an operator console.

> **Status:** Pre-1.0 and simulation-first. Live provider seams exist, but are contract-verified with fakes rather than live-verified. See [Project status](#project-status) and [docs/implementation-audit.md](docs/implementation-audit.md).

## What it is

Voxora Studio owns the campaign and call state: consent checks, suppression, calling windows, retries, audit events, and a deterministic mock telephony path. A Rust bridge models scripted turn-taking and intelligent turn detection behind a PyO3 seam; the console exposes campaigns, calls, voice diagnostics, and audio generation.

The default demo has no code path to a real phone number. Twilio, Amazon Connect, OpenRouter, and OpenAI TTS are explicit opt-in seams with honest status reporting. Tests and the demo use mocks or fake transports; no paid API call or live service is required.

## Features / Highlights

- **Consent-first campaigns** — tenant-scoped contacts, consent records, suppression, calling windows, scheduling, retries, and an append-only audit trail.
- **Deterministic voice bridge** — Rust turn-taking, scripted dialog, WAV inspection, and a PyO3 seam for the Python orchestrator.
- **Intelligent turn detection** — energy VAD, adaptive endpointing, semantic waits, backchannel-aware barge-in, code-switch grace, and provider-failure resilience.
- **Squid-CRM adapter** — contact sync, webhooks, field discovery, retries, and capability-driven consent/suppression enrichment; Squid's missing capabilities are declared false, not simulated.
- **Audio Generation Studio** — mock-first generation, an asset library, non-destructive variants, long-form generation, CSV batches with a dedicated worker, and console views.
- **Operator console** — React + Vite + TypeScript with a generated OpenAPI client and overview, campaign, contact, call, Voice, and Audio tabs.
- **Pluggable telephony** — Twilio and Amazon Connect are equal adapters behind one provider-neutral contract; campaign, consent, and conversation logic never branch on the carrier. See [docs/amazon-connect.md](docs/amazon-connect.md).
- **Honest provider status** — telephony, LLM, STT/TTS routing, and audio TTS status endpoints report what is implemented, configured, live, verified, and simulated.

## Who it's for / Use cases

- **MarTech and campaign operators** who need a consented outbound calling workflow with suppression, calling windows, and retries, without dialing a real number.
- **Voice-AI builders** who want a deterministic scripted bridge and a testable turn-detection engine before committing to a live media provider.
- **CDP and data teams** that need CRM contact sync and webhook replay against a source-verified Squid-CRM contract.
- **Content and operations teams** that need generated campaign audio assets, variants, long-form scripts, and CSV batch processing in a local-first console.
- **Maintainers and reviewers** who want provider seams that fail closed and clearly separate documented-contract support from live-server verification.

## What it is not

- **Not a telephony carrier, SIP trunk, or contact center.** The default runtime places no calls and carries no real-time media. SIP/RTP/WebSocket transport is future work behind a compliance review.
- **Not a CRM source of truth.** The Squid-CRM adapter syncs contacts and webhooks; consent and suppression enforcement stay in Voxora, and Squid's missing capabilities are never faked.
- **Not a general LLM framework.** It implements one agent-turn contract with a deterministic mock and an opt-in OpenRouter provider.
- **Not a live STT/TTS/VAD stack.** The provider routing table refuses unverified `(provider, modality, language)` combinations; audio generation's OpenAI TTS adapter is documented-contract only.
- **Not a paid-API test harness.** Tests never call live Twilio, OpenRouter, Squid-CRM, or OpenAI endpoints.

## Project status

Current release line: **0.2.0** (pre-1.0).

| Area | State |
|---|---|
| FastAPI orchestrator | Working; 642 pytest tests on SQLite + Postgres |
| Rust bridge and turn detection | Working in simulation; 134 cargo tests |
| Operator console | Working; clean production build |
| Squid-CRM adapter | Contact sync, deletions and call reports; checked by hand against a local Squid-CRM server on 2026-12-28 |
| Telephony, LLM, and audio TTS providers | Explicit opt-in seams; contract-verified, live-unverified |
| Audio Generation Studio | Mock-first; 26 batch tests; no paid API calls |

The authoritative detail is in [docs/implementation-audit.md](docs/implementation-audit.md); the remaining roadmap is in [docs/roadmap.md](docs/roadmap.md).

## What is tested

**Well**: automated tests run the real code, including failures, against the real database or service it needs. **Partly**: only some paths are tested, or a local stand-in replaces the outside service. **No**: no automated test runs it. Try anything not marked **Well** with your own setup before you rely on it.

| Area | Tested | How | Not tested |
|---|---|---|---|
| Campaigns, consent, blocked numbers, calling hours, people deleted in the CRM | **Well** | 642 Python tests with real PostgreSQL and SQLite | No known gap |
| Erasure and retention | **Well** | Python tests with real PostgreSQL | No known gap |
| Taking turns in a conversation | **Partly** | 134 Rust tests with made-up speech | Real calls |
| Twilio, Amazon Connect | **Partly** | Stand-ins | Real accounts and calls |
| Squid-CRM | **Partly** | A stand-in; once by hand with a real local server | A hosted Squid-CRM |
| Agent and audio | **Partly** | A practice model | Real models and voices |
| Operator console | **No** | It is only built | In a browser |

Last checked: 2026-12-28.

## Installation

Requires Python 3.9+. Published releases are `voxora-orchestrator` 0.2.1, `voxora-ai-runtime` 0.2.0, and the simulation-only `voxora-voice-runtime` 0.1.0; the Rust bridge can also be built from source with a Rust toolchain. Node.js is needed only for the console.

```bash
# Published Python packages
pip install voxora-orchestrator voxora-ai-runtime voxora-voice-runtime

# Optional: build the Rust bridge from source instead
pip install ./crates/voice-runtime

# From a checkout with uv (recommended for development)
uv sync --all-packages
```

See [Packaging: pip and uv](#packaging-pip-and-uv) below for workspace and editable-install details.

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install -e "services/orchestrator[dev,postgres]"
.venv/bin/pip install -e services/ai-runtime

# tests (both storage backends run when Postgres is up locally)
PYTHONPATH=services/orchestrator/src:services/ai-runtime/src .venv/bin/python -m pytest services/orchestrator/tests services/ai-runtime/tests -q

# build the Rust voice bridge extension (simulation seam)
make py-voice

# run the API (simulation-only)
export VOXORA_API_TOKENS='{"dev-token": {"tenant_id": "tenant-a", "role": "admin", "name": "Admin"}}'
PYTHONPATH=services/orchestrator/src .venv/bin/python -m voxora

# operator console
cd apps/console && npm install && npm run dev   # http://localhost:5173, token: dev-token
```

Docker is also supported:

```bash
export VOXORA_API_TOKENS='{"dev-token": {"tenant_id": "tenant-a", "role": "admin", "name": "Admin"}}'
docker compose up -d
# console: http://localhost:8080   API: http://localhost:8000/api/v1/health
```

## Usage

The API is served under `/api/v1`; interactive OpenAPI docs are at `/docs` on the local server.

```bash
curl -H "Authorization: Bearer dev-token" \
  http://localhost:8000/api/v1/health
```

Main surfaces:

- `/api/v1/campaigns`, `/api/v1/contacts`, `/api/v1/consent`, `/api/v1/suppression` — campaign and eligibility workflows.
- `/api/v1/calls` and `/api/v1/voice-sessions` — call state, scripted sessions, and event replay.

### Consent records from the CMP

`POST /api/v1/contacts/{id}/consent/records` stores the CMP's `consent.v1`
record for a contact (the stack's shared consent contract, validated with
[pyconsent](https://github.com/Mullassery/PyConsent)). Records are append-only
and revision-ordered: `201` applied, `200` identical resend, `409` older or
conflicting revision, `422` invalid. `GET` on the same path lists the history.

- The contact's `consent_state` follows the record for the `marketing_calls`
  purpose: granted → `granted`, denied or withdrawn → `revoked` (and the contact
  is suppressed), anything else → `unknown`.
- Immediately before every dial, the latest record is evaluated again. A record
  that has since expired, been withdrawn or denied blocks the dial
  (`consent_expired`, `consent_withdrawn`, ...), even if a call was already
  queued. Contacts with no record keep the existing rule: `consent_state` must be
  `granted`.
- India's TRAI DND/NCPR registry is a calling rule, not consent; it is not read
  from the record. Keep scrubbing against it with the suppression list.

### Data-subject requests from PyDSR

`POST /api/v1/dsr/tasks?tenant_id=<tenant>` takes one
[PyDSR](https://github.com/Mullassery/PyDSR) `dsr-task.v1` task and answers
with PyDSR's outcome. The task must be signed with `VOXORA_DSR_SECRET`
(`X-DSR-Signature`, 5-minute tolerance). The signature replaces the API token,
and the endpoint returns `503` while the secret is unset. People are found by
`phone`, `email`, `contact_id` or the consent `subject_id`.

| Request | What Voxora does |
|---|---|
| `access`, `portability` | Exports contacts, consent records, campaign recipients, calls, call events, voice sessions (transcripts and recording references) and session events |
| `erasure` | In one transaction, deletes the contact, consent records, recipients, calls, call events and latency, voice sessions with their events, instructions, deliveries and checkpoints, and CRM webhook payloads that mention the person. Only a keyed fingerprint of the phone and email is kept. After that, creating or importing the person returns `409 erased_subject`, CRM syncs skip them, and dials are blocked |
| `restriction`, `objection` | Suppresses the contacts and puts the number on the suppression list, so a CRM re-sync cannot lift it. Lift a restriction with `DELETE /api/v1/suppression/{phone}` |
| `rectification` | Updates `first_name`, `last_name`, `phone`, `email`, `timezone` or `locale` only |

The task log (`dsr_task_log`) and the audit entry hold request ids and outcome
codes, never a phone, email or name.

**Not covered:**

- **Recordings held by the telephony provider.** Erasure removes Voxora's
  reference and queues the provider recording for deletion; the answer is
  `pending` with `provider_recordings`. `python -m voxora.ops recordings`
  (or the scheduler's `recordings` job) deletes them at Twilio, retries
  failures, and logs the request `done` once all of its recordings are gone.
  Twilio deletes only while live calls are enabled. Amazon Connect keeps
  recordings in the customer's own S3 bucket, which Voxora cannot reach:
  delete them there, then run `recordings --mark-deleted amazon_connect <key>`.
- **Backups.** Erasure cannot edit an existing backup. Restoring one re-applies
  every erasure recorded since (see [Operations](#operations-backups-config-checks-and-the-scheduler)).
- **Logs outside Voxora's tables.** Erasure does not reach them.

### Retention

How long call data is kept is the deployment's decision; Voxora applies it.
[`privacy/retention-targets.yaml`](privacy/retention-targets.yaml) lists what
Voxora can clean up, and [PyPrivacyCore](https://github.com/Mullassery/PyPrivacyCore)
turns the deployment's retention policy into a plan with a cutoff per target:

```bash
pyprivacycore retention-plan privacy/retention-targets.yaml --retention /etc/voxora/retention.yaml \
  | python -m voxora.retention            # add --dry-run to count without changing anything
```

| Target | `DELETE` | `ANONYMIZE` |
|---|---|---|
| `calls` (created) | Call, its events and latency samples | Keeps outcome, timing and latency; drops the contact link, provider call id, error text and call events |
| `voice_sessions` (created) | Session with events, instructions, deliveries and checkpoints | Keeps the session row; clears transcript, metadata, contact link, webhook URL and recording reference |
| `webhook_events` (received) | Inbound CRM payloads | — |
| `audit_logs` (created) | Audit entries | — |

- **Which rows.** Rows at or before the plan's cutoff, across all tenants.
  Times are compared as times, not text, so Postgres collations cannot shift them.
- **Gaps.** A `REVIEW` item (no matching rule) changes nothing.
- **Evidence.** Each applied item is logged in `retention_runs` with target, action, rule, cutoff and row count.
- **Provider recordings.** Sessions that referenced a recording list it in the
  report (`provider_recordings`) and queue it for deletion at the provider.

Run it from cron or from the scheduler below.

### Operations: backups, config, checks and the scheduler

`python -m voxora.ops` runs the operational jobs. Every report holds counts
and outcome codes only, and each run is logged in `ops_runs`.

| Command | What it does |
|---|---|
| `backup --dir /backups [--keep-days 14]` | Writes one backup (SQLite online backup, or `pg_dump` for Postgres), mode `0600`, and deletes backups older than `--keep-days` (the newest always stays). Encrypted with AES-256-GCM using `VOXORA_BACKUP_KEY` (32 bytes, base64); `--unencrypted` writes a plain file |
| `restore FILE --yes` | Replaces the database with the backup, then re-applies every erasure recorded in the live database before it was replaced, so people erased after the backup was taken stay erased |
| `config-export [--tenant T] [--out F]` | Writes tenants, agents, model profiles, voice-boost settings, CRM connections and field mappings, and campaign definitions as YAML (`voxora-config.v1`). No contacts, calls or credentials |
| `config-import F [--dry-run]` | Upserts that YAML by id. Existing CRM connections keep their stored key; a new one needs `api_key_env` naming an environment variable. Campaign run state is not touched; new campaigns start as `draft` |
| `privacy-check [--backup-dir D] [--plan P]` | Runs the GDPR data checks below and exits `1` if any fails |
| `recordings [--mark-deleted PROVIDER SID]` | Deletes provider recordings queued by erasure or retention |
| `schedule FILE [--once \| --run NAME]` | Runs jobs from a `voxora-schedule.v1` YAML file: forever, once for what is due (for cron), or one job now |

**Privacy check.** Each check reports `pass`, `warn`, `fail` or `skip` with a
count, never a person. It measures this deployment's data; it does not make
or certify anything compliant.

| Check | Fails or warns when |
|---|---|
| `erased_people_absent` | A contact matches an erasure fingerprint (fail) |
| `dsr_within_deadline` | A request has been `pending` for more than 30 days (fail) |
| `retention_applied` | Rows are past their retention cutoff (warn; needs `--plan`) |
| `backup_recent`, `backup_encrypted`, `backup_retention` | No backup in 36 hours, any unencrypted backup (fail), or backups older than the keep period (warn) |
| `provider_recordings_deleted` | Provider recordings still queued after 7 days (warn) |
| `secret_key_set` | `VOXORA_SECRET_KEY` is the default or under 32 characters (fail) |

**Scheduler.** [`deploy/voxora-schedule.example.yaml`](deploy/voxora-schedule.example.yaml)
runs a nightly backup, the retention plan, recording deletion, an hourly
config snapshot, a daily privacy check and the stack's breach-deadline check.
Jobs are `backup`, `retention`, `config-export`, `privacy-check`,
`recordings` and `command` (another tool; its exit code is the outcome).
`every` takes `s`, `m`, `h` or `d`; `at: "HH:MM"` (UTC) pins daily jobs. A
failing job is logged and does not stop the others. `docker compose` runs it
as the `scheduler` service.
- `/api/v1/voice/turn/*` — voice-turn engine diagnostics.
- `/api/v1/audio/*` — generation, assets, variants, long-form generation, and CSV batches.
- `/api/v1/system/info` — non-secret provider and runtime status.

Produced audio stays in the asset library; the console never injects it into a live call.

### Packaging: pip and uv

The repo is a uv workspace with three installable packages. The published `voxora_voice_runtime` 0.1.0 is simulation-only; source builds remain supported and require a Rust toolchain.

```bash
# uv (recommended): resolves all workspace members and builds the
# Rust extension through maturin
uv sync --all-packages
uv run pytest services/orchestrator/tests -q

# pip: editable installs in dependency order
pip install -e "services/ai-runtime[dev]"
pip install -e "services/orchestrator[dev]"     # + [voice] extra for the engine
pip install -e crates/voice-runtime             # builds the PyO3 extension

# equivalent Makefile targets
make py-install    # the three pip installs above
make uv-sync       # uv sync --all-packages
```

The orchestrator's `[reverse-etl]` extra installs `pyreverseetl>=3.6.0` for
`VOXORA_WEBHOOK_TRANSPORT=pyreverseetl`, which delivers signed voice-session webhooks
through PyReverseETL's `WebhookConnector` with retries and a dead-letter file
(`VOXORA_WEBHOOK_DEAD_LETTER_PATH` is required). Startup fails closed if the installed
PyReverseETL lacks the webhook connector.

The orchestrator's `[voice]` extra declares the engine as an optional accelerator: `voxora.voice_turn_detection.TurnDetectionEngine` raises `TurnDetectionUnavailable` (and `POST /api/v1/voice/turn/engines` returns 503) instead of faking detection when it is missing.

### Intelligent turn detection (Rust engine)

`crates/voice-runtime/src/controller.rs` is the authoritative detection pipeline for one call: energy VAD with hysteresis, adaptive endpointing (fast/normal/deliberate profiles with speech-rate adaptation), a semantic wait heuristic (incomplete thoughts keep listening; timeouts are honestly labeled), backchannel-vs-genuine barge-in classification (an acknowledgement NEVER cancels playback), language code-switch grace, and a provider-degraded resilience mode. States and events are versioned (`schema_version = 1`, `td_events.rs`).

Mapped end to end:

- **Rust** — `TurnDetectionEngine` PyO3 class (`feed_audio`, `feed_transcript`, `feed_semantic`, `feed_lid`, `feed_agent_event`, `note_provider_failure/recovered`, `end_call`, `snapshot`).
- **Python wrapper** — `voxora.voice_turn_detection.TurnDetectionEngine` (validated args, monotonic seq, typed errors).
- **HTTP** — `/api/v1/voice/turn/*`: `GET config`, `POST engines`, `GET/DELETE engines/{id}`, and per-feature feeds `frames`, `transcript`, `semantic`, `lid`, `agent-events`, `provider-failure`, `provider-recovery`, plus `GET engines/{id}/events`. Tenant-scoped, FIFO-bounded registry.
- **Console** — the Voice tab: probe an engine, run a scripted turn, watch the detection event stream.

Config knob | Env | Default
---|---|---
endpoint profile | `VOXORA_TURN_ENDPOINT_PROFILE` | `normal`
semantic waits | `VOXORA_TURN_SEMANTIC_ENABLED` | `true`
word gate | `VOXORA_TURN_WORD_GATE_MIN_WORDS` | `3`
engine registry size | `VOXORA_TURN_DIAGNOSTICS_ENGINES` | `64`

### Audio Generation Studio

The M10 surface is deliberately separate from live calls. It generates assets with a deterministic mock TTS provider, stores them per tenant, produces non-destructive variants (trim, normalize, channel conversion), generates long-form audio in bounded chunks, accepts CSV batches through a dedicated worker, and exposes Generate / Batch / Library / Processing / Settings in the console. OpenAI TTS is an opt-in, documented-contract adapter and is live-unverified. Produced audio is never injected into a live call.

## Documentation

- [Implementation audit](docs/implementation-audit.md) — what shipped and how it was verified.
- [Architecture](docs/architecture.md) — components, data flow, and provider seams.
- [Roadmap](docs/roadmap.md) — M0–M10 status and deferred work.
- [Risks and assumptions](docs/risks-and-assumptions.md) — what could invalidate current claims.
- [Migration ADR](docs/migration/migration-adr.md) — boundaries with Squid-CRM and PyInterviewBot.
- [Capability inventory](docs/migration/capability-inventory.md) — cross-repo ownership.
- [Voice intelligence DSP comparison](docs/voice-intelligence/dsp-engine-comparison.md) — Rust DSP design notes.
- [M10 specs and plans](docs/superpowers/) — audio generation, variants, long-form, and batch design records.

### Repository layout

```text
crates/voice-runtime/     Rust voice bridge + turn detection (vad, endpointing, semantic, controller) + PyO3 seam
services/orchestrator/    FastAPI control plane + voice/audio APIs + tests (SQLite/Postgres)
services/ai-runtime/      scripted agent backend + opt-in OpenRouter provider + tests
apps/console/             Operator console (generated API client, Voice + Audio Generation tabs)
docs/                     architecture · implementation-audit · roadmap · risks · M10 specs/plans
```

## Known issues and deferred work

**Blocked / failed:**

- Live Twilio and Amazon Connect calls require real credentials plus a compliance review; no live-server verification exists here.
- Squid-CRM is not part of the automated tests; it was checked by hand against a local server.
- Real STT/TTS/VAD verification requires observed field data for the quirks registry; the registry is intentionally empty.
- Multi-worker audio batch deployments need a shared lease; the current worker uses a local SQLite/Postgres claim loop.

**Rejected / deferred:**

- SIP/RTP/WebSocket media transport in the default runtime.
- Real calls from the console demo.
- Treating documented-contract or fake-transport tests as proof of live-provider behavior.
- Treating the published `voxora_voice_runtime` wheel as live telephony capability; it remains simulation-only.

Current verified gaps: [docs/implementation-audit.md](docs/implementation-audit.md). Roadmap detail: [docs/roadmap.md](docs/roadmap.md).

## Contributing

Use fakes and mocks for provider work. Do not add live calls, paid API calls, or live service tests to the default suite; provider status must continue to distinguish implemented, configured, live, verified, and simulated.

### Development

```bash
PYTHONPATH=services/orchestrator/src:services/ai-runtime/src .venv/bin/pytest services/orchestrator/tests services/ai-runtime/tests -q
.venv/bin/ruff check services && PYTHONPATH=services/orchestrator/src .venv/bin/mypy --config-file services/orchestrator/pyproject.toml services/orchestrator/src/voxora
cargo test --workspace
make py-voice
cd apps/console && npm run build
```

`make verify` runs lint, typecheck, Python tests, the console build, and Rust tests in one command. After code changes, run `graphify update .` to refresh the committed code graph.

## Related projects

- [PyInterviewBot](../PyInterviewBot) — interview methodology and rubric scoring; Voxora owns telephony, call state, and agent runtime.
- [PyReverseETL](../PyReverseETL) — activation layer that pushes segments to CRM and marketing destinations.
- [PyCustomerHub](../PyCustomerHub) — CDP ingestion infrastructure that can feed Voxora's contact and audience imports.
- [Squid-CRM](../Squid) — contact source and call-outcome sink. Squid-CRM exposes no consent or suppression API, so the adapter declares `consent_read` and `suppression_read` unsupported, and consent shows as `unknown` until it is recorded in Voxora. Finished calls are reported to Squid-CRM's call timeline by themselves (status, disposition, timing, campaign; no phone, email or transcript), for people and leads; servers without that route get a note. Reports are keyed by call id, so a retry never adds a second one. `POST /api/v1/integrations/crm/connections/{connection_id}/calls/{call_id}/activity` sends one again; a call whose contact came from another source is refused with `409 contact_not_from_connection`. Subscribe the webhook to `person.deleted`, `person.soft_deleted` and `person.restored` (and `lead.deleted` if you call leads): people deleted in Squid-CRM are then never called, even if a later audience still names them.

[Browse all projects →](../Mullassery-profile)

## Privacy declaration

[`privacy/processing.yaml`](privacy/processing.yaml) declares what this software
does with personal data, in [PyPrivacyCore](https://github.com/Mullassery/PyPrivacyCore)
format: data categories, purposes, sources, destinations and the legal basis
the code enforces. Decisions that belong to whoever deploys it (controller,
assessments, processors, transfer mechanisms) are left as `TODO`. CI runs
`pyprivacycore validate privacy/` on every push. A deployment fills the
`TODO`s and runs `pyprivacycore validate --deployment`.
[PyDSR](https://github.com/Mullassery/PyDSR) reads the same file
(`pydsr new --registry`) to decide which systems a data-subject request must
reach.

## License

Licensed under the MIT License (workspace-wide).

## Python SDK integration (opt-in producer changes)

Two sibling packages consume Voxora over documented HTTP contracts:
[`../voxora-sdk/README.md`](../voxora-sdk/README.md) (client + webhook verifier)
and [`../pyinterviewbot-sdk/README.md`](../pyinterviewbot-sdk/README.md)
(PyInterviewBot client + opt-in `VoxoraInterviewBridge`). They install
independently; only `pyinterviewbot-sdk[bridge]` pulls in `voxora-sdk`.

This work added two **opt-in producer changes**, both default-safe:

- Per-event webhook dispatch via `record_and_dispatch_event` in
  `services/orchestrator/src/voxora/voice_sessions.py`: intermediate
  `turn_completed` and instruction events are now delivered, while sessions
  without `webhook_url` produce no new traffic and delivery failures never fail
  the producing request. Terminal dispatch is unchanged.
- A silent bridge agent (`SilentBridgeAgent`, `bridge_mode: bool = False`) owned
  by PyInterviewBot instructions. It is only honored with the mock/no-LLM
  provider and rejected with a clear error for OpenRouter.

Default sessions are unchanged: they still speak the mock agent's script,
persist no `bridge_mode` key, and keep existing webhook behavior. Tests use
fakes only; there is no live provider verification, no recording-download or
usage-list endpoint, and `/api/v1/voice/turn/*` still requires the compiled
`voxora_voice_runtime` extension.

