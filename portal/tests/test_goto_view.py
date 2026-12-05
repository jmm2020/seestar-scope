"""Tests for goto view helper functions."""

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

import requests
from views.goto import (
    _alp_probe_url,
    _check_alp_reachable,
    _render_mount_controls,
    _MOUNT_FLASH_KEY,
)
from views.slew_helpers import poll_state_transition as _poll_state_transition


def _alpaca_mock():
    """Minimal stand-in exposing only what the bridge probe needs."""
    a = MagicMock()
    a.alp_base_url = "http://seestar-alp:5555/api/v1"
    return a


def test_alp_probe_url_strips_api_version_path():
    assert _alp_probe_url(_alpaca_mock()) == "http://seestar-alp:5555"


def test_alp_reachable_when_200():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    with patch("views.goto.requests.get", return_value=mock_resp):
        assert _check_alp_reachable(_alpaca_mock()) is True


def test_alp_unreachable_on_connection_error():
    with patch(
        "views.goto.requests.get", side_effect=requests.exceptions.ConnectionError("refused")
    ):
        assert _check_alp_reachable(_alpaca_mock()) is False


def test_alp_unreachable_on_timeout():
    with patch("views.goto.requests.get", side_effect=requests.exceptions.Timeout("timed out")):
        assert _check_alp_reachable(_alpaca_mock()) is False


def test_alp_unreachable_on_non_200():
    mock_resp = MagicMock()
    mock_resp.status_code = 503
    with patch("views.goto.requests.get", return_value=mock_resp):
        assert _check_alp_reachable(_alpaca_mock()) is False


# --- _poll_state_transition tests ---


def _make_alpaca(statuses):
    mock = MagicMock()
    mock.get_telescope_status.side_effect = statuses
    return mock


def test_poll_returns_true_when_predicate_satisfied_immediately():
    alpaca = _make_alpaca([{"at_park": True}])
    with patch("views.goto.time.sleep"):
        result = _poll_state_transition(alpaca, lambda s: s.get("at_park"), timeout_s=5)
    assert result is True


def test_poll_returns_true_after_n_polls():
    alpaca = _make_alpaca([{"at_park": False}, {"at_park": False}, {"at_park": True}])
    times = iter([0, 1, 2, 3])
    with patch("views.goto.time.time", side_effect=times), patch("views.goto.time.sleep"):
        result = _poll_state_transition(alpaca, lambda s: s.get("at_park"), timeout_s=10)
    assert result is True


def test_poll_returns_false_on_timeout():
    alpaca = _make_alpaca([{"at_park": False}] * 100)
    times = iter([0, 20])
    with patch("views.goto.time.time", side_effect=times), patch("views.goto.time.sleep"):
        result = _poll_state_transition(alpaca, lambda s: s.get("at_park"), timeout_s=5)
    assert result is False


def test_poll_swallows_exceptions_and_retries():
    alpaca = _make_alpaca([Exception("network error"), {"at_park": True}])
    times = iter([0, 1, 2])
    with patch("views.goto.time.time", side_effect=times), patch("views.goto.time.sleep"):
        result = _poll_state_transition(alpaca, lambda s: s.get("at_park"), timeout_s=10)
    assert result is True


def test_poll_returns_false_when_all_calls_raise():
    alpaca = _make_alpaca([Exception("refused")] * 100)
    times = iter([0, 20])
    with patch("views.goto.time.time", side_effect=times), patch("views.goto.time.sleep"):
        result = _poll_state_transition(alpaca, lambda s: s.get("at_park"), timeout_s=5)
    assert result is False


def test_poll_fail_closed_on_absent_keys():
    # When status keys are absent, predicates must not give false positives
    alpaca = _make_alpaca([{}, {"at_park": True}])
    times = iter([0, 1, 2])
    with patch("views.goto.time.time", side_effect=times), patch("views.goto.time.sleep"):
        result = _poll_state_transition(
            alpaca, lambda s: s.get("at_park", False) is True, timeout_s=10
        )
    assert result is True


# --- mount-control flash-message tests ---


def _mount_st_mock():
    """A mock of views.goto.st with a real session_state dict and column/spinner CMs."""
    st = MagicMock()
    st.session_state = {}
    st.columns.return_value = [MagicMock() for _ in range(4)]
    st.spinner.return_value = MagicMock()
    return st


def test_unpark_success_flash_survives_rerun():
    """The unpark confirmation is deferred past st.rerun() and renders on the next run."""
    alpaca = MagicMock()
    alpaca.unpark.return_value.success = True
    # Status now comes from render_goto's single read, not a per-panel fetch.
    status = {"tracking": False, "at_park": True, "at_home": False}

    st = _mount_st_mock()

    with patch("views.goto.st", st), patch(
        "views.goto.poll_state_transition", return_value=True
    ):
        # Phase 1 (click): Unpark pressed, other three buttons not pressed.
        st.button.side_effect = [True, False, False, False]
        _render_mount_controls(alpaca, status)

        st.success.assert_not_called()
        assert st.session_state[_MOUNT_FLASH_KEY] == "Scope unparked — ready to slew."
        st.rerun.assert_called_once()

        # Phase 2 (rerun): no buttons pressed; the queued flash renders once and clears.
        st.success.reset_mock()
        st.rerun.reset_mock()
        st.button.side_effect = [False, False, False, False]
        _render_mount_controls(alpaca, status)

        st.success.assert_called_once_with("Scope unparked — ready to slew.")
        assert _MOUNT_FLASH_KEY not in st.session_state
