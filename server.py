"""
speak_mcp - A local TTS MCP server for Claude Code.

Connects to a locally-running mlx-audio Kokoro TTS server (OpenAI-compatible API)
and provides a 'speak' tool that Claude can call to communicate responses verbally.

Features:
- Sentence-level chunking with streaming playback (first chunk plays while next synthesises)
- Interruption support (new speak call cancels previous playback)
- Configurable voice and speed
"""

import asyncio
import io
import json
import os
import re
import tempfile
import time
from typing import Optional

import httpx
from pydantic import BaseModel, Field, ConfigDict
from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
TTS_BASE_URL = os.environ.get("TTS_BASE_URL", "http://127.0.0.1:8000")
TTS_DEFAULT_VOICE = os.environ.get("TTS_DEFAULT_VOICE", "af_heart")
TTS_DEFAULT_SPEED = float(os.environ.get("TTS_DEFAULT_SPEED", "1.0"))

# ---------------------------------------------------------------------------
# Playback state (for interruption support)
# ---------------------------------------------------------------------------
_current_playback_task: Optional[asyncio.Task] = None
_playback_lock = asyncio.Lock()


# ---------------------------------------------------------------------------
# Sentence chunking
# ---------------------------------------------------------------------------
def chunk_into_sentences(text: str) -> list[str]:
    """Split text into sentence-level chunks for streaming TTS.

    Handles common abbreviations and edge cases to avoid mid-sentence splits.
    Groups very short sentences together to reduce API calls.
    """
    # Split on sentence-ending punctuation followed by whitespace or end of string
    raw = re.split(r'(?<=[.!?])\s+', text.strip())

    # Merge very short fragments (< 15 chars) with the next chunk
    merged: list[str] = []
    buffer = ""
    for segment in raw:
        if not segment.strip():
            continue
        if buffer:
            buffer = buffer + " " + segment
        elif len(segment) < 15 and not segment.endswith((".", "!", "?")):
            buffer = segment
        else:
            if len(segment) < 15:
                buffer = segment
            else:
                merged.append(segment)
                continue
        if len(buffer) >= 15:
            merged.append(buffer)
            buffer = ""
    if buffer:
        if merged:
            merged[-1] = merged[-1] + " " + buffer
        else:
            merged.append(buffer)

    return merged if merged else [text]


# ---------------------------------------------------------------------------
# TTS synthesis
# ---------------------------------------------------------------------------
async def synthesise_speech(
    text: str,
    voice: str = TTS_DEFAULT_VOICE,
    speed: float = TTS_DEFAULT_SPEED,
) -> bytes:
    """Call the local mlx-audio TTS server (OpenAI-compatible endpoint) and return raw audio bytes."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            f"{TTS_BASE_URL}/v1/audio/speech",
            json={
                "model": "mlx-community/Kokoro-82M-bf16",
                "input": text,
                "voice": voice,
                "speed": speed,
                "response_format": "wav",
            },
        )
        response.raise_for_status()
        return response.content


# ---------------------------------------------------------------------------
# Audio playback (uses afplay on macOS, aplay on Linux)
# ---------------------------------------------------------------------------
async def play_audio(audio_bytes: bytes) -> asyncio.subprocess.Process:
    """Play WAV audio bytes using the system audio player. Returns the process for cancellation."""
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.write(audio_bytes)
    tmp.flush()
    tmp_path = tmp.name
    tmp.close()

    # macOS uses afplay, Linux uses aplay
    import platform
    if platform.system() == "Darwin":
        cmd = ["afplay", tmp_path]
    else:
        cmd = ["aplay", "-q", tmp_path]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()

    # Clean up temp file
    try:
        os.unlink(tmp_path)
    except OSError:
        pass

    return proc


async def stream_speak(
    text: str,
    voice: str = TTS_DEFAULT_VOICE,
    speed: float = TTS_DEFAULT_SPEED,
) -> None:
    """Synthesise and play text with sentence-level streaming.

    Chunks text into sentences, synthesises the first chunk, starts playback,
    and pre-fetches subsequent chunks so there's minimal gap between sentences.
    """
    sentences = chunk_into_sentences(text)

    # Pre-fetch first chunk
    next_audio: Optional[bytes] = None
    synth_task: Optional[asyncio.Task] = None

    for i, sentence in enumerate(sentences):
        # Check if we've been cancelled
        if asyncio.current_task() and asyncio.current_task().cancelled():
            break

        # Get audio for this sentence (either pre-fetched or synthesise now)
        if next_audio is not None:
            audio = next_audio
            next_audio = None
        else:
            audio = await synthesise_speech(sentence, voice, speed)

        # Start pre-fetching the NEXT sentence while this one plays
        if i + 1 < len(sentences):
            synth_task = asyncio.create_task(
                synthesise_speech(sentences[i + 1], voice, speed)
            )

        # Play current sentence
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        tmp.write(audio)
        tmp.flush()
        tmp_path = tmp.name
        tmp.close()

        import platform
        if platform.system() == "Darwin":
            cmd = ["afplay", tmp_path]
        else:
            cmd = ["aplay", "-q", tmp_path]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()

        try:
            os.unlink(tmp_path)
        except OSError:
            pass

        # Collect pre-fetched audio
        if synth_task is not None:
            try:
                next_audio = await synth_task
            except asyncio.CancelledError:
                return
            synth_task = None


async def cancel_current_playback() -> None:
    """Cancel any currently running playback task."""
    global _current_playback_task
    if _current_playback_task and not _current_playback_task.done():
        _current_playback_task.cancel()
        try:
            await _current_playback_task
        except asyncio.CancelledError:
            pass

    # Also kill any lingering afplay/aplay processes
    import platform
    player = "afplay" if platform.system() == "Darwin" else "aplay"
    proc = await asyncio.create_subprocess_exec(
        "pkill", "-f", player,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------
mcp = FastMCP("speak_mcp")


class SpeakInput(BaseModel):
    """Input for the speak tool."""
    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )

    text: str = Field(
        ...,
        description=(
            "A natural, conversational spoken summary of your response. "
            "Do NOT pass raw code, file diffs, JSON, or terminal output. "
            "Speak as you would to a colleague — give them the gist of what "
            "you did, what you found, or what you're suggesting. Keep it concise "
            "and natural. For example: 'I've refactored the auth module to use "
            "async tokens and added retry logic on the refresh endpoint.' "
            "One to three sentences is ideal."
        ),
        min_length=1,
        max_length=2000,
    )
    voice: Optional[str] = Field(
        default=None,
        description=(
            "Kokoro voice ID to use. Defaults to the server's configured voice. "
            "Common options: af_heart, af_bella, af_nicole, am_adam, am_michael."
        ),
    )
    speed: Optional[float] = Field(
        default=None,
        description="Playback speed multiplier. 1.0 is normal, 0.8 is slower, 1.2 is faster.",
        ge=0.5,
        le=2.0,
    )


@mcp.tool(
    name="speak",
    annotations={
        "title": "Speak aloud via local TTS",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def speak(params: SpeakInput) -> str:
    """Speak a conversational summary of your response aloud using the local TTS engine.

    Call this tool whenever you respond to the user or complete a task, so they
    can hear your response without reading. Pass a natural language summary —
    not raw code or technical output. If you've made code changes, describe what
    you did conversationally. If you're answering a question, give a spoken version
    of your answer.

    This tool interrupts any previous speech that is still playing so the user
    always hears your latest response.

    Args:
        params (SpeakInput): Contains:
            - text (str): Conversational summary to speak aloud (1-3 sentences ideal)
            - voice (Optional[str]): Kokoro voice ID override
            - speed (Optional[float]): Speed multiplier (0.5-2.0)

    Returns:
        str: Confirmation that speech has started playing
    """
    global _current_playback_task

    voice = params.voice or TTS_DEFAULT_VOICE
    speed = params.speed or TTS_DEFAULT_SPEED

    # Cancel any current playback
    async with _playback_lock:
        await cancel_current_playback()

        # Start new playback in background
        _current_playback_task = asyncio.create_task(
            stream_speak(params.text, voice, speed)
        )

    # Wait for playback to complete (or be interrupted)
    try:
        await _current_playback_task
        return f"✓ Spoke: \"{params.text[:80]}{'...' if len(params.text) > 80 else ''}\""
    except asyncio.CancelledError:
        return "Speech interrupted by newer message."


class ListVoicesInput(BaseModel):
    """Input for listing available voices."""
    model_config = ConfigDict(extra="forbid")


@mcp.tool(
    name="speak_list_voices",
    annotations={
        "title": "List available TTS voices",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def speak_list_voices(params: ListVoicesInput) -> str:
    """List the available voices from the local Kokoro TTS server.

    Returns the voices supported by the locally-running mlx-audio server.
    Use this to discover available voice options before calling speak.

    Returns:
        str: JSON list of available voices, or an error message
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # Try the OpenAI-compatible voices endpoint
            response = await client.get(f"{TTS_BASE_URL}/v1/audio/voices")
            if response.status_code == 200:
                return json.dumps(response.json(), indent=2)

            # Fallback: try models endpoint
            response = await client.get(f"{TTS_BASE_URL}/v1/models")
            if response.status_code == 200:
                return json.dumps(response.json(), indent=2)

            return (
                "Could not retrieve voice list. Common Kokoro voices include: "
                "af_heart, af_bella, af_nicole, af_sarah, af_sky, "
                "am_adam, am_michael, bf_emma, bm_george."
            )
    except httpx.ConnectError:
        return (
            "Error: Cannot connect to TTS server at "
            f"{TTS_BASE_URL}. Is mlx_audio.server running?"
        )
    except Exception as e:
        return f"Error listing voices: {e}"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    mcp.run()
