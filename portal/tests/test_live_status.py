"""Tests for the Live Status page's data contract.

These exist because the page read keys the client never returned: it gated the
telescope panel on `status["connected"]` (always missing, so the panel always
said "not connected") and divided RA by 15 even though ALPACA already reports
RA in hours.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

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

from views.live_status import (  # noqa: E402
    _fmt,
    _render_camera_status,
    _render_focuser_status,
    _render_telescope_status,
)


class _RecordingColumn(MagicMock):
    """A column that reports its st.metric calls to a shared list."""

    recorder: list

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metric = MagicMock(side_effect=lambda *a, **k: self.recorder.append((a, k)))


@pytest.fixture()
def st_mock(monkeypatch):
    st = MagicMock()
    metrics: list = []
    st.metric.side_effect = lambda *a, **k: metrics.append((a, k))
    # st.columns(n) must yield n context managers that also collect metrics.
    column_class = type("Col", (_RecordingColumn,), {"recorder": metrics})
    st.columns.side_effect = lambda n, **kw: [column_class() for _ in range(n)]
    monkeypatch.setattr("views.live_status.st", st)
    st.metrics = metrics
    return st


def _alpaca(connected=None, **status_getters):
    a = MagicMock()
    a.connected_devices = connected or {}
    for name, value in status_getters.items():
        getattr(a, name).return_value = value
    return a


def _metrics(st_mock):
    return [args for args, _kwargs in st_mock.metrics]


# --- formatting ---


def test_fmt_none_is_na():
    assert _fmt(None) == "N/A"


def test_fmt_applies_suffix_and_precision():
    assert _fmt(12.5, "h") == "12.5000h"
    assert _fmt(12.5, "\u00b0", 1) == "12.5\u00b0"


def test_fmt_passes_through_non_numbers():
    assert _fmt("Idle", "", 0) == "Idle"


# --- telescope panel ---


def test_telescope_panel_renders_when_client_says_connected(st_mock):
    """Regression: it used to read status["connected"], a key that does not
    exist, so a healthy mount still rendered 'Telescope not connected'."""
    alpaca = _alpaca(
        connected={"telescope": True},
        get_telescope_status={
            "ra": 5.588,
            "dec": -90.0,
            "altitude": None,
            "azimuth": None,
            "tracking": True,
            "slewing": False,
            "at_home": True,
            "at_park": False,
            "site_lat": None,
            "site_long": None,
        },
    )
    _render_telescope_status(alpaca)

    labels = [m[0] for m in _metrics(st_mock)]
    assert "RA" in labels
    ra_value = dict((m[0], m[1]) for m in _metrics(st_mock))["RA"]
    # ALPACA RA is already hours — no division by 15.
    assert ra_value == "5.5880h"
    assert st_mock.error.call_count == 0


def test_telescope_panel_reports_disconnected_from_client(st_mock):
    alpaca = _alpaca(connected={"telescope": False})
    _render_telescope_status(alpaca)
    st_mock.error.assert_called_once()
    alpaca.get_telescope_status.assert_not_called()


# --- camera panel ---


def test_camera_panel_uses_state_code_enum(st_mock):
    alpaca = _alpaca(
        connected={"camera": True},
        get_camera_status={
            "state": "Exposing",
            "state_code": 2,
            "gain": 80,
            "temperature": 20.2,
            "cooler_on": None,
        },
    )
    _render_camera_status(alpaca)
    values = dict((m[0], m[1]) for m in _metrics(st_mock))
    assert values["Sensor Temp"] == "20.2\u00b0C"
    assert values["Gain"] == "80"


def test_camera_panel_shows_na_when_firmware_omits_temperature(st_mock):
    alpaca = _alpaca(
        connected={"camera": True},
        get_camera_status={
            "state": "Idle",
            "state_code": 0,
            "gain": None,
            "temperature": None,
            "cooler_on": None,
        },
    )
    _render_camera_status(alpaca)
    values = dict((m[0], m[1]) for m in _metrics(st_mock))
    assert values["Sensor Temp"] == "N/A"
    assert values["Gain"] == "N/A"


# --- focuser panel ---


def test_focuser_panel_computes_travel_percentage(st_mock):
    alpaca = _alpaca(
        connected={"focuser": True},
        get_focuser_status={"position": 500, "temperature": 18.0, "maxstep": 1000},
    )
    _render_focuser_status(alpaca)
    values = dict((m[0], m[1]) for m in _metrics(st_mock))
    assert values["Travel Used"] == "50%"


def test_focuser_panel_falls_back_to_max_step(st_mock):
    alpaca = _alpaca(
        connected={"focuser": True},
        get_focuser_status={"position": None, "temperature": None, "maxstep": 1000},
    )
    _render_focuser_status(alpaca)
    values = dict((m[0], m[1]) for m in _metrics(st_mock))
    assert values["Max Step"] == "1000"
