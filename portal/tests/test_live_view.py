"""Tests for the live-view mode decision.

The MJPEG tile looked blank for as long as the scope refused to answer the
native JSON-RPC channel that starts its view mode, while ALPACA capture worked
the whole time. These pin the probe that chooses between them.
"""

import socket
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from views.live_view import scope_streaming  # noqa: E402


def _client(host="192.168.1.137"):
    c = MagicMock()
    c.host = host
    return c


def test_streaming_true_when_frames_arrive():
    sock = MagicMock()
    sock.recv.return_value = b"\xff\xd8\xff\xe0" + b"0" * 100
    with patch("views.live_view.socket.create_connection", return_value=sock):
        assert scope_streaming(_client()) is True
    sock.close.assert_called_once()


def test_streaming_false_on_connected_but_silent_port():
    """What the S50 actually did: 4800 accepts, then sends nothing."""
    sock = MagicMock()
    sock.recv.side_effect = socket.timeout("timed out")
    with patch("views.live_view.socket.create_connection", return_value=sock):
        assert scope_streaming(_client()) is False
    sock.close.assert_called_once()


def test_streaming_false_when_port_closed():
    with patch(
        "views.live_view.socket.create_connection",
        side_effect=ConnectionRefusedError("refused"),
    ):
        assert scope_streaming(_client()) is False


def test_streaming_false_on_empty_first_read():
    sock = MagicMock()
    sock.recv.return_value = b""
    with patch("views.live_view.socket.create_connection", return_value=sock):
        assert scope_streaming(_client()) is False


def test_streaming_checks_the_imaging_port_not_alpaca():
    """Frames come from :4800; :32323 is the control port and always answers."""
    sock = MagicMock()
    sock.recv.return_value = b"x" * 32
    with patch("views.live_view.socket.create_connection") as cc:
        scope_streaming(_client("10.0.0.9"))
    cc.assert_called_once_with(("10.0.0.9", 4800), timeout=1.5)
