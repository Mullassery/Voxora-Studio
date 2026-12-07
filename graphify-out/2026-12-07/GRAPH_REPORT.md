# Graph Report - Voxora-Studio  (2026-12-07)

## Corpus Check
- 148 files · ~152,399 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 10 file(s) not represented in the graph (top: (none) 4, .typed 2, .example 1)

## Summary
- 3260 nodes · 8622 edges · 129 communities (108 shown, 21 thin omitted)
- Extraction: 86% EXTRACTED · 14% INFERRED · 0% AMBIGUOUS · INFERRED: 1214 edges (avg confidence: 0.91)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `d32a4f0f`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- test_voice_providers.py
- media.rs
- bridge.rs
- api.py
- eligibility.py
- iso
- enforce_session_budgets
- turn.rs
- Database
- endpointing.rs
- vad.rs
- paths.ts
- controller.rs
- semantic.rs
- LiveTurnEngine
- pytest
- voice_sessions.py
- create_app
- barge_in.rs
- TurnDetectionController
- generate_long_form
- test_openrouter.py
- test_voice_boost_settings.py
- .get_voice_session
- td_events.rs
- test_twilio_webhooks.py
- Voxora Studio — Architecture
- test_campaign_engine.py
- package.json
- App.tsx
- TurnDetectionEngine
- HttpResponse
- ConsoleApi
- test_longform_api.py
- Audio Generation Phase C — Formats + Non-Destructive Variants (Design)
- create_variant
- tts_generation.py
- test_twilio_adapter.py
- dsp.rs
- VoiceBoostStage
- voice_runtime.py
- test_audio_batch_api.py
- CampaignEngine
- test_api.py
- _error_body
- SquidCrmAdapter
- test_voice_sessions.py
- apiTypes.ts
- test_event_dispatch.py
- build_tts_provider
- OpenRouterAgent
- security.py
- compilerOptions
- TurnEventType
- VoiceBoostConfig
- AudioBatchEngine
- Ecosystem Migration — Architecture Decision Records (Phase 2)
- openrouter.py
- CallRequest
- Biquad
- SecretBox
- test_ghl_adapter.py
- test_webhook_replay.py
- test_squid_adapter.py
- TurnDetectionState
- config.py
- Phase 1–3 update (2026-11-01, verified this session)
- Ecosystem Migration — Capability Inventory (Phase 1)
- logging
- voice_turn_detection.py
- .process
- sigv4.py
- CanonicalContact
- audio_batches.py
- test_multi_provider.py
- CheckpointQueue
- test_variants.py
- create_live_session
- test_longform.py
- test_amazon_connect_events.py
- SemanticVerdict
- Amazon Connect integration
- Risks
- generate_asset
- Candidates
- AudioGeneration.tsx
- json
- downsampler_preserves_bandlimited_signal_rms
- postprocess.rs
- ConnectionTest
- AgentReply
- AgentBrain
- Phase 4 design spike: live AI audio over Amazon Connect
- voxora-voice-runtime
- Roadmap
- _turn_engine_or_404
- Task 1: Model-profile dispatch + usage rows (P8)
- voxora-studio
- AgentEvent
- TTSProviderError
- test_voice_turn_detection.py
- LeadConnectorCrmAdapter
- registry.py
- voxora-voice-runtime
- voxora_voice_runtime
- _FakePyReverseETL
- settle_voice_session
- Item 1 — Multi-worker claiming safety (roadmap M4a)
- typing
- Implementation Audit (honest verification record)
- engine_available
- Voxora Studio
- Audio Generation Studio (M10 Phase A–B) — design
- Voice Boost settings surface — design (small)
- AmazonConnectTelephonyAdapter
- NullEchoCanceller
- Settings
- .addRecipients
- .create_audio_asset
- .replaceMappings
- prometheus_metrics

## God Nodes (most connected - your core abstractions)
1. `Database` - 277 edges
2. `create_app()` - 206 edges
3. `Settings` - 75 edges
4. `iso()` - 71 edges
5. `ApiError` - 61 edges
6. `ConsoleApi` - 49 edges
7. `generate_long_form()` - 46 edges
8. `TurnDetectionController` - 42 edges
9. `CampaignEngine` - 42 edges
10. `create_variant()` - 41 edges

## Surprising Connections (you probably didn't know these)
- `ADR-0002 — Independence and the no-source-import rule (supersedes any in-process-import idea)` --references--> `AgentBrain`  [INFERRED]
  docs/migration/migration-adr.md → services/ai-runtime/src/voxora_ai/engine.py
- `M10 Audio Generation, Phase C — non-destructive variants (2026-11-13, verified this session)` --references--> `_page()`  [INFERRED]
  docs/implementation-audit.md → services/orchestrator/src/voxora/api.py
- `Assembly` --references--> `validate_audio_blob()`  [INFERRED]
  docs/superpowers/specs/2026-11-13-longform-generation-design.md → services/orchestrator/src/voxora/audio_assets.py
- `Task 4: API routes` --references--> `AudioGenerationError`  [INFERRED]
  docs/superpowers/plans/2026-11-13-audio-generation-ab.md → services/orchestrator/src/voxora/audio_assets.py
- `CRM integration — Squid (first integration, verified against source)` --references--> `NotSupportedError`  [INFERRED]
  docs/architecture.md → services/orchestrator/src/voxora/crm/base.py

## Import Cycles
- None detected.

## Communities (129 total, 21 thin omitted)

### Community 0 - "test_voice_providers.py"
Cohesion: 0.05
Nodes (32): M7 + M8 completion (2026-11-12, verified this session), M5 — Make the integration contracts real (P0) — COMPLETE 2026-11-04, Task 3: STT/TTS routing table exposure (P7), adapter_from_spec(), adapter_id(), LanguageRoutingTable, normalize_language(), ProviderAdapter (+24 more)

### Community 1 - "media.rs"
Cohesion: 0.06
Nodes (44): assembler_closes_only_after_the_quiet_gap(), ChannelRing, closed_transport_surfaces_honestly(), decision_runs_exactly_once_for_one_utterance(), Encoding, Pcm16, Ulaw, end_to_end_scripted_media_exchange() (+36 more)

### Community 2 - "bridge.rs"
Cohesion: 0.05
Nodes (41): backend(), BridgeError, DialogNeverEnded, EmptyDialog, BridgeEvent, BridgeSummary, DialogBackend, empty_dialog_is_reported_honestly() (+33 more)

### Community 3 - "api.py"
Cohesion: 0.05
Nodes (36): AgentCreate, AiDecideRequest, AudienceConsent, AudienceContact, AudienceImport, AudioAssetGenerate, AudioBatchDefaults, AudioBatchRecord (+28 more)

### Community 4 - "eligibility.py"
Cohesion: 0.11
Nodes (20): EligibilityDecision, evaluate(), is_due(), next_backoff(), summarize(), _window_state(), _pg_url(), _PgConnection (+12 more)

### Community 5 - "iso"
Cohesion: 0.08
Nodes (25): M10 Audio Generation, Phases E-G (2026-11-20, verified this session), M1 — Make the simulation trustworthy at scale (✅ 2026-11-01), iso(), new_id(), seed_demo(), assert_transition(), _engine(), test_metrics_counters_reflect_domain_rows() (+17 more)

### Community 6 - "enforce_session_budgets"
Cohesion: 0.18
Nodes (12): parse_iso(), utcnow(), configured_ceilings(), _elapsed_seconds(), enforce_session_budgets(), _number(), _positive_setting(), _prior_budget_termination() (+4 more)

### Community 7 - "turn.rs"
Cohesion: 0.15
Nodes (20): barge_in_allowed_after_guard(), barge_in_guard_blocks_early_interrupt(), full_conversation_lifecycle(), invalid_transitions_rejected(), InvalidSignal, many_turns_counted(), round_trip(), Signal (+12 more)

### Community 8 - "Database"
Cohesion: 0.10
Nodes (5): Database, _percentile(), test_count_by_status(), test_list_paging_and_title_search(), test_crm_connection_and_mappings_roundtrip()

### Community 9 - "endpointing.rs"
Cohesion: 0.08
Nodes (27): AdaptiveEndpointer, confidence_upgrades_with_overshoot(), continuation_withdraws_candidate_and_does_not_close_the_turn(), EndpointConfig, EndpointDecision, Candidate, Continued, Speaking (+19 more)

### Community 10 - "vad.rs"
Cohesion: 0.10
Nodes (21): background_noise_tolerance_is_adaptive_not_cliffed(), energy_vad_separates_speech_from_silence(), EnergyVad, FRAME_20MS_16K, loud_frame(), per_call_reset_clears_floor_and_state(), quiet_noise_frame(), short_noise_is_rejected() (+13 more)

### Community 11 - "paths.ts"
Cohesion: 0.04
Nodes (56): AudioBatchItem, Campaign, CampaignRow, ConnectionCheck, PageInfo, PATH_Agents, PATH_AiDecide, PATH_AudioAssets (+48 more)

### Community 12 - "controller.rs"
Cohesion: 0.14
Nodes (23): backchannel_acknowledgement_does_not_cancel_playback(), call_cfg(), code_switching_grants_silence_grace_not_a_boundary(), completed_utterance_reaches_turn_complete(), concurrent_calls_are_isolated(), confidence_between(), ControllerConfig, ControllerSnapshot (+15 more)

### Community 13 - "semantic.rs"
Cohesion: 0.08
Nodes (18): book_appointment_for_is_incomplete(), book_appointment_for_monday_is_complete(), CORRECTION_CUES, eval(), HeuristicSemanticEvaluator, language_is_passenger_not_decider(), punctuated_question_is_classified_as_answerable(), PURE_FILLERS (+10 more)

### Community 14 - "LiveTurnEngine"
Cohesion: 0.05
Nodes (39): What PyInterviewBot gets, M7 — Live turn loop + model routing (P1), Integration test: PyInterviewBot consumes Voxora (DONE), M7 + M8 Completion Plan (Voxora-Studio), Review fix pass (whole-branch review findings C1, I1–I6), Review Focus, Rulings (pre-registered), Session addendum (post-plan execution) (+31 more)

### Community 15 - "pytest"
Cohesion: 0.15
Nodes (27): AmazonConnectError, unwrap_event(), static_credentials(), _adapter(), _connect_settings(), _detail(), FakeAwsTransport, _request() (+19 more)

### Community 16 - "voice_sessions.py"
Cohesion: 0.06
Nodes (14): Task 2: DB storage — voice_boost_settings table + session override column, build_event(), deliver_webhook(), dispatch_session_events(), dispatch_session_events_via_pyreverseetl(), _event_envelope(), _FakeSource, signed_envelope_body() (+6 more)

### Community 17 - "create_app"
Cohesion: 0.05
Nodes (78): ApiError, create_app(), _adapter_for(), add_recipients(), add_suppression(), ai_decide(), amazon_connect_test(), _batch_defaults() (+70 more)

### Community 18 - "barge_in.rs"
Cohesion: 0.11
Nodes (20): acknowledgements_are_backchannels_playback_survives(), BargeInConfig, BargeInGate, below_threshold_frame_resets_consecutive_count(), candidate_speech_after_n_frames_triggers(), corrections_reframe_backchannel_tokens_as_genuine(), custom_lexicon_replaces_default(), DEFAULT_BACKCHANNELS (+12 more)

### Community 20 - "generate_long_form"
Cohesion: 0.13
Nodes (23): M10 Audio Generation, Phase D — long-form generation (2026-11-13, verified this session), Self-review notes, Task 3: API routes + models + row lifecycle, AudioGenerationError, _acquire_run_lock(), _check_runnable(), _chunk_entry(), _chunk_path() (+15 more)

### Community 21 - "test_openrouter.py"
Cohesion: 0.15
Nodes (15): build_agent(), _default_env(), make_client(), test_agent_brain_takes_over_turns_and_can_end(), respond(), test_default_transport_is_synchronous_client(), test_end_call_flag_and_local_end_keywords(), test_health_and_key_model_requirements() (+7 more)

### Community 22 - "test_voice_boost_settings.py"
Cohesion: 0.08
Nodes (28): Global Constraints, Review Focus, Task 1: Rust Voice Boost settings seam, Task 4: API routes — GET/PUT settings + intake validation, Task 5: Python ↔ Rust seam test (wheel-built path), Task 6: Roadmap + audit doc update, Voice Boost settings surface Implementation Plan, builtin_voice_boost_settings() (+20 more)

### Community 23 - ".get_voice_session"
Cohesion: 0.06
Nodes (32): utc_token(), check_budget_exhausted(), CheckpointFlusher, flush_checkpoint(), parse_snapshot(), recover_answers(), recover_session(), TranscriptCheckpointError (+24 more)

### Community 24 - "td_events.rs"
Cohesion: 0.09
Nodes (18): age_never_goes_negative(), DetectionSource, BargeIn, Controller, Endpointing, Semantic, Vad, event_carries_schema_version_and_full_identity() (+10 more)

### Community 25 - "test_twilio_webhooks.py"
Cohesion: 0.29
Nodes (10): _configured(), _create_conversation(), _signed_form(), test_async_provider_leaves_calls_in_flight_not_fake_completed(), test_recording_callback_for_unknown_call_is_404(), test_recording_callback_stores_pointer_and_emits_recording_ready(), test_status_callback_settles_call_end_to_end(), test_status_callback_unknown_call_sid_is_404() (+2 more)

### Community 26 - "Voxora Studio — Architecture"
Cohesion: 0.25
Nodes (8): AI runtime (Python), Console (React), CRM integration — Squid (first integration, verified against source), Enforcement of honesty, Goal, Layout, Voice runtime (Rust), Voxora Studio — Architecture

### Community 27 - "test_campaign_engine.py"
Cohesion: 0.18
Nodes (12): CampaignError, _db(), FakeClock, _result(), _setup(), test_cannot_start_empty_campaign(), test_dry_run_campaign_completes_and_records_simulated_calls(), test_idempotency_keys_are_unique_per_attempt() (+4 more)

### Community 28 - "package.json"
Cohesion: 0.09
Nodes (22): dependencies, react, react-dom, devDependencies, @types/react, @types/react-dom, typescript, vite (+14 more)

### Community 29 - "App.tsx"
Cohesion: 0.08
Nodes (32): AgentRow, CallRow, ConnectionTestReport, ContactRow, Envelope, TelephonyProvider, TelephonyProvidersResponse, TurnConfig (+24 more)

### Community 31 - "HttpResponse"
Cohesion: 0.17
Nodes (7): Orchestrator (FastAPI), build_url(), HttpResponse, HttpTransport, UrllibTransport, _http_error(), _http_error()

### Community 33 - "test_longform_api.py"
Cohesion: 0.22
Nodes (15): APIFailOnceProvider, _fail_payload(), _generate_long(), test_delete_longform_cleans_chunk_files(), test_download_processing_asset_is_409_still_processing(), test_generate_long_caps(), test_generate_long_compressed_format_422(), test_generate_long_happy_path_ready_and_downloadable() (+7 more)

### Community 34 - "Audio Generation Phase C — Formats + Non-Destructive Variants (Design)"
Cohesion: 0.12
Nodes (16): A. Offline DSP seam in Rust + variant engine in Python (CHOSEN), Anti-goals (failure even if it technically works), Approaches considered, Audio Generation Phase C — Formats + Non-Destructive Variants (Design), B. Pure-Python post-processing (rejected), Builder-check calls (settled 2026-11-13; these are MY calls, recorded for review), C. Whole variant engine in Rust (rejected), Constraints (+8 more)

### Community 35 - "create_variant"
Cohesion: 0.19
Nodes (9): _apply_rust_op(), _convert_channels(), create_variant(), _frames_to_i16(), _i16_to_frames(), load_extension(), _read_parent_wav(), _trim_silence() (+1 more)

### Community 36 - "tts_generation.py"
Cohesion: 0.10
Nodes (15): validate_audio_blob(), _assemble_wav(), _mock_wav(), compute_speech_analytics(), _decode_wav(), _rms_per_window(), test_validate_compressed_blob_honestly_reports_no_duration(), test_validate_rejects_empty_and_oversized() (+7 more)

### Community 37 - "test_twilio_adapter.py"
Cohesion: 0.15
Nodes (20): TwilioError, _adapter(), _engine_setup(), FakeClock, FakeTwilioTransport, _request(), test_429_retry_after_then_success(), test_busy_callback_requeues_recipient_for_retry() (+12 more)

### Community 38 - "dsp.rs"
Cohesion: 0.12
Nodes (14): bool_of(), config_from_settings_json(), DE_ESS_HZ, disabled_maps_to_bypass(), ENGINE_RATE, EnhancedFrame, LIMITER_LOOKAHEAD, NN_RATE (+6 more)

### Community 39 - "VoiceBoostStage"
Cohesion: 0.19
Nodes (3): EchoCanceller, LookAheadLimiter, VoiceBoostStage

### Community 40 - "voice_runtime.py"
Cohesion: 0.14
Nodes (11): _at(), extension(), telephony_result_from_runtime_json(), VoiceRuntimeTelephonyAdapter, _canonical_payload(), _request(), test_adapter_idempotent_on_idempotency_key(), test_live_calls_refused_for_simulation_providers() (+3 more)

### Community 41 - "test_audio_batch_api.py"
Cohesion: 0.26
Nodes (11): _stub_engine(), StubFailOnce, test_create_process_report_download_and_tenant_isolation(), test_list_batches_uses_page_envelope(), test_preview_rejects_unknown_columns_and_bad_defaults(), test_preview_validates_without_queuing(), test_retry_failed_only_and_conflict(), test_system_info_exposes_audio_settings_without_secrets() (+3 more)

### Community 42 - "CampaignEngine"
Cohesion: 0.15
Nodes (3): CampaignEngine, decision_code(), CampaignWorker

### Community 43 - "test_api.py"
Cohesion: 0.11
Nodes (15): _create_campaign(), _decide_payload(), _health(), _openrouter_client(), test_ai_decide_mock_path_is_deterministic_and_audited(), test_ai_decide_openrouter_success_records_provider_and_usage(), test_ai_decide_openrouter_unavailable_is_503(), test_ai_decide_openrouter_unconfigured_is_501() (+7 more)

### Community 44 - "_error_body"
Cohesion: 0.11
Nodes (17): Task 4: Models + API routes + DB listing, _connection_view(), amazon_connect_event(), api_error_handler(), http_error_handler(), list_connections(), twilio_status_callback(), twilio_twiml() (+9 more)

### Community 45 - "SquidCrmAdapter"
Cohesion: 0.26
Nodes (4): CrmError, _path(), SquidCrmAdapter, _string()

### Community 46 - "test_voice_sessions.py"
Cohesion: 0.20
Nodes (21): _bridge_payload(), _enable_connect(), test_bridge_mode_on_connect_is_refused_before_dialing(), test_bridge_mode_on_default_mock_provider_is_refused(), test_dry_run_interview_over_connect_never_contacts_aws(), test_instruction_capabilities_follow_the_session_provider(), test_live_interview_over_connect_settles_from_contact_event(), test_non_bridge_session_on_connect_still_allowed() (+13 more)

### Community 47 - "apiTypes.ts"
Cohesion: 0.06
Nodes (33): AgentCreate, AiDecideRequest, AudienceConsent, AudienceContact, AudienceImport, Body_create_audio_batch_api_v1_audio_batches_post, Body_preview_audio_batch_api_v1_audio_batches_preview_post, CampaignCreate (+25 more)

### Community 48 - "test_event_dispatch.py"
Cohesion: 0.22
Nodes (14): create_live_session(), FakeResponse, _grant_consent(), _seed_agent(), _session_payload(), test_delivery_failure_does_not_fail_turn(), test_later_event_does_not_redeliver_earlier_event(), fake_transport() (+6 more)

### Community 49 - "build_tts_provider"
Cohesion: 0.11
Nodes (17): Task 2: TTS provider abstraction — mock + OpenAI, audio_provider_status(), build_tts_provider(), OpenAITTSProvider, TTSRequest, TTSResult, _FakeResponse, _FakeTransport (+9 more)

### Community 51 - "security.py"
Cohesion: 0.21
Nodes (8): parse_squid_webhook(), redact(), safe_equal(), squid_signature(), twilio_signature(), VerifiedWebhook, verify_squid_signature(), verify_twilio_signature()

### Community 52 - "compilerOptions"
Cohesion: 0.12
Nodes (15): compilerOptions, esModuleInterop, forceConsistentCasingInFileNames, jsx, lib, module, moduleResolution, noEmit (+7 more)

### Community 53 - "TurnEventType"
Cohesion: 0.12
Nodes (14): TurnEventType, EndpointCandidate, InterruptionDetected, ProviderFailed, Recovered, Rejected, SpeechEnded, SpeechStarted (+6 more)

### Community 54 - "VoiceBoostConfig"
Cohesion: 0.17
Nodes (8): config_round_trips_through_serde(), limiter_bounds_peak_under_overload(), settings_json_applies_profile_and_overrides(), VoiceBoostConfig, VoiceBoostProfile, Clear, Natural, Studio

### Community 55 - "AudioBatchEngine"
Cohesion: 0.19
Nodes (3): Audio Generation Studio (M10), AudioBatchEngine, AudioBatchWorker

### Community 56 - "Ecosystem Migration — Architecture Decision Records (Phase 2)"
Cohesion: 0.18
Nodes (10): A. Squid CRM → Voxora (audience), ADR-0001 — Ownership boundaries (non-negotiable), ADR-0002 — Independence and the no-source-import rule (supersedes any in-process-import idea), ADR-0003 — Integration contracts (v1, all versioned envelopes), ADR-0004 — Migration discipline, ADR-0005 — Voxora internal modules to introduce (Phase 3), B. Voxora → PyInterviewBot (voice sessions), C. Voxora events (versioned webhooks out) (+2 more)

### Community 57 - "openrouter.py"
Cohesion: 0.13
Nodes (10): create_agent_from_env(), _env_int(), OpenRouterError, OpenRouterLLM, _parse_reply(), _safe_float(), _strip_json(), test_llm_decide_round_trip_pins_route_contract() (+2 more)

### Community 58 - "CallRequest"
Cohesion: 0.08
Nodes (13): _attributes(), _duration_ms(), _iso(), _parse_ts(), CallRequest, TelephonyEvent, TelephonyResult, _at() (+5 more)

### Community 59 - "Biquad"
Cohesion: 0.19
Nodes (8): Biquad, clipping_detector_counts_rail_samples(), de_esser_attenuates_sibilance_only(), DeEsser, lowcut_removes_dc_component(), media_bridge_with_voice_boost_still_completes_turns(), presence_eq_boosts_speech_band_but_not_bass(), sine()

### Community 60 - "SecretBox"
Cohesion: 0.22
Nodes (7): crm_providers(), build_crm_adapter(), provider_catalog(), SecretBox, test_registry_builds_the_adapter(), test_encrypts_and_decrypts(), test_wrong_key_rejected()

### Community 61 - "test_ghl_adapter.py"
Cohesion: 0.29
Nodes (8): _adapter(), FakeLeadConnectorTransport, test_connection_success_and_auth_failure(), test_connection_test_reports_bad_location(), test_get_contact_and_suppression_states(), test_list_contacts_maps_and_pages_by_id_cursor(), test_requests_carry_auth_and_version_header(), test_sync_connection_applies_ghl_suppression()

### Community 62 - "test_webhook_replay.py"
Cohesion: 0.44
Nodes (11): _contact_names(), _create_connection(), _delivery(), _person_payload(), _post(), _secret(), _sign(), test_duplicate_delivery_of_same_event_is_noop() (+3 more)

### Community 63 - "test_squid_adapter.py"
Cohesion: 0.26
Nodes (12): adapter(), FakeSquidTransport, test_call_activity_is_a_note_on_the_person(), test_call_activity_requires_call_id(), test_capabilities_declared(), test_create_contact_sends_idempotency_key(), test_field_discovery_marks_unsupported_capabilities(), test_list_contacts_maps_verified_person_shape() (+4 more)

### Community 64 - "TurnDetectionState"
Cohesion: 0.14
Nodes (13): TurnDetectionState, AiSpeaking, AiThinking, Ended, Idle, Interrupted, InterruptionCandidate, InTurn (+5 more)

### Community 65 - "config.py"
Cohesion: 0.09
Nodes (15): create_app_from_env(), _bool(), _float(), _int(), is_live_telephony(), _json_object_env(), TenantPrincipal, client() (+7 more)

### Community 66 - "Phase 1–3 update (2026-11-01, verified this session)"
Cohesion: 0.18
Nodes (11): CI on GitHub (Phase 1), Consent/suppression sync honesty (Phase 3), Console generated client + postgres compose (Phase 2), Not done / unchanged (still honest), Phase 1–3 update (2026-11-01, verified this session), Request-model tightening (Phase 3), Scheduling (Phase 2), Twilio telephony adapter (Phase 5, verified 2026-11-01) (+3 more)

### Community 67 - "Ecosystem Migration — Capability Inventory (Phase 1)"
Cohesion: 0.29
Nodes (6): 1. MudFish (only upstream crawler; keep its lane), 2. QuillSift (only document/knowledge processing; keep its lane), 3. Squid CRM (owns contacts, segmentation, audiences, eligibility records; never executes calls), 4. Voxora Studio (owns telephony, voice agents, OpenRouter, call state, campaigns; never interview methodology), 5. PyInterviewBot (owns interview methodology only; consumes Voxora, never telephony/LLM-provider infra), Ecosystem Migration — Capability Inventory (Phase 1)

### Community 68 - "logging"
Cohesion: 0.17
Nodes (8): WAV contract, main(), configure_logging(), JsonFormatter, _format_with(), test_standard_extra_fields_are_promoted(), test_standard_logrecord_attributes_are_not_leaked(), test_underscore_prefixed_extras_keep_legacy_promotion()

### Community 69 - "voice_turn_detection.py"
Cohesion: 0.20
Nodes (5): now_ms(), _raise_value_error(), _require_runtime(), TurnDetectionError, TurnDetectionUnavailable

### Community 70 - ".process"
Cohesion: 0.29
Nodes (14): Agc, agc_boosts_quiet_speech_to_target_without_clipping(), bypass_preserves_bytes_exactly(), chunk_split_processing_is_deterministic(), empty_input_is_safe(), i16_of(), lcg_noise(), nnnoiseless_preserves_clean_speech_tone() (+6 more)

### Community 71 - "sigv4.py"
Cohesion: 0.09
Nodes (13): test_latency_is_deterministic_and_hash_derived(), test_respond_without_start_raises(), assume_role_credentials(), fetch(), text(), provide(), AwsCredentials, botocore_credentials() (+5 more)

### Community 72 - "CanonicalContact"
Cohesion: 0.08
Nodes (20): CanonicalContact, CrmAdapter, FieldInfo, NotSupportedError, WebhookVerification, sync_connection(), _contact(), InMemoryCrmAdapter (+12 more)

### Community 73 - "audio_batches.py"
Cohesion: 0.13
Nodes (20): batch_report_csv(), BatchCsvError, BatchRateLimiter, parse_batch_csv(), _csv(), _engine(), FailOnceProvider, test_batch_rate_limiter_spaces_calls_with_injected_clock() (+12 more)

### Community 74 - "test_multi_provider.py"
Cohesion: 0.22
Nodes (9): _both_settings(), _campaign(), test_enabled_providers_default_first_and_simulators_always(), test_engine_dials_each_campaign_through_its_own_provider(), test_extra_provider_config_is_validated(), test_live_calls_allowed_when_any_carrier_enabled(), test_provider_status_reports_enabled_default_and_no_secrets(), test_twilio_connection_test_reads_account_without_dialing() (+1 more)

### Community 76 - "test_variants.py"
Cohesion: 0.21
Nodes (18): _make_parent(), settings(), _sine_blob(), test_missing_extension_raises_runtime_error(), test_mono_to_stereo_doubles_frames(), test_non_16bit_parent_refused_honestly(), test_normalize_via_real_extension_raises_peak(), test_ops_apply_in_listed_order_and_record_history() (+10 more)

### Community 77 - "create_live_session"
Cohesion: 0.06
Nodes (52): _import_payload(), _seed(), test_global_suppression_blocks_contact_with_recorded_rejection(), test_import_creates_campaign_with_provenance_and_preserves_squid_ids(), test_invalid_phone_and_garbage_are_rejected_with_validation_errors(), test_missing_consent_is_recorded_unknown_and_not_silently_widened(), test_reimport_is_idempotent_no_duplicate_members(), test_voice_consent_refusal_marks_suppressed_and_reports_reasons() (+44 more)

### Community 78 - "test_longform.py"
Cohesion: 0.14
Nodes (29): chunk_script(), MockTTSProvider, actor_db(), _chunk_entries(), FailOnceProvider, _mock_frames(), _para(), _payload() (+21 more)

### Community 79 - "test_amazon_connect_events.py"
Cohesion: 0.36
Nodes (8): _configure(), _event(), _post(), test_connection_test_endpoint_is_admin_only_and_audited(), test_event_lifecycle_settles_campaign_call(), test_events_without_connect_configured_is_503(), test_malformed_event_is_400(), test_unknown_contact_is_acknowledged_not_retried()

### Community 80 - "SemanticVerdict"
Cohesion: 0.25
Nodes (8): PendingBoundary, SemanticReport, SemanticVerdict, Complete, Correction, Filler, Incomplete, Question

### Community 81 - "Amazon Connect integration"
Cohesion: 0.20
Nodes (6): Amazon Connect integration, Choosing a provider per campaign, Disconnect mapping, Not built yet (roadmap phases 4–7), Setup, What works (roadmap phases 1–3)

### Community 82 - "Risks"
Cohesion: 0.25
Nodes (7): Assumptions made and why, Compliance / legal (highest), Open questions, Project / honest-reporting risks, Risks, Risks, Assumptions, and Open Questions, Technical

### Community 83 - "generate_asset"
Cohesion: 0.07
Nodes (33): Audio Generation Phase D (Long-form) Implementation Plan, Global Constraints, Review Focus, Task 1: Chunker (`longform.py` part 1), Task 2: Run engine — generate chunks, assemble, state machine (`longform.py` part 2), Task 4: Docs + roadmap, A. Chunk manifest on the asset row + chunk files + assembly (CHOSEN), Anti-goals (failure even if it technically works) (+25 more)

### Community 84 - "Candidates"
Cohesion: 0.25
Nodes (7): 1. WebRTC Audio Processing Module (via `webrtc-audio-processing` 2.1.0), 2. RNNoise (via `nnnoiseless` 0.5.2), 3. DeepFilterNet3 (via `deep-filter-rt` 0.1.1), 4. SpeexDSP (`speexdsp` rust-av bindings / `aec-rs` vendored C), Candidates, DSP engine evaluation (Voice Boost, M9), Selection

### Community 85 - "AudioGeneration.tsx"
Cohesion: 0.11
Nodes (26): AudioAsset, AudioBatchDefaults, AudioBatchJob, AudioBatchPreview, AudioProviderStatus, AudioGeneration(), AudioView, batchDefaults() (+18 more)

### Community 86 - "json"
Cohesion: 0.22
Nodes (10): build_app(), _clean_null_anyof(), generate_paths(), main(), path_constant(), ts_object(), ts_type(), test_disabled_settings_map_to_rust_bypass() (+2 more)

### Community 87 - "downsampler_preserves_bandlimited_signal_rms"
Cohesion: 0.24
Nodes (5): Downsampler3, downsampler_preserves_bandlimited_signal_rms(), hermite(), Upsampler3, upsampler_emits_three_outputs_per_input_after_flush()

### Community 88 - "postprocess.rs"
Cohesion: 0.07
Nodes (53): count_clipped(), audio_postprocess_impl(), empty_ops_returns_input_with_diagnostics(), envelope(), normalize_op(), normalize_raises_quiet_signal_to_target_without_new_clipping(), normalize_reduces_gain_when_target_would_clip(), normalize_within_api_range_never_clips() (+45 more)

### Community 89 - "ConnectionTest"
Cohesion: 0.13
Nodes (12): ConnectionTest, ContactPage, CrmCapabilities, test_call_activity_is_pushed_to_the_contacts_crm(), capabilities(), list_contacts(), test_connection(), test_sync_uses_adapter_and_imports_contacts() (+4 more)

### Community 90 - "AgentReply"
Cohesion: 0.10
Nodes (6): Python SDK integration (opt-in producer changes), AgentReply, AgentTurnError, MockAgent, SilentBridgeAgent, turn_from_reply()

### Community 92 - "Phase 4 design spike: live AI audio over Amazon Connect"
Cohesion: 0.22
Nodes (9): Build plan (after the gates), Components to build, Options evaluated, Phase 4 design spike: live AI audio over Amazon Connect, Proposed architecture (option A), Sources, The problem, Validation gates (before building past the codec) (+1 more)

### Community 93 - "voxora-voice-runtime"
Cohesion: 0.50
Nodes (3): Contract notes, Modules, voxora-voice-runtime

### Community 94 - "Roadmap"
Cohesion: 0.18
Nodes (11): Explicit non-goals (patterns rejected from competitor adoption), M0 — Local, simulation-only showcase (current build ✅), M10 — Audio Generation Studio (the PRODUCE half), M2 — Real CRM breadth (Squid first, then one more), M3 — Real voice (the hard part), M4 — Production hygiene, M6 — Real-time media bridge (P1, extends M3's open media item), M8 — Integrity signals (P2) (+3 more)

### Community 95 - "_turn_engine_or_404"
Cohesion: 0.22
Nodes (17): delete_turn_engine(), feed_turn_agent_event(), feed_turn_frame(), feed_turn_lid(), feed_turn_provider_failure(), feed_turn_provider_recovery(), feed_turn_semantic(), feed_turn_transcript() (+9 more)

### Community 96 - "Task 1: Model-profile dispatch + usage rows (P8)"
Cohesion: 0.09
Nodes (17): Task 1: Model-profile dispatch + usage rows (P8), Task 3: voice_boost.py — models, resolution, session intake plumbing, builtin_model_profiles(), _configured_profile_names(), resolve_model_profile(), seed_model_profiles(), UnknownModelProfileError, _decide_payload() (+9 more)

### Community 97 - "voxora-studio"
Cohesion: 0.67
Nodes (3): voxora-ai-runtime, voxora-orchestrator, voxora-studio

### Community 98 - "AgentEvent"
Cohesion: 0.50
Nodes (4): AgentEvent, ThinkingStarted, TtsEnded, TtsStarted

### Community 99 - "TTSProviderError"
Cohesion: 0.11
Nodes (10): Audio Generation Phase A–B Implementation Plan, Global Constraints, Review Focus, Task 1: audio_assets table + Settings storage path, Task 3: audio_assets.py — file store + validation, Task 4: API routes, Task 5: roadmap + audit docs, TTSProviderError (+2 more)

### Community 100 - "test_voice_turn_detection.py"
Cohesion: 0.26
Nodes (10): _feed_silence(), _feed_speak(), test_bad_profile_and_unknown_kind_fail_honestly(), test_config_reports_every_feature(), test_engine_create_and_frame_feats(), test_every_feature_endpoint(), test_registry_eviction_is_bounded(), test_tenant_isolation_on_engines() (+2 more)

### Community 101 - "LeadConnectorCrmAdapter"
Cohesion: 0.35
Nodes (3): LeadConnectorCrmAdapter, _string(), test_capabilities_are_honest()

### Community 102 - "registry.py"
Cohesion: 0.11
Nodes (12): overview(), telephony_providers(), TelephonyAdapter, MockTelephonyAdapter, amazon_connect_credentials(), build_telephony_adapter(), build_telephony_adapters(), _mask() (+4 more)

### Community 107 - "_FakePyReverseETL"
Cohesion: 0.18
Nodes (7): Audio Generation Studio, Packaging: pip and uv, Usage, _FakePyReverseETL, BaseConnector, ConnectorError, WebhookConnector

### Community 108 - "settle_voice_session"
Cohesion: 0.10
Nodes (14): Postgres storage + compat suite (Phase 2), Global Constraints, Task 5: Speech-analytics metadata (M8, P10), session_status_for(), settle_voice_session(), database(), _pg_reachable(), test_engine_usage_persists_across_engines() (+6 more)

### Community 109 - "Item 1 — Multi-worker claiming safety (roadmap M4a)"
Cohesion: 0.40
Nodes (4): Item 1 — Multi-worker claiming safety (roadmap M4a), Item 2 — Prometheus metrics endpoint (roadmap M4c), Item 3 — Second CRM adapter (roadmap M2), Near-term production hygiene — design (small)

### Community 110 - "typing"
Cohesion: 0.07
Nodes (9): squid_webhook(), process_squid_event(), database_from_settings(), normalize_phone(), InvalidTransition, effective_flush_interval(), should_flush(), test_campaign_lifecycle_transitions_are_explicit() (+1 more)

### Community 111 - "Implementation Audit (honest verification record)"
Cohesion: 0.14
Nodes (14): AI runtime, Assumptions made (not verified), Console (React + Vite + TS), Docker Compose (executed after the first audit pass), Environment (verified), Honest gaps vs. master prompt, Implementation Audit (honest verification record), M10 Audio Generation, Phase C — non-destructive variants (2026-11-13, verified this session) (+6 more)

### Community 112 - "engine_available"
Cohesion: 0.33
Nodes (4): engine_available(), extension_version(), extension_version_of(), test_wrapper_unavailable_raises_without_extension()

### Community 113 - "Voxora Studio"
Cohesion: 0.13
Nodes (15): Contributing, Development, Documentation, Features / Highlights, Installation, Known issues and deferred work, License, Project status (+7 more)

### Community 114 - "Audio Generation Studio (M10 Phase A–B) — design"
Cohesion: 0.33
Nodes (5): Approaches considered, Audio Generation Studio (M10 Phase A–B) — design, Binding decisions, Intent, Left to the builder

### Community 115 - "Voice Boost settings surface — design (small)"
Cohesion: 0.33
Nodes (5): Approaches considered, Binding decisions, Intent, Left to the builder, Voice Boost settings surface — design (small)

### Community 119 - "Settings"
Cohesion: 0.18
Nodes (5): Settings, test_settings_defaults_keep_constructor_compatible(), _segments_blob(), test_trim_silence_removes_leading_and_trailing_quiet(), client()

### Community 121 - ".create_audio_asset"
Cohesion: 0.15
Nodes (14): Audio Generation Phase C (Variants) Implementation Plan, Global Constraints, Review Focus, Self-review notes, Task 1: Rust offline windowed-sinc resampler, Task 2: Rust `audio_postprocess` pyfunction (normalize, voice_boost, dispatch), Task 3: Python `variants.py` — WAV I/O, trim/channels, variant creation, Task 5: Docs + roadmap + ledger (+6 more)

## Knowledge Gaps
- **86 isolated node(s):** `@types/react`, `@types/react-dom`, `typescript`, `voxora-voice-runtime`, `voxora_voice_runtime` (+81 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 971 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **21 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `M9 Voice Boost settings surface (2026-11-13, verified this session)` connect `Implementation Audit (honest verification record)` to `dsp.rs`, `test_voice_boost_settings.py`?**
  _High betweenness centrality (0.303) - this node is a cross-community bridge._
- **Are the 142 inferred relationships involving `Database` (e.g. with `M1 — Make the simulation trustworthy at scale (✅ 2026-11-01)` and `Global Constraints`) actually correct?**
  _`Database` has 142 INFERRED edges - model-reasoned connections that need verification._
- **What connects `@types/react`, `@types/react-dom`, `typescript` to the rest of the system?**
  _86 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `test_voice_providers.py` be split into smaller, more focused modules?**
  _Cohesion score 0.053313587560162905 - nodes in this community are weakly interconnected._
- **Why does `config_from_settings_json()` connect `dsp.rs` to `postprocess.rs`, `VoiceBoostConfig`, `Implementation Audit (honest verification record)`?**
  _High betweenness centrality (0.303) - this node is a cross-community bridge._
- **Are the 53 inferred relationships involving `create_app()` (e.g. with `build_app()` and `OpenRouterError`) actually correct?**
  _`create_app()` has 53 INFERRED edges - model-reasoned connections that need verification._
- **Should `media.rs` be split into smaller, more focused modules?**
  _Cohesion score 0.05894736842105263 - nodes in this community are weakly interconnected._