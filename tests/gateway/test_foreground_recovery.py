import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gateway.config import Platform
from gateway.platforms.base import MessageEvent
from gateway.session import SessionSource, build_session_key


def _make_event(text="hello", platform=Platform.TELEGRAM, user_id="12345", chat_id="67890"):
    source = SessionSource(
        platform=platform,
        user_id=user_id,
        chat_id=chat_id,
        user_name="testuser",
    )
    return MessageEvent(text=text, source=source)


def _make_runner():
    from gateway.run import GatewayRunner

    runner = object.__new__(GatewayRunner)
    runner.adapters = {}
    runner._voice_mode = {}
    runner._session_db = None
    runner._reasoning_config = None
    runner._provider_routing = {}
    runner._fallback_model = None
    runner._running_agents = {}
    runner._running_agents_ts = {}
    runner._running = False
    runner._background_tasks = set()
    runner._background_agent_tasks = {}
    runner._pending_messages = {}
    runner._pending_approvals = {}
    runner._update_prompt_pending = {}
    runner._background_task_checkpoint_path = Path(tempfile.mkdtemp()) / "background_tasks.json"
    runner._foreground_turn_checkpoint_path = Path(tempfile.mkdtemp()) / "foreground_turns.json"
    runner._is_user_authorized = lambda _source: True
    runner.session_store = MagicMock()
    runner.session_store._entries = {}
    runner.session_store.load_transcript.return_value = []
    return runner


class TestForegroundTurnRecovery:
    @pytest.mark.asyncio
    async def test_startup_foreground_recovery_replays_pending_turns_after_delay(self):
        runner = _make_runner()
        runner.adapters[Platform.TELEGRAM] = AsyncMock()
        runner._running = True
        event = _make_event(text="resume this turn")
        session_key = build_session_key(event.source)
        runner._checkpoint_foreground_turn(
            session_key=session_key,
            session_id="session-1",
            event=event,
            prepared_message="resume this turn",
        )

        created = []

        def capture_task(coro, *args, **kwargs):
            coro.close()
            task = MagicMock()
            created.append(task)
            return task

        with patch("gateway.run.asyncio.create_task", side_effect=capture_task):
            await runner._startup_foreground_turn_recovery(delay=0)

        assert len(created) == 1
        assert session_key in runner._load_foreground_turn_checkpoints()

    @pytest.mark.asyncio
    async def test_recover_checkpointed_foreground_turn_replays_saved_event(self):
        runner = _make_runner()
        runner.adapters[Platform.TELEGRAM] = AsyncMock()
        event = _make_event(text="resume this turn")
        session_key = build_session_key(event.source)
        runner._checkpoint_foreground_turn(
            session_key=session_key,
            session_id="session-1",
            event=event,
            prepared_message="resume this turn",
        )

        created = []

        def capture_task(coro, *args, **kwargs):
            coro.close()
            task = MagicMock()
            created.append(task)
            return task

        with patch("gateway.run.asyncio.create_task", side_effect=capture_task):
            recovered = await runner._recover_checkpointed_foreground_turns(reason="startup")

        assert recovered == 1
        assert len(created) == 1
        assert session_key in runner._load_foreground_turn_checkpoints()

    @pytest.mark.asyncio
    async def test_recover_checkpointed_foreground_turn_drops_completed_turn(self):
        runner = _make_runner()
        runner.adapters[Platform.TELEGRAM] = AsyncMock()
        event = _make_event(text="already answered")
        session_key = build_session_key(event.source)
        runner.session_store.load_transcript.return_value = [
            {"role": "user", "content": "already answered"},
            {"role": "assistant", "content": "done"},
        ]
        runner._checkpoint_foreground_turn(
            session_key=session_key,
            session_id="session-1",
            event=event,
            prepared_message="already answered",
        )

        recovered = await runner._recover_checkpointed_foreground_turns(reason="startup")

        assert recovered == 0
        assert runner._load_foreground_turn_checkpoints() == {}

    @pytest.mark.asyncio
    async def test_stop_clears_foreground_replay_checkpoint(self):
        runner = _make_runner()
        event = _make_event(text="/stop")
        session_key = build_session_key(event.source)
        runner._running_agents[session_key] = MagicMock()
        runner._checkpoint_foreground_turn(
            session_key=session_key,
            session_id="session-1",
            event=_make_event(text="interrupted work"),
            prepared_message="interrupted work",
        )

        result = await runner._handle_message(event)

        assert "Force-stopped" in result
        assert runner._load_foreground_turn_checkpoints() == {}
