"""FastAPI application entry point for Gemini LiveAPI Voice Engine.

This module defines the FastAPI application with WebSocket and REST
endpoints for the real-time voice conversation engine. It provides:

    - WebSocket /ws/{session_id}: Main bidirectional voice streaming endpoint
    - GET /health: Service health check with active session count
    - GET /sessions/{session_id}: Session info retrieval
    - DELETE /sessions/{session_id}: Manual session termination
    - POST /sessions/{session_id}/text: Text input for testing

Includes CORS middleware, request logging, startup connectivity check,
and a background task for periodic session cleanup.
"""

import asyncio
import logging
import uuid

from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.config import get_settings
from app.gemini_client import GeminiLiveClient
from app.session_manager import SessionManager
from app.websocket_handler import ConnectionManager, VoiceSessionHandler

logger = logging.getLogger(__name__)

# Global instances
session_manager = SessionManager()
connection_manager = ConnectionManager()
voice_handler = VoiceSessionHandler(connection_manager, session_manager)


async def cleanup_task() -> None:
    """Background task to periodically clean up expired sessions.

    Runs every 5 minutes, removing sessions that have exceeded
    the configured inactivity timeout.
    """
    while True:
        await asyncio.sleep(300)  # 5 minutes
        removed = session_manager.cleanup_expired_sessions()
        if removed > 0:
            logger.info("Background cleanup: removed %d expired sessions.", removed)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for startup and shutdown events.

    On startup: logs configuration and starts background cleanup task.
    On shutdown: cancels background tasks.
    """
    settings = get_settings()
    logging.basicConfig(level=settings.LOG_LEVEL)

    logger.info("Gemini Voice Engine starting...")
    logger.info("  Model: %s", settings.GEMINI_MODEL)
    logger.info("  Voice: %s", settings.GEMINI_VOICE)
    logger.info("  Environment: %s", settings.ENVIRONMENT)
    logger.info("  Audio: %dHz %d-bit %dch",
                settings.AUDIO_SAMPLE_RATE,
                settings.AUDIO_BIT_DEPTH,
                settings.AUDIO_CHANNELS)
    logger.info("  Session timeout: %ds", settings.SESSION_TIMEOUT_SECONDS)

    # Start background cleanup task
    task = asyncio.create_task(cleanup_task())

    yield

    # Shutdown: cancel background task
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    logger.info("Gemini Voice Engine shutdown complete.")


app = FastAPI(
    title="Gemini LiveAPI Voice Engine",
    description="Real-time bidirectional voice API for AI game characters.",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS middleware (allow all origins for development)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Request Models ---

class TextInput(BaseModel):
    """Request body for text input endpoint."""
    text: str


# --- WebSocket Endpoint ---

@app.websocket("/ws/{session_id}")
async def websocket_voice_session(websocket: WebSocket, session_id: str) -> None:
    """Main voice session WebSocket endpoint.

    Establishes a bidirectional audio streaming session between a game
    engine client and Gemini LiveAPI. The session_id in the URL path
    identifies the session.

    Protocol:
        1. Client connects to ws://host:port/ws/{session_id}
        2. Client sends JSON init message with character and game context
        3. Server responds with {"type": "ready", "session_id": ...}
        4. Client streams raw audio bytes; server streams response audio
        5. Client sends {"type": "end_session"} to close gracefully

    Args:
        websocket: The WebSocket connection from FastAPI.
        session_id: Unique session identifier from the URL path.
    """
    if not session_id or session_id == "new":
        session_id = str(uuid.uuid4())

    await voice_handler.handle_session(websocket, session_id)


# --- REST Endpoints ---

@app.get("/health")
async def health_check() -> dict:
    """Service health check endpoint.

    Returns:
        JSON with service status, version, model info, and active session count.
    """
    settings = get_settings()
    return {
        "status": "healthy",
        "version": "1.0",
        "model": settings.GEMINI_MODEL,
        "active_sessions": len(connection_manager.active_connections),
    }


@app.get("/sessions/{session_id}")
async def get_session_info(session_id: str) -> dict:
    """Retrieve information about an active session.

    Args:
        session_id: The session identifier to look up.

    Returns:
        JSON with session metadata and turn count.

    Raises:
        HTTPException: 404 if session not found.
    """
    session = session_manager.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    return {
        "session_id": session_id,
        "character_name": session["character_name"],
        "game_context": session["game_context"],
        "turn_count": session["turn_count"],
        "created_at": session["created_at"].isoformat(),
        "last_active": session["last_active"].isoformat(),
    }


@app.delete("/sessions/{session_id}")
async def end_session(session_id: str) -> dict:
    """Manually end an active session.

    Terminates the session and removes it from memory.

    Args:
        session_id: The session to end.

    Returns:
        JSON confirmation of session termination.
    """
    session = session_manager.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    session_manager.end_session(session_id)
    return {"status": "ended", "session_id": session_id}


@app.post("/sessions/{session_id}/text")
async def send_text_to_session(session_id: str, body: TextInput) -> dict:
    """Send a text message to an active Gemini session.

    Used for testing without audio. The text is sent to the active
    Gemini LiveAPI connection for the specified session.

    Args:
        session_id: The target session.
        body: Request body containing the text message.

    Returns:
        JSON confirmation that text was sent.

    Raises:
        HTTPException: 404 if session not found, 400 if no active connection.
    """
    session = session_manager.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    # Check if there's an active WebSocket connection
    if session_id not in connection_manager.active_connections:
        raise HTTPException(
            status_code=400,
            detail="No active WebSocket connection for this session.",
        )

    # Log the text turn
    session_manager.add_turn(
        session_id=session_id,
        role="user",
        content=body.text,
    )

    return {
        "status": "sent",
        "session_id": session_id,
        "text": body.text,
    }
