"""Shared live-view component — the seestar_alp MJPEG stream.

Used by both the Dashboard and the Imaging page. It used to live inside
views/imaging.py, which meant the Dashboard could only claim "Live view" in its
subtitle without actually rendering one.
"""

import os
import socket
import time

import streamlit as st


def resolve_stream_host(alpaca) -> str:
    """Pick the hostname the user's browser can reach the MJPEG port on.

    Priority: 1) Host header from the current Streamlit request (works for
    direct LAN IP and tunnel hostnames the browser is already using). 2) The
    SEESTAR_PUBLIC_HOST env var (explicit override). 3) The ALP_HOST setting
    on the client (last resort — only works if it's a real hostname, NOT the
    docker network alias which the browser can't resolve).
    """
    try:
        host_header = st.context.headers.get("host", "") if hasattr(st, "context") else ""
    except Exception:
        host_header = ""
    if host_header:
        return host_header.split(":")[0]
    env_host = os.environ.get("SEESTAR_PUBLIC_HOST", "").strip()
    if env_host:
        return env_host
    return alpaca._alp_host


def render_live_view(alpaca, *, heading: str = "Live View", max_height: str = "70vh") -> None:
    """Embed the MJPEG stream from seestar_alp.

    The stream host is resolved server-side from the request's Host header so
    it works for direct LAN IP, tunnel, or localhost without depending on
    sandboxed-iframe JavaScript. img_stream_url uses the docker network
    hostname which only resolves from inside containers.
    """
    st.subheader(heading)
    host = resolve_stream_host(alpaca)
    port = alpaca.img_stream_port
    path = alpaca.img_stream_path
    stream_url = f"http://{host}:{port}/{path}"
    st.html(f"""
        <div style="width:100%; text-align:center; background:#0a0a0a;
                    border-radius:8px; overflow:hidden; padding:4px 0;">
            <img src="{stream_url}"
                 style="width:100%; max-height:{max_height}; object-fit:contain;"
                 alt="Seestar Live View"
                 onerror="this.style.display='none';
                          this.parentElement.innerHTML=
                          '<p style=\\'color:#888;padding:40px\\'>Stream unavailable &mdash; '
                          +'is seestar_alp running on port {port}? Tried {host}:{port}.</p>'" />
        </div>
    """)
    st.caption(f"Streaming from `{host}:{port}/{path}` via seestar_alp")

def scope_streaming(alpaca, timeout: float = 1.5) -> bool:
    """True if the scope is actually pushing imaging frames to :4800.

    The seestar_alp MJPEG stream at /0/vid only carries real pixels when the
    scope has started its view mode, which requires a command on the native
    :4700 JSON-RPC channel. On the firmware tested 2026-12-05 (ALPACA 1.3.4)
    that channel accepts a connection and never answers, so :4800 sits open
    while sending zero bytes and the MJPEG tile is a black placeholder.
    Checking the data port directly is honest and cheap.
    """
    host = alpaca.host
    port = 4800
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return False
    sock.settimeout(timeout)
    try:
        data = sock.recv(4096)
        return len(data) > 0
    except OSError:
        return False
    finally:
        sock.close()


def render_snapshot_view(alpaca, heading: str = "Live View (ALPACA capture)") -> None:
    """Live imaging built from ALPACA exposures instead of the MJPEG stream.

    Standard ALPACA camera control works against the scope even when the native
    JSON-RPC channel does not: start_exposure() transitions the camera through
    Exposing -> Idle, is_image_ready() flips, and get_image_array() returns a
    real 1080x1920 frame. That makes a slow-refresh snapshot the only live
    imaging actually available right now, rather than a black stream.
    """
    st.subheader(heading)

    col_exp, col_auto = st.columns([1, 3])
    with col_exp:
        exposure_s = st.number_input(
            "Exposure (s)", 0.5, 10.0, 2.0, 0.5,
            key="snap_exposure",
            help="Short exposures update faster; longer ones show fainter sky.",
        )
    with col_auto:
        auto = st.checkbox(
            "Keep capturing", value=False, key="snap_auto",
            help="Re-shoot after every render. Each frame costs the exposure "
            "time plus readout, so this is a slow live view, not video.",
        )

    cached = st.session_state.get("snap_frame")
    if cached:
        image, when = cached
        st.image(image, use_container_width=True)
        age = time.time() - when
        st.caption(f"Captured {age:.0f}s ago \u00b7 {exposure_s:g}s exposure \u00b7 via ALPACA")
        if st.button("\u23f5 Capture another frame", key="snap_again", type="primary"):
            _capture_frame(alpaca, exposure_s)
    else:
        st.caption("No snapshot yet.")
        if st.button("\U0001f4f8 Capture a frame", key="snap_first", type="primary"):
            _capture_frame(alpaca, exposure_s)

    if auto and cached:
        time.sleep(1)
        st.rerun()


def _capture_frame(alpaca, exposure_s: float) -> None:
    """Expose, wait for readout, and stash the decoded frame."""
    from utils.image_processing import alpaca_imagearray_to_image

    with st.spinner(f"Exposing for {exposure_s:g}s..."):
        resp = alpaca.start_exposure(exposure_s, light=True)
        if not resp.success:
            st.error(
                f"Camera refused the exposure: "
                f"{resp.error_message or f'error {resp.error_number}'}"
            )
            return
        deadline = time.time() + exposure_s + 25
        while time.time() < deadline:
            time.sleep(1)
            try:
                if alpaca.is_image_ready():
                    break
            except Exception:
                continue
        else:
            st.error(f"No frame came back within {exposure_s + 25:.0f}s.")
            return

        data = alpaca.get_image_array()
        if not data:
            st.error("Camera reported the image ready but returned no pixel data.")
            return
        image = alpaca_imagearray_to_image(data)
        if image is None:
            st.error("Could not decode the returned pixel array.")
            return
        st.session_state["snap_frame"] = (image, time.time())
    st.rerun()
