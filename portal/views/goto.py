"""GoTo/Slew control page with Stellarium integration and catalog search."""

import logging
import os
import time

import requests
import streamlit as st

from utils.coordinates import format_ra, format_dec, parse_ra, parse_dec
from catalog.messier import lookup_messier, search_catalog
from views.slew_helpers import (
    ensure_unparked,
    format_slew_error,
    poll_state_transition,
)

logger = logging.getLogger(__name__)

# Seconds to wait for a scope state transition after dispatching a command.
# Increase if your scope is slow to respond (e.g. on a cold boot).
try:
    VERIFY_TIMEOUT_S = int(os.environ.get("SCOPE_VERIFY_TIMEOUT", "15"))
except ValueError:
    logger.warning("SCOPE_VERIFY_TIMEOUT is not a valid integer; defaulting to 15s")
    VERIFY_TIMEOUT_S = 15

# Mount-control success messages are queued here on click and rendered after the
# st.rerun() that refreshes the position panel, so they survive the rerun.
_MOUNT_FLASH_KEY = "goto_mount_flash"


def _set_mount_flash(message: str) -> None:
    """Queue a success message to render after the next rerun."""
    st.session_state[_MOUNT_FLASH_KEY] = message


def _render_mount_flash() -> None:
    """Render and clear any queued mount-control success message."""
    message = st.session_state.pop(_MOUNT_FLASH_KEY, None)
    if message:
        st.success(message)


def _alp_probe_url(alpaca) -> str:
    """Bridge root, derived from the client instead of a module-level config."""
    return alpaca.alp_base_url.rsplit("/api/v1", 1)[0]


def _check_alp_reachable(alpaca) -> bool:
    """Probe seestar-alp with a 2-second GET to detect service-down early."""
    try:
        resp = requests.get(f"{_alp_probe_url(alpaca)}/management/v1/description", timeout=2)
        return resp.status_code == 200
    except Exception:
        return False


# Popular quick-access targets
QUICK_TARGETS = [
    ("M42", "Orion Nebula"),
    ("M31", "Andromeda Galaxy"),
    ("M45", "Pleiades"),
    ("M51", "Whirlpool Galaxy"),
    ("M13", "Great Globular"),
    ("M57", "Ring Nebula"),
    ("M27", "Dumbbell Nebula"),
    ("M81", "Bode's Galaxy"),
    ("M1", "Crab Nebula"),
    ("M104", "Sombrero Galaxy"),
    ("M101", "Pinwheel Galaxy"),
    ("M8", "Lagoon Nebula"),
]


def _slew_and_report(alpaca, ra_hours: float, dec_degrees: float, target_name: str):
    """Issue slew command and display result. Auto-unparks if needed."""
    ok, reason = ensure_unparked(alpaca)
    if not ok:
        st.error(f"Slew to {target_name} aborted — {reason}")
        return

    resp = alpaca.slew_to(ra_hours, dec_degrees)
    if resp.success:
        st.session_state["slewing_target"] = target_name
        st.rerun()
    else:
        st.error(f"Slew to {target_name} failed: {format_slew_error(resp)}")


def _render_slewing_progress(alpaca, status: dict) -> None:
    """Show a live slew indicator while the mount reports slewing.

    ALPACA exposes no slew progress percentage, so this reports the target and
    elapsed time instead of drawing a bar stuck at 50%.
    """
    if not status.get("slewing"):
        st.session_state.pop("slew_started", None)
        return

    target = st.session_state.get("slewing_target", "target")
    started = st.session_state.setdefault("slew_started", time.time())
    elapsed = int(time.time() - started)
    st.info(f"\u27a1\ufe0f Slewing to **{target}** — {elapsed}s elapsed")
    # Only this line refreshes the elapsed counter, and only while slewing.
    if elapsed < 300:
        time.sleep(1)
        st.rerun()
    else:
        st.warning("Slew has run over 5 minutes — check the mount.")
        st.session_state.pop("slew_started", None)


def _render_current_position(alpaca, status: dict) -> None:
    """Display current telescope position from one shared status read."""
    st.subheader("Current Position")
    try:
        if status and status.get("ra") is not None:
            col_ra, col_dec, col_track, col_status = st.columns(4)
            with col_ra:
                st.metric(
                    "RA",
                    format_ra(status["ra"]),
                    help="Right Ascension in J2000 epoch (hours:min:sec)",
                )
            with col_dec:
                st.metric(
                    "Dec",
                    format_dec(status["dec"]),
                    help="Declination in J2000 epoch (degrees:arcmin:arcsec)",
                )
            with col_track:
                st.metric(
                    "Tracking",
                    "ON" if status["tracking"] else "OFF",
                    help="Sidereal tracking compensates for Earth's rotation "
                    "to keep objects centered",
                )
            with col_status:
                if status["slewing"]:
                    st.metric("Status", "SLEWING", help="Telescope is moving to a new target")
                elif status["at_park"]:
                    st.metric("Status", "PARKED", help="Telescope is in its safe park position")
                elif status["at_home"]:
                    st.metric("Status", "HOME", help="Telescope is at its home reference position")
                else:
                    st.metric("Status", "Ready", help="Telescope is idle and ready for commands")
        else:
            st.warning("Telescope not responding")
    except Exception as e:
        st.error(f"Could not read position: {e}")


def _render_manual_input(alpaca, disabled: bool = False):
    """Manual RA/Dec input with Slew button."""
    st.subheader("Manual Coordinates")
    note = st.session_state.pop("goto_prefill_note", None)
    if note:
        st.caption(f"\u21b3 {note}")
    col_ra, col_dec, col_btn = st.columns([2, 2, 1])
    with col_ra:
        ra_text = st.text_input(
            "RA (hours)",
            placeholder="5:35:17 or 5.588",
            help="HH:MM:SS, HHh MMm SSs, or decimal hours",
            key="manual_ra",
        )
    with col_dec:
        dec_text = st.text_input(
            "Dec (degrees)",
            placeholder="-5:23:28 or -5.391",
            help="+/-DD:MM:SS or decimal degrees",
            key="manual_dec",
        )
    with col_btn:
        st.write("")  # spacing
        st.write("")
        slew_manual = st.button(
            "Slew",
            type="primary",
            key="slew_manual",
            use_container_width=True,
            disabled=disabled,
        )

    if slew_manual and ra_text and dec_text:
        try:
            ra = parse_ra(ra_text)
            dec = parse_dec(dec_text)
            if not (0 <= ra < 24):
                st.error("RA must be between 0 and 24 hours")
            elif not (-90 <= dec <= 90):
                st.error("Dec must be between -90 and +90 degrees")
            else:
                _slew_and_report(alpaca, ra, dec, f"RA {format_ra(ra)}")
        except ValueError:
            st.error("Invalid coordinate format. Use HH:MM:SS or decimal.")


def _render_stellarium_panel(alpaca, stellarium, disabled: bool = False):
    """Stellarium selected-object panel with Slew button."""
    st.subheader("Stellarium")
    if not stellarium.is_available():
        st.warning(
            f"Stellarium Remote Control not reachable at {stellarium.base_url}. "
            "Enable it in Stellarium: Configuration → Plugins → Remote Control → "
            "Configure → Start server. "
            "If Stellarium runs on a different machine, set STELLARIUM_HOST=<ip> in .env. "
            "Adjust host/port under Settings → Stellarium."
        )
        return

    obj = stellarium.get_selected_object()
    if not obj:
        st.info("No object selected in Stellarium. Click on something in the sky map.")
        return

    col_info, col_coords, col_btn = st.columns([3, 3, 1])
    with col_info:
        st.markdown(f"**{obj.name}** ({obj.object_type})")
        st.caption(f"Constellation: {obj.constellation} | Mag: {obj.magnitude:.1f}")
    with col_coords:
        st.markdown(f"RA: {format_ra(obj.ra_j2000_hours)}")
        st.markdown(f"Dec: {format_dec(obj.dec_j2000_degrees)}")
    with col_btn:
        if obj.above_horizon:
            if st.button(
                "Slew",
                type="primary",
                key="slew_stellarium",
                use_container_width=True,
                disabled=disabled,
            ):
                _slew_and_report(alpaca, obj.ra_j2000_hours, obj.dec_j2000_degrees, obj.name)
        else:
            st.button(
                "Below horizon",
                disabled=True,
                key="slew_stellarium_disabled",
                use_container_width=True,
            )
            st.caption(f"Alt: {obj.altitude:.1f}")


def _render_object_search(alpaca, stellarium, disabled: bool = False):
    """Named object search - Messier catalog first, then Stellarium fallback."""
    st.subheader("Object Search")
    st.caption(
        "Search the built-in Messier catalog first, then falls back to Stellarium's database."
    )
    col_search, col_btn = st.columns([4, 1])
    with col_search:
        query = st.text_input(
            "Search by name",
            placeholder="M42, Orion Nebula, NGC 7000...",
            key="object_search",
            help="Enter a Messier ID (M42), common name (Orion Nebula), "
            "or object type (galaxy, nebula). Searches the built-in "
            "Messier catalog, then Stellarium if available.",
        )
    with col_btn:
        st.write("")
        st.write("")
        do_search = st.button("Search", key="btn_search", use_container_width=True)

    if do_search and query:
        # Try Messier catalog first (exact lookup)
        messier_obj = lookup_messier(query)
        if messier_obj:
            st.success(
                f"Found: **{messier_obj['id']}** - {messier_obj['common_name']} "
                f"({messier_obj['object_type']})"
            )
            st.write(
                f"RA: {format_ra(messier_obj['ra_hours'])} | "
                f"Dec: {format_dec(messier_obj['dec_degrees'])}"
            )
            if st.button(
                        f"Slew to {messier_obj['id']}",
                        type="primary",
                        key="slew_search_exact",
                        disabled=disabled,
                    ):
                _slew_and_report(
                    alpaca,
                    messier_obj["ra_hours"],
                    messier_obj["dec_degrees"],
                    f"{messier_obj['id']} {messier_obj['common_name']}",
                )
            return

        # Try Messier catalog name search
        catalog_results = search_catalog(query)
        if catalog_results:
            st.info(f"Found {len(catalog_results)} catalog match(es):")
            for obj in catalog_results[:5]:
                col_obj, col_slew = st.columns([4, 1])
                with col_obj:
                    st.write(
                        f"**{obj['id']}** - {obj['common_name']} "
                        f"({obj['object_type']}) | "
                        f"RA {format_ra(obj['ra_hours'])} "
                        f"Dec {format_dec(obj['dec_degrees'])}"
                    )
                with col_slew:
                    if st.button("Slew", key=f"slew_cat_{obj['id']}", disabled=disabled):
                        _slew_and_report(
                            alpaca,
                            obj["ra_hours"],
                            obj["dec_degrees"],
                            f"{obj['id']} {obj['common_name']}",
                        )
            return

        # Fallback to Stellarium lookup
        if stellarium.is_available():
            stel_obj = stellarium.lookup_object(query)
            if stel_obj:
                st.success(f"Found in Stellarium: **{stel_obj.name}** ({stel_obj.object_type})")
                st.write(
                    f"RA: {format_ra(stel_obj.ra_j2000_hours)} | "
                    f"Dec: {format_dec(stel_obj.dec_j2000_degrees)} | "
                    f"Alt: {stel_obj.altitude:.1f}"
                )
                if stel_obj.above_horizon:
                    if st.button(
                        f"Slew to {stel_obj.name}",
                        type="primary",
                        key="slew_search_stel",
                        disabled=disabled,
                    ):
                        _slew_and_report(
                            alpaca,
                            stel_obj.ra_j2000_hours,
                            stel_obj.dec_j2000_degrees,
                            stel_obj.name,
                        )
                else:
                    st.warning(f"{stel_obj.name} is below the horizon")
                return

        st.warning(f"No object found matching '{query}'")


def _render_quick_targets(alpaca, disabled: bool = False):
    """Quick-access buttons for popular deep sky objects."""
    st.subheader("Quick Targets")
    st.caption("Popular deep sky objects from the Messier catalog. Click to slew directly.")
    for row_start in range(0, len(QUICK_TARGETS), 4):
        cols = st.columns(4)
        for i, col in enumerate(cols):
            idx = row_start + i
            if idx >= len(QUICK_TARGETS):
                break
            mid, name = QUICK_TARGETS[idx]
            with col:
                if st.button(
                    f"{mid}\n{name}",
                    key=f"quick_{mid}",
                    use_container_width=True,
                    disabled=disabled,
                ):
                    obj = lookup_messier(mid)
                    if obj:
                        _slew_and_report(
                            alpaca, obj["ra_hours"], obj["dec_degrees"], f"{mid} {name}"
                        )


def _render_mount_controls(alpaca, status: dict, disabled: bool = False) -> None:
    """Unpark, Park, Find Home, and Tracking controls."""
    st.subheader("Mount Controls")
    st.caption(
        "Unpark before slewing. Park stows the arm. Find Home re-references the "
        "mount. Tracking compensates for Earth's rotation."
    )
    _render_mount_flash()
    col_open, col_park, col_home, col_track = st.columns(4)
    with col_open:
        if st.button(
            "Unpark (Open)",
            type="primary",
            use_container_width=True,
            disabled=disabled,
            help="Clear the parked state so the mount can slew. The arm "
            "physically deploys as part of the next slew — no separate "
            "open command is needed on firmware 7.34+.",
        ):
            resp = alpaca.unpark()
            if resp.success:
                with st.spinner(f"Waiting for scope to unpark (up to {VERIFY_TIMEOUT_S}s)..."):
                    transitioned = poll_state_transition(
                        alpaca,
                        lambda s: s.get("at_park", True) is False,
                    )
                if transitioned:
                    _set_mount_flash("Scope unparked — ready to slew.")
                    st.rerun()
                else:
                    st.warning(
                        "Unpark accepted but at_park hasn't cleared yet. "
                        "Give it a few seconds and refresh."
                    )
            else:
                st.error(f"Unpark failed: {resp.error_message}")
    with col_park:
        if st.button(
            "Park (Close)",
            use_container_width=True,
            disabled=disabled,
            help="Stow the telescope to its safe park position via standard "
            "ALPACA Park. Always park before powering off.",
        ):
            resp = alpaca.park()
            if resp.success:
                with st.spinner(f"Waiting for scope to park (up to {VERIFY_TIMEOUT_S}s)..."):
                    transitioned = poll_state_transition(
                        alpaca,
                        lambda s: s.get("at_park", False) is True,
                    )
                if transitioned:
                    _set_mount_flash("Scope parked — arm is closed.")
                    st.rerun()
                else:
                    st.warning(
                        "Park command accepted but at_park state hasn't reported True yet. "
                        "Check the scope physically and refresh the dashboard."
                    )
            else:
                st.error(f"Park failed: {resp.error_message}")
    with col_home:
        if st.button(
            "Find Home",
            use_container_width=True,
            disabled=disabled,
            help="Slew to the home reference position. Useful for re-calibrating "
            "the mount's coordinate system.",
        ):
            resp = alpaca.find_home()
            if resp.success:
                with st.spinner(f"Waiting for scope to reach home (up to {VERIFY_TIMEOUT_S}s)..."):
                    transitioned = poll_state_transition(
                        alpaca,
                        lambda s: s.get("at_home", False) is True,
                    )
                if transitioned:
                    _set_mount_flash("Scope is at home.")
                    st.rerun()
                else:
                    st.warning("Find Home accepted but at_home state hasn't reported True yet.")
            else:
                st.error(f"Find Home failed: {resp.error_message}")
    with col_track:
        tracking = bool(status.get("tracking")) if status else False
        label = "Tracking OFF" if tracking else "Tracking ON"
        if st.button(
            label,
            use_container_width=True,
            disabled=disabled,
            help="Toggle sidereal tracking on/off. Tracking compensates "
            "for Earth's rotation to keep objects centered.",
        ):
            resp = alpaca.set_tracking(not tracking)
            if resp.success:
                _set_mount_flash(f"Tracking {'enabled' if not tracking else 'disabled'}")
                st.rerun()
            else:
                st.error(f"Tracking toggle failed: {resp.error_message}")


def render_goto(alpaca, stellarium):
    """Render the GoTo/Slew control page."""
    from views.theme import render_page_header

    render_page_header("\u2b50 GoTo / Slew", "Point the mount, then start imaging from Imaging.")

    # get_telescope_status() is ~10 ALPACA round trips. This page used to call
    # it three times per render — position, slew progress and the tracking
    # toggle each fetched their own copy — so one page load cost 30 requests.
    try:
        status = alpaca.get_telescope_status()
    except Exception as e:
        logger.error(f"GoTo status read failed: {e}")
        status = {}

    scope_ready = bool(alpaca.connected_devices.get("telescope"))
    if not scope_ready:
        _render_offline_gate(alpaca)

    _render_current_position(alpaca, status)
    _render_slewing_progress(alpaca, status)

    st.divider()

    col_left, col_right = st.columns(2)
    with col_left:
        _render_manual_input(alpaca, disabled=not scope_ready)
    with col_right:
        _render_stellarium_panel(alpaca, stellarium, disabled=not scope_ready)

    st.divider()

    _render_object_search(alpaca, stellarium, disabled=not scope_ready)

    st.divider()

    _render_quick_targets(alpaca, disabled=not scope_ready)

    st.divider()

    _render_mount_controls(alpaca, status, disabled=not scope_ready)


def _render_offline_gate(alpaca) -> None:
    """Say up front that slewing cannot work, instead of failing on click."""
    bridge_up = _check_alp_reachable(alpaca)
    if bridge_up:
        st.error(
            f"\U0001f50c The seestar_alp bridge is up, but the scope is not "
            f"responding to ALPACA at `{alpaca.host}:{alpaca.port}`. Slew and "
            "mount commands will fail. Check the S50 is powered and that "
            "ALPACA is enabled in the Seestar app."
        )
    else:
        st.error(
            f"\U0001f50c The seestar_alp bridge is not reachable at "
            f"`{_alp_probe_url(alpaca)}`, and the scope is not responding at "
            f"`{alpaca.host}:{alpaca.port}`. Nothing on this page can execute "
            "until one of them comes back. Start the stack with "
            "`docker compose up -d`."
        )
