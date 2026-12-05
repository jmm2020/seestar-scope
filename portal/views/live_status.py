"""Live Status — real-time telescope, camera and focuser monitoring.

Refresh is opt-in. It used to end every render with an unconditional
`time.sleep(2); st.rerun()`, so once you opened this page the session
refreshed forever — ten ALPACA round trips every two seconds, and a UI that
could not be interacted with because each script run slept before yielding.
"""

import logging
import os

import requests
import streamlit as st

logger = logging.getLogger(__name__)

BACKEND_URL = os.environ.get("BACKEND_URL", "http://seestar-portal-backend:8503")

# ALPACA Camera camerastate enum (matches AlpacaClient.get_camera_status).
_CAMERA_STATES = {
    0: ("⚪", "Idle"),
    1: ("🟡", "Waiting"),
    2: ("🟢", "Exposing"),
    3: ("🔵", "Reading"),
    4: ("🔵", "Download"),
    5: ("🔴", "Error"),
}


def _fmt(value, suffix: str = "", precision: int = 4) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, (int, float)):
        return f"{value:.{precision}f}{suffix}"
    return f"{value}{suffix}"


def _ws_client_count() -> int | None:
    try:
        resp = requests.get(f"{BACKEND_URL}/api/status/connections", timeout=2)
        if resp.status_code == 200:
            return resp.json().get("active_connections", 0)
    except Exception as e:
        logger.debug(f"Could not fetch connection count: {e}")
    return None


def render_live_status(alpaca):
    """Render the live status page."""
    from views.theme import render_page_header

    render_page_header(
        "\u2604\ufe0f Live Status",
        "Raw ALPACA device state, straight from the scope. "
        "Turn on auto-refresh for a rolling view.",
    )

    col_ctl, col_ws = st.columns([3, 1])
    with col_ctl:
        auto_refresh = st.checkbox("Auto-refresh every 2 seconds", value=False)
    with col_ws:
        count = _ws_client_count()
        if count is None:
            st.metric("\U0001f517 WS Clients", "—", help="Backend status API unreachable")
        else:
            st.metric(
                "\U0001f517 WS Clients",
                count,
                help="Browsers subscribed to the backend status WebSocket",
            )

    if not alpaca.connected_devices.get("telescope"):
        st.info(
            f"\U0001f50c The scope is not reachable at `{alpaca.host}:{alpaca.port}`, "
            "so there is nothing live to show. Power on the S50 and press "
            "**\u26a1 Reconnect All** in the sidebar."
        )

    st.divider()

    if auto_refresh:
        # A fragment re-runs only these three panels. The old code slept and
        # reran the whole app, which froze navigation and the sidebar.
        @st.fragment(run_every=2)
        def _live():
            _render_panels(alpaca)

        _live()
    else:
        _render_panels(alpaca)
        if st.button("\U0001f504 Refresh once"):
            st.rerun()


def _render_panels(alpaca) -> None:
    _render_telescope_status(alpaca)
    st.divider()
    _render_camera_status(alpaca)
    st.divider()
    _render_focuser_status(alpaca)


def _render_telescope_status(alpaca) -> None:
    """Telescope position and mount state.

    The old version gated on `status.get("connected")`, but
    AlpacaClient.get_telescope_status() has never returned a "connected" key,
    so this panel reported "Telescope not connected" on every load, even while
    the mount was tracking. Connection state lives on the client.
    """
    st.markdown("### \U0001f52d Telescope")

    if not alpaca.connected_devices.get("telescope"):
        st.error("\u274c Telescope not connected")
        return

    try:
        status = alpaca.get_telescope_status()
    except Exception as e:
        logger.error(f"Error fetching telescope status: {e}")
        st.error(f"\u26a0\ufe0f Error reading telescope: {e}")
        return

    c1, c2, c3, c4 = st.columns(4)
    # ALPACA reports RA in hours and Dec in degrees. The previous conversion
    # (ra / 15.0) assumed degrees and would have been wrong by 15x.
    c1.metric("RA", _fmt(status.get("ra"), "h"))
    c2.metric("Dec", _fmt(status.get("dec"), "\u00b0", 2))
    c3.metric("Altitude", _fmt(status.get("altitude"), "\u00b0", 2))
    c4.metric("Azimuth", _fmt(status.get("azimuth"), "\u00b0", 2))

    s1, s2, s3 = st.columns(3)
    s1.markdown(
        f"{'🟢' if status.get('tracking') else '🔴'} **Tracking:** "
        f"{'ON' if status.get('tracking') else 'OFF'}"
    )
    s2.markdown(
        f"{'🟡' if status.get('slewing') else '⚪'} **Slewing:** "
        f"{'YES' if status.get('slewing') else 'NO'}"
    )
    parked = status.get("at_park")
    s3.markdown(f"{'🅿️' if parked else '🔓'} **Parked:** {'YES' if parked else 'NO'}")

    home = status.get("at_home")
    if home is not None:
        st.caption(f"At home: {'YES' if home else 'NO'}")


def _render_camera_status(alpaca) -> None:
    """Camera state, temperature and gain.

    Temperature and Cooler used to render unconditionally as N/A / OFF: the
    page read keys that get_camera_status() did not return at all. They are now
    real ALPACA reads, and display N/A when the firmware does not answer.
    """
    st.markdown("### \U0001f4f7 Camera")

    if not alpaca.connected_devices.get("camera"):
        st.error("\u274c Camera not connected")
        return

    try:
        status = alpaca.get_camera_status()
    except Exception as e:
        logger.error(f"Error fetching camera status: {e}")
        st.error(f"\u26a0\ufe0f Camera error: {e}")
        return

    c1, c2, c3, c4 = st.columns(4)

    code = status.get("state_code")
    icon, label = _CAMERA_STATES.get(code, ("❓", status.get("state") or "Unknown"))
    c1.markdown(f"{icon} **State:** {label}")

    temp = status.get("temperature")
    c2.metric("Sensor Temp", _fmt(temp, "\u00b0C", 1), help="ALPACA Camera/Temperature")

    cooler = status.get("cooler_on")
    if cooler is None:
        c3.markdown("❄️ **Cooler:** n/a")
    else:
        c3.markdown(f"{'❄️' if cooler else '🔥'} **Cooler:** {'ON' if cooler else 'OFF'}")

    c4.metric("Gain", _fmt(status.get("gain"), "", 0))


def _render_focuser_status(alpaca) -> None:
    """Focuser position, temperature and range.

    The "Moving" indicator read a key the client never returned, so it always
    said NO. ALPACA exposes focuser moving as the Focusing flag, which the
    Seestar firmware does not implement, so it is dropped rather than faked;
    the range (MaxStep) is real and useful during autofocusing.
    """
    st.markdown("### \U0001f3af Focuser")

    if not alpaca.connected_devices.get("focuser"):
        st.error("\u274c Focuser not connected")
        return

    try:
        status = alpaca.get_focuser_status()
    except Exception as e:
        logger.error(f"Error fetching focuser status: {e}")
        st.error(f"\u26a0\ufe0f Focuser error: {e}")
        return

    c1, c2, c3 = st.columns(3)
    position = status.get("position")
    maxstep = status.get("maxstep")

    c1.metric("Position", _fmt(position, " steps", 0))
    c2.metric("Temperature", _fmt(status.get("temperature"), "\u00b0C", 1))

    if position is not None and maxstep:
        c3.metric(
            "Travel Used",
            f"{position / maxstep * 100:.0f}%",
            help=f"{position:g} of {maxstep:g} steps",
        )
    else:
        c3.metric("Max Step", _fmt(maxstep, "", 0))
