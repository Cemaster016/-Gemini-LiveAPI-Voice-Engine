"""Tests for the WebSocket handler module.

Covers ConnectionManager operations and VoiceSessionHandler message
protocol handling.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from app.websocket_handler import ConnectionManager, VoiceSessionHandler
from app.session_manager import SessionManager


@pytest.fixture
def connection_manager():
    """Create a fresh ConnectionManager instance."""
    return ConnectionManager()


@pytest.fixture
def session_manager():
    """Create a fresh SessionManager instance."""
    return SessionManager()


@pytest.fixture
def voice_handler(connection_manager, session_manager):
    """Create a VoiceSessionHandler with mocked dependencies."""
    return VoiceSessionHandler(connection_manager, session_manager)


@pytest.fixture
def mock_websocket():
    """Create a mock WebSocket instance."""
    ws = AsyncMock()
    ws.accept = AsyncMock()
    ws.send_bytes = AsyncMock()
    ws.send_json = AsyncMock()
    ws.receive = AsyncMock()
    ws.receive_json = AsyncMock()
    return ws


class TestConnectionManager:
    """Tests for the ConnectionManager class."""

    @pytest.mark.asyncio
    async def test_connect_registers_websocket(self, connection_manager, mock_websocket):
        """Connecting should register the WebSocket by session_id."""
        await connection_manager.connect("sess-001", mock_websocket)

        assert "sess-001" in connection_manager.active_connections
        assert connection_manager.active_connections["sess-001"] == mock_websocket
        mock_websocket.accept.assert_called_once()

    @pytest.mark.asyncio
    async def test_disconnect_removes_websocket(self, connection_manager, mock_websocket):
        """Disconnecting should remove the WebSocket from active connections."""
        await connection_manager.connect("sess-001", mock_websocket)
        connection_manager.disconnect("sess-001")

        assert "sess-001" not in connection_manager.active_connections

    @pytest.mark.asyncio
    async def test_send_audio_to_connected_client(self, connection_manager, mock_websocket):
        """send_audio should send bytes to the correct client."""
        await connection_manager.connect("sess-001", mock_websocket)

        audio_data = b"\x00\x01\x02\x03"
        await connection_manager.send_audio("sess-001", audio_data)

        mock_websocket.send_bytes.assert_called_once_with(audio_data)

    @pytest.mark.asyncio
    async def test_send_json_to_connected_client(self, connection_manager, mock_websocket):
        """send_json should send JSON to the correct client."""
        await connection_manager.connect("sess-001", mock_websocket)

        data = {"type": "ready", "session_id": "sess-001"}
        await connection_manager.send_json("sess-001", data)

        mock_websocket.send_json.assert_called_once_with(data)

    @pytest.mark.asyncio
    async def test_send_to_nonexistent_session_does_nothing(self, connection_manager):
        """Sending to a non-registered session should not raise."""
        await connection_manager.send_audio("nonexistent", b"\x00")
        await connection_manager.send_json("nonexistent", {"type": "test"})

    @pytest.mark.asyncio
    async def test_broadcast_json_sends_to_all(self, connection_manager):
        """broadcast_json should send to all connected clients."""
        ws1 = AsyncMock()
        ws1.accept = AsyncMock()
        ws1.send_json = AsyncMock()

        ws2 = AsyncMock()
        ws2.accept = AsyncMock()
        ws2.send_json = AsyncMock()

        await connection_manager.connect("sess-001", ws1)
        await connection_manager.connect("sess-002", ws2)

        data = {"type": "broadcast", "message": "hello"}
        await connection_manager.broadcast_json(data)

        ws1.send_json.assert_called_once_with(data)
        ws2.send_json.assert_called_once_with(data)


class TestVoiceSessionHandler:
    """Tests for the VoiceSessionHandler class."""

    @pytest.mark.asyncio
    async def test_invalid_init_message_sends_error(
        self, voice_handler, mock_websocket, connection_manager
    ):
        """Non-init first message should result in error response."""
        mock_websocket.receive_json = AsyncMock(
            return_value={"type": "invalid"}
        )

        await voice_handler.handle_session(mock_websocket, "sess-001")

        # Should have sent an error message
        mock_websocket.send_json.assert_called()
        error_call = mock_websocket.send_json.call_args[0][0]
        assert error_call["type"] == "error"

    @pytest.mark.asyncio
    @patch("app.websocket_handler.GeminiLiveClient")
    async def test_successful_init_creates_session(
        self, mock_gemini_class, voice_handler, mock_websocket, session_manager
    ):
        """Valid init message should create a session and connect Gemini."""
        mock_gemini = AsyncMock()
        mock_gemini.connect = AsyncMock()
        mock_gemini.close = AsyncMock()
        mock_gemini_class.return_value = mock_gemini

        # First call returns init, second raises disconnect
        mock_websocket.receive_json = AsyncMock(
            return_value={
                "type": "init",
                "character": "Professor Quantum",
                "game_context": {"level": 1},
            }
        )
        # After init, the streaming loop receive raises disconnect
        from fastapi import WebSocketDisconnect
        mock_websocket.receive = AsyncMock(side_effect=WebSocketDisconnect())

        await voice_handler.handle_session(mock_websocket, "sess-test")

        # Gemini client should have been connected
        mock_gemini.connect.assert_called_once()
        # Gemini client should have been closed in cleanup
        mock_gemini.close.assert_called_once()
