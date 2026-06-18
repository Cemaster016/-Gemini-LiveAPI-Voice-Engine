"""WebSocket connection manager and voice session handler.

This module manages WebSocket connections between game engine clients
and the Gemini LiveAPI Voice Engine. It provides:

    - ConnectionManager: Tracks active WebSocket connections and provides
      send/broadcast utilities.
    - VoiceSessionHandler: Orchestrates the full lifecycle of a single
      voice conversation session from WebSocket handshake through
      bidirectional audio streaming to graceful disconnection.

Message protocol:
    Client sends:
        - JSON {"type": "init", "character": str, "game_context": dict}
          (first message, initiates session)
        - Raw audio bytes (player speech, after init)
        - JSON {"type": "end_session"} (graceful close)

    Server sends:
        - JSON {"type": "ready", "session_id": str} (session confirmed)
        - Raw audio bytes (Gemini character response)
        - JSON {"type": "error", "message": str} (error notification)
        - JSON {"type": "session_ended"} (session terminated)
"""

import json
import logging

from fastapi import WebSocket, WebSocketDisconnect

from app.audio_processor import AudioProcessor
from app.config import get_settings
from app.gemini_client import GeminiLiveClient
from app.session_manager import SessionManager

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Manages active WebSocket connections for voice sessions.

    Tracks connections by session_id and provides utilities for
    sending audio data, JSON messages, and broadcasting to all
    connected clients.

    Attributes:
        active_connections: Mapping of session_id to WebSocket instance.
    """

    def __init__(self) -> None:
        """Initialise the connection manager with empty connections dict."""
        self.active_connections: dict[str, WebSocket] = {}

    async def connect(self, session_id: str, websocket: WebSocket) -> None:
        """Accept and register a WebSocket connection.

        Args:
            session_id: Unique session identifier for this connection.
            websocket: The FastAPI WebSocket instance to register.
        """
        await websocket.accept()
        self.active_connections[session_id] = websocket
        logger.info(
            "WebSocket connected: session=%s (active: %d)",
            session_id,
            len(self.active_connections),
        )

    def disconnect(self, session_id: str) -> None:
        """Remove a WebSocket connection from the active pool.

        Args:
            session_id: The session whose connection should be removed.
        """
        self.active_connections.pop(session_id, None)
        logger.info(
            "WebSocket disconnected: session=%s (active: %d)",
            session_id,
            len(self.active_connections),
        )

    async def send_audio(self, session_id: str, audio_bytes: bytes) -> None:
        """Send raw audio bytes to a specific client.

        Args:
            session_id: The target session.
            audio_bytes: Raw audio data to send.
        """
        websocket = self.active_connections.get(session_id)
        if websocket:
            await websocket.send_bytes(audio_bytes)

    async def send_json(self, session_id: str, data: dict) -> None:
        """Send a JSON message to a specific client.

        Args:
            session_id: The target session.
            data: Dictionary to serialise and send as JSON.
        """
        websocket = self.active_connections.get(session_id)
        if websocket:
            await websocket.send_json(data)

    async def broadcast_json(self, data: dict) -> None:
        """Broadcast a JSON message to all connected clients.

        Args:
            data: Dictionary to serialise and send to all connections.
        """
        for websocket in self.active_connections.values():
            try:
                await websocket.send_json(data)
            except Exception as e:
                logger.warning("Broadcast failed for a connection: %s", str(e))


class VoiceSessionHandler:
    """Orchestrates the full lifecycle of a voice conversation session.

    Handles the complete flow from WebSocket connection acceptance
    through Gemini LiveAPI interaction to graceful cleanup:

        1. Accept WebSocket connection
        2. Parse initial handshake (character + game context)
        3. Create session in SessionManager
        4. Connect GeminiLiveClient
        5. Enter bidirectional audio streaming loop
        6. Handle disconnection and cleanup

    Attributes:
        connection_manager: The ConnectionManager for WebSocket operations.
        session_manager: The SessionManager for conversation state.
        audio_processor: The AudioProcessor for audio normalisation.
    """

    def __init__(
        self,
        connection_manager: ConnectionManager,
        session_manager: SessionManager,
    ) -> None:
        """Initialise the voice session handler.

        Args:
            connection_manager: ConnectionManager instance for WebSocket ops.
            session_manager: SessionManager instance for session state.
        """
        self.connection_manager = connection_manager
        self.session_manager = session_manager
        self.audio_processor = AudioProcessor()

    async def handle_session(
        self, websocket: WebSocket, session_id: str
    ) -> None:
        """Handle the full lifecycle of one voice session.

        This is the main entry point called by the WebSocket endpoint.
        Manages connection, handshake, streaming, and cleanup.

        Args:
            websocket: The FastAPI WebSocket connection.
            session_id: Unique identifier for this session.
        """
        settings = get_settings()
        gemini_client: GeminiLiveClient | None = None

        try:
            # Step 1: Accept WebSocket connection
            await self.connection_manager.connect(session_id, websocket)

            # Step 2: Parse initial handshake message
            init_message = await websocket.receive_json()
            if init_message.get("type") != "init":
                await self.connection_manager.send_json(
                    session_id,
                    {"type": "error", "message": "First message must be type 'init'."},
                )
                return

            character_name = init_message.get("character", "Assistant")
            game_context = init_message.get("game_context", {})

            # Step 3: Create session in SessionManager
            self.session_manager.create_session(
                session_id=session_id,
                character_name=character_name,
                game_context=game_context,
            )

            # Step 4: Connect GeminiLiveClient
            system_prompt = (
                f"{settings.GEMINI_SYSTEM_PROMPT}\n"
                f"Your character name is {character_name}.\n"
                f"Game context: {json.dumps(game_context)}"
            )
            gemini_client = GeminiLiveClient(
                session_id=session_id,
                system_prompt=system_prompt,
                character_name=character_name,
            )
            await gemini_client.connect()

            # Step 5: Send confirmation to client
            await self.connection_manager.send_json(
                session_id, {"type": "ready", "session_id": session_id}
            )

            # Step 6: Enter bidirectional streaming loop
            await self._streaming_loop(websocket, session_id, gemini_client)

        except WebSocketDisconnect:
            logger.info("Client disconnected: session=%s", session_id)

        except Exception as e:
            logger.error(
                "Session error: session=%s, error=%s", session_id, str(e)
            )
            try:
                await self.connection_manager.send_json(
                    session_id, {"type": "error", "message": str(e)}
                )
            except Exception:
                pass

        finally:
            # Step 7: Clean up
            if gemini_client is not None:
                await gemini_client.close()
            self.session_manager.end_session(session_id)
            self.connection_manager.disconnect(session_id)
            logger.info("Session cleanup complete: session=%s", session_id)

    async def _streaming_loop(
        self,
        websocket: WebSocket,
        session_id: str,
        gemini_client: GeminiLiveClient,
    ) -> None:
        """Run the bidirectional audio streaming loop.

        Continuously receives audio from the client, processes it,
        sends to Gemini, and streams responses back.

        Args:
            websocket: The active WebSocket connection.
            session_id: The session identifier.
            gemini_client: The connected GeminiLiveClient instance.
        """
        while True:
            # Receive message from client
            message = await websocket.receive()

            # Handle JSON control messages
            if "text" in message:
                data = json.loads(message["text"])
                if data.get("type") == "end_session":
                    await self.connection_manager.send_json(
                        session_id, {"type": "session_ended"}
                    )
                    break
                continue

            # Handle binary audio data
            if "bytes" in message:
                audio_bytes = message["bytes"]

                # Validate audio chunk
                if not self.audio_processor.validate_audio_chunk(audio_bytes):
                    continue

                # Skip if silence detected
                if self.audio_processor.detect_silence(audio_bytes):
                    continue

                # Normalise audio to Gemini format
                normalised_audio = self.audio_processor.normalise_for_gemini(
                    audio_bytes
                )

                # Send to Gemini
                await gemini_client.send_audio(normalised_audio)

                # Log user turn
                self.session_manager.add_turn(
                    session_id=session_id,
                    role="user",
                    content="[audio]",
                    audio_duration_ms=len(audio_bytes) // 32,
                )

                # Receive response from Gemini
                response_audio = await gemini_client.receive_audio()

                if response_audio:
                    # Send response audio back to client
                    await self.connection_manager.send_audio(
                        session_id, response_audio
                    )

                    # Log assistant turn
                    self.session_manager.add_turn(
                        session_id=session_id,
                        role="assistant",
                        content="[audio]",
                        audio_duration_ms=len(response_audio) // 32,
                    )
