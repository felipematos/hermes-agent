import json
import subprocess
from types import SimpleNamespace

import pytest

from gateway.voice_runtime import bridge


def test_load_voice_pipeline_config_reads_helper_payload(monkeypatch):
    payload = {
        "success": True,
        "voice_id": "heitor",
        "voice": {"id": "voice-123", "language": "pt-BR", "name": "Heitor"},
        "tts": {"provider": "cartesia", "model": "sonic-2"},
        "stt": {"provider": "deepgram", "model": "nova-3", "language": "pt-BR"},
    }

    def fake_run(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    result = bridge.load_voice_pipeline_config()

    assert result["voice_id"] == "heitor"
    assert result["voice"]["language"] == "pt-BR"
    assert bridge.current_voice_key() == "heitor"


def test_synthesize_voice_pipeline_tts_uses_helper(monkeypatch, tmp_path):
    output_path = tmp_path / "reply.wav"
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({
                "success": True,
                "audio_path": str(output_path),
                "voice_id": "heitor",
            }),
            stderr="",
        )

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    result = bridge.synthesize_voice_pipeline_tts("olá", output_path=str(output_path))

    assert result["audio_path"] == str(output_path)
    assert any("synthesize" in part for part in calls[0])
    assert str(output_path) in calls[0]


def test_transcribe_voice_pipeline_audio_uses_helper(monkeypatch, tmp_path):
    input_path = tmp_path / "utterance.wav"
    input_path.write_bytes(b"RIFFfake")

    def fake_run(*args, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({
                "success": True,
                "transcript": "oi hermes",
                "language": "pt-BR",
            }),
            stderr="",
        )

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    result = bridge.transcribe_voice_pipeline_audio(str(input_path))

    assert result["transcript"] == "oi hermes"
    assert result["language"] == "pt-BR"


def test_validate_voice_runtime_bridge_checks_paths_before_config(monkeypatch, tmp_path):
    python_path = tmp_path / "python"
    helper_path = tmp_path / "discord_runtime_bridge.py"
    python_path.write_text("#!/bin/sh\n")
    helper_path.write_text("print('ok')\n")

    monkeypatch.setattr(bridge, "VOICE_PIPELINE_PYTHON", python_path)
    monkeypatch.setattr(bridge, "VOICE_RUNTIME_HELPER", helper_path)
    monkeypatch.setattr(
        bridge,
        "load_voice_pipeline_config",
        lambda: {
            "success": True,
            "voice_id": "heitor",
            "voice": {"id": "voice-123", "language": "pt-BR", "name": "Heitor"},
            "tts": {"provider": "cartesia", "model": "sonic-2"},
            "stt": {"provider": "deepgram", "model": "nova-3", "language": "pt-BR"},
        },
    )

    result = bridge.validate_voice_runtime_bridge()

    assert result["voice_id"] == "heitor"


def test_validate_voice_runtime_bridge_fails_when_helper_missing(monkeypatch, tmp_path):
    python_path = tmp_path / "python"
    python_path.write_text("#!/bin/sh\n")

    monkeypatch.setattr(bridge, "VOICE_PIPELINE_PYTHON", python_path)
    monkeypatch.setattr(bridge, "VOICE_RUNTIME_HELPER", tmp_path / "missing_helper.py")

    with pytest.raises(bridge.VoiceRuntimeBridgeError, match="helper not found"):
        bridge.validate_voice_runtime_bridge()


def test_load_voice_pipeline_config_rejects_config_without_voice_id(monkeypatch):
    def fake_run(*args, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({
                "success": True,
                "voice": {"id": "voice-123"},
                "tts": {"provider": "cartesia", "model": "sonic-2"},
                "stt": {"provider": "deepgram", "model": "nova-3", "language": "pt-BR"},
            }),
            stderr="",
        )

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    with pytest.raises(bridge.VoiceRuntimeBridgeError, match="missing required field: voice_id"):
        bridge.load_voice_pipeline_config()


def test_run_voice_bridge_normalizes_subprocess_timeout(monkeypatch):
    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 0))

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    with pytest.raises(bridge.VoiceRuntimeBridgeError, match="timed out"):
        bridge.load_voice_pipeline_config()


@pytest.mark.parametrize(
    ("command", "kwargs", "match"),
    [
        ("synthesize", {"text": "   "}, "empty text"),
        ("transcribe", {"input_path": "missing.wav"}, "input audio file not found"),
    ],
)
def test_bridge_validates_command_inputs(monkeypatch, command, kwargs, match):
    called = False

    def fake_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("subprocess.run should not be reached")

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    with pytest.raises(bridge.VoiceRuntimeBridgeError, match=match):
        if command == "synthesize":
            bridge.synthesize_voice_pipeline_tts(kwargs["text"])
        else:
            bridge.transcribe_voice_pipeline_audio(kwargs["input_path"])

    assert called is False


def test_bridge_rejects_missing_required_payload_fields(monkeypatch, tmp_path):
    input_path = tmp_path / "utterance.wav"
    input_path.write_bytes(b"RIFFfake")

    def fake_run(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout=json.dumps({"success": True}), stderr="")

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)

    with pytest.raises(bridge.VoiceRuntimeBridgeError, match="missing required field"):
        bridge.transcribe_voice_pipeline_audio(str(input_path))


def test_run_voice_bridge_uses_command_specific_timeout(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen[cmd[2]] = kwargs.get("timeout")
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"success": True, "transcript": "ok"}),
            stderr="",
        )

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)
    monkeypatch.setattr(
        bridge,
        "VOICE_RUNTIME_TIMEOUT_DEFAULTS",
        {"config": 9, "synthesize": 29, "transcribe": 19},
    )

    bridge._run_voice_bridge("transcribe", input_path="/tmp/example.wav")

    assert seen["transcribe"] == 19
