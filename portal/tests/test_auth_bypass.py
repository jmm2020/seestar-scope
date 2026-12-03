"""Tests for auth.bypass — AUTH_DISABLED local/dev gate bypass."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import auth.bypass as bypass  # noqa: E402


@pytest.fixture(autouse=True)
def clear_flag(monkeypatch):
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    yield


def test_disabled_false_when_unset():
    assert bypass.is_auth_disabled() is False


@pytest.mark.parametrize("value", ["true", "True", "1", "yes", "on", " TRUE "])
def test_disabled_true_for_truthy_values(monkeypatch, value):
    monkeypatch.setenv("AUTH_DISABLED", value)
    assert bypass.is_auth_disabled() is True


@pytest.mark.parametrize("value", ["", "false", "False", "0", "no", "off", "maybe"])
def test_disabled_false_for_non_truthy_values(monkeypatch, value):
    monkeypatch.setenv("AUTH_DISABLED", value)
    assert bypass.is_auth_disabled() is False
