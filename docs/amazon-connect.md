# Amazon Connect integration

Amazon Connect is an equal telephony provider next to Twilio. Both implement
the same `TelephonyAdapter` contract (`telephony/base.py`), and the campaign
engine, consent and suppression checks, voice sessions, retries and analytics
never check which carrier a call uses. Twilio-specific checks that used to sit
in shared code (live/simulated flags, caller ID, callback lookup) now go
through `Settings.live_telephony`, `Settings.outbound_from_number` and a
provider-scoped `get_call_by_provider_call_id(id, provider)`.

> **Status:** contract-verified, live-unverified, like the Twilio adapter. The
> tests run against a fake transport, AWS's published SigV4 test vector and
> documented response shapes. No sandbox Connect instance has been dialled yet.

## Choosing a provider per campaign

`VOXORA_TELEPHONY_PROVIDER` is the default; `VOXORA_TELEPHONY_PROVIDERS`
enables more carriers alongside it (`twilio,amazon-connect`). Every enabled
carrier's configuration is validated at start-up. A campaign stores its
`telephony_provider` at creation (`POST /api/v1/campaigns`, or the console's
**New campaign** form). Asking for a provider that is not enabled returns
`422 provider_unavailable`. A campaign whose provider is later disabled cannot
start: Voxora never silently switches carriers. Campaigns created before this
change use the default. Callbacks and events are routed by provider, so Twilio
and Connect calls can run at the same time.

The console's **Telephony** tab shows each provider's status, its non-secret
settings, which AWS authentication mode is in use, and its capabilities. It
also has a **Test connection** button for admins (Twilio: fetch the Account
resource; Connect: `DescribeInstance` + `DescribeContactFlow`; never dials).
The endpoint behind it is `POST /api/v1/telephony/providers/{provider}/test`.

## What works (roadmap phases 1–3)

| Capability | How |
|---|---|
| Outbound calls | `StartOutboundVoiceContact` (`PUT /contact/outbound-voice`), SigV4-signed, retried on throttling and 5xx |
| Idempotency | Voxora's call idempotency key is sent as `ClientToken` (Connect dedupes for 7 days); the adapter also dedupes in memory |
| Context propagation | Contact attributes `voxoraCallId`, `voxoraCampaignId`, `voxoraAttempt`, plus contact name / voice-session ids |
| Answering-machine detection | `AMAZON_CONNECT_CAMPAIGN_ID` + `AMAZON_CONNECT_ANSWER_MACHINE_DETECTION=true` send `TrafficType=CAMPAIGN` and `AnswerMachineDetectionConfig` |
| Lifecycle and outcome | EventBridge contact events → `POST /api/v1/telephony/amazon-connect/events`; `DISCONNECTED` settles the call (answered / voicemail / busy / no answer / invalid number / carrier failure / canceled), and retryable outcomes requeue the recipient |
| Cancel | `StopContact`; an already-ended contact (404/410) counts as cancelled |
| Connection test | `POST /api/v1/telephony/amazon-connect/test` (admin): `DescribeInstance` + `DescribeContactFlow`, places no call, writes an audit entry |
| Dry runs | Never contact AWS |

### Disconnect mapping

| Event detail | Call status | Disposition | Retry |
|---|---|---|---|
| `answeringMachineDetectionStatus` = `VOICEMAIL_BEEP` / `VOICEMAIL_NO_BEEP` | completed | voicemail | no |
| `SIT_TONE_BUSY` | busy | busy | yes |
| `AMD_UNANSWERED` | no_answer | no_answer | yes |
| `SIT_TONE_INVALID_NUMBER` | failed | invalid_number | no |
| `FAX_MACHINE_DETECTED` | failed | fax_machine | no |
| `connectedToSystemTimestamp` present | completed | answered (duration = disconnect − connect) | no |
| `disconnectReason` = `TELECOM_PROBLEM` | failed | carrier_failure | no |
| `disconnectReason` = `API` | canceled | canceled | no |
| anything else, never connected | no_answer | no_answer | yes |

In-flight events (`INITIATED`, `CONNECTED_TO_SYSTEM`, `QUEUED`,
`CONNECTED_TO_AGENT`, `CONTACT_DATA_UPDATED`) are written to the call
timeline and settle nothing. Events for contacts Voxora did not start return
`202 ignored`, so EventBridge does not retry them.

## Setup

1. **IAM (least privilege).** Create a role for Voxora with only:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": [
         "connect:StartOutboundVoiceContact",
         "connect:StopContact",
         "connect:DescribeInstance",
         "connect:DescribeContactFlow"
       ],
       "Resource": [
         "arn:aws:connect:REGION:ACCOUNT:instance/INSTANCE_ID",
         "arn:aws:connect:REGION:ACCOUNT:instance/INSTANCE_ID/*"
       ]
     }]
   }
   ```
   Set `AMAZON_CONNECT_ROLE_ARN` (plus `AMAZON_CONNECT_EXTERNAL_ID` for
   cross-account roles). Voxora calls STS `AssumeRole` and caches the
   short-lived credentials until five minutes before they expire. The identity
   it assumes from can be static keys (`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`)
   or, without them, the botocore chain (`pip install "voxora-orchestrator[aws]"`:
   ECS/EC2 roles, SSO, profiles). Avoid long-lived keys in production.
   Credentials stay server-side; the console only sees provider status.
2. **Contact flow.** Build an outbound flow (for example, play a prompt, set
   recording behaviour, transfer to a queue). Set
   `AMAZON_CONNECT_CONTACT_FLOW_ID`, and set `AMAZON_CONNECT_SOURCE_PHONE_NUMBER`
   (a claimed number) or `AMAZON_CONNECT_QUEUE_ID` (which uses the queue's
   outbound caller ID). The flow can read the `voxora*` contact attributes.
3. **Events.** Create an EventBridge rule:
   ```json
   {"source": ["aws.connect"],
    "detail-type": ["Amazon Connect Contact Event"],
    "detail": {"instanceArn": ["arn:aws:connect:REGION:ACCOUNT:instance/INSTANCE_ID"]}}
   ```
   Point it at an API destination for
   `https://<voxora-host>/api/v1/telephony/amazon-connect/events`. The
   destination's connection should use **API key** auth, with header
   `X-Voxora-Connect-Secret` set to `AMAZON_CONNECT_EVENT_SECRET`. Either the
   full event or just `detail` (input transformer) is accepted.
4. **Enable.** Set `VOXORA_TELEPHONY_PROVIDER=amazon-connect` and
   `AMAZON_CONNECT_REGION`/`_INSTANCE_ID`. Call the connection test, then set
   `VOXORA_ALLOW_LIVE_CALLS=true` only after the compliance review.

## Not built yet (roadmap phases 4–7)

Phase 4 design spike: [amazon-connect-media-bridge.md](amazon-connect-media-bridge.md)
recommends Connect's agent-to-agent (A2A) bidirectional voice, with validation
gates. Voice sessions (and so PyInterviewBot interviews) can already pick their
carrier with `telephony_provider` on `POST /api/v1/voice-sessions`.

| Phase | Work | Design notes |
|---|---|---|
| 4 | Real-time AI media bridge | Starting an outbound contact does **not** give Voxora the call audio. Connect's *Start media streaming* block sends customer audio to Kinesis Video Streams (one way). A Voxora consumer would feed KVS audio into the existing `MediaTransport` seam / Rust turn engine (STT, LLM, barge-in, latency metrics). Getting TTS audio back to the caller needs a separately confirmed mechanism, for example Lex bot hand-off or newer Connect streaming capabilities. This has to be checked against current AWS docs before building. |
| 5 | Human-agent handoff | AI decides to escalate → update contact attributes (`UpdateContactAttributes`) that the flow branches on to `Transfer to queue`. Needs the media bridge first. |
| 6 | Recording, transcription, analytics | Recording is set in the contact flow; Contact Lens transcripts and S3 recording keys can be pulled per `ContactId` and attached to voice sessions (like Twilio's `recording.ready`), with consent-aware retention. |
| 7 | Inbound automation | Inbound contacts currently return `202 ignored`. Mapping them to voice sessions requires an inbound flow plus tenant routing by claimed number. |

Also still open: provider settings are per deployment (environment), not per
tenant. Editing them from the console would need tenant-scoped storage
encrypted with `SecretBox`, so the Telephony screen is read-only for now.
Voice sessions choose their provider with `telephony_provider` (default when omitted).
Bridge-mode sessions (`agent.bridge_mode`) need mid-call instructions, so
they are refused (`422 bridge_mode_unsupported`) on Connect and Twilio until
the media bridge exists.
