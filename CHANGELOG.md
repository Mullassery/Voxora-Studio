# Changelog

All notable changes to this project are documented here. The format is based
on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [orchestrator 0.8.0] - 2026-12-29

### Fixed

- **People deleted in the CRM could still be called** when they had been
  imported as an audience: such contacts were not matched to their CRM, so the
  deletion webhook missed them. Deletions now reach every contact with that id,
  are remembered (as a hash), and block later imports and late updates.
  Deletions received before this version are applied at the first start, and
  restoring a backup does not forget them. A restored person needs consent
  again.
- **A refusal could be undone.** When an audience said not to call somebody, a
  later import that said nothing about consent made them callable again. A
  refusal now stays until new consent is recorded for the contact. Somebody a
  later import already released before this version cannot be told apart: import
  those refusals again.
- Single calls (`POST /api/v1/voice-sessions`) are refused when any consent
  record held for the number has expired or been withdrawn.
- The CRM call activity route accepts contacts imported as an audience.
- A campaign that is not a dry run, on a carrier that cannot place calls, is
  recorded as simulated. It was recorded as real.
- Restart recovery failed when an interrupted call had no attempts left.
- A plain `pip install voxora-orchestrator` did not start: `httpx` was missing
  from its dependencies.
- The API and its health check gave the version as 0.5.0. They now give the
  version that is installed.

### Added

- Finished calls are reported to the CRM by themselves, from a queue that
  survives restarts and retries for about a day. A CRM that is down never holds
  up a call. Practice calls and calls blocked before the dial are not reported.
  `GET /api/v1/calls/{id}` shows the state as `crm_report`.
- Calls go to Squid-CRM's call timeline, for people and leads. Older servers get
  a note, as before.
- `crm_connection_id` on an audience import: which connection to report to, if
  there are several to the same CRM.
- Calling hours for single calls: `calling_window_start`, `calling_window_end`
  and `contact.timezone` in the request, and `VOXORA_SESSION_CALLING_WINDOW` for
  the whole deployment. **No hours apply unless one of them is set.**

## [orchestrator 0.7.0 / ai-runtime 0.3.0 / voice-runtime 0.2.0] - 2026-12-14

### Changed

- The Squid-CRM connector uses the repository's name: provider id `squid-crm`
  (connections and contacts saved as `squid` keep working), webhook URL
  `/api/v1/webhooks/squid-crm/{connection_id}` (the old
  `/api/v1/webhooks/squid/…` URL still accepts deliveries), and module
  `voxora.crm.squid_crm`. Comments and docs point at Squid-CRM's renamed
  crates (`squid-crm-*`).
- Squid-CRM webhooks are verified from `x-squid-crm-*` headers; the older
  `x-squid-*` names are still accepted.
