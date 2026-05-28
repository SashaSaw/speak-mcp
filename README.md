# speak-mcp

A local text-to-speech [MCP](https://modelcontextprotocol.io) server that gives Claude a voice. When Claude responds to you or finishes a task, it can call the `speak` tool to read a natural, conversational summary aloud — synthesised on-device by [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) via [mlx-audio](https://github.com/Blaizzy/mlx-audio).

Everything runs locally. No audio or text ever leaves your machine.

## How it works

```
Claude  ──calls `speak` tool──▶  speak-mcp  ──HTTP──▶  mlx-audio / Kokoro  ──▶  audio playback
         (conversational                 (this server)        (localhost:8000)      (afplay / aplay)
          summary text)
```

- **Sentence streaming** — text is split into sentences; the first is synthesised and played immediately while the next is prepared, so speech starts almost instantly.
- **Interruption** — if Claude sends a new response while a previous one is still playing, the old audio is stopped and the new one takes over, so you always hear the latest.
- **Conversational by design** — the tool instructs Claude to speak natural summaries, not raw code, diffs, or terminal output.

## Requirements

- **macOS on Apple Silicon** (mlx-audio uses Apple's MLX framework). Linux works for the MCP server itself if you point `TTS_BASE_URL` at a compatible OpenAI-style TTS endpoint and have `aplay` installed.
- **Python 3.10+**
- **Claude Code** (or any MCP-compatible client)

## Setup

### 1. Install and start the TTS backend

speak-mcp talks to a locally-running [mlx-audio](https://github.com/Blaizzy/mlx-audio) server that exposes an OpenAI-compatible API.

```bash
pip install mlx-audio
mlx_audio.server --host 127.0.0.1 --port 8000
```

Leave this running. The first launch downloads the `Kokoro-82M-bf16` model (a few hundred MB), so give it a moment.

### 2. Install speak-mcp

```bash
git clone https://github.com/SashaSaw/speak-mcp.git
cd speak-mcp

# with uv (recommended)
uv venv && uv pip install -e .

# or with pip
python -m venv .venv && .venv/bin/pip install -e .
```

### 3. Verify it works

With the TTS backend running:

```bash
.venv/bin/python test_speak.py            # synthesises + plays a test phrase
.venv/bin/python test_speak.py --voices   # list available voices
.venv/bin/python test_speak.py "Hi Sasha" # speak a custom phrase
.venv/bin/python test_speak.py --interrupt # test interruption behaviour
```

If you hear audio, you're ready to wire it into Claude.

## Connect it to Claude Code

### Option A — CLI (quickest)

```bash
claude mcp add speak \
  --env TTS_BASE_URL=http://127.0.0.1:8000 \
  --env TTS_DEFAULT_VOICE=af_heart \
  --env TTS_DEFAULT_SPEED=1.0 \
  -- /absolute/path/to/speak-mcp/.venv/bin/python /absolute/path/to/speak-mcp/server.py
```

### Option B — config file

Add the server to your Claude Code MCP config (`~/.claude/claude_code_config.json`):

```json
{
  "mcpServers": {
    "speak": {
      "command": "/absolute/path/to/speak-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/speak-mcp/server.py"],
      "env": {
        "TTS_BASE_URL": "http://127.0.0.1:8000",
        "TTS_DEFAULT_VOICE": "af_heart",
        "TTS_DEFAULT_SPEED": "1.0"
      }
    }
  }
}
```

Restart Claude Code. Run `/mcp` to confirm the `speak` server is connected — you should see the `speak` and `speak_list_voices` tools.

## Using it with Claude

Once connected, Claude has two tools available:

| Tool | What it does |
|------|--------------|
| `speak` | Reads a conversational summary aloud. |
| `speak_list_voices` | Lists the voices your Kokoro server supports. |

**On demand** — just ask:

> "Summarise what you changed and say it out loud."
> "Read me that explanation."
> "Use the am_adam voice and tell me what you found."

**Automatically** — to have Claude speak after every response or completed task, add an instruction to your `CLAUDE.md` (project-level or `~/.claude/CLAUDE.md` for all projects):

```markdown
After you finish responding or complete a task, call the `speak` tool with a
short, natural spoken summary of what you did or found. Keep it to 1–3 sentences.
Do not pass raw code, diffs, or terminal output to the tool.
```

> ⚠️ The TTS backend (`mlx_audio.server`) must be running for the tools to work. If it isn't, `speak` will report a connection error.

## `speak` parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `text` | string | required | Natural-language summary to speak (1–3 sentences ideal). |
| `voice` | string | `af_heart` | Kokoro voice ID. |
| `speed` | float | `1.0` | Playback speed multiplier (0.5–2.0). |

Common Kokoro voices: `af_heart`, `af_bella`, `af_nicole`, `af_sarah`, `af_sky`, `am_adam`, `am_michael`, `bf_emma`, `bm_george`. Run `speak_list_voices` (or `test_speak.py --voices`) to see what your server offers.

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `TTS_BASE_URL` | `http://127.0.0.1:8000` | URL of the mlx-audio TTS server. |
| `TTS_DEFAULT_VOICE` | `af_heart` | Default Kokoro voice. |
| `TTS_DEFAULT_SPEED` | `1.0` | Default speech speed. |

## Troubleshooting

**"Cannot connect to TTS server"**
The mlx-audio backend isn't running. Start it: `mlx_audio.server --host 127.0.0.1 --port 8000`

**No audio output**
On macOS the server plays audio with `afplay`. Check your system volume and that audio works at all: `echo "test" | say`. On Linux it uses `aplay` (install `alsa-utils`).

**Speech is choppy or delayed**
Tune the chunk-merge threshold in `chunk_into_sentences()` in `server.py`, or lower the playback speed.

**Tools don't show up in Claude**
Run `/mcp` in Claude Code to check the connection status, and double-check the absolute paths in your MCP config point at this project's `.venv/bin/python` and `server.py`.

## License

MIT
