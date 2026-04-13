# Discord Voice Runtime Bridge Notes

Date: 2026-04-09

## What was actually implemented tonight

Instead of importing Cartesia/Deepgram directly into the Hermes gateway venv, Hermes now reuses the production voice backend through an external helper process:

- Hermes side:
  - `gateway/voice_runtime/bridge.py`
  - `gateway/platforms/discord.py`
  - `gateway/run.py`
- Voice-pipeline side:
  - `/home/ubuntu/voice-pipeline/agent/discord_runtime_bridge.py`

The gateway shells into the existing `/home/ubuntu/voice-pipeline` venv and asks that helper to do three things:

1. report the production-aligned Discord bridge config
2. synthesize reply audio with Cartesia using `VOICE_ID` from `/home/ubuntu/voice-pipeline/.env`
3. transcribe captured Discord WAV audio with Deepgram

This keeps Discord voice on the same PT-BR voice identity (`heitor`) and the same STT/TTS providers as the production voice pipeline without copying provider SDKs or secrets into the Hermes gateway venv. The helper intentionally reuses the same provider stack and voice map, but it is still a separate helper module, so model constants can drift if someone changes the main voice agent later and forgets this bridge. To fail closed instead of silently drifting, the helper now rejects missing provider credentials and invalid/missing `VOICE_ID` during config preflight.

## Why full AgentSession parity is still impossible tonight

The production runtime is built around LiveKit primitives:

- `AgentSession`
- LiveKit room transport
- native VAD / interruption semantics inside that runtime

Discord VC in Hermes is still a different transport:

- Discord RTP packets are decoded by `VoiceReceiver`
- utterances are still finalized by silence detection inside the gateway
- a synthetic `MessageEvent` is passed into the normal Hermes agent pipeline
- reply audio is synthesized by the production backend helper and played back in the Discord VC

So the architecture is now:

- **shared voice backend semantics** for STT/TTS/voice identity
- **different transport/session orchestration** for Discord vs LiveKit

That means Discord now behaves much closer to the existing Voice product, but it is not literally the same `AgentSession`.

## Closest practical parity now achieved

The Discord path now reuses production voice behavior where it matters most:

- same Cartesia voice identity from `VOICE_ID=heitor`
- same Deepgram PT-BR transcription backend
- spoken replies in the voice channel instead of chat audio attachments
- transcript mirror remains display-only and non-recursive
- lower endpointing thresholds than the old walk-talk flow
- playback interruption when a user starts speaking again, as a practical approximation of interruptible voice turns

## Remaining transport constraints

These are real constraints, not excuses:

1. Discord transport is still utterance-bounded by gateway-side silence detection.
2. Discord cannot directly plug into LiveKit `AgentSession` without a dedicated Discord transport adapter around the voice-runtime primitives.
3. Interruption is approximate: Hermes stops Discord playback when fresh user speech packets arrive, but this is not identical to native LiveKit realtime turn handling.
4. Hermes now fails closed on voice-runtime bridge preflight instead of silently joining with generic gateway fallbacks, because the wrong voice/runtime would be worse than an honest join failure.
5. If the helper dies mid-session, Hermes keeps the text reply path healthy but does not fall back to generic Discord voice synthesis, so voice identity does not silently drift.

## If we want true parity later

A future implementation would need a dedicated Discord transport adapter that feeds Discord audio into the same runtime abstractions the LiveKit voice agent uses, instead of translating Discord utterances into text-channel `MessageEvent`s.
