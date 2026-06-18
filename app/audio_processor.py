"""Audio processing pipeline for Gemini LiveAPI Voice Engine.

This module handles all audio format conversions required to interface
between game engine audio capture and the Gemini LiveAPI. Game engines
produce audio in various formats (44100Hz stereo, 48000Hz, variable
bit depths). Gemini LiveAPI requires exactly:

    - Encoding: 16-bit PCM (signed integer)
    - Sample rate: 16000 Hz
    - Channels: Mono (1)
    - Max chunk size: 32768 bytes

The AudioProcessor class transparently converts any input audio format
to Gemini's requirements using librosa for resampling and soundfile
for encoding, so game engine developers never need to handle audio
format conversion themselves.
"""

import io
import logging

import librosa
import numpy as np
import soundfile as sf

from app.config import get_settings

logger = logging.getLogger(__name__)


class AudioProcessor:
    """Handles audio normalisation, validation, and chunking for Gemini LiveAPI.

    This class provides the complete audio pipeline between raw game engine
    audio capture and the format required by Gemini LiveAPI. All methods
    are stateless and can be called independently.
    """

    def __init__(self) -> None:
        """Initialise AudioProcessor with settings from application config."""
        settings = get_settings()
        self.target_sample_rate: int = settings.AUDIO_SAMPLE_RATE
        self.target_channels: int = settings.AUDIO_CHANNELS
        self.target_bit_depth: int = settings.AUDIO_BIT_DEPTH
        self.max_chunk_bytes: int = settings.MAX_AUDIO_CHUNK_BYTES

    def normalise_for_gemini(
        self,
        audio_bytes: bytes,
        source_sample_rate: int = 44100,
        source_channels: int = 2,
    ) -> bytes:
        """Convert incoming audio bytes to Gemini LiveAPI format.

        Takes raw audio bytes from a game engine (any common format) and
        converts to 16-bit PCM, 16000 Hz, mono — the exact format required
        by Gemini LiveAPI for speech input.

        Args:
            audio_bytes: Raw audio bytes from the game engine.
            source_sample_rate: Sample rate of the input audio in Hz.
                Defaults to 44100 (common in Unity).
            source_channels: Number of channels in the input audio.
                Defaults to 2 (stereo).

        Returns:
            bytes: Audio data in 16-bit PCM, 16000 Hz, mono format
                ready to send to Gemini LiveAPI.

        Raises:
            ValueError: If audio_bytes is empty or cannot be decoded.
        """
        if not audio_bytes:
            raise ValueError("Audio bytes cannot be empty.")

        # Convert raw bytes to numpy array (assume 16-bit PCM input)
        try:
            audio_array = np.frombuffer(audio_bytes, dtype=np.int16).astype(
                np.float32
            )
            # Normalise to [-1.0, 1.0] range for librosa processing
            audio_array = audio_array / 32768.0
        except ValueError as e:
            raise ValueError(f"Failed to decode audio bytes: {e}")

        # Convert stereo to mono if needed
        if source_channels == 2:
            audio_array = audio_array.reshape(-1, 2).mean(axis=1)

        # Resample to target sample rate if needed
        if source_sample_rate != self.target_sample_rate:
            audio_array = librosa.resample(
                audio_array,
                orig_sr=source_sample_rate,
                target_sr=self.target_sample_rate,
            )

        # Convert back to 16-bit PCM bytes
        audio_int16 = (audio_array * 32767).astype(np.int16)
        output_buffer = io.BytesIO()
        sf.write(
            output_buffer,
            audio_int16,
            self.target_sample_rate,
            subtype="PCM_16",
            format="RAW",
        )
        output_buffer.seek(0)

        logger.debug(
            "Normalised audio: %d bytes -> %d bytes (16kHz mono PCM16)",
            len(audio_bytes),
            output_buffer.getbuffer().nbytes,
        )

        return output_buffer.read()

    def validate_audio_chunk(self, audio_bytes: bytes) -> bool:
        """Validate that an audio chunk meets size and content requirements.

        Checks that the audio bytes are not empty and do not exceed the
        maximum chunk size configured for Gemini LiveAPI streaming.

        Args:
            audio_bytes: The audio chunk to validate.

        Returns:
            True if the chunk is valid (non-empty and within size limit),
            False otherwise.
        """
        if not audio_bytes:
            logger.warning("Audio chunk validation failed: empty bytes.")
            return False

        if len(audio_bytes) > self.max_chunk_bytes:
            logger.warning(
                "Audio chunk validation failed: %d bytes exceeds max %d bytes.",
                len(audio_bytes),
                self.max_chunk_bytes,
            )
            return False

        return True

    def detect_silence(
        self, audio_bytes: bytes, threshold_db: float = -40.0
    ) -> bool:
        """Detect if an audio chunk contains only silence.

        Uses amplitude-to-dB conversion to determine if the audio energy
        is below a silence threshold. Used to avoid sending silent chunks
        to Gemini LiveAPI, which would waste quota and add latency.

        Args:
            audio_bytes: Raw 16-bit PCM audio bytes to analyse.
            threshold_db: The dB threshold below which audio is considered
                silence. Defaults to -40.0 dB.

        Returns:
            True if the audio chunk is silence (below threshold),
            False if speech or sound is detected.
        """
        if not audio_bytes:
            return True

        # Convert bytes to float array
        audio_array = np.frombuffer(audio_bytes, dtype=np.int16).astype(
            np.float32
        )
        audio_array = audio_array / 32768.0

        # Calculate RMS amplitude and convert to dB
        rms = np.sqrt(np.mean(audio_array**2))
        if rms == 0:
            return True

        db = librosa.amplitude_to_db(np.array([rms]), ref=1.0)[0]

        is_silent = db < threshold_db
        if is_silent:
            logger.debug("Silence detected: %.1f dB (threshold: %.1f dB)", db, threshold_db)

        return is_silent

    def chunk_audio(
        self, audio_bytes: bytes, chunk_size: int = 32768
    ) -> list[bytes]:
        """Split large audio data into chunks suitable for streaming.

        Divides audio bytes into chunks of the specified size for
        streaming to Gemini LiveAPI. The last chunk may be smaller
        than chunk_size if the audio does not divide evenly.

        Args:
            audio_bytes: The complete audio data to split.
            chunk_size: Maximum size of each chunk in bytes.
                Defaults to 32768 (32KB).

        Returns:
            List of byte chunks, each at most chunk_size bytes.
            Returns empty list if audio_bytes is empty.
        """
        if not audio_bytes:
            return []

        chunks = []
        for i in range(0, len(audio_bytes), chunk_size):
            chunks.append(audio_bytes[i : i + chunk_size])

        logger.debug(
            "Chunked %d bytes into %d chunks (chunk_size=%d)",
            len(audio_bytes),
            len(chunks),
            chunk_size,
        )

        return chunks
