"""Tests for the sequence builder's file round-trip.

Saved sequences live in the shared sessions-data docker volume and can be
hand-edited or left truncated, so the load path is a real input boundary rather
than a trusted internal call.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest  # noqa: E402

from views.sequence import (  # noqa: E402
    FILTER_OPTIONS,
    REQUIRED_TARGET_KEYS,
    _save_sequence,
)

VALID = {
    "name": "M42 Orion Nebula",
    "ra": 5.5881,
    "dec": -5.3911,
    "exposure": 10.0,
    "gain": 80,
    "filter": "LP",
    "filter_idx": 2,
    "frames": 10,
}


@pytest.fixture()
def st_mock(monkeypatch, tmp_path):
    st = MagicMock()
    st.session_state = {}
    monkeypatch.setattr("views.sequence.st", st)
    monkeypatch.setattr("views.sequence.Path", lambda p: tmp_path if p == "sessions" else Path(p))
    return st, tmp_path


def test_save_writes_complete_targets(st_mock):
    st, tmp = st_mock
    _save_sequence([VALID])
    written = list(tmp.glob("sequence_*.json"))
    assert len(written) == 1
    assert json.loads(written[0].read_text())[0] == VALID


def test_rapid_saves_do_not_overwrite_each_other(st_mock):
    """Names were second-resolution: saving twice in one second silently
    destroyed the first sequence with no error."""
    st, tmp = st_mock
    with patch("views.sequence.datetime") as dt:
        dt.now.return_value.strftime.return_value = "20261205_101112"
        _save_sequence([VALID])
        _save_sequence([VALID, VALID])
    assert len(list(tmp.glob("sequence_*.json"))) == 2


def test_unwritable_target_reports_error_not_traceback(st_mock):
    st, tmp = st_mock
    with patch("views.sequence.open", side_effect=OSError("disk full")):
        _save_sequence([VALID])
    st.error.assert_called_once()
    assert "disk full" in st.error.call_args[0][0]
    st.success.assert_not_called()


def test_required_keys_cover_what_the_runner_reads():
    """_execute_sequence_step indexes exactly these; the validator must not be
    looser than the consumer or a bad file crashes mid-sequence."""
    assert set(REQUIRED_TARGET_KEYS) <= set(VALID)
    for key in ("name", "ra", "dec", "exposure", "gain", "filter", "frames"):
        assert key in REQUIRED_TARGET_KEYS


def test_filter_idx_maps_to_the_real_wheel_order():
    """Verified against hardware: get_filter_names() returned
    ['Dark','IR','LP'] on the S50, so index 2 is LP."""
    assert FILTER_OPTIONS == ["Dark", "IR", "LP"]
    assert FILTER_OPTIONS.index("LP") == 2


def test_json_written_by_save_satisfies_load_validation(st_mock):
    """Round-trip: whatever we save must pass our own loader's checks."""
    st, tmp = st_mock
    _save_sequence([VALID])
    loaded = json.loads(next(tmp.glob("sequence_*.json")).read_text())
    assert all(all(k in t for k in REQUIRED_TARGET_KEYS) for t in loaded)
