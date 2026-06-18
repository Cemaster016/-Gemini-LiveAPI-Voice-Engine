# Gemini LiveAPI Conversational Voice Engine

> 
> Real-time bidirectional voice API enabling AI game characters
> to hold natural conversations with players through voice.
> 

[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-green.svg)](https://fastapi.tiangolo.com/)
[![WebSocket](https://img.shields.io/badge/WebSocket-RFC6455-orange.svg)](https://developer.mozilla.org/en-US/docs/Web/API/WebSockets_API)
[![Vertex AI](https://img.shields.io/badge/Vertex_AI-Gemini_Live-red.svg)](https://cloud.google.com/vertex-ai)
[![Docker](https://img.shields.io/badge/Docker-ready-blue.svg)](https://docker.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Overview

This is a production-ready real-time voice API that wraps
Google's Gemini Live 2.5 Flash model (via Vertex AI),
exposing it through a clean WebSocket interface for game engines
and interactive applications.

A game engine connects to the WebSocket endpoint.
A player speaks into their microphone.
The game engine streams the audio to this API.
The API normalises the audio, sends it to Gemini Live,
receives the AI character's voice response, and streams
it back to the game engine — in real time.

The game character remembers the full conversation within
a session, enabling natural multi-turn dialogue with
pedagogical continuity across a game session.

**Built for an AI-powered educational game platform.**

---

## How It Works

```
Player speaks
     │
     ▼
Game Engine captures audio
     │  WebSocket (raw audio bytes)
     ▼
Gemini Voice Engine (this API)
     │
     ├── AudioProcessor
     │     normalise to 16-bit PCM · 16000Hz · mono
     │     silence detection (skip silent chunks)
     │     chunk for streaming
     │
     ├── SessionManager
     │     retrieve conversation context
     │     N-turn memory window
     │
     ├── GeminiLiveClient
     │     stream audio to Gemini Live 2.5 Flash
     │     receive voice response
     │
     └── WebSocket response
           stream audio bytes back to game engine
                │
                ▼
          Game Engine plays response audio
          Player hears AI character speak
```

---

## Key Design Decisions

### Why WebSocket?

REST (HTTP request-response) introduces round-trip latency
that breaks the natural feel of conversation. WebSocket keeps
a persistent bidirectional connection open — audio flows in,
audio flows back, continuously, with minimal overhead.

For a voice AI game character, perceived latency above 800ms
breaks immersion. WebSocket with streaming audio achieves
200-400ms in practice.

### Why Audio Normalisation?

Game engines capture audio in various formats:
44100Hz stereo 32-bit float from Unity, 48000Hz from Unreal,
variable bit depths from browsers.

Gemini LiveAPI requires exactly:
16-bit PCM · 16000Hz · mono

The AudioProcessor converts any input format to Gemini's
requirements using librosa for resampling and soundfile
for encoding — transparently, before the audio reaches Gemini.

This means the game engine developer never needs to think
about audio format. They send whatever their engine captures.

### Why Session-Scoped Memory?

Without memory, every player utterance would be processed
without context — the character would not remember what
was said 10 seconds ago.

SessionManager maintains a per-session conversation history
with a configurable N-turn window. When building the
Gemini context, the last N turns are included — giving
the character full awareness of the current conversation
while keeping the context window manageable.

Sessions are scoped by session_id — two players in
different game sessions are completely isolated.

### Why Not Just Call Gemini Directly from the Game Engine?

Three reasons:

1. **Credential security** — GCP service account credentials
   must not be embedded in a game client (easily extracted).
   This API holds credentials server-side.

2. **Audio processing** — librosa and soundfile are Python
   libraries. Game engines do not run Python.

3. **Session memory** — persistent server-side memory
   across the full game session requires a stateful backend.

---

## API Reference

### WebSocket `/ws/{session_id}`

**Handshake (first message from client):**

```json
{
  "type": "init",
  "character": "Professor Quantum",
  "game_context": {
    "level": 3,
    "topic": "photosynthesis",
    "player_name": "Alex"
  }
}
```

**Server confirms ready:**

```json
{
  "type": "ready",
  "session_id": "abc123"
}
```

**Streaming (after handshake):**

```
Client → Server: raw audio bytes (player speech)
Server → Client: raw audio bytes (character response)
```

**End session:**

```json
{"type": "end_session"}
```

---

### REST Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | /health | Service health + active session count |
| GET | /sessions/{id} | Session info and turn count |
| DELETE | /sessions/{id} | End a session manually |
| POST | /sessions/{id}/text | Send text (testing without audio) |

---

## Audio Format

| Setting | Value |
|---------|-------|
| Encoding | 16-bit PCM |
| Sample rate | 16000 Hz |
| Channels | Mono (1) |
| Chunk size | 32768 bytes max |

The AudioProcessor handles conversion from any common
input format automatically. The game engine receives
audio in the same format.

---

## Setup

### Local Development

```bash
git clone https://github.com/Cemaster016/gemini-voice-engine.git
cd gemini-voice-engine
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill in your GCP project ID and credentials path
uvicorn app.main:app --reload --port 8000
```

### Docker

```bash
docker-compose up --build
```

The service will be available at `ws://localhost:8000/ws/{session_id}`

### GCP Prerequisites

```bash
# Enable required APIs
gcloud services enable aiplatform.googleapis.com

# Create service account
gcloud iam service-accounts create gemini-voice-sa

# Grant Vertex AI access
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:gemini-voice-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"

# Download credentials
gcloud iam service-accounts keys create credentials/sa-key.json \
  --iam-account=gemini-voice-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com
```

---

## Project Structure

```
gemini-voice-engine/
├── app/
│   ├── main.py                # FastAPI + WebSocket endpoints
│   ├── websocket_handler.py   # Session lifecycle management
│   ├── gemini_client.py       # Gemini LiveAPI wrapper
│   ├── audio_processor.py     # 16-bit PCM normalisation
│   ├── session_manager.py     # In-memory conversation store
│   └── config.py              # Environment configuration
├── tests/
│   ├── test_audio_processor.py
│   ├── test_session_manager.py
│   └── test_websocket_handler.py
├── docs/
│   ├── architecture.drawio    # System architecture diagram
│   └── integration_guide.md   # Game engine integration guide
├── Dockerfile
└── docker-compose.yml
```

---

## Running Tests

```bash
pytest tests/ -v
```

---

## Production Deployment (Cloud Run)

```bash
# Build and push container
gcloud builds submit --tag gcr.io/YOUR_PROJECT/gemini-voice-engine

# Deploy to Cloud Run
gcloud run deploy gemini-voice-engine \
  --image gcr.io/YOUR_PROJECT/gemini-voice-engine \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
```

Cloud Run handles scaling automatically. Each container
instance handles multiple concurrent WebSocket sessions.

---

## Key Learnings

1. **Audio normalisation must happen before Gemini.**
   Any format mismatch causes silent failures — Gemini
   receives bytes but produces no response. Always validate
   format before sending.

2. **Silence detection prevents wasted API calls.**
   Sending silent audio chunks to Gemini burns quota
   and introduces unnecessary latency. Skip silence.

3. **Session isolation is non-negotiable.**
   Without strict session_id scoping, conversation
   history from one player leaks into another player's
   context. Always scope memory by session.

4. **WebSocket error handling must be defensive.**
   Game engines disconnect unexpectedly. Network drops
   happen mid-session. Every operation must handle
   ConnectionClosed gracefully without crashing the server.

5. **The API layer is the product.**
   The Gemini model is a commodity. The audio pipeline,
   session management, and clean WebSocket interface are
   what make this usable for a game engine developer.

---

## License

MIT License — see LICENSE file.

---

## Author

**Olaolu Adeniyi**
Senior AI / ML Engineer · Adversarial AI & Security Research

- Portfolio: [adeniyi-olaolu-portfolio.onrender.com](https://adeniyi-olaolu-portfolio.onrender.com/)
- GitHub: [github.com/Cemaster016](https://github.com/Cemaster016)
- LinkedIn: [linkedin.com/in/adeniyi-olaolu-peter](https://linkedin.com/in/adeniyi-olaolu-peter)
