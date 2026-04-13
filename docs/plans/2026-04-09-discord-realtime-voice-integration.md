# Discord Realtime Voice Integration Plan

> For Hermes: use subagent-driven-development to implement this plan task-by-task.

Goal: replace the current Discord voice walk-talk path with a transport that reuses the existing voice-pipeline runtime semantics as closely as possible, using the same PT-BR voice and avoiding duplicate processing from transcript mirror messages.

Architecture: keep Discord as the transport, but stop treating Discord VC as a voice-note proxy. The current Hermes Discord adapter decodes Discord RTP packets into utterance chunks and routes them through the normal text agent pipeline, which produces transcript posts and generic gateway TTS clips. The implementation tonight should bridge Hermes Discord into the production voice runtime backend by shelling into the existing `/home/ubuntu/voice-pipeline` venv for STT/TTS, reusing Deepgram Nova-3 + Cartesia Heitor config without copying credentials into Hermes. Full AgentSession parity is still impossible without a dedicated Discord transport for the LiveKit voice runtime, so the practical bridge is: Discord capture/VAD in Hermes, production STT/TTS providers and voice identity via helper backend, transcript mirrors kept display-only, and playback interruption approximated on the Discord side.

Tech stack: Hermes gateway, Discord adapter, VoiceReceiver, voice-pipeline runtime, Cartesia voice (VOICE_ID=heitor), Deepgram STT, Claude Haiku bridge model, Discord voice transport.

## Plan update after investigation

This plan was partially stale. The implementation in the working tree uses these real files instead of the originally proposed `cartesia_bridge.py` shim:

- Hermes bridge module: `gateway/voice_runtime/bridge.py`
- Voice-pipeline helper: `/home/ubuntu/voice-pipeline/agent/discord_runtime_bridge.py`
- Runtime tests: `tests/gateway/test_voice_pipeline_bridge.py`, `tests/gateway/test_discord_voice_runtime.py`, `tests/gateway/test_discord_voice_transcript_dedup.py`

That architecture is better than importing Cartesia/Deepgram directly into the Hermes gateway venv because it reuses the existing production voice-pipeline venv, secrets, and provider modules.

---

## Findings already verified

1. Duplicate processing via transcript mirror messages is NOT the current main bug.
   - `gateway/platforms/discord.py` ignores the bot's own messages in `on_message`.
   - The `**[Voice]** ...` transcript lines are emitted by the bot itself, so they do not recurse back into input handling.

2. The current Discord voice path is still architecturally walk-talk.
   - `VoiceReceiver.check_silence()` produces completed utterance chunks only after silence detection.
   - `_handle_voice_channel_input()` converts utterance -> synthetic `MessageEvent` -> normal text agent pipeline.
   - Response audio is generated after full text completion, then played or attached.

3. The existing production voice runtime already has the behavior Felipe wants.
   - `voice-pipeline/agent/voice_agent.py` uses Deepgram + Cartesia + VAD + interruptible `AgentSession`.
   - Voice identity comes from `VOICE_ID` in `/home/ubuntu/voice-pipeline/.env` and is currently `heitor`.

---

## Task 1: Lock in non-duplication guarantee

Objective: ensure transcript mirror lines remain display-only forever.

Files:
- Verify: `gateway/platforms/discord.py`
- Test: `tests/gateway/test_discord_voice_transcript_dedup.py`

Step 1: Write failing test
- Simulate a Discord message authored by the bot with content starting `**[Voice]**`.
- Assert it is ignored by `on_message`/`_handle_message` dispatch.

Step 2: Run targeted test
- `source venv/bin/activate && pytest tests/gateway/test_discord_voice_transcript_dedup.py -q`

Step 3: If needed, harden with explicit guard
- Keep the existing self-message ignore.
- Optionally add a second explicit skip for transcript marker lines authored by the bot.

Step 4: Re-run tests
- `source venv/bin/activate && pytest tests/gateway/test_discord_voice_transcript_dedup.py -q`

Step 5: Commit
- `git add tests/gateway/test_discord_voice_transcript_dedup.py gateway/platforms/discord.py`
- `git commit -m "test: lock discord voice transcript dedup behavior"`

---

## Task 2: Extract a reusable PT-BR voice backend shim from voice-pipeline

Objective: create a reusable Python module that exposes the same configured voice identity and TTS backend as the production voice pipeline.

Files:
- Create: `gateway/voice_runtime/cartesia_bridge.py`
- Reference: `/home/ubuntu/voice-pipeline/agent/voice_agent.py`
- Test: `tests/gateway/test_cartesia_bridge.py`

Step 1: Write failing test
- Assert config loader resolves `VOICE_ID=heitor`
- Assert the bridge returns Cartesia voice metadata for `heitor`
- Mock synthesis call and assert it produces an output audio file path

Step 2: Implement module
- Read `/home/ubuntu/voice-pipeline/.env`
- Resolve the same `VOICE_OPTIONS` mapping as the voice pipeline
- Provide:
  - `load_voice_pipeline_config()`
  - `synthesize_voice_pipeline_tts(text, output_path=None)`
  - `current_voice_key()`

Step 3: Use the same semantics
- Voice key default must come from `VOICE_ID`
- Voice should default to `heitor`
- Language should be PT-BR

Step 4: Run tests
- `source venv/bin/activate && pytest tests/gateway/test_cartesia_bridge.py -q`

Step 5: Commit
- `git add gateway/voice_runtime/cartesia_bridge.py tests/gateway/test_cartesia_bridge.py`
- `git commit -m "feat: add reusable cartesia bridge for discord voice"`

---

## Task 3: Replace Discord VC response synthesis to use the voice-pipeline voice

Objective: stop using clip-style generic gateway TTS for Discord VC replies.

Files:
- Modify: `gateway/run.py`
- Modify: `gateway/platforms/discord.py`
- Test: `tests/gateway/test_discord_voice_reply_backend.py`

Step 1: Write failing test
- When a Discord voice-channel reply is generated and the bot is connected to VC,
  assert the audio generation path uses `cartesia_bridge.synthesize_voice_pipeline_tts`
  instead of generic `text_to_speech_tool`.

Step 2: Implement minimal change
- Add a specialized Discord VC reply path, e.g. `_send_discord_voice_runtime_reply()`
- This path should:
  - generate audio with `cartesia_bridge`
  - play it with `adapter.play_in_voice_channel()`
  - never send it as a chat attachment unless playback fails

Step 3: Preserve fallback
- If Cartesia/backend fails, log and optionally fall back to text-only (not attachment spam)

Step 4: Run tests
- `source venv/bin/activate && pytest tests/gateway/test_discord_voice_reply_backend.py -q`

Step 5: Commit
- `git add gateway/run.py gateway/platforms/discord.py tests/gateway/test_discord_voice_reply_backend.py`
- `git commit -m "feat: route discord vc replies through voice pipeline voice"`

---

## Task 4: Reduce walk-talk friction in the Discord transport

Objective: tighten turn timing and make Discord feel as close as possible to realtime, even if Discord transport remains utterance-based.

Files:
- Modify: `gateway/platforms/discord.py`
- Modify: `gateway/run.py`
- Test: `tests/gateway/test_discord_voice_latency_controls.py`

Step 1: Write failing test
- Assert configured silence threshold / endpointing are lower for Discord VC replies than current defaults
- Assert transcript mirror posting is optional/configurable

Step 2: Implement
- Lower `VoiceReceiver.SILENCE_THRESHOLD` for Discord VC runtime mode
- Add config flag for transcript mirror visibility, e.g. `discord.voice_show_transcript: true`
- Ensure transcript posting is informational only and non-blocking
- Keep voice playback prioritized over chat noise

Step 3: Run tests
- `source venv/bin/activate && pytest tests/gateway/test_discord_voice_latency_controls.py -q`

Step 4: Commit
- `git add gateway/platforms/discord.py gateway/run.py tests/gateway/test_discord_voice_latency_controls.py`
- `git commit -m "feat: reduce discord voice walk-talk latency"`

---

## Task 5: Evaluate true runtime bridge into voice-pipeline session

Objective: determine whether Discord can directly hand off into the existing voice runtime instead of only reusing its voice backend.

Files:
- Research: `/home/ubuntu/voice-pipeline/agent/voice_agent.py`
- Create note: `docs/plans/discord-voice-runtime-bridge-notes.md`

Step 1: Investigate whether LiveKit `AgentSession` can be driven without a LiveKit room
- If yes, document minimal adapter plan
- If no, document that Discord transport can only approximate realtime unless a new transport adapter is written

Step 2: Document constraints clearly
- Discord RTP transport != LiveKit room transport
- Full parity may require a dedicated Discord transport adapter around the voice runtime primitives

Step 3: Save notes and commit
- `git add docs/plans/discord-voice-runtime-bridge-notes.md`
- `git commit -m "docs: capture discord realtime voice integration constraints"`

---

## Verification checklist

After implementation:
- Hermes joins Discord VC without OpenClaw conflict
- User speech is transcribed once and shown optionally in chat
- Transcript mirror does not trigger a second input stream
- Replies are spoken in the VC, not posted as `.ogg` attachments in chat
- Voice identity matches the production voice pipeline (`heitor` / Cartesia PT-BR)
- End-to-end latency is materially lower than the previous walk-talk implementation

## Honest constraint

If Task 5 concludes that Discord transport cannot directly reuse `AgentSession` semantics without a new transport adapter, document that explicitly. Do not bullshit Felipe with “realtime” if the transport is still utterance-bounded by Discord packet capture + silence segmentation.

## Final implementation note

- The bridge now fails closed on join preflight: if the production voice runtime helper is unavailable, Hermes does **not** enter Discord VC with generic gateway STT/TTS.
- Mid-session helper failures keep the text pipeline alive, but Discord VC speech will not silently fall back to a different voice backend.
- Playback is serialized per guild to avoid overlapping reply races, and voice-input processing is serialized per guild to preserve conversational order.
