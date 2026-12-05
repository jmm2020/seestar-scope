"""Tests for the focuser page's move path."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

for _mod in (
    "streamlit",
    "numpy",
    "PIL",
    "PIL.Image",
    "scipy",
    "skimage",
    "cv2",
    "sep",
    "photutils",
    "astroalign",
    "lacosmic",
    "utils.image_processing",
):
    sys.modules.setdefault(_mod, MagicMock())

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest  # noqa: E402

from views.focus import _POSITION_TOLERANCE, _clamp, _move_and_verify  # noqa: E402

DEFAULT_MAX = 2600


def test_clamp_blocks_negative_absolute_move():
    """-100 steps from position 40 used to be sent as Position=-60."""
    assert _clamp(40 - 100, DEFAULT_MAX) == 0


def test_clamp_blocks_move_past_travel():
    assert _clamp(2550 + 100, DEFAULT_MAX) == DEFAULT_MAX


def test_clamp_allows_in_range():
    assert _clamp(1000, DEFAULT_MAX) == 1000


def test_clamp_handles_missing_maxstep():
    """Some firmware revisions report no MaxStep; fall back to the known range."""
    assert _clamp(-50, None) == 0
    assert _clamp(99999, 0) == DEFAULT_MAX


@pytest.fixture()
def st_mock(monkeypatch):
    st = MagicMock()
    st.session_state = {}
    monkeypatch.setattr("views.focus.st", st)
    return st


def _alpaca(positions, move_ok=True):
    """A mock client. `positions` repeats its last entry so the poll loop
    never runs out of side-effect values and never hits StopIteration."""
    a = MagicMock()
    a.move_focuser.return_value = MagicMock(
        success=move_ok, error_message="" if move_ok else "Invalid value"
    )
    seq = [{"position": p} for p in positions] or [{"position": None}]
    calls = {"n": 0}

    def _next_status():
        i = min(calls["n"], len(seq) - 1)
        calls["n"] += 1
        return seq[i]

    a.get_focuser_status.side_effect = _next_status
    return a


def test_move_waits_for_position_to_reach_target(st_mock):
    """resp.success only means the command was queued. The page must confirm
    the focuser actually arrived before claiming success."""
    alpaca = _alpaca([100, 100, 500])
    with patch("views.focus._MOVE_TIMEOUT_S", 3), patch("views.focus.time.sleep"):
        _move_and_verify(alpaca, 500, DEFAULT_MAX)

    alpaca.move_focuser.assert_called_once_with(500)
    assert st_mock.session_state["focus_flash"].startswith("\u2705")
    st_mock.error.assert_not_called()


def test_move_negative_request_is_clamped_before_dispatch(st_mock):
    alpaca = _alpaca([40, 0, 0, 0])
    with patch("views.focus._MOVE_TIMEOUT_S", 3), patch("views.focus.time.sleep"):
        _move_and_verify(alpaca, 40 - 100, DEFAULT_MAX)
    alpaca.move_focuser.assert_called_once_with(0)


def test_refused_move_reports_error_without_polling(st_mock):
    alpaca = _alpaca([], move_ok=False)
    _move_and_verify(alpaca, 500, DEFAULT_MAX)
    st_mock.error.assert_called_once()
    alpaca.get_focuser_status.assert_not_called()
    assert "focus_flash" not in st_mock.session_state


def test_timeout_warns_instead_of_claiming_success(st_mock):
    """If the focuser never reports the target, say so — do not show success."""
    alpaca = _alpaca([100])
    with (
        patch("views.focus._MOVE_TIMEOUT_S", 2),
        patch("views.focus.time.sleep"),

    ):
        _move_and_verify(alpaca, 500, DEFAULT_MAX)

    st_mock.warning.assert_called_once()
    st_mock.success.assert_not_called()
    assert "focus_flash" not in st_mock.session_state


def test_tolerance_constant_is_small():
    assert _POSITION_TOLERANCE == 1
