"""Tests for gallery view layer — fetch_onboard_items and render_onboard_card."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

# Stub heavy/unavailable packages before project imports.

sys.path.insert(0, str(Path(__file__).parent.parent))

from tests.stub_support import HEAVY_STUBS, stub_missing_modules

stub_missing_modules(HEAVY_STUBS)

from views.backend_api import BACKEND_URL  # noqa: E402
from views.gallery import fetch_onboard_items, render_onboard_card  # noqa: E402


def test_render_onboard_card_hands_the_browser_an_encoded_proxy_url(monkeypatch):
    """The card must give st.image a URL, not fetch thumbnails on the server.

    It used to requests.get() every thumbnail with a 10s timeout during render,
    so a gallery of N onboard frames serialised N blocking fetches before the
    page appeared.
    """
    st_mock = MagicMock()
    monkeypatch.setattr("views.gallery.st", st_mock)

    item = {
        "name": "M 13",
        "is_video": False,
        "thumb_url": "http://10.0.0.1/MyWorks/M 13/img_thn.jpg",
        "full_url": "http://10.0.0.1/MyWorks/M 13/img.jpg",
    }
    with patch("views.gallery.requests.get") as mock_get:
        render_onboard_card(item)

    mock_get.assert_not_called()
    st_mock.image.assert_called_once()
    src = st_mock.image.call_args[0][0]
    assert isinstance(src, str), "st.image must receive a URL so the browser fetches it"
    assert " " not in src, "Spaces must be percent-encoded in the proxy URL"
    assert "%20" in src, "Space must be encoded as %20"
    assert "path=" in src, "Proxy URL must use path= param, not url="


def test_render_onboard_card_url_points_at_backend_proxy(monkeypatch):
    st_mock = MagicMock()
    monkeypatch.setattr("views.gallery.st", st_mock)
    item = {
        "name": "M42",
        "is_video": False,
        "thumb_url": "http://10.0.0.1/MyWorks/M42/img_thn.jpg",
        "full_url": "http://10.0.0.1/MyWorks/M42/img.jpg",
    }
    render_onboard_card(item)
    src = st_mock.image.call_args[0][0]
    assert src.startswith(f"{BACKEND_URL}/api/gallery/onboard/thumbnail?path=")
    assert src.endswith("MyWorks/M42/img_thn.jpg")


def test_render_onboard_card_video_plays_from_scope_directly(monkeypatch):
    """Videos are too large to proxy; the browser pulls them straight from the scope."""
    st_mock = MagicMock()
    monkeypatch.setattr("views.gallery.st", st_mock)
    item = {
        "name": "M42_video",
        "is_video": True,
        "thumb_url": "http://10.0.0.1/MyWorks/M42_video/img_thn.jpg",
        "full_url": "http://10.0.0.1/MyWorks/M42_video/img.mp4",
    }
    render_onboard_card(item)
    st_mock.video.assert_called_once_with(item["full_url"])
    st_mock.image.assert_not_called()


def test_render_onboard_card_video_no_try_except(monkeypatch):
    """st.video is called directly for video items; no misleading try/except."""
    st_mock = MagicMock()
    monkeypatch.setattr("views.gallery.st", st_mock)

    item = {
        "name": "Solar_video",
        "is_video": True,
        "thumb_url": "http://10.0.0.1/MyWorks/Solar_video/thn.jpg",
        "full_url": "http://10.0.0.1/MyWorks/Solar_video/timelapse.mp4",
    }
    render_onboard_card(item)

    assert st_mock.video.called, "st.video must be called for a video item"
    video_url = st_mock.video.call_args[0][0]
    assert video_url == item["full_url"]
    # The LAN-access caption must be present.
    caption_calls = [str(c) for c in st_mock.caption.call_args_list]
    assert any("LAN" in c for c in caption_calls), "Video card must include LAN access caption"


def test_fetch_onboard_items_returns_list_on_200(monkeypatch):
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = [
        {
            "name": "img",
            "thumb_url": "http://s/t_thn.jpg",
            "full_url": "http://s/t.jpg",
            "is_video": False,
        }
    ]

    with patch("views.gallery.requests.get", return_value=fake_response):
        result = fetch_onboard_items()

    assert len(result) == 1
    assert result[0]["name"] == "img"


def test_fetch_onboard_items_returns_empty_on_error():
    with patch("views.gallery.requests.get", side_effect=Exception("boom")):
        result = fetch_onboard_items()
    assert result == []


def test_fetch_onboard_items_returns_empty_on_non_200():
    fake_response = MagicMock()
    fake_response.status_code = 502
    fake_response.text = "scope offline"

    with patch("views.gallery.requests.get", return_value=fake_response):
        result = fetch_onboard_items()

    assert result == []
