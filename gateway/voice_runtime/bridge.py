from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VOICE_PIPELINE_ROOT = Path(os.getenv("VOICE_PIPELINE_ROOT", "/home/ubuntu/voice-pipeline"))
VOICE_PIPELINE_PYTHON = Path(
    os.getenv("VOICE_PIPELINE_PYTHON", str(VOICE_PIPELINE_ROOT / "venv" / "bin" / "python"))
)
VOICE_RUNTIME_HELPER = Path(
    os.getenv(
        "VOICE_RUNTIME_HELPER",
        str(VOICE_PIPELINE_ROOT / "agent" / "discord_runtime_bridge.py"),
    )
)
VOICE_RUNTIME_TIMEOUT_DEFAULTS = {
    "config": int(os.getenv("VOICE_RUNTIME_CONFIG_TIMEOUT", "10")),
    "synthesize": int(os.getenv("VOICE_RUNTIME_SYNTH_TIMEOUT", os.getenv("VOICE_RUNTIME_TIMEOUT", "30"))),
    "transcribe": int(os.getenv("VOICE_RUNTIME_TRANSCRIBE_TIMEOUT", os.getenv("VOICE_RUNTIME_TIMEOUT", "25"))),
}


class VoiceRuntimeBridgeError(RuntimeError):
    """Raised when the external voice runtime bridge fails."""


_REQUIRED_PAYLOAD_FIELDS: dict[str, tuple[str, ...]] = {
    "config": ("voice_id", "voice", "tts", "stt"),
    "synthesize": ("audio_path",),
    "transcribe": ("transcript",),
}


def _parse_bridge_payload(command: str, stdout: str, stderr: str) -> dict[str, Any]:
    text = (stdout or "").strip()
    if not text:
        raise VoiceRuntimeBridgeError(stderr.strip() or "voice runtime bridge returned no output")

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise VoiceRuntimeBridgeError(
            f"voice runtime bridge returned invalid JSON: {text[:300]}"
        ) from exc

    if not isinstance(payload, dict):
        raise VoiceRuntimeBridgeError("voice runtime bridge returned non-object JSON")

    if not payload.get("success", False):
        raise VoiceRuntimeBridgeError(payload.get("error") or stderr.strip() or "voice runtime bridge failed")

    for field in _REQUIRED_PAYLOAD_FIELDS.get(command, ()):
        if field not in payload:
            raise VoiceRuntimeBridgeError(
                f"voice runtime bridge response for {command!r} is missing required field: {field}"
            )

    return payload


def _run_voice_bridge(command: str, *, text: str | None = None, input_path: str | None = None, output_path: str | None = None) -> dict[str, Any]:
    cmd = [str(VOICE_PIPELINE_PYTHON), str(VOICE_RUNTIME_HELPER), command]
    if text is not None:
        cmd.extend(["--text", text])
    if input_path is not None:
        cmd.extend(["--input", input_path])
    if output_path is not None:
        cmd.extend(["--output", output_path])

    timeout_seconds = int(VOICE_RUNTIME_TIMEOUT_DEFAULTS.get(command, VOICE_RUNTIME_TIMEOUT_DEFAULTS["synthesize"]))
    logger.debug("Running voice runtime bridge command: %s", cmd[:3] + ["..."] if len(cmd) > 3 else cmd)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise VoiceRuntimeBridgeError(
            f"voice runtime bridge command {command!r} timed out after {timeout_seconds}s"
        ) from exc
    except OSError as exc:
        raise VoiceRuntimeBridgeError(
            f"voice runtime bridge command {command!r} failed to start: {exc}"
        ) from exc
    if proc.returncode != 0:
        raise VoiceRuntimeBridgeError(proc.stderr.strip() or proc.stdout.strip() or f"bridge exited with {proc.returncode}")
    return _parse_bridge_payload(command, proc.stdout, proc.stderr)


def load_voice_pipeline_config() -> dict[str, Any]:
    return _run_voice_bridge("config")


def validate_voice_runtime_bridge() -> dict[str, Any]:
    if not VOICE_PIPELINE_PYTHON.is_file():
        raise VoiceRuntimeBridgeError(
            f"voice runtime python not found: {VOICE_PIPELINE_PYTHON}"
        )
    if not VOICE_RUNTIME_HELPER.is_file():
        raise VoiceRuntimeBridgeError(
            f"voice runtime helper not found: {VOICE_RUNTIME_HELPER}"
        )
    return load_voice_pipeline_config()


def current_voice_key() -> str:
    return str(load_voice_pipeline_config()["voice_id"])


def synthesize_voice_pipeline_tts(text: str, output_path: str | None = None) -> dict[str, Any]:
    if not (text or "").strip():
        raise VoiceRuntimeBridgeError("cannot synthesize empty text")
    return _run_voice_bridge("synthesize", text=text, output_path=output_path)


def transcribe_voice_pipeline_audio(input_path: str) -> dict[str, Any]:
    if not input_path:
        raise VoiceRuntimeBridgeError("audio input path is required")
    if not Path(input_path).is_file():
        raise VoiceRuntimeBridgeError(f"input audio file not found: {input_path}")
    return _run_voice_bridge("transcribe", input_path=input_path)
