"""Application configuration module using Pydantic Settings.

This module provides centralised configuration management for the Gemini
LiveAPI Voice Engine. All settings are loaded from environment variables
with defaults matching .env.example. Uses Pydantic BaseSettings for
automatic type coercion and validation.

Usage:
    from app.config import get_settings
    settings = get_settings()
    print(settings.GEMINI_MODEL)
"""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    All values have sensible defaults matching the .env.example file.
    Override by setting the corresponding environment variable or
    placing values in a .env file in the project root.
    """

    # Google Cloud / Vertex AI
    GOOGLE_CLOUD_PROJECT: str = "your-gcp-project-id"
    GOOGLE_CLOUD_LOCATION: str = "us-central1"
    GOOGLE_APPLICATION_CREDENTIALS: str = "/path/to/service-account.json"

    # Gemini LiveAPI
    GEMINI_MODEL: str = "gemini-live-2.5-flash"
    GEMINI_VOICE: str = "Puck"
    GEMINI_SYSTEM_PROMPT: str = (
        "You are an enthusiastic educational game character. "
        "Respond naturally and encourage learning."
    )

    # Audio Settings
    AUDIO_SAMPLE_RATE: int = 16000
    AUDIO_CHANNELS: int = 1
    AUDIO_BIT_DEPTH: int = 16
    MAX_AUDIO_CHUNK_BYTES: int = 32768

    # Session Settings
    SESSION_TIMEOUT_SECONDS: int = 1800
    MAX_CONVERSATION_TURNS: int = 50
    SESSION_MEMORY_TTL_SECONDS: int = 3600

    # Application
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    class Config:
        """Pydantic settings configuration."""

        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


@lru_cache()
def get_settings() -> Settings:
    """Return cached application settings instance.

    Uses lru_cache to ensure settings are only loaded once from
    environment variables and reused across the application lifecycle.

    Returns:
        Settings: The validated application settings.
    """
    return Settings()
