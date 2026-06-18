# Game Engine Integration Guide

> Complete guide for integrating the Gemini LiveAPI Voice Engine
> with game engines (Unity, Unreal Engine) and browser applications.

---

## 1. Prerequisites

Before integrating, ensure you have:

- **Google Cloud Platform project** with billing enabled
- **Vertex AI API** enabled on the project:
  ```bash
  gcloud services enable aiplatform.googleapis.com
  ```
- **Service account** with `roles/aiplatform.user` role
- **Service account key** (JSON) downloaded to a secure location
- **Gemini Voice Engine** deployed and accessible (local or Cloud Run)

---

## 2. Local Setup

### Clone and Configure

```bash
git clone https://github.com/Cemaster016/gemini-voice-engine.git
cd gemini-voice-engine

# Create virtual environment
python -m venv .venv
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\activate   # Windows

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
```

### Edit `.env`

```ini
GOOGLE_CLOUD_PROJECT=your-actual-project-id
GOOGLE_CLOUD_LOCATION=us-central1
GOOGLE_APPLICATION_CREDENTIALS=./credentials/sa-key.json
GEMINI_MODEL=gemini-live-2.5-flash
GEMINI_VOICE=Puck
```

### Run Locally

```bash
uvicorn app.main:app --reload --port 8000
```

The WebSocket endpoint will be available at:
`ws://localhost:8000/ws/{session_id}`

---

## 3. Docker Setup

### Build the Container

```bash
docker-compose up --build
```

### Configure Credentials Volume

Place your service account key at `./credentials/sa-key.json`.
The docker-compose file mounts `./credentials` as a read-only volume.

### Environment Variables

Create a `.env` file (not committed to git) with your production values:

```ini
GOOGLE_CLOUD_PROJECT=your-project-id
GOOGLE_APPLICATION_CREDENTIALS=/app/credentials/sa-key.json
ENVIRONMENT=production
LOG_LEVEL=WARNING
```

### Run

```bash
docker-compose up -d
```

Check health:
```bash
curl http://localhost:8000/health
```

---

## 4. WebSocket Protocol

### Connection Flow

```
Client                          Voice Engine                    Gemini Live
  │                                  │                              │
  │──── WebSocket Connect ──────────►│                              │
  │                                  │                              │
  │──── JSON: init message ─────────►│                              │
  │                                  │──── Connect to Gemini ──────►│
  │                                  │◄─── Connection ready ────────│
  │◄─── JSON: ready ────────────────│                              │
  │                                  │                              │
  │──── Audio bytes (speech) ───────►│                              │
  │                                  │──── Normalised audio ───────►│
  │                                  │◄─── Response audio ──────────│
  │◄─── Audio bytes (response) ─────│                              │
  │                                  │                              │
  │──── JSON: end_session ──────────►│                              │
  │◄─── JSON: session_ended ────────│──── Close connection ────────►│
  │                                  │                              │
```

### Step-by-Step

1. **Connect** to `ws://{host}:{port}/ws/{session_id}`
2. **Send init message** (JSON):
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
3. **Wait for ready** response:
   ```json
   {
     "type": "ready",
     "session_id": "your-session-id"
   }
   ```
4. **Stream audio**: Send raw audio bytes (player speech)
5. **Receive audio**: Receive raw audio bytes (character response)
6. **End session**: Send `{"type": "end_session"}`

---

### Unity (C#) Example

```csharp
using System;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

public class VoiceEngineClient : MonoBehaviour
{
    private ClientWebSocket _ws;
    private string _serverUrl = "ws://localhost:8000/ws/";
    private string _sessionId;

    public async Task Connect(string character, string topic)
    {
        _sessionId = Guid.NewGuid().ToString();
        _ws = new ClientWebSocket();
        
        await _ws.ConnectAsync(
            new Uri(_serverUrl + _sessionId),
            CancellationToken.None
        );

        // Send init message
        var initMsg = JsonUtility.ToJson(new InitMessage {
            type = "init",
            character = character,
            game_context = new GameContext { topic = topic }
        });
        
        var initBytes = Encoding.UTF8.GetBytes(initMsg);
        await _ws.SendAsync(
            new ArraySegment<byte>(initBytes),
            WebSocketMessageType.Text,
            true,
            CancellationToken.None
        );

        // Wait for ready response
        var buffer = new byte[1024];
        var result = await _ws.ReceiveAsync(
            new ArraySegment<byte>(buffer),
            CancellationToken.None
        );
        
        Debug.Log("Voice engine ready!");
    }

    public async Task SendAudio(byte[] audioData)
    {
        await _ws.SendAsync(
            new ArraySegment<byte>(audioData),
            WebSocketMessageType.Binary,
            true,
            CancellationToken.None
        );
    }

    public async Task<byte[]> ReceiveAudio()
    {
        var buffer = new byte[65536];
        var result = await _ws.ReceiveAsync(
            new ArraySegment<byte>(buffer),
            CancellationToken.None
        );
        
        var audio = new byte[result.Count];
        Array.Copy(buffer, audio, result.Count);
        return audio;
    }
}
```

---

### Unreal Engine (C++) Example

```cpp
// Using IWebSocket from the WebSockets module
#include "WebSocketsModule.h"
#include "IWebSocket.h"

void UVoiceEngineClient::Connect(FString Character, FString Topic)
{
    FString SessionId = FGuid::NewGuid().ToString();
    FString Url = FString::Printf(
        TEXT("ws://localhost:8000/ws/%s"), *SessionId
    );

    WebSocket = FWebSocketsModule::Get().CreateWebSocket(Url);
    
    WebSocket->OnConnected().AddLambda([this, Character, Topic]()
    {
        // Send init message
        FString InitMsg = FString::Printf(
            TEXT("{\"type\":\"init\",\"character\":\"%s\","
                 "\"game_context\":{\"topic\":\"%s\"}}"),
            *Character, *Topic
        );
        WebSocket->Send(InitMsg);
    });

    WebSocket->OnMessage().AddLambda([](const FString& Message)
    {
        UE_LOG(LogTemp, Log, TEXT("Received: %s"), *Message);
    });

    WebSocket->OnRawMessage().AddLambda(
        [this](const void* Data, SIZE_T Size, SIZE_T)
    {
        // Handle incoming audio bytes
        TArray<uint8> AudioData;
        AudioData.Append((uint8*)Data, Size);
        OnAudioReceived(AudioData);
    });

    WebSocket->Connect();
}
```

---

### Browser (JavaScript) Example

```javascript
class VoiceEngineClient {
    constructor(serverUrl = 'ws://localhost:8000/ws/') {
        this.serverUrl = serverUrl;
        this.ws = null;
        this.onAudioReceived = null;
    }

    connect(sessionId, character, gameContext) {
        return new Promise((resolve, reject) => {
            this.ws = new WebSocket(this.serverUrl + sessionId);
            this.ws.binaryType = 'arraybuffer';

            this.ws.onopen = () => {
                // Send init message
                this.ws.send(JSON.stringify({
                    type: 'init',
                    character: character,
                    game_context: gameContext
                }));
            };

            this.ws.onmessage = (event) => {
                if (typeof event.data === 'string') {
                    const msg = JSON.parse(event.data);
                    if (msg.type === 'ready') {
                        resolve(msg.session_id);
                    } else if (msg.type === 'error') {
                        reject(new Error(msg.message));
                    }
                } else {
                    // Binary audio data
                    if (this.onAudioReceived) {
                        this.onAudioReceived(event.data);
                    }
                }
            };

            this.ws.onerror = (err) => reject(err);
        });
    }

    sendAudio(audioBuffer) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(audioBuffer);
        }
    }

    endSession() {
        if (this.ws) {
            this.ws.send(JSON.stringify({ type: 'end_session' }));
        }
    }
}

// Usage with Web Audio API
const client = new VoiceEngineClient();
const sessionId = crypto.randomUUID();

await client.connect(sessionId, 'Professor Quantum', {
    level: 3,
    topic: 'photosynthesis'
});

// Set up audio playback
const audioContext = new AudioContext({ sampleRate: 16000 });
client.onAudioReceived = (audioBuffer) => {
    const float32 = new Float32Array(
        new Int16Array(audioBuffer)
    ).map(s => s / 32768);
    
    const buffer = audioContext.createBuffer(1, float32.length, 16000);
    buffer.getChannelData(0).set(float32);
    
    const source = audioContext.createBufferSource();
    source.buffer = buffer;
    source.connect(audioContext.destination);
    source.start();
};
```

---

## 5. Audio Format Requirements

### What the Client Must Send

| Setting      | Value           |
|-------------|-----------------|
| Encoding    | Any common format (auto-converted) |
| Sample rate | Any (auto-resampled to 16000 Hz) |
| Channels    | Any (auto-mixed to mono) |
| Max chunk   | 32768 bytes |

The Voice Engine's AudioProcessor handles all format conversion
automatically. Send whatever your game engine's audio capture produces.

### What the Client Receives

| Setting      | Value           |
|-------------|-----------------|
| Encoding    | 16-bit PCM (signed int16) |
| Sample rate | 16000 Hz |
| Channels    | Mono (1) |

The client is responsible for playing the received audio at 16000 Hz.

---

## 6. Session Management

### How Sessions Work

- Each WebSocket connection creates one session
- Sessions are identified by `session_id` in the URL path
- The session stores full conversation history (up to 50 turns)
- Memory is scoped to the session — no cross-session leakage

### Timeouts

- **Session timeout**: 30 minutes of inactivity (configurable)
- **Background cleanup**: Runs every 5 minutes
- Expired sessions are removed automatically

### Ending a Session

Three ways to end a session:

1. **Client sends** `{"type": "end_session"}` via WebSocket
2. **REST API**: `DELETE /sessions/{session_id}`
3. **Automatic**: Session expires after timeout

---

## 7. Error Handling

### Common Errors

| Error | Cause | Solution |
|-------|-------|----------|
| WebSocket connection refused | Server not running | Check server is up on correct port |
| `{"type": "error", "message": "..."}` | Server-side error | Check server logs for details |
| No audio response | Audio format issue | Ensure audio is not all silence |
| Connection drops mid-session | Network issue | Implement reconnection logic |
| 404 on session endpoint | Session expired or ended | Create a new session |

### Reconnection Strategy

```
1. Detect WebSocket close event
2. Wait 1 second
3. Generate new session_id
4. Reconnect to /ws/{new_session_id}
5. Re-send init message with same character/context
6. Note: conversation history from previous session is lost
```

### Game Engine Best Practices

- **Buffer outgoing audio**: Don't send every tiny capture frame; buffer
  to ~500ms chunks before sending
- **Handle silence**: The server detects silence but client-side silence
  detection reduces unnecessary network traffic
- **Timeout handling**: If no response arrives within 5 seconds, show
  a "thinking" indicator to the player
- **Graceful degradation**: If the voice engine is unavailable, fall back
  to text-based interaction

---

## 8. Production Deployment

### Cloud Run Deployment

```bash
# Authenticate with GCP
gcloud auth login
gcloud config set project YOUR_PROJECT_ID

# Build container image
gcloud builds submit --tag gcr.io/YOUR_PROJECT_ID/gemini-voice-engine

# Deploy to Cloud Run
gcloud run deploy gemini-voice-engine \
  --image gcr.io/YOUR_PROJECT_ID/gemini-voice-engine \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID \
  --set-env-vars ENVIRONMENT=production \
  --set-env-vars LOG_LEVEL=WARNING \
  --min-instances=1 \
  --max-instances=10 \
  --memory=1Gi \
  --cpu=2 \
  --session-affinity
```

### Environment Variables for Production

```ini
GOOGLE_CLOUD_PROJECT=your-production-project
GOOGLE_CLOUD_LOCATION=us-central1
GEMINI_MODEL=gemini-live-2.5-flash
GEMINI_VOICE=Puck
ENVIRONMENT=production
LOG_LEVEL=WARNING
SESSION_TIMEOUT_SECONDS=1800
MAX_CONVERSATION_TURNS=50
```

### Important Notes

- **Session affinity** is required for WebSocket connections on Cloud Run
- **Min instances = 1** prevents cold start latency for voice sessions
- Cloud Run automatically scales based on concurrent connections
- Each instance handles multiple concurrent WebSocket sessions
- Use Cloud Run's built-in health check with the `/health` endpoint
- For authentication in production, remove `--allow-unauthenticated`
  and use IAP or API Gateway

### Monitoring

- Use Cloud Run metrics for connection count and latency
- Set up alerts for error rates above 1%
- Monitor Vertex AI quota usage in the GCP console
- Use structured logging (JSON) for Cloud Logging integration
