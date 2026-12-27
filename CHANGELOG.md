# Changelog

All notable changes to this project are documented here. The format is based
on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [orchestrator 0.7.1 / ai-runtime 0.3.1 / voice-runtime 0.2.1] - 2026-12-27

### Changed

- Package metadata names Georgi Mammen Mullassery as author and links to the
  GitHub repository.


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
