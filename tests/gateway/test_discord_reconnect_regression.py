import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gateway.config import PlatformConfig
from gateway.platforms.discord import DiscordAdapter
import gateway.platforms.discord as discord_platform


class FakeTree:
    def __init__(self):
        self.sync = AsyncMock(return_value=[])

    def command(self, *args, **kwargs):
        def decorator(fn):
            return fn
        return decorator


class FakeBot:
    def __init__(self, *, intents, proxy=None):
        self.intents = intents
        self.proxy = proxy
        self._events = {}
        self.tree = FakeTree()
        self.close = AsyncMock()
        self.user = SimpleNamespace(id=123, name="Hermes")
        self.start_calls = []

    def event(self, fn):
        self._events[fn.__name__] = fn
        return fn

    async def start(self, token, *, reconnect=True):
        self.start_calls.append({"token": token, "reconnect": reconnect})
        if "on_ready" in self._events:
            await self._events["on_ready"]()


@pytest.mark.asyncio
async def test_discord_connect_keeps_library_reconnect_enabled(monkeypatch):
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="test-token"))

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
    assert created["bot"].start_calls == [{"token": "test-token", "reconnect": True}]

    await adapter.disconnect()
