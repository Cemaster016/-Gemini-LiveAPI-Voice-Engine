"""Tests for the AudioProcessor module.

Covers audio normalisation, validation, silence detection, and chunking
functionality required for the Gemini LiveAPI audio pipeline.
"""

import numpy as np
import pytest

from app.audio_processor import AudioProcessor


@pytest.fixture
def processor():
    """Create an AudioProcessor instance for testing."""
    return AudioProcessor()


@pytest.fixture
def sample_audio_stereo_44100():
    """Generate sample stereo audio at 44100 Hz (1 second sine wave)."""
    duration = 0.5  # seconds
    sample_rate = 44100
    channels = 2
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    # Generate a 440 Hz sine wave
    mono = (np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    # Interleave for stereo
    stereo = np.column_stack([mono, mono]).flatten()
    return stereo.tobytes()


@pytest.fixture
def sample_audio_mono_16000():
    """Generate sample mono audio at 16000 Hz."""
    duration = 0.5
    sample_rate = 16000
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    mono = (np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    return mono.tobytes()


@pytest.fixture
def silent_audio():
    """Generate silent audio (all zeros)."""
    # 0.5 seconds of silence at 16000 Hz mono 16-bit
    num_samples = 8000
    return np.zeros(num_samples, dtype=np.int16).tobytes()


class TestNormaliseForGemini:
    """Tests for the normalise_for_gemini method."""

    def test_returns_bytes(self, processor, sample_audio_stereo_44100):
        """Normalised output should be bytes."""
        result = processor.normalise_for_gemini(
            sample_audio_stereo_44100,
            source_sample_rate=44100,
            source_channels=2,
        )
        assert isinstance(result, bytes)

    def test_output_is_16bit_pcm(self, processor, sample_audio_stereo_44100):
        """Output should be valid 16-bit PCM (each sample is 2 bytes)."""
        result = processor.normalise_for_gemini(
            sample_audio_stereo_44100,
            source_sample_rate=44100,
            source_channels=2,
        )
        # 16-bit PCM means length must be even (2 bytes per sample)
        assert len(result) % 2 == 0
        # Should be interpretable as int16 array
        audio_array = np.frombuffer(result, dtype=np.int16)
        assert len(audio_array) > 0

    def test_output_sample_rate_is_16000(self, processor, sample_audio_stereo_44100):
        """Output sample count should correspond to 16000 Hz."""
        result = processor.normalise_for_gemini(
            sample_audio_stereo_44100,
            source_sample_rate=44100,
            source_channels=2,
        )
        # Input: 0.5s stereo 44100Hz = 44100 samples (per channel)
        # Output: 0.5s mono 16000Hz = 8000 samples = 16000 bytes
        output_samples = len(result) // 2  # 2 bytes per sample
        expected_samples = 8000  # 0.5s * 16000Hz
        # Allow 5% tolerance for resampling
        assert abs(output_samples - expected_samples) < expected_samples * 0.05

    def test_output_is_mono(self, processor, sample_audio_stereo_44100):
        """Output from stereo input should be mono (single channel)."""
        result = processor.normalise_for_gemini(
            sample_audio_stereo_44100,
            source_sample_rate=44100,
            source_channels=2,
        )
        # Mono output at 16000Hz for 0.5s should be ~16000 bytes
        # Stereo output would be ~32000 bytes
        assert len(result) < 20000  # Well under stereo size

    def test_empty_audio_raises_value_error(self, processor):
        """Empty audio bytes should raise ValueError."""
        with pytest.raises(ValueError):
            processor.normalise_for_gemini(b"")


class TestDetectSilence:
    """Tests for the detect_silence method."""

    def test_silent_audio_returns_true(self, processor, silent_audio):
        """Pure silence should be detected as silent."""
        assert processor.detect_silence(silent_audio) is True

    def test_audio_with_content_returns_false(self, processor, sample_audio_mono_16000):
        """Audio with a sine wave should not be detected as silent."""
        assert processor.detect_silence(sample_audio_mono_16000) is False

    def test_empty_bytes_returns_true(self, processor):
        """Empty bytes should be treated as silence."""
        assert processor.detect_silence(b"") is True


class TestChunkAudio:
    """Tests for the chunk_audio method."""

    def test_splits_correctly_by_chunk_size(self, processor):
        """Audio should be split into chunks of the specified size."""
        audio = b"\x00" * 100000  # 100KB
        chunks = processor.chunk_audio(audio, chunk_size=32768)
        # Should be ceil(100000 / 32768) = 4 chunks
        assert len(chunks) == 4
        assert len(chunks[0]) == 32768
        assert len(chunks[1]) == 32768
        assert len(chunks[2]) == 32768
        assert len(chunks[3]) == 100000 - 3 * 32768

    def test_small_audio_single_chunk(self, processor):
        """Audio smaller than chunk_size should produce single chunk."""
        audio = b"\x00" * 1000
        chunks = processor.chunk_audio(audio, chunk_size=32768)
        assert len(chunks) == 1
        assert chunks[0] == audio

    def test_empty_audio_returns_empty_list(self, processor):
        """Empty audio should return empty list."""
        chunks = processor.chunk_audio(b"")
        assert chunks == []


class TestValidateAudioChunk:
    """Tests for the validate_audio_chunk method."""

    def test_valid_chunk_returns_true(self, processor):
        """A normal-sized chunk should be valid."""
        audio = b"\x00" * 16000
        assert processor.validate_audio_chunk(audio) is True

    def test_empty_chunk_returns_false(self, processor):
        """Empty bytes should be invalid."""
        assert processor.validate_audio_chunk(b"") is False

    def test_oversized_chunk_returns_false(self, processor):
        """Chunk exceeding max size should be invalid."""
        audio = b"\x00" * (processor.max_chunk_bytes + 1)
        assert processor.validate_audio_chunk(audio) is False
