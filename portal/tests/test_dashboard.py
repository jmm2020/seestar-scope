"""Tests for dashboard isinstance guards — no live Streamlit session required."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

# Stub heavy/unavailable packages before any project imports resolve them.
# dashboard.py → utils.coordinates (via utils/__init__ → utils.image_processing → numpy)

sys.path.insert(0, str(Path(__file__).parent.parent))

from tests.stub_support import HEAVY_STUBS, stub_missing_modules

stub_missing_modules(HEAVY_STUBS)

import pytest  # noqa: E402

from views.dashboard import (  # noqa: E402
    _refresh_interval,
    _render_device_health,
    _render_event_stream,
    _render_view_state,
)


@pytest.fixture()
def mock_st(monkeypatch):
    """Patch the streamlit module used inside dashboard after import."""
    st = MagicMock()
    # Panels call st.columns(n) and unpack n items, so the mock has to yield
    # exactly n children for whatever n the code asks for.
    st.columns.side_effect = lambda n, **kw: [MagicMock() for _ in range(n)]
    monkeypatch.setattr("views.dashboard.st", st)
    return st


def test_render_device_health_string_state_shows_warning(mock_st):
    """Non-dict state (error string) must show a warning — not crash on .get()."""
    alpaca = MagicMock()
    alpaca.get_device_state.return_value = "Error: Exceeded allotted wait time"
    alpaca.get_event_state.return_value = None

    _render_device_health(alpaca)

    mock_st.warning.assert_called_once()
    # The full telemetry grid must not render, but the PiStatus fallback may
    # still show one metric, so assert on the grid rather than on metric().
    mock_st.progress.assert_not_called()


def test_device_health_warning_does_not_blame_the_bridge(mock_st):
    """The old text said "seestar_alp may not support method_sync" and sent
    people debugging the bridge. The bridge answers fine; the scope never
    replies on :4700. The message must name the actual culprit."""
    alpaca = MagicMock()
    # A non-dict (the bridge's error string) is what triggers the degraded path.
    alpaca.get_device_state.return_value = "Error: Exceeded allotted wait time"
    alpaca.get_event_state.return_value = None

    _render_device_health(alpaca)

    text = mock_st.warning.call_args[0][0]
    assert "method_sync" not in text or "timed out" in text
    assert ":4700" in text, "should point at the scope's silent request channel"
    assert "Event Stream" in text, "should redirect to the panel that does work"


def test_render_device_health_none_state_shows_warning(mock_st):
    """None return (normal timeout/error path) also shows warning and exits cleanly."""
    alpaca = MagicMock()
    alpaca.get_device_state.return_value = None
    alpaca.get_event_state.return_value = None

    _render_device_health(alpaca)

    mock_st.warning.assert_called_once()
    mock_st.progress.assert_not_called()


def test_event_stream_renders_scope_reported_state(mock_st):
    """get_event_state is the one native source that works without the PEM."""
    alpaca = MagicMock()
    alpaca.get_event_state.return_value = {
        "PiStatus": {"Event": "PiStatus", "Timestamp": "3268.06", "temp": 44.0},
        "ScopeTrack": {
            "Event": "ScopeTrack",
            "Timestamp": "2940.39",
            "state": "off",
            "tracking": False,
            "error": "below horizon",
            "code": 270,
        },
        "ScopeGoto": {"Event": "ScopeGoto", "Timestamp": "1665.07", "state": "complete", "lapse_ms": 563},
        "mount": {"Event": "Mount", "equ_mode": None, "equ_mode_confirmed": False},
    }
    mock_st.columns.side_effect = lambda n, **kw: [MagicMock() for _ in range(n)]
    mock_st.dataframe.side_effect = lambda *a, **k: None

    _render_event_stream(alpaca)

    labels = [c.args[0] for c in mock_st.metric.call_args_list]
    assert "Pi Temp" in labels
    assert "Tracking" in labels
    # The scope reported a tracking failure; that must surface, not vanish.
    tracking_call = next(c for c in mock_st.metric.call_args_list if c.args[0] == "Tracking")
    assert tracking_call.kwargs.get("delta") == "below horizon"


def test_event_stream_empty_is_not_an_error(mock_st):
    alpaca = MagicMock()
    alpaca.get_event_state.return_value = None
    _render_event_stream(alpaca)
    mock_st.info.assert_called_once()
    mock_st.error.assert_not_called()


def test_render_view_state_none_shows_info(mock_st):
    """None view_data shows info message and does not crash."""
    alpaca = MagicMock()
    alpaca.get_view_state.return_value = None

    _render_view_state(alpaca)

    mock_st.info.assert_called_once()


def test_render_view_state_string_shows_info(mock_st):
    """Non-dict view_data (error string) shows info message and does not crash."""
    alpaca = MagicMock()
    alpaca.get_view_state.return_value = "Error: Exceeded allotted wait time"

    _render_view_state(alpaca)

    mock_st.info.assert_called_once()
    mock_st.metric.assert_not_called()


# --- Settings -> Dashboard refresh wiring ---


def test_refresh_interval_reads_config():
    cfg = MagicMock()
    cfg.refresh_interval = 7
    assert _refresh_interval(cfg) == 7


def test_refresh_interval_defaults_without_config():
    assert _refresh_interval(None) == 2


def test_refresh_interval_rejects_a_storm():
    """0 or 1 second would poll ~10 ALPACA requests per second indefinitely."""
    cfg = MagicMock()
    cfg.refresh_interval = 0
    assert _refresh_interval(cfg) == 2
    cfg.refresh_interval = 1
    assert _refresh_interval(cfg) == 2


def test_refresh_interval_clamps_absurd_values():
    cfg = MagicMock()
    cfg.refresh_interval = 99999
    assert _refresh_interval(cfg) == 60


def test_refresh_interval_survives_garbage():
    cfg = MagicMock()
    cfg.refresh_interval = "two"
    assert _refresh_interval(cfg) == 2
