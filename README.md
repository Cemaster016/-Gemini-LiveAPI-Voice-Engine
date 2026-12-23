# Gemini Live API Voice Engine

Real-time voice API that lets a game character talk to a player. A game engine streams microphone audio over a **WebSocket**. The service cleans the audio, sends it to **Gemini Live (Vertex AI)**, and sends the character's spoken reply back.

<p align="left">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-WebSocket-009688?logo=fastapi&logoColor=white">
  <img alt="Vertex AI" src="https://img.shields.io/badge/Vertex_AI-Gemini_Live-4285F4?logo=googlecloud&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white">
  <img alt="Tests" src="https://img.shields.io/badge/tests-38_(37_pass)-yellow">
</p>

Part of the AI layer built for **Movable Games**, an educational game platform. Sister repo: [MOVABLES_GAMES](https://github.com/Cemaster016/MOVABLES_GAMES) (speech to text, text to speech, video).

## Table of contents
- [Architecture](#architecture)
- [Session flow](#session-flow)
- [Audio pipeline](#audio-pipeline)
- [Session lifecycle](#session-lifecycle)
- [Deployment](#deployment)
- [API reference](#api-reference)
- [Design decisions](#design-decisions)
- [Quick start](#quick-start)
- [Tests](#tests)
- [Security](#security)
- [Known limitations and roadmap](#known-limitations-and-roadmap)

---

## Architecture

```mermaid
flowchart LR
    subgraph Client["Game client (Unity / Unreal / Browser)"]
        MIC[(Microphone)]
        GE[Game engine]
        SPK[(Speaker)]
    end

    subgraph Svc["Voice Engine (FastAPI, Python 3.11)"]
        direction TB
        WS["main.py<br/>WS /ws/{session_id}<br/>REST /health /sessions"]
        H["websocket_handler.py<br/>ConnectionManager<br/>VoiceSessionHandler"]
        AP["audio_processor.py<br/>validate - silence gate<br/>resample - mono - chunk"]
        SM["session_manager.py<br/>in-memory sessions<br/>TTL + turn cap"]
        GC["gemini_client.py<br/>GeminiLiveClient<br/>one per session"]
        CFG["config.py<br/>pydantic-settings<br/>env vars"]
    end

    subgraph GCP["Google Cloud"]
        VTX["Vertex AI<br/>Gemini Live 2.5 Flash"]
    end

    MIC --> GE
    GE <-- "WebSocket<br/>JSON control + binary audio" --> WS
    WS --> H
    H --> AP
    H <--> SM
    H --> GC
    GC <-- "streaming session<br/>(service account / ADC)" --> VTX
    GE --> SPK
    CFG -.-> H
    CFG -.-> AP
    CFG -.-> GC
```

| Module | Job |
|---|---|
| `app/main.py` | FastAPI app, WebSocket route, REST routes, CORS, startup log, 5 minute cleanup task |
| `app/websocket_handler.py` | `ConnectionManager` (open sockets) and `VoiceSessionHandler` (handshake, loop, cleanup) |
| `app/audio_processor.py` | Validate chunk size, detect silence, convert to 16 kHz mono PCM16, chunk |
| `app/gemini_client.py` | One Gemini Live session per player: connect, send audio or text, receive audio, close |
| `app/session_manager.py` | Per session record: character, game context, turn log, timeout |
| `app/config.py` | All settings from environment variables |

---

## Session flow

```mermaid
sequenceDiagram
    autonumber
    participant G as Game engine
    participant W as WebSocket handler
    participant A as AudioProcessor
    participant S as SessionManager
    participant C as GeminiLiveClient
    participant V as Vertex AI (Gemini Live)

    G->>W: connect /ws/{session_id}
    G->>W: {"type":"init","character":"...","game_context":{...}}
    W->>S: create_session()
    W->>C: build system prompt (persona + game context)
    C->>V: live.connect(model, voice, AUDIO only)
    W-->>G: {"type":"ready","session_id":"..."}

    loop each audio chunk
        G->>W: binary audio
        W->>A: validate_audio_chunk()
        W->>A: detect_silence() (skip if quiet)
        W->>A: normalise_for_gemini()
        W->>C: send_audio() in 32 KB chunks
        C->>V: realtime audio input
        V-->>C: audio response (until turn_complete)
        C-->>W: response bytes
        W->>S: add_turn(user) / add_turn(assistant)
        W-->>G: binary audio (character voice)
    end

    G->>W: {"type":"end_session"}
    W-->>G: {"type":"session_ended"}
    W->>C: close()
    W->>S: end_session()
```

---

## Audio pipeline

Gemini Live expects **16 bit PCM, 16 000 Hz, mono**. Game engines send other formats, so every chunk passes through a small pipeline first.

```mermaid
flowchart LR
    IN["Binary chunk<br/>from client"] --> V{"Valid?<br/>not empty<br/>at most 32768 bytes"}
    V -- no --> DROP1[Dropped, warning logged]
    V -- yes --> SIL{"Silent?<br/>RMS below -40 dB"}
    SIL -- yes --> DROP2[Skipped, saves quota]
    SIL -- no --> N["Normalise<br/>int16 to float<br/>stereo to mono<br/>resample to 16 kHz<br/>back to int16"]
    N --> CH["Chunk<br/>up to 32 KB each"]
    CH --> G[Gemini Live]
```

| Setting | Value |
|---|---|
| Encoding | 16 bit PCM |
| Sample rate | 16 000 Hz |
| Channels | mono |
| Max chunk | 32 768 bytes |
| Silence threshold | -40 dB (RMS) |

---

## Session lifecycle

```mermaid
stateDiagram-v2
    [*] --> Connected: WebSocket accepted
    Connected --> Initialised: init message OK
    Connected --> Closed: first message is not init (error sent)
    Initialised --> Streaming: Gemini connected, ready sent
    Initialised --> Closed: Gemini connection failed
    Streaming --> Streaming: audio in, audio out
    Streaming --> Closed: end_session
    Streaming --> Closed: client disconnects
    Streaming --> Closed: error
    Closed --> [*]: close Gemini, end session, drop socket
```

Cleanup always runs in a `finally` block, so a dropped game client cannot leak a Gemini connection. A background task also removes sessions idle longer than `SESSION_TIMEOUT_SECONDS` (default 1800).

---

## Deployment

```mermaid
flowchart LR
    GC["Game clients"] -- "wss://" --> LB["Cloud Run<br/>(container)"]
    subgraph Container["Docker image: python:3.11-slim"]
        UV["uvicorn + FastAPI"]
        LIB["libsndfile1 + ffmpeg"]
    end
    LB --- Container
    Container -- "service account" --> VTX["Vertex AI"]
    SA["Secret Manager / env vars<br/>(recommended)"] -.-> Container
```

State is held in process memory, so **one instance owns each session**. To run several instances, use sticky routing or move sessions to Redis (see roadmap).

---

## API reference

### WebSocket `/ws/{session_id}`

Use `new` as the id to get a generated UUID.

| Direction | Message | When |
|---|---|---|
| Client to server | `{"type":"init","character":str,"game_context":{}}` | first message |
| Server to client | `{"type":"ready","session_id":str}` | Gemini connected |
| Client to server | binary audio | any time after ready |
| Server to client | binary audio | Gemini reply |
| Client to server | `{"type":"end_session"}` | close politely |
| Server to client | `{"type":"session_ended"}` / `{"type":"error","message":str}` | |

### REST

| Method | Path | Description |
|---|---|---|
| GET | `/health` | status, model, active connections |
| GET | `/sessions/{id}` | character, context, turn count, timestamps |
| DELETE | `/sessions/{id}` | end a session |
| POST | `/sessions/{id}/text` | logs a text turn (testing, see limitations) |

Full client examples are in [`docs/integration_guide.md`](docs/integration_guide.md).

---

## Design decisions

| Decision | Why |
|---|---|
| **WebSocket, not REST** | One open connection avoids a new HTTP round trip per utterance. |
| **Server side proxy to Gemini** | Google credentials stay on the server, never inside a game client. Python audio libraries are not available in game engines. |
| **One `GeminiLiveClient` per session** | The conversation lives inside that Gemini live session, so each player is isolated. |
| **Normalise audio on the server** | The game developer sends what the engine captures. The service converts it. |
| **Silence gate before the model** | Quiet chunks are not sent, which saves quota. |
| **Config from environment** | Model, voice, prompt, audio and timeouts change without code changes. |
| **Cleanup in `finally` plus a TTL task** | Handles abrupt disconnects and abandoned sessions. |

---

## Quick start

```bash
git clone https://github.com/Cemaster016/-Gemini-LiveAPI-Voice-Engine.git
cd -Gemini-LiveAPI-Voice-Engine
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # set GOOGLE_CLOUD_PROJECT and credentials path
uvicorn app.main:app --reload --port 8000
```

Docker: `docker-compose up --build`, then connect to `ws://localhost:8000/ws/{session_id}`.

GCP setup:

```bash
gcloud services enable aiplatform.googleapis.com
gcloud iam service-accounts create gemini-voice-sa
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:gemini-voice-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"
```

Cloud Run: build with `gcloud builds submit`, deploy with `gcloud run deploy`, and **do not** use `--allow-unauthenticated` in production.

---

## Tests

```bash
pytest tests/ -v
```

38 tests across `AudioProcessor`, `SessionManager` and the WebSocket handler. At the last run, 37 pass and 1 fails (`test_audio_with_content_returns_false`, the silence detector on a random noise sample). It is listed below.

---

## Security

- Credentials come from environment variables or a mounted file, never from the repo (`.env` is git ignored).
- Sessions are isolated by `session_id`.
- **Not yet production safe:** the WebSocket and REST routes have no authentication, and CORS allows all origins. Add token auth and restrict origins before exposing this publicly.

---

## Known limitations and roadmap

Written honestly after a code review, so contributors know where to help.

- [ ] **Source format is assumed.** The handler calls `normalise_for_gemini()` with its defaults (44.1 kHz stereo). A client already sending 16 kHz mono would be converted wrongly. Fix: let the client declare format in the `init` message.
- [ ] **Turn based, not full duplex.** The loop sends audio, then waits for `turn_complete` before sending the reply. There is no barge in (interrupting the character) and the reply is returned as one block, not streamed chunk by chunk. Fix: run send and receive as two concurrent tasks and forward chunks as they arrive.
- [ ] **Turn log is not used as model context.** `SessionManager` stores turns and exposes `get_conversation_context()`, but only for metadata. Memory across turns comes from the live Gemini session itself. Fix: seed or resume context from the stored turns after a reconnect.
- [ ] **`POST /sessions/{id}/text` only logs the text.** It does not call `GeminiLiveClient.send_text()` yet.
- [ ] **No latency measurements in the repo.** Add timing around each stage (receive, normalise, Gemini first byte, reply) and publish p50 and p95.
- [ ] **Dependencies.** `requirements.txt` lists `google-generativeai` but the code imports `google-genai`, and `pydantic-settings` is missing. The Docker health check calls `curl`, which `python:3.11-slim` does not include.
- [ ] **Single instance state.** Move sessions to Redis for horizontal scale.
- [ ] **Auth, CORS, rate limits.**
- [ ] **Fix the failing silence test** and add CI.
- [ ] **Add a `LICENSE` file** (the README names MIT).

---

## Author

Olaolu Adeniyi, Senior AI / ML Engineer.
[Portfolio](https://adeniyi-olaolu-portfolio.onrender.com/) · [GitHub](https://github.com/Cemaster016)
