"""Tests for the comment-preserving config writer.

Settings -> Save Settings used to call toml.dump() over the whole file. That
re-serialises the document and discards every comment. portal/config.toml is 57
lines of which 30 contain "#", holding the notes that explain what each port is
for, why autodiscover exists, and that the site must match .env — and the file is
bind-mounted from the repo, so one click deleted them in the working tree.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config_loader import _comment_offset, _format_toml_value, update_config_text  # noqa: E402

SAMPLE = """\
title = "SeestarScope - Seestar S50 Control"

[seestar]
# Primary control path — the scope's native Alpaca server.
# The address has already moved three times.
ip_address = "192.168.1.137"
alpaca_port = 32323
auto_connect = true
img_port = 7556                   # MJPEG live view stream port (bridge)

[imaging]
default_gain = 80
save_directory = "./captures"      # where to save captured images
auto_save = false                  # auto-save after each capture
"""


def test_comments_survive_a_write():
    out = update_config_text(SAMPLE, {"seestar": {"ip_address": "10.0.0.9"}})
    assert out.count("#") == SAMPLE.count("#")
    assert "Primary control path" in out
    assert "moved three times" in out


def test_line_count_is_stable():
    out = update_config_text(SAMPLE, {"seestar": {"ip_address": "10.0.0.9"}})
    assert out.count("\n") == SAMPLE.count("\n")


def test_untouched_lines_are_byte_identical():
    out = update_config_text(SAMPLE, {"seestar": {"ip_address": "10.0.0.9"}})
    before = SAMPLE.splitlines()
    after = out.splitlines()
    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert changed == [('ip_address = "192.168.1.137"', 'ip_address = "10.0.0.9"')]


def test_no_change_means_no_diff():
    """Saving with the same values must not touch the file at all."""
    out = update_config_text(SAMPLE, {"seestar": {"ip_address": "192.168.1.137"}})
    assert out == SAMPLE


def test_inline_comment_keeps_its_column():
    out = update_config_text(SAMPLE, {"seestar": {"img_port": 7557}})
    line = next(ln for ln in out.splitlines() if ln.startswith("img_port"))
    assert line == "img_port = 7557                   # MJPEG live view stream port (bridge)"


def test_quoted_value_keeps_its_trailing_comment():
    """The naive check ("if the line has a quote there is no comment") dropped
    this one, because save_directory's value is a quoted string."""
    out = update_config_text(SAMPLE, {"imaging": {"save_directory": "/mnt/NAS"}})
    line = next(ln for ln in out.splitlines() if ln.startswith("save_directory"))
    assert "# where to save captured images" in line
    assert '"/mnt/NAS"' in line


def test_bool_and_number_rendering():
    out = update_config_text(SAMPLE, {"seestar": {"auto_connect": False}})
    assert "auto_connect = false" in out
    out = update_config_text(SAMPLE, {"imaging": {"default_gain": 200}})
    assert "default_gain = 200" in out
    out = update_config_text(SAMPLE, {"imaging": {"save_directory": "x"}})
    assert 'save_directory = "x"' in out


def test_float_drops_trailing_zero():
    assert _format_toml_value(10.0) == "10"
    assert _format_toml_value(1.5) == "1.5"


def test_bool_before_int():
    """bool is a subclass of int; True must not serialise as 1."""
    assert _format_toml_value(True) == "true"
    assert _format_toml_value(False) == "false"
    assert _format_toml_value(1) == "1"


def test_missing_key_is_appended_to_its_section():
    out = update_config_text(SAMPLE, {"seestar": {"autodiscover": True}})
    assert "autodiscover = true" in out
    # appended inside [seestar], before the [imaging] header
    assert out.index("autodiscover") < out.index("[imaging]")


def test_missing_section_is_created():
    out = update_config_text(SAMPLE, {"site": {"latitude": 43.1892, "name": "Concord NH"}})
    assert "[site]" in out
    assert "latitude = 43.1892" in out
    assert 'name = "Concord NH"' in out


def test_string_quotes_are_escaped():
    assert _format_toml_value('a"b') == '"a\\"b"'


def test_comment_offset_ignores_hashes_inside_strings():
    assert _comment_offset('"a # b"') is None
    # 12 quote-chars + 6 spaces
    assert _comment_offset('"./captures"      # note') == 18
    assert _comment_offset("80  # gain") == 4  # "80" + two spaces
    assert _comment_offset("80") is None
    # an escaped quote must not terminate the value early: the "#" is at index 9
    assert _comment_offset('"a \\" b" # note') == 9


def test_other_sections_untouched():
    out = update_config_text(SAMPLE, {"seestar": {"alpaca_port": 1234}})
    assert 'title = "SeestarScope - Seestar S50 Control"' in out
    assert "auto_save = false                  # auto-save after each capture" in out
