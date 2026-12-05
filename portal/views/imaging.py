"""Camera control, live view stream, and stacking controls page."""

import logging
import os
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path

import requests
import streamlit as st
from PIL import Image

from clients.seestar_observer import SeestarObserverError
from clients.sessions_client import SessionsClient
from utils.image_processing import alpaca_imagearray_to_image, save_image
from views.imaging_stacked import render_stacked_image_panel
from views.live_view import render_live_view as _render_live_view
from views.session_status import mode_label, stage_label, state_label

logger = logging.getLogger(__name__)

BACKEND_URL = os.environ.get("BACKEND_URL", "http://seestar-portal-backend:8503")

try:
    from backend.config import settings as _backend_settings

    BACKEND_PORT = _backend_settings.port  # sourced from config.py / .env
except Exception:
    BACKEND_PORT = 8503




def _live_mode(alpaca) -> str:
    """Which live-view implementation to use.

    The seestar_alp MJPEG stream needs the scope's native view mode, started
    over the :4700 JSON-RPC channel. When that channel is unresponsive the
    stream serves a black placeholder and the page looks broken even though the
    portal is behaving. ALPACA capture still works in that state, so fall back
    to it instead of showing nothing.
    """
    from views.live_view import scope_streaming

    if scope_streaming(alpaca):
        return "stream"
    st.session_state["live_view_reason"] = (
        "The scope is not pushing frames to :4800 \u2014 its native view channel "
        "is not answering \u2014 so the MJPEG stream would only be a black "
        "placeholder. Showing ALPACA captures instead."
    )
    return "snapshot"


# --- Session Status ---


def _render_session_status(alpaca):
    """Show live stacking/view state with optional auto-poll."""
    st.subheader("Session Status")

    col_btn, col_auto = st.columns([1, 3])
    with col_btn:
        st.button("Update Status", key="btn_update_status", use_container_width=True)
    with col_auto:
        auto_poll = st.checkbox(
            "Auto-poll (5s)",
            key="auto_poll_status",
            help="Automatically refresh status every 5 seconds. "
            "Does NOT interrupt the live stream.",
        )

    view_data = alpaca.get_view_state()
    if not view_data or not isinstance(view_data, dict):
        st.info("No view state available - Seestar may not be connected")
        return None, False

    view = view_data.get("View", view_data)
    if not isinstance(view, dict):
        st.info("View state unavailable")
        return None, False
    state = view.get("state", "idle")
    mode = view.get("mode", "unknown")
    stage = view.get("stage", "unknown")
    target = view.get("target_name", "")
    gain = view.get("gain")
    lp_filter = view.get("lp_filter", False)
    is_stacking = stage == "Stack"

    # Get FPS and elapsed from stage-specific data
    # isinstance guards: the scope returns plain error strings here on
    # firmware that rejects method_sync, and .get() on a str is a TypeError.
    stage_data = view.get(stage)
    fps = stage_data.get("fps") if isinstance(stage_data, dict) else None
    lapse_ms = view.get("lapse_ms", 0)
    elapsed_min = lapse_ms / 60000 if isinstance(lapse_ms, (int, float)) else 0

    # Frame count from Stack sub-dict
    stack_data = view.get("Stack")
    frame_count = stack_data.get("count", 0) if isinstance(stack_data, dict) else 0

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    with c1:
        st.metric("State", state_label(state))
    with c2:
        st.metric("Mode", mode_label(mode))
    with c3:
        st.metric("Stage", stage_label(stage))
    with c4:
        st.metric("Gain", gain if gain is not None else "N/A")
    with c5:
        st.metric("LP Filter", "ON" if lp_filter else "OFF")
    with c6:
        if fps is not None:
            st.metric("FPS", f"{fps:.1f}")
        else:
            st.metric("FPS", "N/A")

    # Second row: elapsed, frames, target
    if is_stacking or elapsed_min > 0:
        c7, c8, c9 = st.columns(3)
        with c7:
            st.metric("Elapsed", f"{elapsed_min:.1f}m")
        with c8:
            st.metric("Frames", frame_count)
        with c9:
            st.metric("Target", target if target else "Manual")

    if auto_poll:
        time.sleep(5)
        st.rerun()

    return view, is_stacking


# --- Live Stack Panel ---


def _render_live_stack_panel():
    """Live stack progress panel — metrics update via WebSocket without page reruns.

    Embeds an inline JS WebSocket listener that updates DOM elements directly.
    """
    st.subheader("Live Stack Progress")

    st.html(f"""
    <div id="lsp-container" style="background:#0d1117;border:1px solid #30363d;
                                   border-radius:8px;padding:20px;margin:4px 0;">
        <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:16px;
                    text-align:center;font-family:monospace;">
            <div>
                <div style="color:#8b949e;font-size:0.7em;text-transform:uppercase;
                             letter-spacing:0.08em;margin-bottom:4px;">Frames</div>
                <div id="lsp-frames"
                     style="color:#3fb950;font-size:2em;font-weight:700;">0</div>
            </div>
            <div>
                <div style="color:#8b949e;font-size:0.7em;text-transform:uppercase;
                             letter-spacing:0.08em;margin-bottom:4px;">SNR Gain</div>
                <div id="lsp-snr"
                     style="color:#58a6ff;font-size:2em;font-weight:700;">1.0x</div>
            </div>
            <div>
                <div style="color:#8b949e;font-size:0.7em;text-transform:uppercase;
                             letter-spacing:0.08em;margin-bottom:4px;">Elapsed</div>
                <div id="lsp-elapsed"
                     style="color:#d29922;font-size:2em;font-weight:700;">0m 0s</div>
            </div>
            <div>
                <div style="color:#8b949e;font-size:0.7em;text-transform:uppercase;
                             letter-spacing:0.08em;margin-bottom:4px;">Target</div>
                <div id="lsp-target"
                     style="color:#bc8cff;font-size:1.3em;font-weight:700;">—</div>
            </div>
        </div>
        <div id="lsp-status"
             style="color:#484f58;font-size:0.7em;text-align:right;margin-top:12px;">
            Connecting to status stream…
        </div>
    </div>

    <script>
    (function() {{
        var PORT = {BACKEND_PORT};
        var wsUrl = 'ws://' + window.location.hostname + ':' + PORT + '/api/status/ws';
        var restUrl = 'http://' + window.location.hostname + ':' + PORT + '/api/status/live-stack';
        var ws = null;
        var retryDelay = 1000;

        function fmtElapsed(s) {{
            return Math.floor(s / 60) + 'm ' + Math.floor(s % 60) + 's';
        }}

        function updateUI(data) {{
            var framesEl = document.getElementById('lsp-frames');
            if (!framesEl) return;  // DOM not ready / Streamlit rerender
            var fc = data.frame_count || 0;
            framesEl.textContent = fc;
            document.getElementById('lsp-snr').textContent =
                data.snr_estimate ? data.snr_estimate.toFixed(1) + 'x' : '1.0x';
            document.getElementById('lsp-elapsed').textContent =
                data.elapsed_s ? fmtElapsed(data.elapsed_s) : '0m 0s';
            document.getElementById('lsp-target').textContent = data.target || '—';
            var el = document.getElementById('lsp-status');
            el.textContent = '● Live  ' + new Date().toLocaleTimeString();
            el.style.color = '#3fb950';
        }}

        function setStatus(msg, color) {{
            var el = document.getElementById('lsp-status');
            if (el) {{ el.textContent = msg; el.style.color = color || '#484f58'; }}
        }}

        function connect() {{
            ws = new WebSocket(wsUrl);
            ws.onopen = function() {{
                setStatus('Connected', '#58a6ff');
                retryDelay = 1000;
            }};
            ws.onmessage = function(e) {{
                try {{
                    var msg = JSON.parse(e.data);
                    if (msg.type === 'stack_progress' && msg.data) {{
                        updateUI(msg.data);
                    }}
                }} catch(err) {{
                    console.error('[lsp] onmessage error:', err);
                }}
            }};
            var hadError = false;
            ws.onerror = function() {{
                hadError = true;
            }};
            ws.onclose = function() {{
                setStatus(hadError ? 'Stream error — reconnecting…' : 'Reconnecting…', '#d29922');
                hadError = false;
                setTimeout(connect, Math.min(retryDelay, 30000));
                retryDelay = Math.min(retryDelay * 2, 30000);
            }};
        }}

        // Fetch last known state immediately for reconnect recovery
        fetch(restUrl)
            .then(function(r) {{ return r.json(); }})
            .then(function(d) {{ if (d.state && d.state.frame_count) updateUI(d.state); }})
            .catch(function(err) {{ console.warn('[lsp] pre-fetch failed:', err); }});

        connect();
    }})();
    </script>
    """)


# --- Stacking Controls ---


def _render_stacking_controls(alpaca, view, is_stacking):
    """Gain and LP filter, plus start/stop/restart buttons."""
    st.subheader("Stacking Controls")

    current_gain = view.get("gain", 80) if view else 80

    # There is deliberately no stack-exposure control here. The page used to
    # render an "Exposure (ms)" number input that nothing ever read: stacking
    # starts via iscope_start_stack and the only control the bridge sends is
    # set_control_value(["gain", ...]). Seestar stacks a continuous feed rather
    # than taking timed frames, so the value was not just unwired — the concept
    # does not apply. Timed exposure lives in Single Frame Capture below, where
    # start_exposure() actually uses it.
    col_gain, col_lp = st.columns(2)
    with col_gain:
        gain = st.slider("Stack Gain", 0, 400, value=int(current_gain), step=1, key="stack_gain")
    with col_lp:
        lp_on = view.get("lp_filter", False) if view else False
        lp_filter = st.checkbox("LP Filter", value=lp_on, key="stack_lp")

    scope_ready = bool(alpaca.connected_devices.get("camera"))
    if not scope_ready:
        st.caption(
            "\u26d4 Stacking needs a live camera connection. Reconnect the "
            "scope from the sidebar to enable these controls."
        )

    col_start, col_stop, col_restart = st.columns(3)
    with col_start:
        if st.button(
            "Start Stack",
            type="primary",
            disabled=is_stacking or not scope_ready,
            use_container_width=True,
            key="btn_start_stack",
            help="Begin a new stacking session at the current gain",
        ):
            with st.spinner("Starting stack..."):
                try:
                    gain_applied = alpaca.observer.start_stack(restart=False, gain=gain)
                    if not gain_applied:
                        st.warning("Stack started — gain update failed; using prior scope gain.")
                    if lp_filter != lp_on:
                        alpaca.observer.set_stack_lp_filter(lp_filter)
                except (SeestarObserverError, OSError, ValueError) as exc:
                    st.error(f"Start Stack failed: {exc}")
                    st.rerun()
            # Auto-create session when stacking starts
            if st.session_state.get("active_session_id") is None:
                _sc = SessionsClient()
                target = st.session_state.get("slewing_target", "Unknown")
                session = _sc.start_session(target_name=target)
                if session:
                    st.session_state["active_session_id"] = session["id"]
                    logger.info(f"Session {session['id']} started for {target}")
                else:
                    st.warning(
                        "Session history unavailable — backend not reachable; imaging continues without logging"
                    )
                    logger.warning(f"Could not start session for {target}: backend unreachable")
            st.rerun()
    with col_stop:
        if st.button(
            "Stop Stack",
            disabled=not is_stacking or not scope_ready,
            use_container_width=True,
            key="btn_stop_stack",
            help="Stop the active stacking session",
        ):
            with st.spinner("Stopping..."):
                try:
                    alpaca.observer.stop_stack()
                except (SeestarObserverError, OSError, ValueError) as exc:
                    st.error(f"Stop Stack failed: {exc}")
                    st.rerun()
                else:
                    # Only runs if stop_stack() succeeded — session cleanup is safe here
                    sid = st.session_state.get("active_session_id")
                    if sid is not None:
                        _sc = SessionsClient()
                        result = _sc.end_session(sid)
                        if result is None:
                            st.warning(
                                f"Session {sid} could not be closed in history — backend unreachable"
                            )
                            logger.warning(
                                f"Session {sid} end_session failed; session may appear open in history"
                            )
                        else:
                            logger.info(f"Session {sid} ended")
                        st.session_state["active_session_id"] = None
            st.rerun()
    with col_restart:
        if st.button(
            "Restart Stack",
            use_container_width=True,
            disabled=not scope_ready,
            key="btn_restart_stack",
            help="Stop the current stack (if any) and start a fresh one",
        ):
            with st.spinner("Restarting stack..."):
                try:
                    alpaca.observer.stop_stack()
                    time.sleep(1)
                    alpaca.observer.start_stack(restart=True, gain=gain)
                    if lp_filter != lp_on:
                        alpaca.observer.set_stack_lp_filter(lp_filter)
                except (SeestarObserverError, OSError, ValueError) as exc:
                    st.error(f"Restart Stack failed: {exc}")
                    st.rerun()
            st.rerun()

    # Apply gain change if user adjusted slider while stacking
    if is_stacking:
        if st.button(
            "Apply Gain",
            key="btn_apply_stack_gain",
            help="Send current slider value to the Seestar without restarting",
        ):
            try:
                alpaca.observer.set_stack_gain(gain)
                st.success(f"Gain set to {gain}")
            except (SeestarObserverError, OSError, ValueError) as exc:
                st.error(f"Apply Gain failed: {exc}")

    # Reject & Restart — discard contaminated sub-stack and start fresh
    if is_stacking:
        st.divider()
        col_rej, col_rej_help = st.columns([1, 3])
        with col_rej:
            if st.button(
                "Reject & Restart",
                type="secondary",
                use_container_width=True,
                key="btn_reject_frame",
                help="Discard current sub-stack and restart fresh from zero.",
            ):
                with st.spinner("Restarting stack…"):
                    try:
                        alpaca.observer.stop_stack()
                        time.sleep(1)
                        alpaca.observer.start_stack(restart=True, gain=gain)
                        if lp_filter != lp_on:
                            alpaca.observer.set_stack_lp_filter(lp_filter)
                        st.success("Stack restarted — accumulating fresh frames from this point.")
                    except (SeestarObserverError, OSError, ValueError) as exc:
                        st.error(f"Reject & Restart failed: {exc}")
                st.rerun()
        with col_rej_help:
            st.caption(
                "Use when clouds or an aircraft contaminate the current sub-stack. "
                "This discards accumulated data and starts counting from frame 1 again."
            )


# --- Stack Settings (Expander) ---


def _render_stack_settings(alpaca):
    """Expandable panel for stack processing options and dither."""
    with st.expander("Stack Settings", expanded=False):
        # Fetch current settings
        dev_state = alpaca.get_device_state()
        settings = dev_state.get("setting", {}) if dev_state else {}
        stack_cfg = settings.get("stack", {})
        dither_cfg = settings.get("stack_dither", {})

        st.caption("Processing Options")
        c1, c2, c3 = st.columns(3)
        with c1:
            dbe = st.checkbox(
                "DBE (Background Extraction)", value=stack_cfg.get("dbe", True), key="opt_dbe"
            )
            star_corr = st.checkbox(
                "Star Correction", value=stack_cfg.get("star_correction", True), key="opt_star_corr"
            )
        with c2:
            airplane = st.checkbox(
                "Airplane Removal",
                value=stack_cfg.get("airplane_line_removal", False),
                key="opt_airplane",
            )
            drizzle = st.checkbox(
                "Drizzle 2x", value=stack_cfg.get("drizzle2x", False), key="opt_drizzle"
            )
        with c3:
            save_ok = st.checkbox(
                "Save OK Frames",
                value=stack_cfg.get("save_discrete_ok_frame", True),
                key="opt_save_ok",
            )
            save_all = st.checkbox(
                "Save All Frames",
                value=stack_cfg.get("save_discrete_frame", False),
                key="opt_save_all",
            )

        st.caption("Dither Settings")
        cd1, cd2, cd3 = st.columns(3)
        with cd1:
            dither_en = st.checkbox(
                "Enable Dither", value=dither_cfg.get("enable", True), key="opt_dither_en"
            )
        with cd2:
            dither_pix = st.number_input(
                "Dither Pixels",
                min_value=10,
                max_value=500,
                value=dither_cfg.get("pix", 100),
                step=10,
                key="opt_dither_pix",
            )
        with cd3:
            dither_int = st.number_input(
                "Dither Interval",
                min_value=1,
                max_value=50,
                value=dither_cfg.get("interval", 5),
                step=1,
                key="opt_dither_int",
            )

        if st.button("Apply Settings", use_container_width=True, key="btn_apply_settings"):
            with st.spinner("Applying..."):
                alpaca.set_stack_setting("dbe", dbe)
                alpaca.set_stack_setting("star_correction", star_corr)
                alpaca.set_stack_setting("airplane_line_removal", airplane)
                alpaca.set_stack_setting("drizzle2x", drizzle)
                alpaca.set_stack_setting("save_discrete_ok_frame", save_ok)
                alpaca.set_stack_setting("save_discrete_frame", save_all)
                alpaca.set_stack_dither(dither_en, dither_pix, dither_int)
            st.success("Stack settings applied")


# --- Camera Status (existing) ---

CAMERA_STATES = {
    0: "Idle",
    1: "Waiting",
    2: "Exposing",
    3: "Reading",
    4: "Download",
    5: "Error",
}


def _render_camera_status(alpaca):
    """Show current camera state and settings."""
    try:
        cam = alpaca.get_camera_status()
        state_code = cam.get("state_code")
        state_text = cam.get("state", "Unknown")
        gain = cam.get("gain")

        col_state, col_gain, col_filter = st.columns(3)
        with col_state:
            st.metric(
                "Camera State",
                state_text,
                help="Idle = ready, Exposing = capturing light, "
                "Reading = transferring from sensor, Error = problem detected",
            )
        with col_gain:
            st.metric(
                "Current Gain",
                gain if gain is not None else "N/A",
                help="Sony IMX462 sensor gain (0-400). Higher = brighter but noisier.",
            )
        with col_filter:
            try:
                names = alpaca.get_filter_names()
                pos = alpaca.get_filter_position()
                current = (
                    names[pos] if names and pos is not None and pos < len(names) else "Unknown"
                )
            except Exception as exc:
                logger.debug("Filter status unavailable: %s", exc)
                current = "N/A"
            st.metric(
                "Filter",
                current,
                help="Active filter: Dark = no filter, IR = infrared cut, LP = light pollution",
            )

        return state_code
    except Exception as e:
        st.error(f"Camera status error: {e}")
        return None


# --- Single Frame Capture (existing) ---


def _render_exposure_controls(alpaca, config=None):
    """Exposure time, gain, and filter controls."""
    st.subheader("Exposure Settings")
    st.caption("Adjust exposure time, sensor gain, and filter.")

    # Settings -> Imaging Defaults used to be decoration: [imaging]
    # default_gain and default_exposure_seconds each have a config_loader
    # property, and neither was referenced outside settings.py. Exposure fell
    # back to a literal 10.0 and gain fell back to nothing at all, so the
    # slider sat at its minimum (0) whenever the camera reported no gain.
    # Hardware remains the first choice when it answers; config is now the
    # fallback instead of a magic number.
    cfg_gain = getattr(config, "default_gain", 80) if config is not None else 80
    cfg_exp = getattr(config, "default_exposure", 10.0) if config is not None else 10.0

    if "gain_slider" not in st.session_state:
        try:
            cam = alpaca.get_camera_status()
            hw_gain = cam.get("gain")
            st.session_state["gain_slider"] = (
                int(hw_gain) if hw_gain is not None else int(cfg_gain)
            )
        except Exception:
            st.session_state["gain_slider"] = int(cfg_gain)

    if "img_exposure" not in st.session_state:
        st.session_state["img_exposure"] = float(cfg_exp)

    try:
        filter_names = alpaca.get_filter_names()
    except Exception:
        filter_names = ["Dark", "IR", "LP"]

    try:
        hw_filter_pos = alpaca.get_filter_position()
        if hw_filter_pos is not None and "filter_select" not in st.session_state:
            st.session_state["filter_select"] = int(hw_filter_pos)
    except Exception:
        pass

    col_exp, col_gain, col_filter = st.columns(3)

    with col_exp:
        exposure = st.number_input(
            "Exposure (seconds)",
            min_value=0.001,
            max_value=2000.0,
            value=float(st.session_state.get("img_exposure", 10.0)),
            step=1.0,
            format="%.3f",
            key="exposure_input",
        )
        st.session_state["img_exposure"] = exposure

    with col_gain:
        gain = st.slider("Gain", min_value=0, max_value=400, step=1, key="gain_slider")
        if st.button("Set Gain", key="apply_gain", use_container_width=True):
            resp = alpaca.set_gain(gain)
            if resp.success:
                st.rerun()
            else:
                st.error(f"Set gain failed: {resp.error_message}")

    with col_filter:
        filter_choice = st.selectbox(
            "Filter",
            options=list(range(len(filter_names))),
            format_func=lambda i: filter_names[i] if i < len(filter_names) else f"Filter {i}",
            key="filter_select",
        )
        if st.button("Set Filter", key="apply_filter", use_container_width=True):
            resp = alpaca.set_filter(filter_choice)
            if resp.success:
                st.rerun()
            else:
                st.error(f"Set filter failed: {resp.error_message}")

    return exposure, gain


def _render_capture_controls(alpaca, exposure):
    """Capture, Abort, and Loop mode controls."""
    st.subheader("Capture")

    col_cap, col_abort, col_loop = st.columns([2, 1, 2])

    with col_cap:
        if st.button("Capture", type="primary", use_container_width=True, key="btn_capture"):
            resp = alpaca.start_exposure(exposure, light=True)
            if resp.success:
                # Invalidate any previously-captured frame so the new exposure
                # downloads cleanly instead of re-showing the stale preview.
                st.session_state.pop("last_image", None)
                st.session_state.pop("enhanced_image", None)
                st.session_state.pop("enhance_params_key", None)
                st.session_state["exposing"] = True
                st.session_state["exposure_start"] = time.time()
                st.session_state["exposure_duration"] = exposure
                st.rerun()
            else:
                st.error(f"Capture failed: {resp.error_message}")

    with col_abort:
        if st.button("Abort", use_container_width=True, key="btn_abort"):
            resp = alpaca.abort_exposure()
            if resp.success:
                st.session_state["exposing"] = False
                st.warning("Exposure aborted")
            else:
                st.error(f"Abort failed: {resp.error_message}")

    with col_loop:
        loop_enabled = st.checkbox("Loop Mode", key="loop_mode")
        if loop_enabled:
            frame_count = st.number_input(
                "Frames",
                min_value=1,
                max_value=999,
                value=st.session_state.get("loop_frames", 10),
                step=1,
                key="frame_count_input",
            )
            st.session_state["loop_frames"] = frame_count
            completed = st.session_state.get("loop_completed", 0)
            st.caption(f"Completed: {completed} / {frame_count}")


def _poll_exposure(alpaca):
    """Poll camera state during exposure and show progress."""
    if not st.session_state.get("exposing"):
        return

    try:
        cam = alpaca.get_camera_status()
        state_code = cam.get("state_code")
        state_text = cam.get("state", "Unknown")
    except Exception as exc:
        logger.debug("Camera poll failed during exposure: %s", exc)
        st.warning("Camera connection lost during exposure — retrying...")
        time.sleep(1)
        st.rerun()
        return

    duration = st.session_state.get("exposure_duration", 10)
    elapsed = time.time() - st.session_state.get("exposure_start", time.time())

    if state_code == 2:  # Exposing
        progress = min(elapsed / max(duration, 0.001), 0.99)
        remaining = max(duration - elapsed, 0)
        st.progress(progress, text=f"Exposing... {remaining:.1f}s remaining")
        time.sleep(1)
        st.rerun()
    elif state_code in (1, 3, 4):  # Waiting, Reading, Download
        st.info(f"Camera: {state_text}")
        time.sleep(0.5)
        st.rerun()
    elif state_code == 0:  # Idle - check if image ready
        if alpaca.is_image_ready():
            st.session_state["exposing"] = False
            st.session_state["image_ready"] = True
            st.rerun()
        else:
            time.sleep(0.5)
            st.rerun()
    elif state_code == 5:  # Error
        st.session_state["exposing"] = False
        st.error("Camera reported an error during exposure")


def _check_postprocessing_health() -> bool:
    """Probe the FastAPI postprocessing endpoint."""
    try:
        return requests.get(f"{BACKEND_URL}/api/postprocessing/health", timeout=2).ok
    except requests.exceptions.ConnectionError as exc:
        logger.debug("Postprocessing health check: connection refused: %s", exc)
        return False
    except requests.exceptions.Timeout:
        logger.debug("Postprocessing health check: timed out after 2s")
        return False
    except Exception as exc:
        logger.debug("Postprocessing health check failed: %s", exc)
        return False


def _render_enhancement_panel(image):
    """Render PixInsight-style controls and return the enhanced PIL image."""
    from utils.image_enhancement import (
        ENHANCEMENT_PRESETS,
        STRETCH_LABELS,
        detect_stars,
        draw_star_overlay,
        run_pipeline,
    )

    st.subheader("Image Enhancement")
    st.caption("Apply PixInsight-style processing. Each step is optional and applied in order.")

    preset_names = list(ENHANCEMENT_PRESETS.keys())
    preset_choice = st.selectbox(
        "Preset",
        preset_names,
        index=0,
        key="enhance_preset",
        help="Quick-apply common combinations. Choose 'Custom' for full manual control.",
    )

    preset = ENHANCEMENT_PRESETS.get(preset_choice)
    is_custom = preset is None

    stretch_keys = list(STRETCH_LABELS.keys())
    if not is_custom and preset:
        default_stretch_idx = stretch_keys.index(preset.get("stretch", "none"))
    else:
        default_stretch_idx = (
            stretch_keys.index(st.session_state.get("enhance_stretch", "stf"))
            if st.session_state.get("enhance_stretch") in stretch_keys
            else 2
        )

    stretch_choice = st.radio(
        "Stretch Method",
        stretch_keys,
        index=default_stretch_idx,
        format_func=lambda k: STRETCH_LABELS[k],
        key="enhance_stretch",
        horizontal=True,
        disabled=not is_custom,
        help="How to map the linear image data to a visible brightness range.",
    )

    stretch_params: dict = {}
    if stretch_choice == "ghs":
        col_d, col_b, col_sp = st.columns(3)
        with col_d:
            ghs_D = st.slider(
                "D (stretch factor)",
                0.0,
                20.0,
                preset.get("ghs_D", 5.0) if preset else 5.0,
                step=0.5,
                key="ghs_D",
                help="Stretch intensity. 0=none, 5=moderate, 15=extreme.",
            )
        with col_b:
            ghs_b = st.slider(
                "b (bias)",
                0.01,
                1.0,
                preset.get("ghs_b", 0.25) if preset else 0.25,
                step=0.01,
                key="ghs_b",
                help="Controls where stretch is concentrated.",
            )
        with col_sp:
            ghs_SP = st.slider(
                "SP (symmetry)",
                0.0,
                1.0,
                preset.get("ghs_SP", 0.0) if preset else 0.0,
                step=0.01,
                key="ghs_SP",
                help="Focus point of the stretch.",
            )
        stretch_params = {"D": ghs_D, "b": ghs_b, "SP": ghs_SP}
    elif stretch_choice == "arcsinh":
        arcsinh_scale = st.slider(
            "Scale",
            1.0,
            100.0,
            10.0,
            step=1.0,
            key="arcsinh_scale",
            help="Stretch intensity. Higher = more compression of brights.",
        )
        stretch_params = {"scale": arcsinh_scale}
    elif stretch_choice == "clahe":
        clahe_clip = st.slider(
            "CLAHE Clip Limit",
            0.5,
            10.0,
            2.0,
            step=0.5,
            key="clahe_clip",
            help="Contrast limit. Higher = more enhancement but may add noise.",
        )
        stretch_params = {"clip_limit": clahe_clip}

    st.divider()

    st.caption("Enhancement Steps (applied in order before stretch)")
    col1, col2, col3 = st.columns(3)

    with col1:
        bg_sub = st.checkbox(
            "Background Subtraction",
            value=preset.get("background_sub", False) if preset else False,
            key="enhance_bg_sub",
            disabled=not is_custom,
            help="Remove light pollution gradient using sep.",
        )
        hot_px = st.checkbox(
            "Hot Pixel Removal",
            value=preset.get("hot_pixel", False) if preset else False,
            key="enhance_hot_pixel",
            disabled=not is_custom,
            help="Remove hot pixels / cosmic rays.",
        )
    with col2:
        denoise = st.checkbox(
            "Noise Reduction",
            value=preset.get("denoise", False) if preset else False,
            key="enhance_denoise",
            disabled=not is_custom,
            help="Non-Local Means denoising (OpenCV).",
        )
        if denoise:
            denoise_str = st.slider(
                "Strength",
                3,
                21,
                preset.get("denoise_strength", 7) if preset else 7,
                step=2,
                key="enhance_denoise_str",
                help="3=mild, 7=moderate, 15=strong, 21=very strong.",
            )
        else:
            denoise_str = 7
    with col3:
        sharpen = st.checkbox(
            "Sharpening",
            value=preset.get("sharpen", False) if preset else False,
            key="enhance_sharpen",
            disabled=not is_custom,
            help="Unsharp mask sharpening.",
        )
        if sharpen:
            sharp_amt = st.slider(
                "Amount",
                0.5,
                5.0,
                preset.get("sharpen_amount", 1.0) if preset else 1.0,
                step=0.5,
                key="enhance_sharp_amt",
                help="0.5=subtle, 1.0=moderate, 2.5=strong.",
            )
            sharp_rad = st.slider(
                "Radius",
                0.5,
                5.0,
                preset.get("sharpen_radius", 1.5) if preset else 1.5,
                step=0.5,
                key="enhance_sharp_rad",
                help="Smaller=fine detail, larger=broader features.",
            )
        else:
            sharp_amt, sharp_rad = 1.0, 1.5

    color_bal = st.checkbox(
        "Color Balance",
        value=preset.get("color_balance", False) if preset else False,
        key="enhance_color_bal",
        disabled=not is_custom,
        help="Gray world white balance correction.",
    )

    star_overlay = st.checkbox(
        "Star Detection Overlay",
        key="enhance_star_overlay",
        help="Detect and circle stars using photutils DAOStarFinder.",
    )

    if preset and not is_custom:
        params = {
            "stretch": preset["stretch"],
            "stretch_params": stretch_params,
            "background_sub": preset.get("background_sub", False),
            "hot_pixel": preset.get("hot_pixel", False),
            "hot_pixel_method": "median",
            "denoise": preset.get("denoise", False),
            "denoise_strength": preset.get("denoise_strength", 7),
            "sharpen": preset.get("sharpen", False),
            "sharpen_amount": preset.get("sharpen_amount", 1.0),
            "sharpen_radius": preset.get("sharpen_radius", 1.5),
            "color_balance": preset.get("color_balance", False),
        }
    else:
        params = {
            "stretch": stretch_choice,
            "stretch_params": stretch_params,
            "background_sub": bg_sub,
            "hot_pixel": hot_px,
            "hot_pixel_method": "median",
            "denoise": denoise,
            "denoise_strength": denoise_str,
            "sharpen": sharpen,
            "sharpen_amount": sharp_amt,
            "sharpen_radius": sharp_rad,
            "color_balance": color_bal,
        }

    params_key = repr(sorted(params.items(), key=lambda kv: kv[0]))
    if (
        st.session_state.get("enhance_params_key") != params_key
        or "enhanced_image" not in st.session_state
    ):
        with st.spinner("Processing..."):
            try:
                enhanced = run_pipeline(image, params)
            except Exception as exc:  # algorithm deps may be missing
                st.error(f"Enhancement failed: {exc}")
                return image
            st.session_state["enhanced_image"] = enhanced
            st.session_state["enhance_params_key"] = params_key
    else:
        enhanced = st.session_state["enhanced_image"]

    if star_overlay:
        try:
            import numpy as np

            data = np.array(enhanced, dtype=np.float64) / 255.0
            stars = detect_stars(data)
            enhanced_display = draw_star_overlay(enhanced, stars)
            st.caption(f"Detected {len(stars)} stars")
        except Exception as exc:
            st.warning(f"Star detection unavailable: {exc}")
            enhanced_display = enhanced
    else:
        enhanced_display = enhanced

    st.session_state["enhance_params"] = params
    return enhanced_display


def _render_comparison(original, enhanced):
    """Render before/after comparison in the user-selected mode."""
    mode = st.selectbox(
        "Comparison Mode",
        ["Side-by-Side", "Slider Overlay", "Toggle"],
        key="comparison_mode",
        help="Side-by-Side: two images. Slider: drag divider. Toggle: switch between.",
    )

    if mode == "Side-by-Side":
        col_orig, col_enh = st.columns(2)
        with col_orig:
            st.image(original, caption="Original (Raw)", use_container_width=True)
        with col_enh:
            st.image(enhanced, caption="Enhanced", use_container_width=True)
    elif mode == "Slider Overlay":
        try:
            from streamlit_image_comparison import image_comparison

            image_comparison(
                img1=original,
                img2=enhanced,
                label1="Original",
                label2="Enhanced",
                starting_position=50,
                make_responsive=True,
            )
        except ImportError:
            col_orig, col_enh = st.columns(2)
            with col_orig:
                st.image(original, caption="Original", use_container_width=True)
            with col_enh:
                st.image(enhanced, caption="Enhanced", use_container_width=True)
    else:  # Toggle
        show_enhanced = st.checkbox("Show Enhanced", value=True, key="toggle_enhanced")
        if show_enhanced:
            st.image(enhanced, caption="Enhanced", use_container_width=True)
        else:
            st.image(original, caption="Original (Raw)", use_container_width=True)

def _register_in_gallery(filepath: str, target_name: str, processed: bool = False) -> bool:
    """Index a saved capture in the backend gallery so it is listable.

    The save path wrote PNGs and returned a path, but never told the gallery
    database: GalleryDatabase.add_image() existed with no caller and no POST
    route, so the Gallery page and its stats were permanently empty and the
    Stacking page had no frames to offer.
    """
    # save_image() returns a path relative to the UI's WORKDIR (/app), e.g.
    # "captures/M31_20261205.png". Both containers share that WORKDIR and the
    # same captures volume, so the relative form happens to resolve — but it
    # silently breaks if either CWD ever differs. Sending an absolute path makes
    # the contract explicit, and the endpoint checks it exists.
    absolute = str(Path(filepath).resolve()) if not str(filepath).startswith("/") else str(filepath)
    payload = {
        "png_path": absolute,
        "session_id": str(st.session_state.get("active_session_id") or "manual"),
        "target": target_name,
        "exposure": float(st.session_state.get("img_exposure", 10.0)),
        "gain": int(st.session_state.get("gain_slider", 80)),
        "filter": st.session_state.get("filter_name") or "L",
        "processed": bool(processed),
    }
    try:
        resp = requests.post(f"{BACKEND_URL}/api/gallery/", json=payload, timeout=5)
        if resp.status_code in (201, 200):
            return True
        logger.warning(
            "gallery registration refused for %s: HTTP %s %s",
            filepath,
            resp.status_code,
            resp.text[:160],
        )
    except requests.RequestException as exc:
        logger.warning("gallery registration failed for %s: %s", filepath, exc)
    st.warning(
        f"Saved to `{filepath}`, but the backend gallery did not index it — "
        "it will not appear on the Gallery page or in Stacking's frame picker."
    )
    return False



def _render_preview_and_save(alpaca, config):
    """Download image, show enhancement panel + comparison, and offer saves."""
    # Render whenever there's something to show: a fresh capture to download,
    # OR a previously-downloaded image still in state. Returning when only
    # image_ready is False would blank the preview on every widget change
    # (preset switch, comparison-mode change, etc.) — Streamlit reruns the
    # whole script on each interaction.
    if not st.session_state.get("image_ready") and "last_image" not in st.session_state:
        return

    if "last_image" not in st.session_state:
        with st.spinner("Downloading image from camera..."):
            image_data = alpaca.get_image_array()
            if image_data:
                image = alpaca_imagearray_to_image(image_data)
                if image:
                    st.session_state["last_image"] = image
                    st.session_state["image_ready"] = False
                else:
                    st.error("Failed to convert image data")
                    st.session_state["image_ready"] = False
                    return
            else:
                st.error("Failed to download image from camera")
                st.session_state["image_ready"] = False
                return

    image = st.session_state.get("last_image")
    if image is None:
        return

    if not _check_postprocessing_health():
        st.warning("⚠️ Post-processing backend unreachable — running enhancement locally only.")

    st.subheader("Preview")
    enhanced = _render_enhancement_panel(image)
    _render_comparison(image, enhanced)

    def _png_bytes(img: Image.Image) -> bytes:
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    col_name, col_save_orig, col_dl_orig, col_save_enh, col_dl_enh = st.columns([3, 1, 1, 1, 1])
    with col_name:
        target_name = st.text_input(
            "Target name",
            value=st.session_state.get("slewing_target", "capture"),
            key="save_target_name",
        )
    _ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    _safe_target = target_name.replace(" ", "_").replace("/", "_") or "capture"
    with col_save_orig:
        st.write("")
        st.write("")
        if st.button("Save Raw", key="btn_save_raw", use_container_width=True):
            save_dir = getattr(config, "save_directory", "./captures")
            filepath = save_image(image, target_name, save_dir=save_dir)
            indexed = _register_in_gallery(filepath, target_name)
            st.success(f"Raw saved: {filepath}" + (" \u2713 indexed in gallery" if indexed else ""))
            # Log frame to active session
            sid = st.session_state.get("active_session_id")
            if sid is not None:
                _sc = SessionsClient()
                _sc.add_frame(
                    session_id=sid,
                    filename=str(filepath),
                    exposure_s=st.session_state.get("img_exposure", 10.0),
                    gain=st.session_state.get("gain_slider", 80),
                    filter_name="Unknown",
                )
    with col_dl_orig:
        st.write("")
        st.write("")
        st.download_button(
            "⬇ Raw",
            data=_png_bytes(image),
            file_name=f"{_safe_target}_{_ts}.png",
            mime="image/png",
            key="dl_raw",
            use_container_width=True,
            help="Download the unenhanced capture to your device.",
        )
    with col_save_enh:
        st.write("")
        st.write("")
        if st.button(
            "Save Enhanced",
            type="primary",
            key="btn_save_enh",
            use_container_width=True,
        ):
            save_dir = getattr(config, "save_directory", "./captures")
            filepath = save_image(enhanced, f"{target_name}_enhanced", save_dir=save_dir)
            indexed = _register_in_gallery(filepath, f"{target_name} (enhanced)", processed=True)
            st.success(
                f"Enhanced saved: {filepath}"
                + (" \u2713 indexed in gallery" if indexed else "")
            )
    with col_dl_enh:
        st.write("")
        st.write("")
        st.download_button(
            "⬇ Enhanced",
            data=_png_bytes(enhanced),
            file_name=f"{_safe_target}_enhanced_{_ts}.png",
            mime="image/png",
            key="dl_enhanced",
            type="primary",
            use_container_width=True,
            help="Download the enhanced capture to your device.",
        )

    # Loop mode auto-save - saves the enhanced image
    if st.session_state.get("loop_mode"):
        completed = st.session_state.get("loop_completed", 0) + 1
        st.session_state["loop_completed"] = completed
        total = st.session_state.get("loop_frames", 10)

        save_dir = getattr(config, "save_directory", "./captures")
        loop_target = st.session_state.get("slewing_target", "loop")
        filepath = save_image(
            enhanced,
            f"{loop_target}_frame{completed}",
            save_dir=save_dir,
        )
        _register_in_gallery(filepath, f"{loop_target} frame {completed}")
        st.caption(f"Auto-saved frame {completed}: {filepath}")

        if completed < total:
            st.session_state.pop("last_image", None)
            st.session_state.pop("enhanced_image", None)
            st.session_state.pop("enhance_params_key", None)
            exposure = st.session_state.get("img_exposure", 10.0)
            resp = alpaca.start_exposure(exposure, light=True)
            if resp.success:
                st.session_state["exposing"] = True
                st.session_state["exposure_start"] = time.time()
                st.session_state["exposure_duration"] = exposure
                time.sleep(0.5)
                st.rerun()
            else:
                st.error(f"Loop capture failed on frame {completed + 1}: {resp.error_message}")
        else:
            st.success(f"Loop complete: {completed} frames captured")
            st.session_state["loop_completed"] = 0
            # Auto-disarm the checkbox so the next Capture click is a one-shot,
            # not a fresh N-frame cycle. del lets the widget re-initialize at
            # its default (False) on next render — direct assignment to the
            # widget key isn't allowed mid-script in Streamlit.
            st.session_state.pop("loop_mode", None)


# --- Main Page ---


def render_imaging(alpaca, config):
    """Render the camera imaging page."""
    from views.theme import render_page_header

    render_page_header(
        "\U0001f4f7 Camera & Imaging",
        "Live stacking from the scope, plus single-frame capture.",
    )

    # timeout=3 x 2 internal attempts, so a dead bridge costs ~6s per
    # render instead of the default 6s x 2 = 12s.
    alp_available = alpaca.is_alp_available(timeout=3)
    if not alp_available:
        st.warning(
            f"⚠️ **seestar_alp bridge is not responding** at `{alpaca.alp_base_url}` — "
            "the MJPEG Live View below may show placeholder frames. Direct stacked-frame "
            "polling on scope :4800 is unaffected."
        )

    if "active_session_id" not in st.session_state:
        st.session_state["active_session_id"] = None

    # Live MJPEG stream
    if _live_mode(alpaca) == "snapshot":
        from views.live_view import render_snapshot_view

        render_snapshot_view(alpaca)
    else:
        _render_live_view(alpaca)

    st.divider()

    # Session status with auto-poll
    view, is_stacking = _render_session_status(alpaca)

    if is_stacking:
        _render_live_stack_panel()
        render_stacked_image_panel(BACKEND_PORT)

    st.divider()

    # Stacking controls
    _render_stacking_controls(alpaca, view, is_stacking)

    # Stack settings expander
    _render_stack_settings(alpaca)

    st.divider()

    # Existing camera status and single-frame capture in expanders
    with st.expander("Camera Status", expanded=False):
        _render_camera_status(alpaca)

    with st.expander("Single Frame Capture", expanded=False):
        exposure, gain = _render_exposure_controls(alpaca, config)
        _render_capture_controls(alpaca, exposure)
        _poll_exposure(alpaca)
        _render_preview_and_save(alpaca, config)
