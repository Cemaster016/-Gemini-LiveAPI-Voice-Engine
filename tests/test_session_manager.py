"""Tests for the SessionManager module.

Covers session creation, retrieval, turn management, context windowing,
session termination, expiration cleanup, and session isolation.
"""

import time
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import pytest

from app.session_manager import SessionManager


@pytest.fixture
def manager():
    """Create a fresh SessionManager instance for each test."""
    return SessionManager()


@pytest.fixture
def session_with_turns(manager):
    """Create a session with 5 pre-populated turns."""
    session_id = "test-session-001"
    manager.create_session(
        session_id=session_id,
        character_name="Professor Quantum",
        game_context={"level": 1, "topic": "physics"},
    )
    for i in range(5):
        role = "user" if i % 2 == 0 else "assistant"
        manager.add_turn(
            session_id=session_id,
            role=role,
            content=f"Turn {i + 1} content",
            audio_duration_ms=1000,
        )
    return session_id


class TestCreateSession:
    """Tests for the create_session method."""

    def test_returns_valid_session_dict(self, manager):
        """Created session should contain all expected fields."""
        session = manager.create_session(
            session_id="sess-001",
            character_name="Explorer Bot",
            game_context={"level": 3},
        )

        assert "created_at" in session
        assert "last_active" in session
        assert "conversation_history" in session
        assert "character_name" in session
        assert "game_context" in session
        assert "turn_count" in session

        assert session["character_name"] == "Explorer Bot"
        assert session["game_context"] == {"level": 3}
        assert session["conversation_history"] == []
        assert session["turn_count"] == 0
        assert isinstance(session["created_at"], datetime)

    def test_default_game_context_is_empty_dict(self, manager):
        """Session with no game_context should default to empty dict."""
        session = manager.create_session(
            session_id="sess-002",
            character_name="Helper",
        )
        assert session["game_context"] == {}


class TestGetSession:
    """Tests for the get_session method."""

    def test_returns_none_for_unknown_session_id(self, manager):
        """Unknown session_id should return None."""
        assert manager.get_session("nonexistent-id") is None

    def test_returns_session_for_valid_id(self, manager):
        """Valid session_id should return the session dict."""
        manager.create_session(
            session_id="sess-003",
            character_name="Guide",
        )
        session = manager.get_session("sess-003")
        assert session is not None
        assert session["character_name"] == "Guide"


class TestAddTurn:
    """Tests for the add_turn method."""

    def test_increments_turn_count(self, manager):
        """Adding a turn should increment turn_count."""
        manager.create_session("sess-004", "Bot")
        manager.add_turn("sess-004", "user", "Hello")
        manager.add_turn("sess-004", "assistant", "Hi there!")

        session = manager.get_session("sess-004")
        assert session["turn_count"] == 2

    def test_appends_to_conversation_history(self, manager):
        """Turn should appear in conversation_history."""
        manager.create_session("sess-005", "Bot")
        manager.add_turn("sess-005", "user", "What is gravity?")

        session = manager.get_session("sess-005")
        assert len(session["conversation_history"]) == 1
        assert session["conversation_history"][0]["role"] == "user"
        assert session["conversation_history"][0]["content"] == "What is gravity?"

    def test_raises_key_error_for_unknown_session(self, manager):
        """Adding turn to nonexistent session should raise KeyError."""
        with pytest.raises(KeyError):
            manager.add_turn("nonexistent", "user", "Hello")


class TestGetConversationContext:
    """Tests for the get_conversation_context method."""

    def test_returns_last_n_turns_only(self, manager, session_with_turns):
        """Should return only the last N turns."""
        context = manager.get_conversation_context(session_with_turns, last_n=3)
        assert len(context) == 3
        # Should be the last 3 turns (Turn 3, 4, 5)
        assert context[0]["content"] == "Turn 3 content"
        assert context[1]["content"] == "Turn 4 content"
        assert context[2]["content"] == "Turn 5 content"

    def test_returns_all_if_fewer_than_n(self, manager):
        """Should return all turns if fewer than N exist."""
        manager.create_session("sess-006", "Bot")
        manager.add_turn("sess-006", "user", "Hi")
        manager.add_turn("sess-006", "assistant", "Hello")

        context = manager.get_conversation_context("sess-006", last_n=10)
        assert len(context) == 2

    def test_returns_empty_list_for_unknown_session(self, manager):
        """Unknown session should return empty list."""
        context = manager.get_conversation_context("nonexistent", last_n=5)
        assert context == []


class TestMaxTurnsLimit:
    """Tests for max conversation turns enforcement."""

    def test_removes_oldest_turn_when_limit_exceeded(self, manager):
        """When max_turns is reached, oldest turn should be removed."""
        manager.max_turns = 3  # Set low limit for testing
        manager.create_session("sess-007", "Bot")

        manager.add_turn("sess-007", "user", "Turn 1")
        manager.add_turn("sess-007", "assistant", "Turn 2")
        manager.add_turn("sess-007", "user", "Turn 3")
        manager.add_turn("sess-007", "assistant", "Turn 4")  # Should push out Turn 1

        session = manager.get_session("sess-007")
        assert len(session["conversation_history"]) == 3
        # Oldest should be Turn 2 (Turn 1 was removed)
        assert session["conversation_history"][0]["content"] == "Turn 2"
        assert session["conversation_history"][-1]["content"] == "Turn 4"


class TestEndSession:
    """Tests for the end_session method."""

    def test_removes_session_from_memory(self, manager):
        """Ended session should no longer be retrievable."""
        manager.create_session("sess-008", "Bot")
        assert manager.get_session("sess-008") is not None

        manager.end_session("sess-008")
        assert manager.get_session("sess-008") is None

    def test_end_nonexistent_session_does_not_raise(self, manager):
        """Ending a nonexistent session should not raise."""
        manager.end_session("nonexistent")  # Should not raise


class TestCleanupExpiredSessions:
    """Tests for the cleanup_expired_sessions method."""

    def test_removes_old_sessions(self, manager):
        """Sessions past timeout should be cleaned up."""
        manager.timeout_seconds = 1  # 1 second timeout for testing

        manager.create_session("sess-009", "Bot")
        # Manually set last_active to the past
        manager.sessions["sess-009"]["last_active"] = datetime.now(
            timezone.utc
        ) - timedelta(seconds=10)

        removed = manager.cleanup_expired_sessions()
        assert removed == 1
        assert manager.get_session("sess-009") is None

    def test_keeps_active_sessions(self, manager):
        """Recently active sessions should not be removed."""
        manager.create_session("sess-010", "Bot")

        removed = manager.cleanup_expired_sessions()
        assert removed == 0
        assert manager.get_session("sess-010") is not None


class TestSessionIsolation:
    """Tests for session isolation between different session IDs."""

    def test_two_sessions_do_not_share_history(self, manager):
        """Turns added to one session must not appear in another."""
        manager.create_session("session-a", "Character A")
        manager.create_session("session-b", "Character B")

        manager.add_turn("session-a", "user", "Message for A")
        manager.add_turn("session-b", "user", "Message for B")

        context_a = manager.get_conversation_context("session-a")
        context_b = manager.get_conversation_context("session-b")

        assert len(context_a) == 1
        assert len(context_b) == 1
        assert context_a[0]["content"] == "Message for A"
        assert context_b[0]["content"] == "Message for B"
