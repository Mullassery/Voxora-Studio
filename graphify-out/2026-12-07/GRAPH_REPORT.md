# Graph Report - Voxora-Studio  (2026-12-07)

## Corpus Check
- 140 files · ~141,871 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 10 file(s) not represented in the graph (top: (none) 4, .typed 2, .example 1)

## Summary
- 3086 nodes · 8081 edges · 121 communities (103 shown, 18 thin omitted)
- Extraction: 86% EXTRACTED · 14% INFERRED · 0% AMBIGUOUS · INFERRED: 1164 edges (avg confidence: 0.91)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `3a6d228c`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- test_voice_providers.py
- media.rs
- bridge.rs
- api.py
- test_session_budgets.py
- iso
- test_bridge_agent.py
- CampaignEngine
- Database
- endpointing.rs
- vad.rs
- paths.ts
- controller.rs
- semantic.rs
- LiveTurnEngine
- .recover_inflight
- voice_sessions.py
- create_app
- barge_in.rs
- TurnDetectionController
- generate_long_form
- openrouter.py
- test_voice_boost_settings.py
- test_voice_session_checkpoints.py
- td_events.rs
- AgentBrain
- Voxora Studio — Architecture
- SecretBox
- package.json
- App.tsx
- TurnDetectionEngine
- HttpResponse
- ConsoleApi
- test_eligibility.py
- PostgresDatabase
- wav.rs
- audio_batches.py
- test_twilio_adapter.py
- dsp.rs
- VoiceBoostStage
- pytest
- dispatch_pending_webhooks
- typing
- test_api.py
- turn.rs
- SquidCrmAdapter
- json
- apiTypes.ts
- test_event_dispatch.py
- build_tts_provider
- settle_voice_session
- security.py
- compilerOptions
- TurnEventType
- VoiceBoostConfig
- Phase 1–3 update (2026-11-01, verified this session)
- Ecosystem Migration — Architecture Decision Records (Phase 2)
- OpenRouterLLM
- amazon_connect.py
- Biquad
- voice_session_checkpoints.py
- test_ghl_adapter.py
- test_longform_api.py
- test_squid_adapter.py
- TurnDetectionState
- test_campaign_engine.py
- engine_available
- Ecosystem Migration — Capability Inventory (Phase 1)
- logging
- _turn_engine_or_404
- .process
- sigv4.py
- CrmAdapter
- test_audio_batches.py
- _page
- CheckpointQueue
- Settings
- test_audio_batch_api.py
- test_longform.py
- sync_connection
- SemanticVerdict
- TelephonyResult
- Risks
- generate_asset
- Candidates
- AudioGeneration.tsx
- campaign.py
- downsampler_preserves_bandlimited_signal_rms
- postprocess.rs
- ConnectionTest
- SilentBridgeAgent
- OpenRouterAgent
- test_voice_turn_detection.py
- voxora-voice-runtime
- Roadmap
- config.py
- Task 1: Model-profile dispatch + usage rows (P8)
- voxora-studio
- AgentEvent
- TTSProviderError
- LeadConnectorCrmAdapter
- ._write
- CallRequest
- voxora-voice-runtime
- voxora_voice_runtime
- voice_turn_detection.py
- _FakePyReverseETL
- prometheus_metrics
- Implementation Audit (honest verification record)
- AudioGenerationError
- Voxora Studio
- Audio Generation Studio (M10 Phase A–B) — design
- Voice Boost settings surface — design (small)
- NullEchoCanceller
- Near-term production hygiene — design (small)
- .addRecipients

## God Nodes (most connected - your core abstractions)
1. `Database` - 274 edges
2. `create_app()` - 198 edges
3. `iso()` - 71 edges
4. `Settings` - 65 edges
5. `ApiError` - 60 edges
6. `ConsoleApi` - 47 edges
7. `generate_long_form()` - 46 edges
8. `TurnDetectionController` - 42 edges
9. `create_variant()` - 41 edges
10. `_require_writer()` - 40 edges

## Surprising Connections (you probably didn't know these)
- `ADR-0002 — Independence and the no-source-import rule (supersedes any in-process-import idea)` --references--> `AgentBrain`  [INFERRED]
  docs/migration/migration-adr.md → services/ai-runtime/src/voxora_ai/engine.py
- `M10 Audio Generation, Phase C — non-destructive variants (2026-11-13, verified this session)` --references--> `_page()`  [INFERRED]
  docs/implementation-audit.md → services/orchestrator/src/voxora/api.py
- `Assembly` --references--> `validate_audio_blob()`  [INFERRED]
  docs/superpowers/specs/2026-11-13-longform-generation-design.md → services/orchestrator/src/voxora/audio_assets.py
- `CRM integration — Squid (first integration, verified against source)` --references--> `NotSupportedError`  [INFERRED]
  docs/architecture.md → services/orchestrator/src/voxora/crm/base.py
- `Consent/suppression sync honesty (Phase 3)` --references--> `NotSupportedError`  [INFERRED]
  docs/implementation-audit.md → services/orchestrator/src/voxora/crm/base.py

## Import Cycles
- None detected.

## Communities (121 total, 18 thin omitted)

### Community 0 - "test_voice_providers.py"
Cohesion: 0.06
Nodes (31): Task 3: STT/TTS routing table exposure (P7), adapter_from_spec(), adapter_id(), LanguageRoutingTable, normalize_language(), provider_status(), ProviderAdapter, routing_table_from_settings() (+23 more)

### Community 1 - "media.rs"
Cohesion: 0.06
Nodes (44): assembler_closes_only_after_the_quiet_gap(), ChannelRing, closed_transport_surfaces_honestly(), decision_runs_exactly_once_for_one_utterance(), Encoding, Pcm16, Ulaw, end_to_end_scripted_media_exchange() (+36 more)

### Community 2 - "bridge.rs"
Cohesion: 0.05
Nodes (41): backend(), BridgeError, DialogNeverEnded, EmptyDialog, BridgeEvent, BridgeSummary, DialogBackend, empty_dialog_is_reported_honestly() (+33 more)

### Community 3 - "api.py"
Cohesion: 0.04
Nodes (40): get_voice_session(), lifespan(), _voice_session_view(), AgentCreate, AiDecideRequest, AudienceConsent, AudienceContact, AudienceImport (+32 more)

### Community 4 - "test_session_budgets.py"
Cohesion: 0.12
Nodes (25): utcnow(), check_budget_exhausted(), configured_ceilings(), _elapsed_seconds(), enforce_session_budgets(), _number(), _positive_setting(), _prior_budget_termination() (+17 more)

### Community 5 - "iso"
Cohesion: 0.10
Nodes (22): M1 — Make the simulation trustworthy at scale (✅ 2026-11-01), Item 1 — Multi-worker claiming safety (roadmap M4a), iso(), seed_demo(), assert_transition(), test_metrics_counters_reflect_domain_rows(), _campaign_with_one_recipient(), test_agent_crud_scoped() (+14 more)

### Community 6 - "test_bridge_agent.py"
Cohesion: 0.22
Nodes (12): capture(), _capture(), create_live_session(), FakeResponse, _grant_consent(), _seed_agent(), test_bridge_mode_never_ends_call_on_its_own(), test_bridge_mode_speaks_only_instructions() (+4 more)

### Community 7 - "CampaignEngine"
Cohesion: 0.18
Nodes (4): CampaignEngine, CampaignError, test_cannot_start_empty_campaign(), test_policy_blocked_recipients_never_dial()

### Community 8 - "Database"
Cohesion: 0.10
Nodes (5): process_squid_event(), Database, database_from_settings(), _percentile(), test_crm_connection_and_mappings_roundtrip()

### Community 9 - "endpointing.rs"
Cohesion: 0.08
Nodes (27): AdaptiveEndpointer, confidence_upgrades_with_overshoot(), continuation_withdraws_candidate_and_does_not_close_the_turn(), EndpointConfig, EndpointDecision, Candidate, Continued, Speaking (+19 more)

### Community 10 - "vad.rs"
Cohesion: 0.10
Nodes (21): background_noise_tolerance_is_adaptive_not_cliffed(), energy_vad_separates_speech_from_silence(), EnergyVad, FRAME_20MS_16K, loud_frame(), per_call_reset_clears_floor_and_state(), quiet_noise_frame(), short_noise_is_rejected() (+13 more)

### Community 11 - "paths.ts"
Cohesion: 0.04
Nodes (50): AudioBatchItem, PageInfo, PATH_Agents, PATH_AiDecide, PATH_AudioAssets, PATH_AudioAssetsByAssetId(), PATH_AudioAssetsByAssetIdDownload(), PATH_AudioAssetsGenerate (+42 more)

### Community 12 - "controller.rs"
Cohesion: 0.14
Nodes (23): backchannel_acknowledgement_does_not_cancel_playback(), call_cfg(), code_switching_grants_silence_grace_not_a_boundary(), completed_utterance_reaches_turn_complete(), concurrent_calls_are_isolated(), confidence_between(), ControllerConfig, ControllerSnapshot (+15 more)

### Community 13 - "semantic.rs"
Cohesion: 0.08
Nodes (18): book_appointment_for_is_incomplete(), book_appointment_for_monday_is_complete(), CORRECTION_CUES, eval(), HeuristicSemanticEvaluator, language_is_passenger_not_decider(), punctuated_question_is_classified_as_answerable(), PURE_FILLERS (+10 more)

### Community 14 - "LiveTurnEngine"
Cohesion: 0.06
Nodes (37): M7 — Live turn loop + model routing (P1), Integration test: PyInterviewBot consumes Voxora (DONE), M7 + M8 Completion Plan (Voxora-Studio), Review fix pass (whole-branch review findings C1, I1–I6), Review Focus, Rulings (pre-registered), Session addendum (post-plan execution), Task 2: Live turn loop mounted for the media backend (M7) (+29 more)

### Community 16 - "voice_sessions.py"
Cohesion: 0.07
Nodes (15): M5 — Make the integration contracts real (P0) — COMPLETE 2026-11-04, Task 2: DB storage — voice_boost_settings table + session override column, build_event(), deliver_webhook(), dispatch_session_events(), dispatch_session_events_via_pyreverseetl(), _event_envelope(), _FakeSource (+7 more)

### Community 17 - "create_app"
Cohesion: 0.07
Nodes (62): ApiError, _connection_view(), create_app(), _adapter_for(), add_recipients(), add_suppression(), ai_decide(), audio_provider_status() (+54 more)

### Community 18 - "barge_in.rs"
Cohesion: 0.11
Nodes (20): acknowledgements_are_backchannels_playback_survives(), BargeInConfig, BargeInGate, below_threshold_frame_resets_consecutive_count(), candidate_speech_after_n_frames_triggers(), corrections_reframe_backchannel_tokens_as_genuine(), custom_lexicon_replaces_default(), DEFAULT_BACKCHANNELS (+12 more)

### Community 20 - "generate_long_form"
Cohesion: 0.10
Nodes (29): M10 Audio Generation, Phase D — long-form generation (2026-11-13, verified this session), Self-review notes, Task 2: Run engine — generate chunks, assemble, state machine (`longform.py` part 2), Task 3: API routes + models + row lifecycle, download_audio_asset(), AudioFileStore, _acquire_run_lock(), _assemble_wav() (+21 more)

### Community 21 - "openrouter.py"
Cohesion: 0.12
Nodes (18): create_agent_from_env(), _safe_float(), build_agent(), _default_env(), make_client(), test_agent_brain_takes_over_turns_and_can_end(), respond(), test_default_transport_is_synchronous_client() (+10 more)

### Community 22 - "test_voice_boost_settings.py"
Cohesion: 0.05
Nodes (39): Global Constraints, Review Focus, Task 1: Rust Voice Boost settings seam, Task 3: voice_boost.py — models, resolution, session intake plumbing, Task 4: API routes — GET/PUT settings + intake validation, Task 5: Python ↔ Rust seam test (wheel-built path), Task 6: Roadmap + audit doc update, Voice Boost settings surface Implementation Plan (+31 more)

### Community 23 - "test_voice_session_checkpoints.py"
Cohesion: 0.09
Nodes (16): CheckpointFlusher, flush_checkpoint(), parse_snapshot(), recover_answers(), recover_session(), _flusher(), _seed_session(), test_corrupt_entry_shape_fails_closed_without_resurrection() (+8 more)

### Community 24 - "td_events.rs"
Cohesion: 0.09
Nodes (18): age_never_goes_negative(), DetectionSource, BargeIn, Controller, Endpointing, Semantic, Vad, event_carries_schema_version_and_full_identity() (+10 more)

### Community 26 - "Voxora Studio — Architecture"
Cohesion: 0.18
Nodes (7): Console (React), CRM integration — Squid (first integration, verified against source), Enforcement of honesty, Goal, Layout, Voice runtime (Rust), Voxora Studio — Architecture

### Community 27 - "SecretBox"
Cohesion: 0.17
Nodes (9): Orchestrator (FastAPI), crm_providers(), build_crm_adapter(), provider_catalog(), SecretBox, InvalidTransition, test_registry_builds_the_adapter(), test_encrypts_and_decrypts() (+1 more)

### Community 28 - "package.json"
Cohesion: 0.09
Nodes (22): dependencies, react, react-dom, devDependencies, @types/react, @types/react-dom, typescript, vite (+14 more)

### Community 29 - "App.tsx"
Cohesion: 0.10
Nodes (24): AgentRow, CallRow, Campaign, CampaignRow, ContactRow, Envelope, TurnConfig, TurnEngineView (+16 more)

### Community 31 - "HttpResponse"
Cohesion: 0.14
Nodes (6): build_url(), HttpResponse, HttpTransport, UrllibTransport, _http_error(), _http_error()

### Community 33 - "test_eligibility.py"
Cohesion: 0.47
Nodes (10): _campaign(), _contact(), _db(), test_backoff_is_exponential_and_capped(), test_calling_window_with_timezone_retry(), test_contact_suppression_blocks(), test_inside_window_is_eligible(), test_invalid_timezone_is_terminal() (+2 more)

### Community 34 - "PostgresDatabase"
Cohesion: 0.16
Nodes (4): _pg_url(), _PgConnection, PostgresDatabase, _translate_sqlite_sql()

### Community 35 - "wav.rs"
Cohesion: 0.14
Nodes (18): custom_header_goofiness_detected(), duration_at_8khz(), encode_pcm16_mono(), inspect(), le_u16(), le_u32(), rejects_garbage(), rejects_non_pcm16() (+10 more)

### Community 36 - "audio_batches.py"
Cohesion: 0.11
Nodes (13): validate_audio_blob(), _mock_wav(), compute_speech_analytics(), _decode_wav(), _rms_per_window(), test_validate_compressed_blob_honestly_reports_no_duration(), test_validate_rejects_empty_and_oversized(), test_validate_wav_blob_reports_duration_and_size() (+5 more)

### Community 37 - "test_twilio_adapter.py"
Cohesion: 0.18
Nodes (18): _adapter(), _engine_setup(), FakeClock, FakeTwilioTransport, _request(), test_429_retry_after_then_success(), test_busy_callback_requeues_recipient_for_retry(), test_callback_result_maps_documented_statuses() (+10 more)

### Community 38 - "dsp.rs"
Cohesion: 0.12
Nodes (14): bool_of(), config_from_settings_json(), DE_ESS_HZ, disabled_maps_to_bypass(), ENGINE_RATE, EnhancedFrame, LIMITER_LOOKAHEAD, NN_RATE (+6 more)

### Community 39 - "VoiceBoostStage"
Cohesion: 0.19
Nodes (3): EchoCanceller, LookAheadLimiter, VoiceBoostStage

### Community 40 - "pytest"
Cohesion: 0.11
Nodes (16): M3 — Real voice (the hard part), TelephonyEvent, _at(), extension(), telephony_result_from_runtime_json(), VoiceRuntimeTelephonyAdapter, test_campaign_lifecycle_transitions_are_explicit(), test_build_provider_requires_key_for_openai() (+8 more)

### Community 41 - "dispatch_pending_webhooks"
Cohesion: 0.10
Nodes (17): api_error_handler(), create_voice_session(), http_error_handler(), run_voice_session_turn(), squid_webhook(), terminate_voice_session(), twilio_status_callback(), twilio_twiml() (+9 more)

### Community 43 - "test_api.py"
Cohesion: 0.11
Nodes (15): _create_campaign(), _decide_payload(), _health(), _openrouter_client(), test_ai_decide_mock_path_is_deterministic_and_audited(), test_ai_decide_openrouter_success_records_provider_and_usage(), test_ai_decide_openrouter_unavailable_is_503(), test_ai_decide_openrouter_unconfigured_is_501() (+7 more)

### Community 44 - "turn.rs"
Cohesion: 0.14
Nodes (20): barge_in_allowed_after_guard(), barge_in_guard_blocks_early_interrupt(), full_conversation_lifecycle(), invalid_transitions_rejected(), InvalidSignal, many_turns_counted(), round_trip(), Signal (+12 more)

### Community 45 - "SquidCrmAdapter"
Cohesion: 0.22
Nodes (7): CanonicalContact, CrmError, _path(), SquidCrmAdapter, _string(), capabilities(), capabilities()

### Community 46 - "json"
Cohesion: 0.07
Nodes (43): build_app(), _clean_null_anyof(), generate_paths(), main(), path_constant(), ts_object(), ts_type(), _configured() (+35 more)

### Community 47 - "apiTypes.ts"
Cohesion: 0.05
Nodes (35): AgentCreate, AiDecideRequest, AudienceConsent, AudienceContact, AudienceImport, Body_create_audio_batch_api_v1_audio_batches_post, Body_preview_audio_batch_api_v1_audio_batches_preview_post, CampaignCreate (+27 more)

### Community 48 - "test_event_dispatch.py"
Cohesion: 0.20
Nodes (15): record_and_dispatch_event(), create_live_session(), FakeResponse, _grant_consent(), _seed_agent(), _session_payload(), test_delivery_failure_does_not_fail_turn(), test_later_event_does_not_redeliver_earlier_event() (+7 more)

### Community 49 - "build_tts_provider"
Cohesion: 0.11
Nodes (16): Task 2: TTS provider abstraction — mock + OpenAI, build_tts_provider(), OpenAITTSProvider, TTSProvider, TTSRequest, TTSResult, _FakeResponse, _FakeTransport (+8 more)

### Community 50 - "settle_voice_session"
Cohesion: 0.14
Nodes (10): Global Constraints, Task 5: Speech-analytics metadata (M8, P10), settle_voice_session(), test_engine_usage_persists_across_engines(), test_restart_recovery_terminates_voice_session(), _FakeSettings, test_no_audio_omits_speech_analytics(), test_settle_computes_and_stores_analytics() (+2 more)

### Community 51 - "security.py"
Cohesion: 0.19
Nodes (10): parse_squid_webhook(), redact(), safe_equal(), squid_signature(), twilio_signature(), utc_token(), VerifiedWebhook, verify_squid_signature() (+2 more)

### Community 52 - "compilerOptions"
Cohesion: 0.12
Nodes (15): compilerOptions, esModuleInterop, forceConsistentCasingInFileNames, jsx, lib, module, moduleResolution, noEmit (+7 more)

### Community 53 - "TurnEventType"
Cohesion: 0.12
Nodes (14): TurnEventType, EndpointCandidate, InterruptionDetected, ProviderFailed, Recovered, Rejected, SpeechEnded, SpeechStarted (+6 more)

### Community 54 - "VoiceBoostConfig"
Cohesion: 0.17
Nodes (8): config_round_trips_through_serde(), limiter_bounds_peak_under_overload(), settings_json_applies_profile_and_overrides(), VoiceBoostConfig, VoiceBoostProfile, Clear, Natural, Studio

### Community 55 - "Phase 1–3 update (2026-11-01, verified this session)"
Cohesion: 0.17
Nodes (12): CI on GitHub (Phase 1), Consent/suppression sync honesty (Phase 3), Console generated client + postgres compose (Phase 2), Not done / unchanged (still honest), Phase 1–3 update (2026-11-01, verified this session), Postgres storage + compat suite (Phase 2), Request-model tightening (Phase 3), Scheduling (Phase 2) (+4 more)

### Community 56 - "Ecosystem Migration — Architecture Decision Records (Phase 2)"
Cohesion: 0.18
Nodes (10): A. Squid CRM → Voxora (audience), ADR-0001 — Ownership boundaries (non-negotiable), ADR-0002 — Independence and the no-source-import rule (supersedes any in-process-import idea), ADR-0003 — Integration contracts (v1, all versioned envelopes), ADR-0004 — Migration discipline, ADR-0005 — Voxora internal modules to introduce (Phase 3), B. Voxora → PyInterviewBot (voice sessions), C. Voxora events (versioned webhooks out) (+2 more)

### Community 57 - "OpenRouterLLM"
Cohesion: 0.10
Nodes (7): _env_int(), OpenRouterError, OpenRouterLLM, _parse_reply(), _strip_json(), test_llm_decide_round_trip_pins_route_contract(), explode()

### Community 58 - "amazon_connect.py"
Cohesion: 0.14
Nodes (7): AmazonConnectError, AmazonConnectTelephonyAdapter, _attributes(), _duration_ms(), _iso(), _parse_ts(), unwrap_event()

### Community 59 - "Biquad"
Cohesion: 0.19
Nodes (8): Biquad, clipping_detector_counts_rail_samples(), de_esser_attenuates_sibilance_only(), DeEsser, lowcut_removes_dc_component(), media_bridge_with_voice_boost_still_completes_turns(), presence_eq_boosts_speech_band_but_not_bass(), sine()

### Community 60 - "voice_session_checkpoints.py"
Cohesion: 0.12
Nodes (5): effective_flush_interval(), should_flush(), TranscriptCheckpointError, CampaignWorker, test_dialing_effective_interval_is_boundary_exactly_2_5x_heartbeat()

### Community 61 - "test_ghl_adapter.py"
Cohesion: 0.29
Nodes (8): _adapter(), FakeLeadConnectorTransport, test_connection_success_and_auth_failure(), test_connection_test_reports_bad_location(), test_get_contact_and_suppression_states(), test_list_contacts_maps_and_pages_by_id_cursor(), test_requests_carry_auth_and_version_header(), test_sync_connection_applies_ghl_suppression()

### Community 62 - "test_longform_api.py"
Cohesion: 0.22
Nodes (15): APIFailOnceProvider, _fail_payload(), _generate_long(), test_delete_longform_cleans_chunk_files(), test_download_processing_asset_is_409_still_processing(), test_generate_long_caps(), test_generate_long_compressed_format_422(), test_generate_long_happy_path_ready_and_downloadable() (+7 more)

### Community 63 - "test_squid_adapter.py"
Cohesion: 0.26
Nodes (12): adapter(), FakeSquidTransport, test_call_activity_is_a_note_on_the_person(), test_call_activity_requires_call_id(), test_capabilities_declared(), test_create_contact_sends_idempotency_key(), test_field_discovery_marks_unsupported_capabilities(), test_list_contacts_maps_verified_person_shape() (+4 more)

### Community 64 - "TurnDetectionState"
Cohesion: 0.14
Nodes (13): TurnDetectionState, AiSpeaking, AiThinking, Ended, Idle, Interrupted, InterruptionCandidate, InTurn (+5 more)

### Community 65 - "test_campaign_engine.py"
Cohesion: 0.19
Nodes (9): ScriptedTelephonyAdapter, _db(), FakeClock, _result(), _setup(), test_dry_run_campaign_completes_and_records_simulated_calls(), test_idempotency_keys_are_unique_per_attempt(), test_restart_recovery_requeues_inflight() (+1 more)

### Community 66 - "engine_available"
Cohesion: 0.33
Nodes (4): engine_available(), extension_version(), extension_version_of(), test_wrapper_unavailable_raises_without_extension()

### Community 67 - "Ecosystem Migration — Capability Inventory (Phase 1)"
Cohesion: 0.29
Nodes (6): 1. MudFish (only upstream crawler; keep its lane), 2. QuillSift (only document/knowledge processing; keep its lane), 3. Squid CRM (owns contacts, segmentation, audiences, eligibility records; never executes calls), 4. Voxora Studio (owns telephony, voice agents, OpenRouter, call state, campaigns; never interview methodology), 5. PyInterviewBot (owns interview methodology only; consumes Voxora, never telephony/LLM-provider infra), Ecosystem Migration — Capability Inventory (Phase 1)

### Community 68 - "logging"
Cohesion: 0.16
Nodes (8): WAV contract, main(), configure_logging(), JsonFormatter, _format_with(), test_standard_extra_fields_are_promoted(), test_standard_logrecord_attributes_are_not_leaked(), test_underscore_prefixed_extras_keep_legacy_promotion()

### Community 69 - "_turn_engine_or_404"
Cohesion: 0.22
Nodes (17): delete_turn_engine(), feed_turn_agent_event(), feed_turn_frame(), feed_turn_lid(), feed_turn_provider_failure(), feed_turn_provider_recovery(), feed_turn_semantic(), feed_turn_transcript() (+9 more)

### Community 70 - ".process"
Cohesion: 0.29
Nodes (14): Agc, agc_boosts_quiet_speech_to_target_without_clipping(), bypass_preserves_bytes_exactly(), chunk_split_processing_is_deterministic(), empty_input_is_safe(), i16_of(), lcg_noise(), nnnoiseless_preserves_clean_speech_tone() (+6 more)

### Community 71 - "sigv4.py"
Cohesion: 0.12
Nodes (9): test_latency_is_deterministic_and_hash_derived(), test_respond_without_start_raises(), AwsCredentials, botocore_credentials(), provide(), _hmac(), sign_request(), static_credentials() (+1 more)

### Community 72 - "CrmAdapter"
Cohesion: 0.10
Nodes (6): CrmAdapter, CrmCapabilities, FieldInfo, NotSupportedError, WebhookVerification, InMemoryCrmAdapter

### Community 73 - "test_audio_batches.py"
Cohesion: 0.08
Nodes (23): Audio Generation Studio (M10), AudioBatchEngine, AudioBatchWorker, batch_report_csv(), BatchCsvError, BatchRateLimiter, parse_batch_csv(), _csv() (+15 more)

### Community 74 - "_page"
Cohesion: 0.18
Nodes (10): M10 Audio Generation, Phases A-B (2026-11-13, verified this session), Task 4: Models + API routes + DB listing, list_audio_assets(), list_audio_batches(), list_audio_variants(), list_calls(), list_campaigns(), list_contacts() (+2 more)

### Community 76 - "Settings"
Cohesion: 0.06
Nodes (46): Audio Generation Phase C (Variants) Implementation Plan, Global Constraints, Review Focus, Self-review notes, Task 1: Rust offline windowed-sinc resampler, Task 2: Rust `audio_postprocess` pyfunction (normalize, voice_boost, dispatch), Task 3: Python `variants.py` — WAV I/O, trim/channels, variant creation, Task 5: Docs + roadmap + ledger (+38 more)

### Community 77 - "test_audio_batch_api.py"
Cohesion: 0.08
Nodes (33): _import_payload(), _seed(), test_global_suppression_blocks_contact_with_recorded_rejection(), test_import_creates_campaign_with_provenance_and_preserves_squid_ids(), test_invalid_phone_and_garbage_are_rejected_with_validation_errors(), test_missing_consent_is_recorded_unknown_and_not_silently_widened(), test_reimport_is_idempotent_no_duplicate_members(), test_voice_consent_refusal_marks_suppressed_and_reports_reasons() (+25 more)

### Community 78 - "test_longform.py"
Cohesion: 0.14
Nodes (29): chunk_script(), MockTTSProvider, actor_db(), _chunk_entries(), FailOnceProvider, _mock_frames(), _para(), _payload() (+21 more)

### Community 79 - "sync_connection"
Cohesion: 0.20
Nodes (14): sync_connection(), _contact(), _records(), test_contract_capabilities_honestly_disable_unsupported_ops(), test_contract_connection_test_and_capabilities(), test_contract_create_then_get_round_trip(), test_contract_field_discovery_includes_required_canonical_fields(), test_contract_list_contacts_returns_page() (+6 more)

### Community 80 - "SemanticVerdict"
Cohesion: 0.25
Nodes (8): PendingBoundary, SemanticReport, SemanticVerdict, Complete, Correction, Filler, Incomplete, Question

### Community 81 - "TelephonyResult"
Cohesion: 0.18
Nodes (5): TelephonyResult, _basic(), _iso(), TwilioError, TwilioTelephonyAdapter

### Community 82 - "Risks"
Cohesion: 0.25
Nodes (7): Assumptions made and why, Compliance / legal (highest), Open questions, Project / honest-reporting risks, Risks, Risks, Assumptions, and Open Questions, Technical

### Community 83 - "generate_asset"
Cohesion: 0.09
Nodes (25): Audio Generation Phase D (Long-form) Implementation Plan, Global Constraints, Review Focus, Task 1: Chunker (`longform.py` part 1), Task 4: Docs + roadmap, A. Chunk manifest on the asset row + chunk files + assembly (CHOSEN), Anti-goals (failure even if it technically works), API (+17 more)

### Community 84 - "Candidates"
Cohesion: 0.25
Nodes (7): 1. WebRTC Audio Processing Module (via `webrtc-audio-processing` 2.1.0), 2. RNNoise (via `nnnoiseless` 0.5.2), 3. DeepFilterNet3 (via `deep-filter-rt` 0.1.1), 4. SpeexDSP (`speexdsp` rust-av bindings / `aec-rs` vendored C), Candidates, DSP engine evaluation (Voice Boost, M9), Selection

### Community 85 - "AudioGeneration.tsx"
Cohesion: 0.11
Nodes (26): AudioAsset, AudioBatchDefaults, AudioBatchJob, AudioBatchPreview, AudioProviderStatus, AudioGeneration(), AudioView, batchDefaults() (+18 more)

### Community 86 - "campaign.py"
Cohesion: 0.23
Nodes (7): decision_code(), EligibilityDecision, evaluate(), is_due(), next_backoff(), summarize(), _window_state()

### Community 87 - "downsampler_preserves_bandlimited_signal_rms"
Cohesion: 0.24
Nodes (5): Downsampler3, downsampler_preserves_bandlimited_signal_rms(), hermite(), Upsampler3, upsampler_emits_three_outputs_per_input_after_flush()

### Community 88 - "postprocess.rs"
Cohesion: 0.12
Nodes (35): count_clipped(), audio_postprocess_impl(), empty_ops_returns_input_with_diagnostics(), envelope(), normalize_op(), normalize_raises_quiet_signal_to_target_without_new_clipping(), normalize_reduces_gain_when_target_would_clip(), normalize_within_api_range_never_clips() (+27 more)

### Community 89 - "ConnectionTest"
Cohesion: 0.17
Nodes (9): ConnectionTest, ContactPage, test_call_activity_is_pushed_to_the_contacts_crm(), list_contacts(), test_connection(), test_sync_uses_adapter_and_imports_contacts(), describe_fields(), list_contacts() (+1 more)

### Community 91 - "OpenRouterAgent"
Cohesion: 0.11
Nodes (6): AI runtime (Python), AgentReply, AgentTurnError, MockAgent, turn_from_reply(), OpenRouterAgent

### Community 92 - "test_voice_turn_detection.py"
Cohesion: 0.25
Nodes (10): client(), _feed_silence(), _feed_speak(), test_bad_profile_and_unknown_kind_fail_honestly(), test_config_reports_every_feature(), test_engine_create_and_frame_feats(), test_every_feature_endpoint(), test_registry_eviction_is_bounded() (+2 more)

### Community 93 - "voxora-voice-runtime"
Cohesion: 0.50
Nodes (3): Contract notes, Modules, voxora-voice-runtime

### Community 94 - "Roadmap"
Cohesion: 0.20
Nodes (10): Explicit non-goals (patterns rejected from competitor adoption), M0 — Local, simulation-only showcase (current build ✅), M10 — Audio Generation Studio (the PRODUCE half), M2 — Real CRM breadth (Squid first, then one more), M4 — Production hygiene, M6 — Real-time media bridge (P1, extends M3's open media item), M8 — Integrity signals (P2), M9 + M10 — one mission: the complete voice pipeline (+2 more)

### Community 95 - "config.py"
Cohesion: 0.14
Nodes (10): create_app_from_env(), _bool(), _float(), _int(), _json_object_env(), TenantPrincipal, _settings(), test_metrics_exposes_expected_families() (+2 more)

### Community 96 - "Task 1: Model-profile dispatch + usage rows (P8)"
Cohesion: 0.09
Nodes (16): Task 1: Model-profile dispatch + usage rows (P8), builtin_model_profiles(), _configured_profile_names(), resolve_model_profile(), seed_model_profiles(), UnknownModelProfileError, _decide_payload(), _openrouter_client() (+8 more)

### Community 97 - "voxora-studio"
Cohesion: 0.67
Nodes (3): voxora-ai-runtime, voxora-orchestrator, voxora-studio

### Community 98 - "AgentEvent"
Cohesion: 0.50
Nodes (4): AgentEvent, ThinkingStarted, TtsEnded, TtsStarted

### Community 99 - "TTSProviderError"
Cohesion: 0.19
Nodes (4): TTSProviderError, test_generate_asset_provider_failure_leaves_no_partial_state(), generate(), StubFailOnce

### Community 100 - "LeadConnectorCrmAdapter"
Cohesion: 0.35
Nodes (3): LeadConnectorCrmAdapter, _string(), test_capabilities_are_honest()

### Community 101 - "._write"
Cohesion: 0.11
Nodes (15): new_id(), _asset_values(), test_assets_are_tenant_scoped(), test_count_by_status(), test_create_get_roundtrip_decodes_history(), test_delete_returns_true_then_missing(), test_list_paging_and_title_search(), test_update_title_and_status() (+7 more)

### Community 102 - "CallRequest"
Cohesion: 0.10
Nodes (10): overview(), telephony_providers(), CallRequest, TelephonyAdapter, _at(), MockTelephonyAdapter, _transcript(), build_telephony_adapter() (+2 more)

### Community 107 - "voice_turn_detection.py"
Cohesion: 0.22
Nodes (6): now_ms(), _raise_value_error(), _require_runtime(), TurnDetectionError, TurnDetectionUnavailable, test_wrapper_validation_is_explicit()

### Community 108 - "_FakePyReverseETL"
Cohesion: 0.18
Nodes (7): Audio Generation Studio, Packaging: pip and uv, Usage, _FakePyReverseETL, BaseConnector, ConnectorError, WebhookConnector

### Community 111 - "Implementation Audit (honest verification record)"
Cohesion: 0.14
Nodes (14): AI runtime, Assumptions made (not verified), Console (React + Vite + TS), Docker Compose (executed after the first audit pass), Environment (verified), Honest gaps vs. master prompt, Implementation Audit (honest verification record), M10 Audio Generation, Phase C — non-destructive variants (2026-11-13, verified this session) (+6 more)

### Community 112 - "AudioGenerationError"
Cohesion: 0.17
Nodes (8): Audio Generation Phase A–B Implementation Plan, Global Constraints, Review Focus, Task 1: audio_assets table + Settings storage path, Task 3: audio_assets.py — file store + validation, Task 4: API routes, Task 5: roadmap + audit docs, AudioGenerationError

### Community 113 - "Voxora Studio"
Cohesion: 0.13
Nodes (15): Contributing, Development, Documentation, Features / Highlights, Installation, Known issues and deferred work, License, Project status (+7 more)

### Community 114 - "Audio Generation Studio (M10 Phase A–B) — design"
Cohesion: 0.33
Nodes (5): Approaches considered, Audio Generation Studio (M10 Phase A–B) — design, Binding decisions, Intent, Left to the builder

### Community 115 - "Voice Boost settings surface — design (small)"
Cohesion: 0.33
Nodes (5): Approaches considered, Binding decisions, Intent, Left to the builder, Voice Boost settings surface — design (small)

### Community 119 - "Near-term production hygiene — design (small)"
Cohesion: 0.50
Nodes (3): Item 2 — Prometheus metrics endpoint (roadmap M4c), Item 3 — Second CRM adapter (roadmap M2), Near-term production hygiene — design (small)

## Knowledge Gaps
- **86 isolated node(s):** `@types/react`, `@types/react-dom`, `typescript`, `voxora-voice-runtime`, `voxora_voice_runtime` (+81 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 925 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **18 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `M9 Voice Boost settings surface (2026-11-13, verified this session)` connect `Implementation Audit (honest verification record)` to `dsp.rs`, `test_voice_boost_settings.py`?**
  _High betweenness centrality (0.315) - this node is a cross-community bridge._
- **Are the 139 inferred relationships involving `Database` (e.g. with `M1 — Make the simulation trustworthy at scale (✅ 2026-11-01)` and `Global Constraints`) actually correct?**
  _`Database` has 139 INFERRED edges - model-reasoned connections that need verification._
- **What connects `@types/react`, `@types/react-dom`, `typescript` to the rest of the system?**
  _86 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `test_voice_providers.py` be split into smaller, more focused modules?**
  _Cohesion score 0.0563165905631659 - nodes in this community are weakly interconnected._
- **Why does `config_from_settings_json()` connect `dsp.rs` to `postprocess.rs`, `VoiceBoostConfig`, `Implementation Audit (honest verification record)`?**
  _High betweenness centrality (0.315) - this node is a cross-community bridge._
- **Are the 52 inferred relationships involving `create_app()` (e.g. with `build_app()` and `OpenRouterError`) actually correct?**
  _`create_app()` has 52 INFERRED edges - model-reasoned connections that need verification._
- **Should `media.rs` be split into smaller, more focused modules?**
  _Cohesion score 0.05894736842105263 - nodes in this community are weakly interconnected._