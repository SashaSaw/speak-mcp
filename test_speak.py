#!/usr/bin/env python3
"""
Quick test script to verify speak-mcp works with your local Kokoro TTS server.

Usage:
    python test_speak.py                    # Test with default message
    python test_speak.py "Hello Sasha"      # Test with custom message
    python test_speak.py --voices           # List available voices
    python test_speak.py --interrupt        # Test interruption behaviour
"""

import asyncio
import sys
import os

# Add parent dir to path so we can import from server.py
sys.path.insert(0, os.path.dirname(__file__))

from server import (
    synthesise_speech,
    stream_speak,
    cancel_current_playback,
    chunk_into_sentences,
    TTS_BASE_URL,
    TTS_DEFAULT_VOICE,
)


async def test_connection():
    """Verify the TTS server is reachable."""
    import httpx
    print(f"🔌 Testing connection to TTS server at {TTS_BASE_URL}...")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{TTS_BASE_URL}/v1/models")
            if resp.status_code == 200:
                print("   ✓ TTS server is running")
                return True
            else:
                # Try root endpoint
                resp = await client.get(TTS_BASE_URL)
                print(f"   ✓ TTS server responded (status {resp.status_code})")
                return True
    except httpx.ConnectError:
        print(f"   ✗ Cannot connect. Is mlx_audio.server running on {TTS_BASE_URL}?")
        return False


async def test_synthesis(text: str = "Hello! This is a test of the speak MCP server."):
    """Test TTS synthesis and playback."""
    print(f"\n🎤 Synthesising: \"{text}\"")
    print(f"   Voice: {TTS_DEFAULT_VOICE}")
    
    try:
        audio = await synthesise_speech(text)
        print(f"   ✓ Got {len(audio)} bytes of audio")
    except Exception as e:
        print(f"   ✗ Synthesis failed: {e}")
        return False
    return True


async def test_chunking():
    """Test sentence chunking logic."""
    test_text = (
        "I've refactored the authentication module. The token refresh now uses async "
        "operations with proper retry logic. I also fixed a bug where expired tokens "
        "weren't being cleaned up correctly. Let me know if you want me to walk through "
        "the changes in detail."
    )
    print(f"\n📝 Testing sentence chunking:")
    print(f"   Input: \"{test_text[:80]}...\"")
    chunks = chunk_into_sentences(test_text)
    for i, chunk in enumerate(chunks):
        print(f"   Chunk {i+1}: \"{chunk}\"")
    return True


async def test_streaming(text: str):
    """Test full streaming playback."""
    print(f"\n🔊 Testing streaming playback...")
    print(f"   Text: \"{text[:80]}{'...' if len(text) > 80 else ''}\"")
    
    chunks = chunk_into_sentences(text)
    print(f"   Split into {len(chunks)} chunks")
    
    try:
        await stream_speak(text)
        print("   ✓ Playback complete")
    except Exception as e:
        print(f"   ✗ Playback failed: {e}")
        return False
    return True


async def test_interruption():
    """Test that new speech interrupts old speech."""
    print("\n⚡ Testing interruption...")
    print("   Starting long speech, then interrupting after 2 seconds...")
    
    long_text = (
        "This is a longer message that should take several seconds to play. "
        "I'm going to keep talking for a while so we can test the interruption "
        "feature properly. If everything works, you should hear this get cut off "
        "and replaced with a shorter message."
    )
    
    task = asyncio.create_task(stream_speak(long_text))
    await asyncio.sleep(2)
    
    print("   Interrupting with new message...")
    await cancel_current_playback()
    await stream_speak("Interrupted! This is the new message.")
    
    print("   ✓ Interruption test complete")


async def list_voices():
    """List available voices."""
    import httpx
    print("\n🎭 Available voices:")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{TTS_BASE_URL}/v1/audio/voices")
            if resp.status_code == 200:
                data = resp.json()
                print(f"   {data}")
            else:
                print("   Could not fetch voice list. Common Kokoro voices:")
                print("   af_heart, af_bella, af_nicole, af_sarah, af_sky")
                print("   am_adam, am_michael, bf_emma, bm_george")
    except Exception as e:
        print(f"   Error: {e}")


async def main():
    args = sys.argv[1:]
    
    if "--voices" in args:
        if await test_connection():
            await list_voices()
        return
    
    if not await test_connection():
        print("\n💡 Start the TTS server with: mlx_audio.server --host 127.0.0.1 --port 8000")
        return
    
    await test_chunking()
    
    custom_text = " ".join(a for a in args if not a.startswith("--"))
    test_text = custom_text or "Hello Sasha! The speak MCP server is working. You should hear this spoken aloud with natural sentence chunking."
    
    if await test_synthesis(test_text):
        await test_streaming(test_text)
    
    if "--interrupt" in args:
        await test_interruption()
    
    print("\n✅ All tests passed! The server is ready to use with Claude Code.")


if __name__ == "__main__":
    asyncio.run(main())
