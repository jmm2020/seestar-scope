"""Tests for POST /api/gallery/ — the write path the gallery never had.

GalleryDatabase.add_image() existed from the beginning with no caller and no
route, so captures were written to disk and never indexed: the Gallery page and
its stats were permanently empty, and Stacking's frame picker had nothing to
offer.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.database import get_db  # noqa: E402
from backend.routers import gallery as gallery_router  # noqa: E402

app = FastAPI()
app.include_router(gallery_router.router, prefix="/api/gallery")


def _client_with_db():
    db = MagicMock()
    db.add_image.return_value = 42
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), db


def test_register_returns_created_id():
    client, db = _client_with_db()
    payload = {
        "png_path": "/app/captures/M31.png",
        "target": "M31",
        "exposure": 4.0,
        "gain": 80,
    }
    with patch.object(gallery_router.Path, "exists", return_value=True), patch.object(
        gallery_router.Path, "is_file", return_value=True
    ):
        resp = client.post("/api/gallery/", json=payload)
    assert resp.status_code == 201
    assert resp.json()["id"] == 42
    record = db.add_image.call_args[0][0]
    assert record.metadata.target == "M31"
    assert record.metadata.exposure == 4.0


def test_register_rejects_missing_file():
    """A path the backend cannot read is useless for stacking later, so it must
    be refused at registration with an actionable message."""
    client, db = _client_with_db()
    with patch.object(gallery_router.Path, "exists", return_value=False):
        resp = client.post(
            "/api/gallery/",
            json={"png_path": "/nope.png", "target": "X", "exposure": 1, "gain": 10},
        )
    assert resp.status_code == 404
    assert "/nope.png" in resp.json()["detail"]
    db.add_image.assert_not_called()


def test_gain_out_of_range_is_422():
    client, _ = _client_with_db()
    resp = client.post(
        "/api/gallery/",
        json={"png_path": "/a.png", "target": "X", "exposure": 1, "gain": 9999},
    )
    assert resp.status_code == 422
    assert any(e["loc"][-1] == "gain" for e in resp.json()["detail"])


def test_exposure_out_of_range_is_422():
    client, _ = _client_with_db()
    resp = client.post(
        "/api/gallery/",
        json={"png_path": "/a.png", "target": "X", "exposure": -3, "gain": 10},
    )
    assert resp.status_code == 422


def test_target_is_required():
    client, _ = _client_with_db()
    resp = client.post("/api/gallery/", json={"png_path": "/a.png", "exposure": 1, "gain": 10})
    assert resp.status_code == 422


def test_processed_flag_reaches_record():
    client, db = _client_with_db()
    with patch.object(gallery_router.Path, "exists", return_value=True), patch.object(
        gallery_router.Path, "is_file", return_value=True
    ):
        resp = client.post(
            "/api/gallery/",
            json={
                "png_path": "/a.png",
                "target": "M31 (enhanced)",
                "exposure": 4,
                "gain": 80,
                "processed": True,
            },
        )
    assert resp.status_code == 201
    assert db.add_image.call_args[0][0].processed is True


def test_database_failure_is_500_not_silent_success():
    client, db = _client_with_db()
    db.add_image.side_effect = RuntimeError("disk full")
    with patch.object(gallery_router.Path, "exists", return_value=True), patch.object(
        gallery_router.Path, "is_file", return_value=True
    ):
        resp = client.post(
            "/api/gallery/",
            json={"png_path": "/a.png", "target": "X", "exposure": 1, "gain": 10},
        )
    assert resp.status_code == 500
