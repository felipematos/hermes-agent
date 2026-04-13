import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from gateway.config import Platform
from gateway.platforms.base import MessageEvent, MessageType
from gateway.platforms.discord import DiscordAdapter
from gateway.run import GatewayRunner
from gateway.session import SessionSource


@pytest.mark.asyncio
async def test_send_voice_reply_uses_voice_pipeline_bridge_for_discord_vc(monkeypatch, tmp_path):
    runner = object.__new__(GatewayRunner)
    adapter = SimpleNamespace(
        is_in_voice_channel=lambda guild_id: guild_id == 42,
        play_in_voice_channel=AsyncMock(return_value=True),
        send_voice=AsyncMock(),
    )
    runner.adapters = {Platform.DISCORD: adapter}

    audio_path = tmp_path / "reply.wav"
    audio_path.write_bytes(b"wav")

    synth_mock = MagicMock(return_value={"success": True, "audio_path": str(audio_path)})
    monkeypatch.setattr(
        "gateway.voice_runtime.bridge.synthesize_voice_pipeline_tts",
        synth_mock,
    )

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="123",
            user_id="u1",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="oi",
        message_type=MessageType.VOICE,
        raw_message=SimpleNamespace(guild_id=42, guild=None),
    )

    await GatewayRunner._send_voice_reply(runner, event, "Resposta curta.")

    synth_mock.assert_called_once()
    adapter.play_in_voice_channel.assert_awaited_once_with(42, str(audio_path))
    adapter.send_voice.assert_not_called()


@pytest.mark.asyncio
async def test_send_voice_reply_keeps_text_only_when_bridge_fails(monkeypatch, tmp_path):
    runner = object.__new__(GatewayRunner)
    adapter = SimpleNamespace(
        is_in_voice_channel=lambda guild_id: guild_id == 42,
        play_in_voice_channel=AsyncMock(return_value=True),
        send_voice=AsyncMock(),
    )
    runner.adapters = {Platform.DISCORD: adapter}

    def explode(*_args, **_kwargs):
        raise RuntimeError("bridge offline")

    monkeypatch.setattr(
        "gateway.voice_runtime.bridge.synthesize_voice_pipeline_tts",
        explode,
    )
    monkeypatch.setattr("tools.tts_tool._strip_markdown_for_tts", lambda text: text)

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="123",
            user_id="u1",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="oi",
        message_type=MessageType.VOICE,
        raw_message=SimpleNamespace(guild_id=42, guild=None),
    )

    await GatewayRunner._send_voice_reply(runner, event, "Resposta curta.")

    adapter.play_in_voice_channel.assert_not_called()
    adapter.send_voice.assert_not_called()


@pytest.mark.asyncio
async def test_send_voice_reply_keeps_text_only_when_runtime_playback_fails(monkeypatch, tmp_path):
    runner = object.__new__(GatewayRunner)
    adapter = SimpleNamespace(
        is_in_voice_channel=lambda guild_id: guild_id == 42,
        play_in_voice_channel=AsyncMock(return_value=False),
        send_voice=AsyncMock(),
    )
    runner.adapters = {Platform.DISCORD: adapter}

    runtime_audio = tmp_path / "runtime.wav"
    runtime_audio.write_bytes(b"wav")

    monkeypatch.setattr(
        "gateway.voice_runtime.bridge.synthesize_voice_pipeline_tts",
        lambda *_args, **_kwargs: {"success": True, "audio_path": str(runtime_audio)},
    )
    monkeypatch.setattr("tools.tts_tool._strip_markdown_for_tts", lambda text: text)

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="123",
            user_id="u1",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="oi",
        message_type=MessageType.VOICE,
        raw_message=SimpleNamespace(guild_id=42, guild=None),
    )

    await GatewayRunner._send_voice_reply(runner, event, "Resposta curta.")

    adapter.play_in_voice_channel.assert_awaited_once_with(42, str(runtime_audio))
    adapter.send_voice.assert_not_called()


@pytest.mark.asyncio
async def test_deliver_media_from_response_falls_back_to_send_voice_when_vc_playback_fails(monkeypatch, tmp_path):
    runner = object.__new__(GatewayRunner)
    runner._get_guild_id = lambda _event: 42

    audio_path = tmp_path / "reply.wav"
    audio_path.write_bytes(b"wav")

    adapter = SimpleNamespace(
        extract_media=lambda response: ([(str(audio_path), False)], response),
        extract_images=lambda response: ([], response),
        extract_local_files=lambda response: ([], response),
        is_in_voice_channel=lambda guild_id: guild_id == 42,
        play_in_voice_channel=AsyncMock(return_value=False),
        send_voice=AsyncMock(),
        send_video=AsyncMock(),
        send_image_file=AsyncMock(),
        send_document=AsyncMock(),
    )

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="123",
            user_id="u1",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="oi",
        message_type=MessageType.VOICE,
        raw_message=SimpleNamespace(guild_id=42, guild=None),
    )

    await GatewayRunner._deliver_media_from_response(runner, "MEDIA:/tmp/ignored", event, adapter)

    adapter.play_in_voice_channel.assert_awaited_once_with(42, str(audio_path))
    adapter.send_voice.assert_awaited_once_with(chat_id="123", audio_path=str(audio_path), metadata=None)
    adapter.send_video.assert_not_called()
    adapter.send_image_file.assert_not_called()
    adapter.send_document.assert_not_called()


@pytest.mark.asyncio
async def test_handle_voice_channel_join_seeds_text_channel_before_join(monkeypatch):
    runner = object.__new__(GatewayRunner)
    runner._voice_mode = {}
    runner._save_voice_modes = lambda: None
    runner._set_adapter_auto_tts_disabled = lambda *_args, **_kwargs: None
    runner._get_guild_id = lambda _event: 7

    async def get_user_voice_channel(_guild_id, _user_id):
        return SimpleNamespace(name="Sala")

    async def join_voice_channel(_voice_channel):
        assert adapter._voice_text_channels[7] == 77
        return True

    adapter = SimpleNamespace(
        _voice_text_channels={},
        _voice_input_callback=None,
        _on_voice_disconnect=None,
        get_user_voice_channel=get_user_voice_channel,
        join_voice_channel=join_voice_channel,
    )
    runner.adapters = {Platform.DISCORD: adapter}

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="77",
            user_id="99",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="/voice",
        message_type=MessageType.TEXT,
        raw_message=SimpleNamespace(guild_id=7, guild=None),
    )

    result = await GatewayRunner._handle_voice_channel_join(runner, event)

    assert "Joined voice channel" in result
    assert adapter._voice_text_channels[7] == 77


@pytest.mark.asyncio
async def test_handle_voice_channel_join_surfaces_adapter_join_error(monkeypatch):
    runner = object.__new__(GatewayRunner)
    runner._voice_mode = {}
    runner._save_voice_modes = lambda: None
    runner._set_adapter_auto_tts_disabled = lambda *_args, **_kwargs: None
    runner._get_guild_id = lambda _event: 7

    async def get_user_voice_channel(_guild_id, _user_id):
        return SimpleNamespace(name="Sala")

    adapter = SimpleNamespace(
        _voice_text_channels={},
        _voice_input_callback=None,
        _on_voice_disconnect=None,
        _last_voice_join_error="voice runtime bridge preflight failed: bridge offline",
        get_user_voice_channel=get_user_voice_channel,
        join_voice_channel=AsyncMock(return_value=False),
    )
    runner.adapters = {Platform.DISCORD: adapter}

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="77",
            user_id="99",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="/voice",
        message_type=MessageType.TEXT,
        raw_message=SimpleNamespace(guild_id=7, guild=None),
    )

    result = await GatewayRunner._handle_voice_channel_join(runner, event)

    assert result == "Failed to join voice channel: voice runtime bridge preflight failed: bridge offline"
    assert 7 not in adapter._voice_text_channels


@pytest.mark.asyncio
async def test_handle_voice_channel_input_can_skip_transcript_mirror(monkeypatch):
    runner = object.__new__(GatewayRunner)
    runner._is_user_authorized = lambda _source: True

    channel = SimpleNamespace(send=AsyncMock())
    adapter = SimpleNamespace(
        _voice_text_channels={7: 77},
        _client=SimpleNamespace(get_channel=lambda chat_id: channel),
        handle_message=AsyncMock(),
    )
    runner.adapters = {Platform.DISCORD: adapter}

    monkeypatch.setenv("DISCORD_VOICE_SHOW_TRANSCRIPT", "0")

    await GatewayRunner._handle_voice_channel_input(runner, guild_id=7, user_id=99, transcript="oi hermes")

    channel.send.assert_not_called()
    adapter.handle_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_handle_voice_channel_input_posts_transcript_mirror_when_enabled(monkeypatch):
    runner = object.__new__(GatewayRunner)
    runner._is_user_authorized = lambda _source: True

    channel = SimpleNamespace(send=AsyncMock())
    allowed_mentions = SimpleNamespace(none=lambda: "NO_PINGS")
    adapter = SimpleNamespace(
        _voice_text_channels={7: 77},
        _client=SimpleNamespace(get_channel=lambda chat_id: channel),
        handle_message=AsyncMock(),
    )
    runner.adapters = {Platform.DISCORD: adapter}

    monkeypatch.setenv("DISCORD_VOICE_SHOW_TRANSCRIPT", "1")
    monkeypatch.setattr("discord.AllowedMentions", allowed_mentions, raising=False)

    await GatewayRunner._handle_voice_channel_input(runner, guild_id=7, user_id=99, transcript="oi hermes")

    channel.send.assert_awaited_once_with("**[Voice]** <@99>: oi hermes", allowed_mentions="NO_PINGS")
    adapter.handle_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_send_voice_reply_only_cleans_up_runtime_temp_files(monkeypatch, tmp_path):
    runner = object.__new__(GatewayRunner)
    adapter = SimpleNamespace(
        is_in_voice_channel=lambda guild_id: guild_id == 42,
        play_in_voice_channel=AsyncMock(return_value=True),
        send_voice=AsyncMock(),
    )
    runner.adapters = {Platform.DISCORD: adapter}
    runner._get_guild_id = lambda _event: 42

    external_audio = tmp_path / "external.wav"
    external_audio.write_bytes(b"wav")

    monkeypatch.setattr(
        "gateway.voice_runtime.bridge.synthesize_voice_pipeline_tts",
        lambda *_args, **_kwargs: {"success": True, "audio_path": str(external_audio)},
    )
    monkeypatch.setattr("tools.tts_tool._strip_markdown_for_tts", lambda text: text)

    event = MessageEvent(
        source=SessionSource(
            platform=Platform.DISCORD,
            chat_id="123",
            user_id="u1",
            user_name="Felipe",
            chat_type="channel",
        ),
        text="oi",
        message_type=MessageType.VOICE,
        raw_message=SimpleNamespace(guild_id=42, guild=None),
    )

    await GatewayRunner._send_voice_reply(runner, event, "Resposta curta.")

    assert external_audio.exists()
    adapter.play_in_voice_channel.assert_awaited_once_with(42, str(external_audio))


@pytest.mark.asyncio
async def test_play_in_voice_channel_returns_false_on_playback_timeout(monkeypatch):
    adapter = DiscordAdapter.__new__(DiscordAdapter)
    adapter._voice_clients = {7: SimpleNamespace(is_connected=lambda: True, is_playing=lambda: False, play=MagicMock(), stop=MagicMock())}
    adapter._voice_playback_locks = {}
    adapter._reset_voice_timeout = MagicMock()
    adapter.PLAYBACK_TIMEOUT = 0.01

    monkeypatch.setattr("gateway.platforms.discord.discord.FFmpegPCMAudio", MagicMock(return_value="source"))
    monkeypatch.setattr("gateway.platforms.discord.discord.PCMVolumeTransformer", MagicMock(side_effect=lambda source, volume=1.0: source))

    result = await DiscordAdapter.play_in_voice_channel(adapter, 7, "/tmp/test.wav")

    assert result is False
    adapter._voice_clients[7].stop.assert_called_once()
    adapter._reset_voice_timeout.assert_not_called()


@pytest.mark.asyncio
async def test_play_in_voice_channel_returns_false_on_playback_error(monkeypatch):
    adapter = DiscordAdapter.__new__(DiscordAdapter)
    vc = SimpleNamespace(is_connected=lambda: True, is_playing=lambda: False, stop=MagicMock())
    adapter._voice_clients = {7: vc}
    adapter._voice_playback_locks = {}
    adapter._reset_voice_timeout = MagicMock()

    def play(_source, after):
        after(RuntimeError("ffmpeg exploded"))

    vc.play = play

    monkeypatch.setattr("gateway.platforms.discord.discord.FFmpegPCMAudio", MagicMock(return_value="source"))
    monkeypatch.setattr("gateway.platforms.discord.discord.PCMVolumeTransformer", MagicMock(side_effect=lambda source, volume=1.0: source))

    result = await DiscordAdapter.play_in_voice_channel(adapter, 7, "/tmp/test.wav")

    assert result is False
    adapter._reset_voice_timeout.assert_not_called()


@pytest.mark.asyncio
async def test_play_in_voice_channel_serializes_concurrent_playback(monkeypatch):
    adapter = DiscordAdapter.__new__(DiscordAdapter)
    adapter._voice_playback_locks = {}
    adapter._reset_voice_timeout = MagicMock()

    first_after = {"callback": None}

    class FakeVC:
        def __init__(self):
            self.connected = True
            self.play_calls = 0
            self.active = False

        def is_connected(self):
            return self.connected

        def is_playing(self):
            return self.active

        def stop(self):
            self.active = False
            cb = first_after.get("callback")
            if cb:
                first_after["callback"] = None
                cb(None)

        def play(self, _source, after):
            self.play_calls += 1
            self.active = True
            if self.play_calls == 1:
                first_after["callback"] = after
            else:
                self.active = False
                after(None)

    vc = FakeVC()
    adapter._voice_clients = {7: vc}

    monkeypatch.setattr("gateway.platforms.discord.discord.FFmpegPCMAudio", MagicMock(return_value="source"))
    monkeypatch.setattr("gateway.platforms.discord.discord.PCMVolumeTransformer", MagicMock(side_effect=lambda source, volume=1.0: source))

    first_task = asyncio.create_task(DiscordAdapter.play_in_voice_channel(adapter, 7, "/tmp/one.wav"))
    await asyncio.sleep(0)
    second_task = asyncio.create_task(DiscordAdapter.play_in_voice_channel(adapter, 7, "/tmp/two.wav"))
    await asyncio.sleep(0.05)

    assert vc.play_calls == 1
    vc.stop()

    first_result, second_result = await asyncio.gather(first_task, second_task)

    assert first_result is True
    assert second_result is True
    assert vc.play_calls == 2


@pytest.mark.asyncio
async def test_start_voice_processing_task_tracks_new_work(monkeypatch):
    adapter = DiscordAdapter.__new__(DiscordAdapter)
    adapter._voice_processing_tasks = {}
    adapter._process_voice_input = AsyncMock()

    created_tasks = []

    class FakeTask:
        def __init__(self):
            self.callback = None

        def add_done_callback(self, callback):
            self.callback = callback

        def exception(self):
            return None

    def fake_create_task(coro):
        coro.close()
        task = FakeTask()
        created_tasks.append(task)
        return task

    monkeypatch.setattr("gateway.platforms.discord.asyncio.create_task", fake_create_task)

    DiscordAdapter._start_voice_processing_task(adapter, 7, 99, b"pcm")

    assert len(created_tasks) == 1
    assert created_tasks[0] in adapter._voice_processing_tasks[7]


@pytest.mark.asyncio
async def test_voice_listen_loop_resets_timeout_on_completed_utterance(monkeypatch):
    adapter = DiscordAdapter.__new__(DiscordAdapter)

    class FakeReceiver:
        def __init__(self):
            self._running = True
            self._checks = 0

        def has_recent_speech(self):
            return False

        def check_silence(self):
            self._checks += 1
            if self._checks == 1:
                return [(99, b"pcm")]
            self._running = False
            return []

    receiver = FakeReceiver()
    adapter._voice_receivers = {7: receiver}
    adapter._voice_clients = {7: SimpleNamespace(is_connected=lambda: True, is_playing=lambda: False)}
    adapter._voice_listen_tasks = {}
    adapter._voice_timeout_tasks = {}
    adapter._voice_processing_tasks = {}
    adapter._allowed_user_ids = set()

    reset_calls = []
    spawned = []
    adapter._reset_voice_timeout = lambda guild_id: reset_calls.append(guild_id)
    adapter._is_allowed_user = lambda user_id: True
    adapter._start_voice_processing_task = lambda guild_id, user_id, pcm_data: spawned.append((guild_id, user_id, pcm_data))

    await DiscordAdapter._voice_listen_loop(adapter, 7)

    assert reset_calls == [7]
    assert spawned == [(7, 99, b"pcm")]
