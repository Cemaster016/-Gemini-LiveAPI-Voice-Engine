"""Session-scoped memory manager for conversation state.

This module provides in-memory session storage for the Gemini LiveAPI
Voice Engine. Each voice session (one player talking to one AI character)
gets its own isolated memory space containing conversation history,
character configuration, and game context.

Design decisions:
    - In-memory storage (dict) for low-latency access during real-time
      voice conversations. Sessions are ephemeral — they exist only
      for the duration of a game session.
    - Session isolation: two sessions with different session_ids never
      share or leak conversation history.
    - Configurable turn limit: prevents unbounded memory growth during
      long play sessions by removing oldest turns when the limit is reached.
    - TTL-based expiration: sessions that go inactive beyond the timeout
      are automatically cleaned up to prevent memory leaks.

For production deployments with multiple server instances, this should
be replaced with Redis or another shared session store.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)


class SessionManager:
    """Manages in-memory session state for voice conversation sessions.

    Each session stores conversation history, character identity, and
    game context. Sessions are identified by a unique session_id and
    are completely isolated from each other.

    Attributes:
        sessions: Dictionary mapping session_id to session state.
        max_turns: Maximum conversation turns before oldest are removed.
        timeout_seconds: Seconds of inactivity before a session expires.
    """

    def __init__(self) -> None:
        """Initialise SessionManager with settings from application config."""
        settings = get_settings()
        self.sessions: dict[str, dict[str, Any]] = {}
        self.max_turns: int = settings.MAX_CONVERSATION_TURNS
        self.timeout_seconds: int = settings.SESSION_TIMEOUT_SECONDS

    def create_session(
        self,
        session_id: str,
        character_name: str,
        game_context: dict | None = None,
    ) -> dict:
        """Create a new voice session with empty conversation history.

        Initialises a session entry with metadata, empty history, and
        the specified character and game context configuration.

        Args:
            session_id: Unique identifier for this session.
            character_name: Name of the AI character for this session.
            game_context: Optional game state context (level, topic, etc.).

        Returns:
            The newly created session dictionary containing all fields.
        """
        now = datetime.now(timezone.utc)
        session = {
            "created_at": now,
            "last_active": now,
            "conversation_history": [],
            "character_name": character_name,
            "game_context": game_context or {},
            "turn_count": 0,
        }
        self.sessions[session_id] = session

        logger.info(
            "Session created: %s (character: %s)", session_id, character_name
        )
        return session

    def get_session(self, session_id: str) -> dict | None:
        """Retrieve a session by ID if it exists and has not expired.

        Checks the session timeout before returning. If the session has
        been inactive beyond SESSION_TIMEOUT_SECONDS, it is removed and
        None is returned.

        Args:
            session_id: The session identifier to look up.

        Returns:
            The session dictionary if found and active, None otherwise.
        """
        session = self.sessions.get(session_id)
        if session is None:
            return None

        # Check if session has expired
        elapsed = (
            datetime.now(timezone.utc) - session["last_active"]
        ).total_seconds()
        if elapsed > self.timeout_seconds:
            logger.info("Session expired: %s (inactive %.0fs)", session_id, elapsed)
            self.end_session(session_id)
            return None

        return session

    def add_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        audio_duration_ms: int = 0,
    ) -> None:
        """Append a conversation turn to the session history.

        Records a user or assistant turn with timestamp and optional
        audio duration metadata. If the conversation exceeds max_turns,
        the oldest turn is removed to maintain the memory window.

        Args:
            session_id: The session to add the turn to.
            role: Either "user" or "assistant".
            content: Text content or description of the turn.
            audio_duration_ms: Duration of the audio in milliseconds.

        Raises:
            KeyError: If session_id does not exist.
        """
        session = self.sessions.get(session_id)
        if session is None:
            raise KeyError(f"Session not found: {session_id}")

        turn = {
            "role": role,
            "content": content,
            "audio_duration_ms": audio_duration_ms,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        session["conversation_history"].append(turn)
        session["turn_count"] += 1
        session["last_active"] = datetime.now(timezone.utc)

        # Enforce max turns limit — remove oldest if exceeded
        if len(session["conversation_history"]) > self.max_turns:
            removed = session["conversation_history"].pop(0)
            logger.debug(
                "Session %s: removed oldest turn (limit %d reached)",
                session_id,
                self.max_turns,
            )

        logger.debug(
            "Session %s: added %s turn (total: %d)",
            session_id,
            role,
            session["turn_count"],
        )

    def get_conversation_context(
        self, session_id: str, last_n: int = 10
    ) -> list[dict]:
        """Return the last N turns of conversation history.

        Used to build the context window sent to Gemini LiveAPI so the
        AI character has awareness of recent conversation. Returns fewer
        turns if the session has fewer than N turns total.

        Args:
            session_id: The session to retrieve context from.
            last_n: Number of most recent turns to return. Defaults to 10.

        Returns:
            List of turn dictionaries (most recent last), or empty list
            if session not found.
        """
        session = self.sessions.get(session_id)
        if session is None:
            return []

        history = session["conversation_history"]
        return history[-last_n:] if len(history) > last_n else list(history)

    def end_session(self, session_id: str) -> None:
        """Remove a session from memory and log session summary.

        Calculates and logs the session duration and total turn count
        before removing the session data.

        Args:
            session_id: The session to end and remove.
        """
        session = self.sessions.pop(session_id, None)
        if session is None:
            logger.warning("Attempted to end non-existent session: %s", session_id)
            return

        duration = (
            datetime.now(timezone.utc) - session["created_at"]
        ).total_seconds()
        logger.info(
            "Session ended: %s (duration: %.0fs, turns: %d, character: %s)",
            session_id,
            duration,
            session["turn_count"],
            session["character_name"],
        )

    def cleanup_expired_sessions(self) -> int:
        """Remove all sessions that have exceeded the inactivity timeout.

        Iterates over all sessions and removes any where the time since
        last_active exceeds SESSION_TIMEOUT_SECONDS. Should be called
        periodically (e.g., every 5 minutes) by a background task.

        Returns:
            The number of sessions that were removed.
        """
        now = datetime.now(timezone.utc)
        expired_ids = []

        for session_id, session in self.sessions.items():
            elapsed = (now - session["last_active"]).total_seconds()
            if elapsed > self.timeout_seconds:
                expired_ids.append(session_id)

        for session_id in expired_ids:
            self.end_session(session_id)

        if expired_ids:
            logger.info(
                "Cleanup: removed %d expired sessions.", len(expired_ids)
            )

        return len(expired_ids)
