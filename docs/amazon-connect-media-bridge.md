# Phase 4 design spike: live AI audio over Amazon Connect

**Status:** design spike, 2026-12-07. No bridge code yet. The facts below come
from the AWS documentation (sources at the end). Where AWS doesn't document
something, this file says so and turns it into a validation gate.

## The problem

`StartOutboundVoiceContact` places the call and runs a contact flow, but
Voxora never hears the caller or speaks to them. For a live AI conversation
(campaigns, PyInterviewBot interviews), Voxora needs **two-way audio** in real
time, plus barge-in, keypad (DTMF) input, and a clean way to hand the caller
to a human.

## Options evaluated

| Option | Two-way audio | What Voxora must build | Verdict |
|---|---|---|---|
| **A. Agent-to-agent (A2A) bidirectional voice** (Connect Customer, Sept 2026) | Yes: 16-bit mono PCM at 8/16/24 kHz over `wss://` | An A2A WebSocket server, plus live STT/TTS | **Recommended** |
| B. External voice transfer (SIP) | Yes (SIP/RTP) | A SIP stack or session border controller (SBC), RTP media, a quota request; launched in us-east-1/us-west-2 only | Fallback for customers who can't use A |
| C. Start media streaming → Kinesis Video Streams | **No**: customer audio only, 8 kHz, one stream per call | A Kinesis consumer | Not for phase 4; useful for phase 6 (live transcription, analytics) |
| D. Lex bot whose Lambda calls Voxora `/ai/decide` | Connect owns the audio; Voxora sees text turns | Lambda glue | Low-effort fallback; no Voxora voice, barge-in or latency control |

### Why A

AWS added this exactly for "bring your own AI agent" on a live voice contact,
and it already covers most of phases 4 and 5:

- **Audio:** linear PCM, 16-bit mono, at 8000, 16000 or 24000 Hz, agreed at
  session start (`audioInputConfiguration` / `audioOutputConfiguration`). Connect
  converts to and from the caller's telephone audio. Voxora's Rust engine
  already works in 16 kHz PCM (`PCM16_16K` in `crates/voice-runtime/src/media.rs`),
  so choosing 16 kHz needs **no format conversion**.
- **Barge-in:** `INTERRUPTION` events (`USER_AUDIO_INPUT`, `DTMF_INPUT`,
  `SYSTEM`) in both directions. When Voxora detects the caller talking over it,
  it tells Connect to drop the audio it has buffered. Voxora's existing
  barge-in detector (`barge_in.rs`) provides that signal.
- **Keypad input:** `DTMF_INPUT_COMPLETE` with the digits entered.
- **Human handoff (phase 5):** `FINISH` with `ESCALATE` sends the contact down
  the flow's Escalate branch, where the flow transfers it to a queue.
  `FINISH` with `COMPLETE` ends normally.
- **Resilience:** Connect reconnects once if the socket drops, resending
  `INIT_SESSION` with the same `contextId`, so Voxora can resume from its saved
  session state (`voice_session_checkpoints.py`).

## Proposed architecture (option A)

```
Voxora campaign / PyInterviewBot interview
  └─ StartOutboundVoiceContact (built)  ── flow: Get customer input → Lex bot
                                              (AMAZON.QInConnectIntent, Nova Sonic locale)
                                              → Connect AI agent → immediate handoff
                                                         │  wss://, Bearer API key
                                                         ▼
     /api/v1/telephony/amazon-connect/a2a   (NEW: A2A server in the orchestrator)
        INIT_SESSION  → match contactArn to the call row (ContactId already stored)
                      → reply INIT_SESSION_RESPONSE (16 kHz both ways)
        CHANNEL_STATE READY → speak the opening line
        caller audio (base64 `audio/lpcm`) → Rust MediaBridge (VAD, endpointing,
                      barge-in, Voice Boost) → streaming STT → agent turn
                      (LiveTurnEngine / PyInterviewBot) → streaming TTS
                      → AUDIO_RESPONSE_CHUNK artifacts (artifactId, append, lastChunk)
        INTERRUPTION ↔ barge-in      DTMF_INPUT_COMPLETE → agent input
        TRACING_SPAN every turn (OTLP JSON)
        FINISH COMPLETE | ESCALATE  → settles the voice session / campaign call
```

### Components to build

1. **Protocol codec** (`telephony/connect_a2a.py`): JSON-RPC 2.0 `SendMessage`
   envelopes, with event types read from the metadata key
   `https://docs.aws.amazon.com/connect/a2a/ext/v1/eventType`. Echo the
   `A2A-Extensions` header. Never fragment audio (`FRAGMENT` is not allowed
   for audio).
2. **Auth and registration:** a constant-time Bearer API key check
   (`AMAZON_CONNECT_A2A_API_KEY`). Connect only supports API keys here (stored
   in Secrets Manager with a customer-managed KMS key). Registration is
   `appintegrations create-application --application-type A2A_SERVER`.
3. **Correlation:** Connect does **not** pass custom contact attributes to an
   outside agent, only the contact ARN and instance ARN. Voxora already stores
   the `ContactId` from `StartOutboundVoiceContact` as `provider_call_id`, so
   the contact ARN's last segment finds the call, its voice session and
   PyInterviewBot's metadata. No attributes need to travel.
4. **Media path:** a new Rust `MediaTransport` implementation that emits
   `AUDIO_RESPONSE_CHUNK` artifacts. Inbound audio feeds the existing
   `MediaBridge`. Each chunk must fit in **one WebSocket frame**; AWS gives no
   size, so start at 20–40 ms (640–1,280 bytes at 16 kHz) and tune.
5. **Live STT/TTS (the biggest dependency):** Voxora's STT/TTS are simulated
   today, and the provider routing table rejects unverified providers. Phase 4
   needs one streaming STT and one streaming TTS verified for 16 kHz PCM. This
   is a product decision (vendor, cost, languages) and should be made at
   gate G2.
6. **Tracing:** one `TRACING_SPAN` per turn, with `traceId`, `spanId`, `name`,
   and start/end times, plus message events. **AWS turns off endpoints that
   don't send traces.** Builds on `observability.py`.
7. **Capabilities:** once the bridge works, Connect voice sessions report
   `mid_call_instructions: true`. Today `POST /voice-sessions/{id}/instructions`
   returns 409 for Connect, as it does for Twilio.

## Validation gates (before building past the codec)

| Gate | Question | How |
|---|---|---|
| **G1** | Does A2A voice work on **outbound** contacts started with `StartOutboundVoiceContact`? AWS docs don't say. One vendor guide says the same flow serves inbound and outbound. | Sandbox Connect instance, or ask the AWS Solutions Architect (AWS recommends involving them for audio streaming) |
| **G2** | Mouth-to-ear latency, and which STT/TTS | Measure in the sandbox; AWS publishes no latency figures |
| **G3** | Concurrency: the default is **5 concurrent outbound third-party agent connections per instance** (adjustable) | Request a quota increase sized to campaign concurrency, and enforce it in the campaign engine |
| **G4** | Regions and locale: needs the Connect Customer tier, and a Lex locale using Nova Sonic speech-to-speech. Nova Sonic launched in us-east-1 and us-west-2; the "agentic voice" region list is wider. | Check the customer's region before onboarding |
| **G5** | Cost: per-minute streaming charge on top of Connect voice usage | Add to campaign cost estimates |

If G1 fails (inbound only), outbound campaigns use **option B** (SIP
transfer). Option A still covers inbound (phase 7) and handoff.

## What PyInterviewBot gets

**Available now** (shipped with this spike):
- Each interview can choose its carrier. `POST /api/v1/voice-sessions` accepts
  `telephony_provider`. `voxora-sdk` and `VoxoraInterviewBridge` pass it
  through, and PyInterviewBot's `voxora_client` reads
  `PYINTERVIEWBOT_VOXORA_TELEPHONY_PROVIDER` (overridable per call).
- An interview can ring the candidate from the employer's own Amazon Connect
  number. The call's outcome comes back through the same voice-session events
  and webhooks PyInterviewBot already uses.
- Fixed while adding this: when a carrier reported the end of a voice-session
  call, the session settled but the call row stayed at "dialing" (Twilio and
  Connect alike). The call row is now closed too.

**After phase 4 / 5:**
- Live spoken interviews over Connect, with barge-in.
- `session_instruction` (follow-up questions injected mid-call) works for
  Connect sessions instead of returning 409.
- Keypad answers (`DTMF_INPUT_COMPLETE`), e.g. "press 1 to confirm your
  availability".
- Recruiter handoff: `FINISH ESCALATE` → the employer's queue.
- Phase 6: recordings and Contact Lens transcripts attached as scoring
  evidence. Phase 7: candidates call in to start an interview.

**Latency note for bridge mode:** PyInterviewBot's bridge decides each turn by
webhook → PyInterviewBot → instruction back to Voxora. Over a live call that
round trip adds to response time. G2 should measure it; if it's too slow, use
`/ai/decide` with PyInterviewBot's interview template inside Voxora's loop.

## Build plan (after the gates)

1. Codec plus a fake Connect client that replays AWS's sample events (contract tests).
2. `INIT_SESSION` handshake, correlation, format agreement, reconnect with the same `contextId`.
3. Rust `MediaTransport` for A2A, barge-in → `INTERRUPTION`, DTMF.
4. Streaming STT/TTS (chosen at G2), tracing spans, `FINISH` (COMPLETE/ESCALATE).
5. Sandbox end-to-end test: outbound call → conversation → escalate to queue; record latency.

## Sources

- AWS, *How agent-to-agent collaboration works*: https://docs.aws.amazon.com/connect/latest/adminguide/a2a-how-it-works.html
- AWS, *Set up an external AI agent integration*: https://docs.aws.amazon.com/connect/latest/adminguide/a2a-setup-external.html
- AWS, *External A2A server behavior*: https://docs.aws.amazon.com/connect/latest/adminguide/a2a-external-server.html
- AWS, *A2A developer guide* (protocol contract): https://docs.aws.amazon.com/connect/latest/devguide/a2a-developer-guide.html
- AWS, *A2A sample events*: https://docs.aws.amazon.com/connect/latest/devguide/a2a-sample-events.md
- AWS, *A2A quotas*: https://docs.aws.amazon.com/connect/latest/adminguide/a2a-quotas.html
- AWS What's New, A2A launch (2026-09-22): https://aws.amazon.com/about-aws/whats-new/2026/09/Amazon-Connect-Customer-A2A/
- AWS, *Pricing appendix* (bidirectional voice collaboration charge): https://aws.amazon.com/products/connect/customer/pricing/appendix/
- AWS, *Plan live media streaming to Kinesis Video Streams*: https://docs.aws.amazon.com/connect/latest/adminguide/plan-live-media-streams.html
- AWS What's New, external voice transfers (2024-12): https://aws.amazon.com/about-aws/whats-new/2024/12/amazon-connect-external-voice-transfers
- AWS What's New, third-party STT/TTS for self-service (2025-11): https://aws.amazon.com/about-aws/whats-new/2025/11/amazon-connect-third-party-speech-to-text-to-speech-ai-models
- AWS What's New, agentic self-service / Nova Sonic (2025-11): https://aws.amazon.com/about-aws/whats-new/2025/11/amazon-connect-agentic-self-service
- ElevenLabs, Amazon Connect integration (third-party, outbound pattern): https://elevenlabs.io/docs/eleven-agents/phone-numbers/c-caa-s-integrations/amazon-connect
