"""Main dashboard page - live telescope status + native device telemetry."""

import logging

import streamlit as st

from utils.coordinates import format_ra, format_dec
from views.live_view import render_live_view
from views.session_status import elapsed_label, mode_label, stage_label, state_label

logger = logging.getLogger(__name__)



def _refresh_interval(config) -> int:
    """Dashboard auto-refresh cadence, in seconds, clamped to something sane.

    Reads [ui] refresh_interval_seconds via config.refresh_interval. A bare
    0 or 1 would poll the scope continuously, so the floor is 2s; the ceiling
    keeps a typo out of "looks frozen" territory.
    """
    raw = getattr(config, "refresh_interval", 2) if config is not None else 2
    try:
        return max(2, min(60, int(raw)))
    except (TypeError, ValueError):
        return 2


def render_dashboard(alpaca, stellarium, config=None):
    """Render the main status dashboard."""
    from views.theme import render_page_header

    render_page_header(
        "\u2604\ufe0f Seestar S50 Dashboard",
        "Mount, camera and native scope telemetry at a glance.",
    )

    scope_online = bool(alpaca.connected_devices.get("telescope", False))
    if not scope_online:
        _render_offline_notice(alpaca)

    if scope_online:
        from views.live_view import render_snapshot_view, scope_streaming

        if scope_streaming(alpaca):
            render_live_view(alpaca, heading="Live View", max_height="42vh")
        else:
            render_snapshot_view(
                alpaca,
                heading="Live View (ALPACA capture \u00b7 no scope stream)",
            )
        st.divider()

    # Connection status row
    cols = st.columns(5)
    for i, device in enumerate(alpaca.DEVICES):
        connected = alpaca.connected_devices.get(device, False)
        cols[i].metric(
            device.title(),
            "Connected" if connected else "Disconnected",
            delta=None,
            help=f"ALPACA {device} device (DeviceNumber 0)",
        )

    st.divider()

    # Panels below read the scope, so there is nothing to show while it is
    # offline; the live-view tile above is the one thing that can still work.
    if scope_online:
        _render_scope_panels(alpaca)

    _render_stellarium_panel(alpaca, stellarium)

    # Auto-refresh controls. The cadence comes from Settings -> UI ->
    # [ui] refresh_interval_seconds. That config key has existed since the
    # start, was writable from the Settings page, and was read by nothing —
    # the label said "5s" while config.toml said 2, so moving the slider
    # changed the number on screen and nothing else.
    interval = _refresh_interval(config)
    st.divider()
    col_refresh, col_auto = st.columns([1, 3])
    with col_refresh:
        if st.button("Refresh Now", key="dash_refresh", use_container_width=True):
            st.rerun()
    with col_auto:
        auto_refresh = st.checkbox(
            f"Auto-refresh ({interval}s)",
            value=False,
            help=f"Refresh the telemetry panels every {interval} seconds. "
            "Set the interval under Settings \u2192 UI. "
            "Disabled by default to prevent flickering.",
        )

    if auto_refresh:
        # A fragment re-runs just the telemetry panels. The old time.sleep() +
        # st.rerun() blocked the whole script run, so nothing else on the page —
        # sidebar, nav, buttons — responded until the interval elapsed.
        @st.fragment(run_every=interval)
        def _auto():
            if scope_online:
                _render_scope_panels(alpaca)

        _auto()



def _render_offline_notice(alpaca) -> None:
    """One clear statement that the scope is down, instead of a wall of warnings."""
    st.error(
        "\U0001f50c **Scope offline.** No ALPACA response from "
        f"`{alpaca.host}:{alpaca.port}`, so telescope, camera, focuser, "
        "filter wheel and switch telemetry are unavailable."
    )
    with st.expander("How to bring the S50 back"):
        st.markdown(
            f"""
1. Power on the S50 and wait ~2 minutes for it to boot.
2. Confirm it is on this network: `ping {alpaca.host}`
3. Confirm ALPACA is enabled — the Seestar app turns it **off** after a
   firmware update. Check the scope's web UI on port 80.
4. Press **\u26a1 Reconnect All** in the sidebar.

If the scope's address changed, update `ip_address` in `portal/config.toml`
(the UI reads that file, not `.env`) and restart the UI container.
"""
        )


def _render_device_health(alpaca):
    """Display native Seestar device health — battery, WiFi, storage, sensors."""
    st.subheader("Device Health")
    try:
        state = alpaca.get_device_state()
        # isinstance guard: truthy error string would crash on .get()
        if not isinstance(state, dict):
            # The old text blamed seestar_alp ("may not support method_sync").
            # That is wrong, and it sent people debugging the bridge. Verified
            # live: the bridge DOES answer method_sync — with ErrorNumber 0 and
            # the failure nested inside Value.result as
            # "Error: Exceeded allotted wait time for result", because the scope
            # accepts :4700 but never replies to a request. Its one-way event
            # stream still works, so the panel below reads that instead.
            st.warning(
                "\U0001f50c **`get_device_state` timed out** — the scope answers "
                "standard ALPACA but not native JSON-RPC requests on `:4700` "
                "(the PEM/signed-verify gate). Battery, WiFi, storage and sensor "
                "fields are unavailable. The **Scope Event Stream** panel below "
                "shows what the scope does report."
            )
            _render_pi_status_fallback(alpaca)
            return

        # --- Row 1: Power & Connectivity ---
        col_batt, col_wifi, col_storage, col_temp = st.columns(4)

        # Battery
        pi = state.get("pi_status", {})
        with col_batt:
            batt_pct = pi.get("battery_capacity")
            charge = pi.get("charger_status", "Unknown")
            if batt_pct is not None:
                # Color-coded label
                if batt_pct >= 50:
                    batt_icon = "\U0001f7e2"  # green circle
                elif batt_pct >= 20:
                    batt_icon = "\U0001f7e1"  # yellow circle
                else:
                    batt_icon = "\U0001f534"  # red circle
                st.metric("Battery", f"{batt_pct}%", help=f"Charge status: {charge}")
                st.progress(batt_pct / 100)
                batt_temp = pi.get("battery_temp")
                caption_parts = [charge]
                if batt_temp is not None:
                    caption_parts.append(f"{batt_temp}\u00b0C")
                st.caption(f"{batt_icon} {' | '.join(caption_parts)}")
            else:
                st.metric("Battery", "N/A")

        # WiFi
        station = state.get("station", {})
        with col_wifi:
            sig = station.get("sig_lev")
            if sig is not None:
                # Convert dBm to approximate percentage
                # -30 dBm = excellent (100%), -90 dBm = unusable (0%)
                wifi_pct = max(0, min(100, int((sig + 90) * 100 / 60)))
                st.metric(
                    "WiFi Signal",
                    f"{sig} dBm",
                    help=f"Connected to: {station.get('ssid', 'Unknown')}",
                )
                st.progress(wifi_pct / 100)
                ssid = station.get("ssid", "Unknown")
                ip = station.get("ip", "")
                st.caption(f"{ssid} | {ip}")
            else:
                st.metric("WiFi Signal", "N/A")

        # Storage
        storage = state.get("storage", {})
        with col_storage:
            volumes = storage.get("storage_volume", [])
            if volumes:
                vol = volumes[0]
                free_mb = vol.get("free_mb", 0)
                total_mb = vol.get("total_mb", 1)
                used_pct = vol.get("used_percent", 0)
                free_gb = free_mb / 1024
                total_gb = total_mb / 1024
                st.metric("Free Storage", f"{free_gb:.1f} GB", help=f"Total: {total_gb:.1f} GB")
                st.progress(1.0 - (used_pct / 100))  # Show free as progress
                st.caption(f"{100 - used_pct}% free of {total_gb:.0f} GB")
            else:
                st.metric("Free Storage", "N/A")

        # CPU Temperature
        with col_temp:
            cpu_temp = pi.get("temp")
            if cpu_temp is not None:
                # Temperature warning thresholds
                if cpu_temp >= 70:
                    temp_icon = "\U0001f534"  # red
                elif cpu_temp >= 55:
                    temp_icon = "\U0001f7e1"  # yellow
                else:
                    temp_icon = "\U0001f7e2"  # green
                st.metric(
                    "CPU Temp",
                    f"{cpu_temp:.1f}\u00b0C",
                    help="Seestar processor temperature. >70\u00b0C may cause throttling.",
                )
                is_over = pi.get("is_overtemp", False)
                st.caption(f"{temp_icon} {'OVERTEMP!' if is_over else 'Normal'}")
            else:
                st.metric("CPU Temp", "N/A")

        # --- Row 2: Sensors & Device Info ---
        col_balance, col_compass, col_mount, col_info = st.columns(4)

        # Balance sensor
        balance = state.get("balance_sensor", {})
        with col_balance:
            bdata = balance.get("data", {})
            angle = bdata.get("angle")
            if angle is not None:
                if angle <= 5:
                    lvl_icon = "\U0001f7e2"
                elif angle <= 15:
                    lvl_icon = "\U0001f7e1"
                else:
                    lvl_icon = "\U0001f534"
                st.metric(
                    "Tilt Angle",
                    f"{angle:.1f}\u00b0",
                    help="Leveling sensor. <5\u00b0 is good for equatorial mode.",
                )
                st.caption(f"{lvl_icon} {'Level' if angle <= 5 else 'Tilted'}")
            else:
                st.metric("Tilt Angle", "N/A")

        # Compass
        compass = state.get("compass_sensor", {})
        with col_compass:
            cdata = compass.get("data", {})
            direction = cdata.get("direction")
            if direction is not None:
                # Cardinal direction
                cardinals = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
                idx = int((direction + 22.5) / 45) % 8
                cardinal = cardinals[idx]
                st.metric(
                    "Compass",
                    f"{direction:.1f}\u00b0 {cardinal}",
                    help="Magnetic heading from the internal compass sensor",
                )
            else:
                st.metric("Compass", "N/A")

        # Mount info
        mount = state.get("mount", {})
        with col_mount:
            equ = mount.get("equ_mode", False)
            closed = mount.get("close", False)
            mode = "Equatorial" if equ else "Alt-Az"
            arm = "Closed" if closed else "Open"
            st.metric(
                "Mount Mode",
                mode,
                help="Equatorial mode enables better tracking for long exposures",
            )
            st.caption(f"Arm: {arm} | Tracking: {'ON' if mount.get('tracking') else 'OFF'}")

        # Device info
        device = state.get("device", {})
        setting = state.get("setting", {})
        with col_info:
            fw = device.get("firmware_ver_string", "Unknown")
            model = device.get("product_model", "Seestar")
            focal = setting.get("focal_pos", "N/A")
            st.metric("Firmware", f"v{fw}", help=f"{model} | SN: {device.get('sn', 'N/A')}")
            st.caption(
                f"Focal: {focal} | f/{device.get('fnumber', '?')} {device.get('focal_len', '?')}mm"
            )

    except Exception as e:
        logger.error(f"Device health error: {e}")
        st.warning(f"Could not load device telemetry: {e}")




def _render_pi_status_fallback(alpaca) -> None:
    """Show what the event stream can still give when get_device_state fails."""
    events = alpaca.get_event_state()
    if not events:
        return
    pi = events.get("PiStatus") or {}
    if pi.get("temp") is None:
        return
    st.metric(
        "Pi Temperature (from event stream)",
        f"{pi['temp']:.1f}\u00b0C",
        help="Reported by the scope's unsolicited PiStatus event — the only "
        "device-health field reachable without the native request channel.",
    )


def _render_event_stream(alpaca) -> None:
    """The scope's own reported event history, via seestar_alp's event buffer.

    This panel exists because get_device_state()/get_view_state() never answer —
    the native :4700 request channel is gated — while the scope's one-way event
    stream *does* arrive and the bridge keeps it. Nobody was reading it. It is
    the only scope-side operational history available without the PEM.
    """
    st.subheader("Scope Event Stream")
    events = alpaca.get_event_state()
    if not events:
        st.info(
            "No events buffered yet. Events arrive from the scope's one-way "
            "status stream, so they appear after a few seconds of connection."
        )
        return

    uptime = None
    pi = events.get("PiStatus") or {}
    if pi.get("Timestamp"):
        try:
            uptime = float(pi["Timestamp"]) / 60.0
        except (TypeError, ValueError):
            uptime = None

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Pi Temp", f"{pi['temp']:.1f}\u00b0C" if pi.get("temp") is not None else "—",
                  help="Reported by the scope's own PiStatus event, not the ALPACA camera.")
    with c2:
        st.metric("Scope Uptime", f"{uptime:.0f} min" if uptime is not None else "—")

    track = events.get("ScopeTrack") or {}
    with c3:
        st.metric(
            "Tracking",
            (track.get("state") or "—").title(),
            delta=track.get("error") or None,
            help="The scope's own tracking report, including any error it hit.",
        )
    sched = events.get("scheduler") or {}
    with c4:
        st.metric("Scheduler", (sched.get("state") or "—").title())

    mount = events.get("mount") or {}
    if mount:
        equ = mount.get("equ_mode")
        st.caption(
            f"Mount: {'Equatorial' if equ else 'Alt-Az' if equ is False else 'mode unknown'}"
            f"{' (confirmed)' if mount.get('equ_mode_confirmed') else ''}"
        )

    # Completed operations, newest first, so the last thing the scope did is visible.
    st.markdown("**Recent scope-reported operations**")
    rows = []
    labels = {
        "ScopeGoto": "GoTo",
        "ScopeHome": "Home",
        "Imaging": "Imaging",
        "Exposure": "Exposure",
        "PlateSolve": "Plate solve",
        "Annotate": "Annotation",
    }
    for key, label in labels.items():
        ev = events.get(key)
        if not isinstance(ev, dict) or "state" not in ev:
            continue
        detail = ev.get("error")
        if not detail and ev.get("exp_ms") is not None:
            detail = f"{ev['exp_ms']:.0f} ms"
        if not detail and ev.get("lapse_ms") is not None:
            detail = f"{ev['lapse_ms'] / 1000:.1f} s"
        rows.append(
            {
                "Operation": label,
                "State": ev.get("state", "?"),
                "Detail": detail or "—",
                "Scope time": f"{float(ev['Timestamp']) / 60:.0f} min up"
                if ev.get("Timestamp")
                else "—",
            }
        )
    if rows:
        st.dataframe(rows, use_container_width=True, hide_index=True)
    else:
        st.caption("No completed operations reported yet.")


def _render_view_state(alpaca):
    """Display current imaging/view state from native Seestar API."""
    st.subheader("Session Status")
    try:
        view_data = alpaca.get_view_state()
        if not isinstance(view_data, dict):
            st.info("No active view state")
            return

        view = view_data.get("View", {})
        if not view:
            st.info("Idle \u2014 no active session")
            return

        state = view.get("state", "idle")
        mode = view.get("mode", "unknown")
        stage = view.get("stage", "unknown")
        target = view.get("target_name", "unknown")
        gain = view.get("gain")
        lp_filter = view.get("lp_filter", False)

        col_state, col_mode, col_stage, col_target = st.columns(4)

        with col_state:
            st.metric(
                "State",
                state_label(state),
                help="Working = the scope is actively imaging",
            )

        with col_mode:
            st.metric("Mode", mode_label(mode), help=f"Raw mode: {mode}")

        with col_stage:
            st.metric("Stage", stage_label(stage), help=f"Raw stage: {stage}")

        with col_target:
            st.metric(
                "Target",
                target if target != "unknown" else "Manual",
                help="Named target from catalog or 'Manual' for custom coordinates",
            )

        # Extra detail row
        col_gain, col_filter, col_fps, col_elapsed = st.columns(4)

        with col_gain:
            if gain is not None:
                st.metric("Session Gain", gain)

        with col_filter:
            st.metric("LP Filter", "ON" if lp_filter else "OFF", help="Light pollution filter")

        with col_fps:
            # FPS lives in the sub-dict named after the active stage.
            stage_data = view.get(stage)
            fps = stage_data.get("fps") if isinstance(stage_data, dict) else None
            if fps is not None:
                st.metric("FPS", f"{fps:.1f}")

        with col_elapsed:
            elapsed = elapsed_label(view.get("lapse_ms", 0))
            if elapsed:
                st.metric("Elapsed", elapsed)

    except Exception as e:
        logger.error(f"View state error: {e}")
        st.info("View state unavailable")


def _render_scope_panels(alpaca):
    """Mount, camera/sensors, native health, and view state."""

    # Telescope status and Camera/Sensors side by side
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Mount")
        try:
            status = alpaca.get_telescope_status()
            if status["ra"] is not None:
                st.metric(
                    "Right Ascension",
                    format_ra(status["ra"]),
                    help="Current RA in J2000 epoch (hours, minutes, seconds)",
                )
                st.metric(
                    "Declination",
                    format_dec(status["dec"]),
                    help="Current Dec in J2000 epoch (degrees, arcmin, arcsec)",
                )
                st.metric(
                    "Tracking",
                    "ON" if status["tracking"] else "OFF",
                    help="Sidereal tracking compensates for Earth's rotation",
                )

                status_text = []
                if status["slewing"]:
                    status_text.append("SLEWING")
                if status["at_home"]:
                    status_text.append("HOME")
                if status["at_park"]:
                    status_text.append("PARKED")
                st.metric(
                    "Status",
                    " | ".join(status_text) if status_text else "Ready",
                    help="Ready = idle, SLEWING = moving to target, PARKED = safe position",
                )
            else:
                st.warning("Telescope not responding")
        except Exception as e:
            st.error(f"Could not read telescope status: {e}")

    with col2:
        st.subheader("Camera & Sensors")
        try:
            cam = alpaca.get_camera_status()
            st.metric(
                "Camera State", cam["state"], help="Idle, Exposing, Reading, Download, or Error"
            )
            st.metric(
                "Gain",
                cam["gain"],
                help="Sony IMX462 sensor gain (0\u2013400). Higher = brighter but noisier",
            )
        except Exception as e:
            st.error(f"Camera status error: {e}")

        try:
            focus = alpaca.get_focuser_status()
            st.metric(
                "Focuser Position",
                focus["position"],
                help="Relative focuser step position (lower = closer to sensor)",
            )
            temp = focus["temperature"]
            temp_str = (
                f"{temp:.1f}\u00b0C / {temp * 9 / 5 + 32:.1f}\u00b0F" if temp is not None else "N/A"
            )
            st.metric(
                "Temperature",
                temp_str,
                help="Focuser/sensor temperature \u2014 affects focus drift over time",
            )
        except Exception as e:
            st.error(f"Focuser status error: {e}")

        try:
            filter_names = alpaca.get_filter_names()
            filter_pos = alpaca.get_filter_position()
            current_filter = (
                filter_names[filter_pos]
                if filter_names and filter_pos is not None and filter_pos < len(filter_names)
                else "Unknown"
            )
            st.metric(
                "Filter",
                current_filter,
                help="Dark = no filter, IR = infrared cut, LP = light pollution",
            )
        except Exception as e:
            st.error(f"Filter wheel error: {e}")

        try:
            dew = alpaca.get_dew_heater()
            st.metric(
                "Dew Heater",
                "ON" if dew else "OFF",
                help="Prevents condensation on the lens in humid conditions",
            )
        except Exception as e:
            st.error(f"Dew heater error: {e}")

    # --- Native Device Telemetry ---
    st.divider()
    _render_device_health(alpaca)

    # --- Scope event stream (works where get_device_state does not) ---
    st.divider()
    _render_event_stream(alpaca)

    # --- View State ---
    st.divider()
    _render_view_state(alpaca)


def _render_stellarium_panel(alpaca, stellarium):
    """Stellarium is independent of the scope: it works while the S50 is off."""

    # Stellarium connection status
    st.divider()
    st.subheader("Stellarium")
    if stellarium.is_available():
        obj = stellarium.get_selected_object()
        if obj:
            st.success(f"Selected: **{obj.name}** ({obj.object_type}) in {obj.constellation}")
            st.write(
                f"RA: {format_ra(obj.ra_j2000_hours)} | "
                f"Dec: {format_dec(obj.dec_j2000_degrees)} | "
                f"Alt: {obj.altitude:.1f}\u00b0 | Mag: {obj.magnitude:.1f}"
            )
            if obj.above_horizon:
                if st.button(
                    "Slew to Selected Object",
                    type="primary",
                    help="Send a GoTo command to slew the telescope to this object",
                ):
                    resp = alpaca.slew_to(obj.ra_j2000_hours, obj.dec_j2000_degrees)
                    if resp.success:
                        st.session_state["slewing_target"] = obj.name
                    else:
                        st.error(f"Slew failed: {resp.error_message}")
            else:
                st.warning(f"{obj.name} is below the horizon")
        else:
            st.info("No object selected in Stellarium. Click on something in the sky map.")
    else:
        st.warning(
            f"Stellarium Remote Control not reachable at {stellarium.base_url}. "
            "Enable it in Stellarium: Configuration → Plugins → Remote Control → "
            "Configure → Start server. "
            "If Stellarium runs on a different machine than the portal, set "
            "STELLARIUM_HOST=<ip> in your .env file."
        )