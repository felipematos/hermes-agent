import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gateway.config import PlatformConfig


def _ensure_discord_mock():
    if "discord" in sys.modules and hasattr(sys.modules["discord"], "__file__"):
        return

    discord_mod = MagicMock()
    discord_mod.Intents.default.return_value = MagicMock()
    discord_mod.Client = MagicMock
    discord_mod.File = MagicMock
    discord_mod.DMChannel = type("DMChannel", (), {})
    discord_mod.Thread = type("Thread", (), {})
    discord_mod.ForumChannel = type("ForumChannel", (), {})
    discord_mod.MessageType = SimpleNamespace(default=0, reply=1)
    discord_mod.ui = SimpleNamespace(View=object, button=lambda *a, **k: (lambda fn: fn), Button=object)
    discord_mod.ButtonStyle = SimpleNamespace(success=1, primary=2, danger=3, green=1, blurple=2, red=3, grey=4, secondary=5)
    discord_mod.Color = SimpleNamespace(orange=lambda: 1, green=lambda: 2, blue=lambda: 3, red=lambda: 4, gold=lambda: 5, greyple=lambda: 6)
    discord_mod.Interaction = object
    discord_mod.Embed = MagicMock
    discord_mod.app_commands = SimpleNamespace(
        describe=lambda **kwargs: (lambda fn: fn),
        choices=lambda **kwargs: (lambda fn: fn),
        Choice=lambda **kwargs: SimpleNamespace(**kwargs),
    )
    discord_mod.opus = SimpleNamespace(is_loaded=lambda: True)

    ext_mod = MagicMock()
    commands_mod = MagicMock()
    commands_mod.Bot = MagicMock
    ext_mod.commands = commands_mod

    sys.modules.setdefault("discord", discord_mod)
    sys.modules.setdefault("discord.ext", ext_mod)
    sys.modules.setdefault("discord.ext.commands", commands_mod)


_ensure_discord_mock()

import gateway.platforms.discord as discord_platform  # noqa: E402
from gateway.platforms.discord import DiscordAdapter  # noqa: E402


class FakeTree:
    def __init__(self):
        self.sync = AsyncMock(return_value=[])

    def command(self, *args, **kwargs):
        return lambda fn: fn


class FakeBot:
    def __init__(self, *, intents, proxy=None):
        self.intents = intents
        self.proxy = proxy
        self.user = SimpleNamespace(id=999, name="Hermes")
        self._events = {}
        self.tree = FakeTree()
        self.close = AsyncMock()

    def event(self, fn):
        self._events[fn.__name__] = fn
        return fn

    async def start(self, token):
        if "on_ready" in self._events:
            await self._events["on_ready"]()


class SlowSyncTree(FakeTree):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.allow_finish = asyncio.Event()

        async def _slow_sync():
            self.started.set()
            await self.allow_finish.wait()
            return []

        self.sync = AsyncMock(side_effect=_slow_sync)


class SlowSyncBot(FakeBot):
    def __init__(self, *, intents, proxy=None):
        super().__init__(intents=intents, proxy=proxy)
        self.tree = SlowSyncTree()


class _SentinelReadyWait:
    def __init__(self, started_event):
        self._started_event = started_event

    def __await__(self):
        async def _wait_forever():
            self._started_event.set()
            await asyncio.Future()

        return _wait_forever().__await__()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("allowed_users", "expected_members_intent"),
    [
        ("769524422783664158", False),
        ("abhey-gupta", True),
        ("769524422783664158,abhey-gupta", True),
    ],
)
async def test_connect_only_requests_members_intent_when_needed(monkeypatch, allowed_users, expected_members_intent):
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))

    monkeypatch.setenv("DISCORD_ALLOWED_USERS", allowed_users)
    monkeypatch.setattr("gateway.status.acquire_scoped_lock", lambda scope, identity, metadata=None: (True, None))
    monkeypatch.setattr("gateway.status.release_scoped_lock", lambda scope, identity: None)

    intents = SimpleNamespace(message_content=False, dm_messages=False, guild_messages=False, members=False, voice_states=False)
    monkeypatch.setattr(discord_platform.Intents, "default", lambda: intents)

    created = {}

    def fake_bot_factory(*, command_prefix, intents, proxy=None):
        created["bot"] = FakeBot(intents=intents, proxy=proxy)
        return created["bot"]

    monkeypatch.setattr(discord_platform.commands, "Bot", fake_bot_factory)
    monkeypatch.setattr(adapter, "_resolve_allowed_usernames", AsyncMock())

    ok = await adapter.connect()

    assert ok is True
    assert created["bot"].intents.members is expected_members_intent

    await adapter.disconnect()


@pytest.mark.asyncio
async def test_connect_releases_token_lock_on_timeout(monkeypatch):
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))

    monkeypatch.setattr("gateway.status.acquire_scoped_lock", lambda scope, identity, metadata=None: (True, None))
    released = []
    monkeypatch.setattr("gateway.status.release_scoped_lock", lambda scope, identity: released.append((scope, identity)))

    intents = SimpleNamespace(message_content=False, dm_messages=False, guild_messages=False, members=False, voice_states=False)
    monkeypatch.setattr(discord_platform.Intents, "default", lambda: intents)

    monkeypatch.setattr(
        discord_platform.commands,
        "Bot",
        lambda **kwargs: FakeBot(intents=kwargs["intents"], proxy=kwargs.get("proxy")),
    )

    async def fake_wait_for(awaitable, timeout):
        awaitable.close()
        raise asyncio.TimeoutError()

    monkeypatch.setattr(discord_platform.asyncio, "wait_for", fake_wait_for)

    ok = await adapter.connect()

    assert ok is False
    assert released == [("discord-bot-token", "test-token")]
    assert adapter._platform_lock_identity is None


@pytest.mark.asyncio
async def test_connect_does_not_wait_for_slash_sync(monkeypatch):
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))

    monkeypatch.setattr("gateway.status.acquire_scoped_lock", lambda scope, identity, metadata=None: (True, None))
    monkeypatch.setattr("gateway.status.release_scoped_lock", lambda scope, identity: None)

    intents = SimpleNamespace(message_content=False, dm_messages=False, guild_messages=False, members=False, voice_states=False)
    monkeypatch.setattr(discord_platform.Intents, "default", lambda: intents)

    created = {}

    def fake_bot_factory(*, command_prefix, intents, proxy=None):
        bot = SlowSyncBot(intents=intents, proxy=proxy)
        created["bot"] = bot
        return bot

    monkeypatch.setattr(discord_platform.commands, "Bot", fake_bot_factory)
    monkeypatch.setattr(adapter, "_resolve_allowed_usernames", AsyncMock())

    ok = await asyncio.wait_for(adapter.connect(), timeout=1.0)

    assert ok is True
    assert adapter._ready_event.is_set()

    await asyncio.wait_for(created["bot"].tree.started.wait(), timeout=1.0)
    assert created["bot"].tree.sync.await_count == 1

    created["bot"].tree.allow_finish.set()
    await asyncio.sleep(0)
    await adapter.disconnect()


@pytest.mark.asyncio
async def test_connect_fails_immediately_when_bot_task_exits_before_ready():
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))
    fake_bot = FakeBot(intents=SimpleNamespace(), proxy=None)
    ready_wait_started = asyncio.Event()
    sentinel_ready_wait = _SentinelReadyWait(ready_wait_started)
    adapter._ready_event.wait = lambda: sentinel_ready_wait

    async def guarding_wait_for(awaitable, timeout):
        assert awaitable is not sentinel_ready_wait, "connect() waited only on _ready_event"
        return await awaitable

    with patch("gateway.status.acquire_scoped_lock", return_value=(True, {})), \
         patch("gateway.status.release_scoped_lock"), \
         patch("gateway.platforms.discord.commands.Bot", return_value=fake_bot), \
         patch.object(adapter, "_register_slash_commands"), \
         patch.object(adapter, "_resolve_allowed_usernames", AsyncMock()), \
         patch("gateway.platforms.discord.asyncio.wait_for", side_effect=guarding_wait_for):
        result = await adapter.connect()

    assert result is False
    assert adapter._running is False
    assert adapter._client is None
    assert adapter._bot_task is None
    assert ready_wait_started.is_set() is False


@pytest.mark.asyncio
async def test_unexpected_disconnect_does_not_short_circuit_library_reconnect():
    class BlockingBot(FakeBot):
        def __init__(self, *, intents, proxy=None):
            super().__init__(intents=intents, proxy=proxy)
            self.allow_exit = asyncio.Event()

        async def start(self, token):
            if "on_ready" in self._events:
                await self._events["on_ready"]()
            await self.allow_exit.wait()

    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))
    fake_bot = BlockingBot(intents=SimpleNamespace(), proxy=None)
    fatal_handler = AsyncMock()
    adapter.set_fatal_error_handler(fatal_handler)

    async def ready_wait_for(awaitable, timeout):
        adapter._ready_event.set()
        return await awaitable

    with patch("gateway.status.acquire_scoped_lock", return_value=(True, {})), \
         patch("gateway.status.release_scoped_lock"), \
         patch("gateway.platforms.discord.commands.Bot", return_value=fake_bot), \
         patch.object(adapter, "_register_slash_commands"), \
         patch.object(adapter, "_resolve_allowed_usernames", AsyncMock()), \
         patch("gateway.platforms.discord.asyncio.wait_for", side_effect=ready_wait_for):
        result = await adapter.connect()

    assert result is True
    assert adapter._bot_task is not None
    assert adapter._bot_task.cancelled() is False
    await fake_bot._events["on_disconnect"]()

    assert adapter.has_fatal_error is False
    fatal_handler.assert_not_awaited()

    fake_bot.allow_exit.set()
    await adapter.disconnect()


@pytest.mark.asyncio
async def test_bot_task_exit_after_ready_notifies_retryable_fatal_error():
    class BlockingBot(FakeBot):
        def __init__(self, *, intents, proxy=None):
            super().__init__(intents=intents, proxy=proxy)
            self.allow_exit = asyncio.Event()

        async def start(self, token):
            if "on_ready" in self._events:
                await self._events["on_ready"]()
            await self.allow_exit.wait()
            raise RuntimeError("gateway heartbeat timeout")

    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))
    fake_bot = BlockingBot(intents=SimpleNamespace(), proxy=None)
    fatal_handler = AsyncMock()
    adapter.set_fatal_error_handler(fatal_handler)

    async def ready_wait_for(awaitable, timeout):
        adapter._ready_event.set()
        return await awaitable

    with patch("gateway.status.acquire_scoped_lock", return_value=(True, {})), \
         patch("gateway.status.release_scoped_lock"), \
         patch("gateway.platforms.discord.commands.Bot", return_value=fake_bot), \
         patch.object(adapter, "_register_slash_commands"), \
         patch.object(adapter, "_resolve_allowed_usernames", AsyncMock()), \
         patch("gateway.platforms.discord.asyncio.wait_for", side_effect=ready_wait_for):
        result = await adapter.connect()

    assert result is True

    fake_bot.allow_exit.set()
    await asyncio.sleep(0.05)
    assert adapter._bot_task.done() is True

    assert adapter.has_fatal_error is True
    assert adapter.fatal_error_code == "discord_gateway_task_exited"
    assert adapter.fatal_error_retryable is True
    fatal_handler.assert_awaited_once_with(adapter)


@pytest.mark.asyncio
async def test_requested_disconnect_does_not_notify_fatal_error():
    class BlockingBot(FakeBot):
        def __init__(self, *, intents, proxy=None):
            super().__init__(intents=intents, proxy=proxy)
            self.allow_exit = asyncio.Event()

        async def start(self, token):
            if "on_ready" in self._events:
                await self._events["on_ready"]()
            await self.allow_exit.wait()

    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))
    fake_bot = BlockingBot(intents=SimpleNamespace(), proxy=None)
    fatal_handler = AsyncMock()
    adapter.set_fatal_error_handler(fatal_handler)

    async def ready_wait_for(awaitable, timeout):
        adapter._ready_event.set()
        return await awaitable

    with patch("gateway.status.acquire_scoped_lock", return_value=(True, {})), \
         patch("gateway.status.release_scoped_lock"), \
         patch("gateway.platforms.discord.commands.Bot", return_value=fake_bot), \
         patch.object(adapter, "_register_slash_commands"), \
         patch.object(adapter, "_resolve_allowed_usernames", AsyncMock()), \
         patch("gateway.platforms.discord.asyncio.wait_for", side_effect=ready_wait_for):
        result = await adapter.connect()

    assert result is True
    adapter._disconnect_requested = True
    await fake_bot._events["on_disconnect"]()

    assert adapter.has_fatal_error is False
    fatal_handler.assert_not_awaited()

    fake_bot.allow_exit.set()
    await adapter.disconnect()


@pytest.mark.asyncio
async def test_connect_marks_connected_and_clears_stale_runtime_error(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))

    from gateway.status import read_runtime_status, write_runtime_status

    write_runtime_status(
        platform="discord",
        platform_state="fatal",
        error_code="discord_token_lock",
        error_message="Discord bot token already in use (PID 3232978). Stop the other gateway first.",
    )

    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))
    fake_bot = FakeBot(intents=SimpleNamespace(), proxy=None)

    async def ready_wait_for(awaitable, timeout):
        adapter._ready_event.set()
        return await awaitable

    with patch("gateway.status.acquire_scoped_lock", return_value=(True, {})), \
         patch("gateway.status.release_scoped_lock"), \
         patch("gateway.platforms.discord.commands.Bot", return_value=fake_bot), \
         patch.object(adapter, "_register_slash_commands"), \
         patch.object(adapter, "_resolve_allowed_usernames", AsyncMock()), \
         patch("gateway.platforms.discord.asyncio.wait_for", side_effect=ready_wait_for):
        result = await adapter.connect()

    assert result is True
    assert adapter.is_connected is True
    payload = read_runtime_status()
    discord = payload["platforms"]["discord"]
    assert discord["state"] == "connected"
    assert discord["error_code"] is None
    assert discord["error_message"] is None
