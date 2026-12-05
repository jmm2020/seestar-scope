"""Shared backend API access for the view layer.

Four views (gallery, stacking, autofocus, platesolve) each carried their own
copy of BACKEND_URL and check_backend_health(). conditions.py had a third
spelling of the same probe. They could drift, and they did: only some of them
handled a non-200 response, and the failure guidance told people to run uvicorn
by hand rather than bring the compose service up.
"""

import logging
import os

import requests

logger = logging.getLogger(__name__)

BACKEND_URL = os.environ.get("BACKEND_URL", "http://seestar-portal-backend:8503")


def backend_health(timeout: float = 2.0) -> bool:
    """True when the FastAPI backend answers /health."""
    try:
        return requests.get(f"{BACKEND_URL}/health", timeout=timeout).status_code == 200
    except Exception as exc:
        logger.debug("Backend health check failed: %s", exc)
        return False


def backend_down_message() -> str:
    """How to bring the backend up in this stack."""
    return (
        f"\u26a0\ufe0f Backend API is not reachable at `{BACKEND_URL}`. Start it with "
        "`docker compose up -d seestar-portal-backend`."
    )


def get_json(path: str, timeout: float = 5.0, default=None):
    """GET a backend endpoint and decode JSON, returning `default` on any failure."""
    try:
        resp = requests.get(f"{BACKEND_URL}{path}", timeout=timeout)
        if resp.status_code == 200:
            return resp.json()
        logger.warning("GET %s returned HTTP %s", path, resp.status_code)
    except Exception as exc:
        logger.debug("GET %s failed: %s", path, exc)
    return default
