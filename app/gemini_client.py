"""Gemini LiveAPI client wrapper for real-time voice interaction.

This module provides an async wrapper around Google's Gemini Live model
accessed through Vertex AI. It manages the full connection lifecycle
for a single voice session:

    1. Connect — Establish a streaming session with Gemini Live,
       configuring system prompt, voice, and audio format.
    2. Stream — Send audio chunks and receive audio responses
       bidirectionally in real time.
    3. Close — Gracefully terminate the connection and release resources.

Connection lifecycle:
    - Each GeminiLiveClient instance represents ONE voice session.
    - The connection is established via connect() and torn down via close().
    - Audio is streamed bidirectionally while the connection is active.
    - If the connection drops unexpectedly, is_connected() returns False
      and the session handler should clean up.

Error handling strategy:
    - Connection errors are logged and re-raised for the caller to handle.
    - Send/receive errors are logged; the caller decides whether to retry
      or close the session.
    - All operations check is_connected() before proceeding.
"""

import logging
from typing import Any

from google import genai
from google.genai import types

from app.audio_processor import AudioProcessor
from app.config import get_settings

logger = logging.getLogger(__name__)


class GeminiLiveClient:
    """Async wrapper for Gemini LiveAPI streaming voice sessions.

    Manages a single bidirectional audio streaming session with
    Gemini Live. Each instance is bound to one session_id and one
    character configuration.

    Attributes:
        session_id: Unique identifier for this voice session.
        system_prompt: The system instruction defining character behaviour.
        character_name: Name of the AI character for logging.
        model: The Gemini model identifier from config.
        voice: The Gemini voice preset from config.
    """

    def __init__(
        self,
        session_id: str,
        system_prompt: str,
        character_name: str,
    ) -> None:
        """Initialise Gemini LiveAPI client for a voice session.

        Sets up the client configuration but does not establish the
        connection. Call connect() to start the streaming session.

        Args:
            session_id: Unique identifier for this session.
            system_prompt: System instruction defining character behaviour
                and personality for Gemini.
            character_name: Name of the AI character (for logging).
        """
        settings = get_settings()

        self.session_id = session_id
        self.system_prompt = system_prompt
        self.character_name = character_name
        self.model = settings.GEMINI_MODEL
        self.voice = settings.GEMINI_VOICE

        self._client = genai.Client(
            vertexai=True,
            project=settings.GOOGLE_CLOUD_PROJECT,
            location=settings.GOOGLE_CLOUD_LOCATION,
        )
        self._session: Any = None
        self._connected: bool = False
        self._audio_processor = AudioProcessor()

        logger.info(
            "GeminiLiveClient initialised: session=%s, character=%s, model=%s",
            session_id,
            character_name,
            self.model,
        )

    async def connect(self) -> None:
        """Establish a streaming connection to Gemini LiveAPI.

        Configures the live session with:
            - system_instruction: Character personality and behaviour
            - voice: The voice preset for audio responses
            - response_modalities: Audio output only
            - input audio: 16000Hz, 16-bit PCM, mono

        Raises:
            ConnectionError: If the connection to Gemini cannot be established.
        """
        try:
            config = types.LiveConnectConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(
                            voice_name=self.voice,
                        )
                    )
                ),
                system_instruction=types.Content(
                    parts=[types.Part(text=self.system_prompt)]
                ),
            )

            self._session = await self._client.aio.live.connect(
                model=self.model, config=config
            )
            self._connected = True

            logger.info(
                "Gemini connection established: session=%s, voice=%s",
                self.session_id,
                self.voice,
            )

        except Exception as e:
            self._connected = False
            logger.error(
                "Failed to connect to Gemini: session=%s, error=%s",
                self.session_id,
                str(e),
            )
            raise ConnectionError(
                f"Failed to establish Gemini connection: {e}"
            ) from e

    async def send_audio(self, audio_bytes: bytes) -> None:
        """Send normalised audio bytes to Gemini LiveAPI.

        Handles chunking for large audio inputs using AudioProcessor.
        Each chunk is sent sequentially to maintain audio ordering.

        Args:
            audio_bytes: Normalised 16-bit PCM 16kHz mono audio bytes
                ready for Gemini.

        Raises:
            ConnectionError: If the client is not connected.
            RuntimeError: If sending fails.
        """
        if not self._connected or self._session is None:
            raise ConnectionError("Gemini client is not connected.")

        try:
            chunks = self._audio_processor.chunk_audio(audio_bytes)
            for chunk in chunks:
                await self._session.send(
                    input=types.LiveClientRealtimeInput(
                        media_chunks=[
                            types.Blob(data=chunk, mime_type="audio/pcm")
                        ]
                    )
                )

            logger.debug(
                "Sent %d bytes (%d chunks) to Gemini: session=%s",
                len(audio_bytes),
                len(chunks),
                self.session_id,
            )

        except Exception as e:
            logger.error(
                "Failed to send audio to Gemini: session=%s, error=%s",
                self.session_id,
                str(e),
            )
            raise RuntimeError(f"Failed to send audio: {e}") from e

    async def receive_audio(self) -> bytes | None:
        """Receive audio response from Gemini LiveAPI.

        Collects all audio data from the server response turn.
        Returns the complete audio response as bytes, or None if
        no audio response is available.

        Returns:
            Response audio bytes (16-bit PCM 16kHz mono) or None
            if no audio response was generated.
        """
        if not self._connected or self._session is None:
            return None

        try:
            audio_data = b""

            async for response in self._session.receive():
                if response.data:
                    audio_data += response.data
                if response.server_content and response.server_content.turn_complete:
                    break

            if audio_data:
                logger.debug(
                    "Received %d bytes from Gemini: session=%s",
                    len(audio_data),
                    self.session_id,
                )
                return audio_data

            return None

        except Exception as e:
            logger.error(
                "Failed to receive audio from Gemini: session=%s, error=%s",
                self.session_id,
                str(e),
            )
            return None

    async def send_text(self, text: str) -> None:
        """Send text input to Gemini LiveAPI.

        Used for testing and fallback scenarios where audio input
        is not available. The response will still be audio.

        Args:
            text: Text message to send to Gemini.

        Raises:
            ConnectionError: If the client is not connected.
        """
        if not self._connected or self._session is None:
            raise ConnectionError("Gemini client is not connected.")

        try:
            await self._session.send(
                input=types.LiveClientContent(
                    turns=[
                        types.Content(parts=[types.Part(text=text)])
                    ]
                )
            )
            logger.debug(
                "Sent text to Gemini: session=%s, length=%d",
                self.session_id,
                len(text),
            )

        except Exception as e:
            logger.error(
                "Failed to send text to Gemini: session=%s, error=%s",
                self.session_id,
                str(e),
            )
            raise RuntimeError(f"Failed to send text: {e}") from e

    async def close(self) -> None:
        """Gracefully close the Gemini LiveAPI connection.

        Terminates the streaming session and releases resources.
        Safe to call multiple times — subsequent calls are no-ops.
        """
        if self._session is not None:
            try:
                await self._session.close()
            except Exception as e:
                logger.warning(
                    "Error closing Gemini session: session=%s, error=%s",
                    self.session_id,
                    str(e),
                )
            finally:
                self._session = None
                self._connected = False

        logger.info("Gemini connection closed: session=%s", self.session_id)

    def is_connected(self) -> bool:
        """Check if the Gemini LiveAPI connection is active.

        Returns:
            True if the connection is established and active,
            False otherwise.
        """
        return self._connected and self._session is not None
