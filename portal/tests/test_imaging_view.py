"""Tests for imaging view service-down banner and disabled controls."""

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from clients.alpaca_client import AlpacaClient


def _expander_mock():
    """Mock for st.expander that supports `with` block."""
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def test_is_alp_available_called_in_render(monkeypatch):
    """render_imaging() must call is_alp_available() once."""
    import streamlit as st

    client = AlpacaClient()
    monkeypatch.setattr(client, "is_alp_available", MagicMock(return_value=True))

    with (
        patch.object(st, "title"),
        patch.object(st, "caption"),
        patch.object(st, "error"),
        patch.object(st, "divider"),
        patch("views.imaging._render_live_view"),
        patch("views.imaging._live_mode", return_value="stream"),
        patch("views.imaging._render_session_status", return_value=(None, False)),
        patch("views.imaging._render_stacking_controls"),
        patch("views.imaging._render_stack_settings"),
        patch("views.imaging._render_camera_status"),
        patch("views.imaging._render_exposure_controls", return_value=(1000, 80)),
        patch("views.imaging._render_capture_controls"),
        patch("views.imaging._poll_exposure"),
        patch("views.imaging._render_preview_and_save"),
        patch.object(st, "expander", side_effect=lambda *a, **kw: _expander_mock()),
    ):
        from views.imaging import render_imaging

        render_imaging(client, MagicMock())

    client.is_alp_available.assert_called_once()


def test_banner_shown_when_alp_down(monkeypatch):
    """st.warning() must be called when is_alp_available() returns False."""
    import streamlit as st

    client = AlpacaClient()
    monkeypatch.setattr(client, "is_alp_available", MagicMock(return_value=False))

    warning_calls = []
    with (
        patch.object(st, "title"),
        patch.object(st, "caption"),
        patch.object(st, "warning", side_effect=lambda msg: warning_calls.append(msg)),
        patch.object(st, "error"),
        patch.object(st, "divider"),
        patch("views.imaging._render_live_view"),
        patch("views.imaging._live_mode", return_value="stream"),
        patch("views.imaging._render_session_status", return_value=(None, False)),
        patch("views.imaging._render_stacking_controls"),
        patch("views.imaging._render_stack_settings"),
        patch("views.imaging._render_camera_status"),
        patch("views.imaging._render_exposure_controls", return_value=(1000, 80)),
        patch("views.imaging._render_capture_controls"),
        patch("views.imaging._poll_exposure"),
        patch("views.imaging._render_preview_and_save"),
        patch.object(st, "expander", side_effect=lambda *a, **kw: _expander_mock()),
    ):
        from views.imaging import render_imaging

        render_imaging(client, MagicMock())

    assert len(warning_calls) == 1
    assert "seestar_alp" in warning_calls[0]
    assert client.alp_base_url in warning_calls[0]


def test_no_banner_when_alp_up(monkeypatch):
    """st.error() must NOT be called when is_alp_available() returns True."""
    import streamlit as st

    client = AlpacaClient()
    monkeypatch.setattr(client, "is_alp_available", MagicMock(return_value=True))

    error_calls = []
    with (
        patch.object(st, "title"),
        patch.object(st, "caption"),
        patch.object(st, "error", side_effect=lambda msg: error_calls.append(msg)),
        patch.object(st, "divider"),
        patch("views.imaging._render_live_view"),
        patch("views.imaging._live_mode", return_value="stream"),
        patch("views.imaging._render_session_status", return_value=(None, False)),
        patch("views.imaging._render_stacking_controls"),
        patch("views.imaging._render_stack_settings"),
        patch("views.imaging._render_camera_status"),
        patch("views.imaging._render_exposure_controls", return_value=(1000, 80)),
        patch("views.imaging._render_capture_controls"),
        patch("views.imaging._poll_exposure"),
        patch("views.imaging._render_preview_and_save"),
        patch.object(st, "expander", side_effect=lambda *a, **kw: _expander_mock()),
    ):
        from views.imaging import render_imaging

        render_imaging(client, MagicMock())

    assert len(error_calls) == 0


def test_stacking_controls_called_with_three_args(monkeypatch):
    """render_imaging() must call _render_stacking_controls(alpaca, view, is_stacking) — no alp_available."""
    import streamlit as st

    client = AlpacaClient()
    monkeypatch.setattr(client, "is_alp_available", MagicMock(return_value=False))

    captured_args = {}

    def capture(*args, **kwargs):
        captured_args["args"] = args
        captured_args["kwargs"] = kwargs

    with (
        patch.object(st, "title"),
        patch.object(st, "caption"),
        patch.object(st, "warning"),
        patch.object(st, "error"),
        patch.object(st, "divider"),
        patch("views.imaging._render_live_view"),
        patch("views.imaging._live_mode", return_value="stream"),
        patch("views.imaging._render_session_status", return_value=(None, False)),
        patch("views.imaging._render_stacking_controls", side_effect=capture),
        patch("views.imaging._render_stack_settings"),
        patch("views.imaging._render_camera_status"),
        patch("views.imaging._render_exposure_controls", return_value=(1000, 80)),
        patch("views.imaging._render_capture_controls"),
        patch("views.imaging._poll_exposure"),
        patch("views.imaging._render_preview_and_save"),
        patch.object(st, "expander", side_effect=lambda *a, **kw: _expander_mock()),
    ):
        from views.imaging import render_imaging

        render_imaging(client, MagicMock())

    assert len(captured_args["args"]) == 3  # alpaca, view, is_stacking — no 4th arg


def test_live_stack_panel_shown_when_stacking(monkeypatch):
    """_render_live_stack_panel() must be called when is_stacking is True."""
    import streamlit as st

    client = AlpacaClient()
    monkeypatch.setattr(client, "is_alp_available", MagicMock(return_value=True))

    panel_calls = []

    with (
        patch.object(st, "title"),
        patch.object(st, "caption"),
        patch.object(st, "divider"),
        patch.object(st, "error"),
        patch("views.imaging._render_live_view"),
        patch("views.imaging._live_mode", return_value="stream"),
        patch("views.imaging._render_session_status", return_value=({}, True)),
        patch("views.imaging._render_live_stack_panel", side_effect=lambda: panel_calls.append(1)),
        patch("views.imaging._render_stacking_controls"),
        patch("views.imaging._render_stack_settings"),
        patch("views.imaging._render_camera_status"),
        patch("views.imaging._render_exposure_controls", return_value=(1000, 80)),
        patch("views.imaging._render_capture_controls"),
        patch("views.imaging._poll_exposure"),
        patch("views.imaging._render_preview_and_save"),
        patch.object(st, "expander", side_effect=lambda *a, **kw: _expander_mock()),
    ):
        from views.imaging import render_imaging

        render_imaging(client, MagicMock())

    assert len(panel_calls) == 1


def test_live_stack_panel_hidden_when_not_stacking(monkeypatch):
    """_render_live_stack_panel() must NOT be called when is_stacking is False."""
    import streamlit as st

    client = AlpacaClient()
    monkeypatch.setattr(client, "is_alp_available", MagicMock(return_value=True))

    panel_calls = []

    with (
        patch.object(st, "title"),
        patch.object(st, "caption"),
        patch.object(st, "divider"),
        patch.object(st, "error"),
        patch("views.imaging._render_live_view"),
        patch("views.imaging._live_mode", return_value="stream"),
        patch("views.imaging._render_session_status", return_value=(None, False)),
        patch("views.imaging._render_live_stack_panel", side_effect=lambda: panel_calls.append(1)),
        patch("views.imaging._render_stacking_controls"),
        patch("views.imaging._render_stack_settings"),
        patch("views.imaging._render_camera_status"),
        patch("views.imaging._render_exposure_controls", return_value=(1000, 80)),
        patch("views.imaging._render_capture_controls"),
        patch("views.imaging._poll_exposure"),
        patch("views.imaging._render_preview_and_save"),
        patch.object(st, "expander", side_effect=lambda *a, **kw: _expander_mock()),
    ):
        from views.imaging import render_imaging

        render_imaging(client, MagicMock())

    assert len(panel_calls) == 0


# --- Imaging Defaults actually reach the widgets ---


def _seeded_exposure(st_mock):
    """The value= passed to the Exposure number_input."""
    for call in st_mock.number_input.call_args_list:
        if call.args and call.args[0] == "Exposure (seconds)":
            return call.kwargs.get("value")
    raise AssertionError("Exposure widget never rendered")


def _exposure_st():
    st = MagicMock()
    st.columns.side_effect = lambda n, **kw: [MagicMock() for _ in range(n)]
    st.session_state = {}
    st.expander.return_value.__enter__.return_value = MagicMock()
    return st


def test_exposure_seeded_from_config_not_a_literal():
    """[imaging] default_exposure_seconds had a config_loader property that was
    referenced nowhere; the widget fell back to a hardcoded 10.0."""
    from views.imaging import _render_exposure_controls

    st = _exposure_st()
    alpaca = MagicMock()
    alpaca.get_camera_status.return_value = {"gain": None, "state": "Idle", "state_code": 0}
    alpaca.get_filter_names.return_value = ["Dark", "IR", "LP"]
    alpaca.get_filter_position.return_value = None
    cfg = MagicMock()
    cfg.default_gain = 150
    cfg.default_exposure = 4.0

    with patch("views.imaging.st", st):
        _render_exposure_controls(alpaca, cfg)

    # Assert on the value handed to the widget: the line after it writes the
    # widget's return back into session_state, which a MagicMock clobbers.
    assert _seeded_exposure(st) == 4.0
    assert st.session_state["gain_slider"] == 150


def test_camera_gain_beats_config_when_it_answers():
    """Hardware is still the first choice; config is only the fallback."""
    from views.imaging import _render_exposure_controls

    st = _exposure_st()
    alpaca = MagicMock()
    alpaca.get_camera_status.return_value = {"gain": 42, "state": "Idle", "state_code": 0}
    alpaca.get_filter_names.return_value = []
    alpaca.get_filter_position.return_value = None
    cfg = MagicMock()
    cfg.default_gain = 150
    cfg.default_exposure = 10.0

    with patch("views.imaging.st", st):
        _render_exposure_controls(alpaca, cfg)

    assert st.session_state["gain_slider"] == 42


def test_unreadable_camera_still_gets_configured_gain():
    """Without config the slider had no seed and sat at its minimum of 0."""
    from views.imaging import _render_exposure_controls

    st = _exposure_st()
    alpaca = MagicMock()
    alpaca.get_camera_status.side_effect = RuntimeError("scope down")
    alpaca.get_filter_names.side_effect = RuntimeError("scope down")
    alpaca.get_filter_position.side_effect = RuntimeError("scope down")
    cfg = MagicMock()
    cfg.default_gain = 80
    cfg.default_exposure = 10.0

    with patch("views.imaging.st", st):
        _render_exposure_controls(alpaca, cfg)

    assert st.session_state["gain_slider"] == 80
    assert _seeded_exposure(st) == 10.0
    assert st.session_state["gain_slider"] == 80


def test_existing_user_value_is_not_overwritten():
    """A value the user already set must survive a rerun."""
    from views.imaging import _render_exposure_controls

    st = _exposure_st()
    st.session_state["img_exposure"] = 1.5
    st.session_state["gain_slider"] = 7
    alpaca = MagicMock()
    alpaca.get_camera_status.return_value = {"gain": 99, "state": "Idle", "state_code": 0}
    alpaca.get_filter_names.return_value = []
    alpaca.get_filter_position.return_value = None
    cfg = MagicMock()
    cfg.default_gain = 80
    cfg.default_exposure = 10.0

    with patch("views.imaging.st", st):
        _render_exposure_controls(alpaca, cfg)

    assert _seeded_exposure(st) == 1.5
    assert st.session_state["gain_slider"] == 7
