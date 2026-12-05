"""Settings configuration page."""

import os
from pathlib import Path

import streamlit as st

from config_loader import write_config_values


def render_settings(config, alpaca=None, stellarium=None):
    """Render settings page. Config can be a Config object or raw dict."""
    from views.theme import render_page_header

    render_page_header(
        "\u2699\ufe0f Settings",
        "Writes portal/config.toml. Values overridden by an environment "
        "variable or a .env entry are marked below — changing those here "
        "has no effect until the env var is removed.",
    )

    # Support both Config object and raw dict
    def _get(section, key, default=None):
        if hasattr(config, "_data"):
            return config._data.get(section, {}).get(key, default)
        elif isinstance(config, dict):
            return config.get(section, {}).get(key, default)
        return default

    def _shadowed(*env_names: str) -> str | None:
        """Name the env var that would silently override a config.toml value."""
        for name in env_names:
            if os.environ.get(name):
                return name
        return None

    def _warn_shadowed(field: str, *env_names: str) -> None:
        winner = _shadowed(*env_names)
        if winner:
            st.caption(
                f"\u26a0\ufe0f {field} is currently overridden by `{winner}"
                f"={os.environ[winner]}` — this field will be ignored."
            )

    def _set(section, key, value):
        if hasattr(config, "_data"):
            config._data.setdefault(section, {})[key] = value
        elif isinstance(config, dict):
            config.setdefault(section, {})[key] = value

    with st.form("settings_form"):
        st.subheader("Seestar Connection")
        st.caption(
            "Configure the network connection to your Seestar S50 telescope. "
            "The phone app must connect first to enable ALPACA."
        )
        ip = st.text_input(
            "Seestar IP Address",
            value=_get("seestar", "ip_address", "192.168.1.136"),
            help="Wi-Fi IP address of the Seestar S50. Find it in your "
            "router's DHCP table or the ZWO app's network info.",
        )
        port = st.number_input(
            "ALPACA Port",
            value=_get("seestar", "alpaca_port", 32323),
            min_value=1,
            max_value=65535,
            help="ASCOM ALPACA REST API port. The Seestar S50 "
            "uses 32323 by default. Do not change unless "
            "you have a custom configuration.",
        )
        if _shadowed("SEESTAR_IP"):
            _warn_shadowed("Seestar IP", "SEESTAR_IP")
        if _shadowed("SEESTAR_PORT"):
            _warn_shadowed("ALPACA port", "SEESTAR_PORT")

        discover = st.checkbox(
            "Search the LAN if this address does not answer",
            value=bool(_get("seestar", "autodiscover", True)),
            help="The S50 takes a DHCP lease, so its address can change. When "
            "enabled the portal sweeps the local /24 for an ALPACA server that "
            "names itself a Seestar and connects to that instead, then warns "
            "you that this file is stale. A DHCP reservation on the router is "
            "still the better fix.",
        )
        auto_connect = st.checkbox(
            "Auto-connect on startup",
            value=_get("seestar", "auto_connect", True),
            help="Automatically connect to all 5 ALPACA devices "
            "(telescope, camera, focuser, filter wheel, switch) "
            "when the app starts.",
        )

        st.subheader("Stellarium")
        st.caption(
            "Connect to Stellarium's Remote Control plugin for visual target "
            "selection. Enable it in Stellarium: Configuration > Plugins > Remote Control."
        )
        st_host = st.text_input(
            "Stellarium Host",
            value=_get("stellarium", "host", "localhost"),
            help="Hostname where Stellarium is running. Use 'localhost' "
            "if it's on the same machine, or an IP address for "
            "a remote instance.",
        )
        if _shadowed("STELLARIUM_HOST"):
            _warn_shadowed("Stellarium host", "STELLARIUM_HOST")

        st_port = st.number_input(
            "Stellarium Port",
            value=_get("stellarium", "port", 8090),
            min_value=1,
            max_value=65535,
            help="Stellarium Remote Control plugin port. Default is "
            "8090. Must match the port in Stellarium's plugin settings "
            "(Configuration > Plugins > Remote Control > Configure).",
        )

        st.subheader("seestar_alp Bridge")
        st.caption(
            "Only needed for what the ZWO firmware does not expose over "
            "standard ALPACA: MJPEG live view, stacking control, and raw "
            "JSON-RPC (get_device_state, get_view_state)."
        )
        b1, b2, b3 = st.columns(3)
        with b1:
            alp_host = st.text_input(
                "Bridge Host",
                value=_get("seestar", "alp_host", "localhost"),
                help="Host running seestar_alp. Inside the compose network "
                "this is usually the service name, seestar-alp.",
            )
        with b2:
            alp_port = st.number_input(
                "Bridge Action Port",
                value=_get("seestar", "alp_port", 5555),
                min_value=1,
                max_value=65535,
            )
        with b3:
            img_port = st.number_input(
                "MJPEG Stream Port",
                value=_get("seestar", "img_port", 7556),
                min_value=1,
                max_value=65535,
                help="Published to the host so the browser can reach the "
                "live view directly.",
            )
        if _shadowed("ALP_HOST", "SEESTAR_ALP_HOST"):
            _warn_shadowed("Bridge host", "ALP_HOST", "SEESTAR_ALP_HOST")

        st.subheader("Observing Site")
        st.caption(
            "Used for cloud cover, sun/moon altitude and twilight. The site "
            "here must match where the scope actually is — Conditions "
            "previously computed the sky for a placeholder in California."
        )
        s1, s2, s3, s4 = st.columns(4)
        with s1:
            site_name = st.text_input(
                "Site Name", value=_get("site", "name", "My Observatory")
            )
        with s2:
            site_lat = st.number_input(
                "Latitude", value=float(_get("site", "latitude", 43.1892)),
                min_value=-90.0, max_value=90.0, step=0.0001, format="%.4f",
                help="Degrees N positive, S negative.",
            )
        with s3:
            site_lon = st.number_input(
                "Longitude", value=float(_get("site", "longitude", -71.5121)),
                min_value=-180.0, max_value=180.0, step=0.0001, format="%.4f",
                help="Degrees E positive, W negative.",
            )
        with s4:
            site_elev = st.number_input(
                "Elevation (m)", value=float(_get("site", "elevation_m", 0)),
                min_value=-500.0, max_value=9000.0, step=1.0,
            )
        for label, names in (
            ("SITE_LAT", ("SITE_LAT", "SITE_LATITUDE")),
            ("SITE_LON", ("SITE_LON", "SITE_LONGITUDE")),
        ):
            if _shadowed(*names):
                _warn_shadowed(f"Site {label.split('_')[-1].title()}", *names)
        st.warning(
            "\u2139\ufe0f The **backend** computes conditions from SITE_LAT / "
            "SITE_LON in `.env`, not from this file. Save here and mirror the "
            "values into `.env`, then `docker compose up -d "
            "seestar-portal-backend`, or Conditions will disagree."
        )

        st.subheader("Imaging Defaults")
        st.caption(
            "Default values used when the Imaging page loads for the first time. "
            "These can be changed per-session on the Imaging page."
        )
        default_gain = st.number_input(
            "Default Gain",
            value=_get("imaging", "default_gain", 80),
            min_value=0,
            max_value=400,
            help="Sony IMX462 sensor gain (0-400). Lower values "
            "= less noise but dimmer. 80 is good for deep sky, "
            "200+ for planets/moon.",
        )
        default_exp = st.number_input(
            "Default Exposure (s)",
            value=float(_get("imaging", "default_exposure_seconds", 10.0)),
            min_value=0.001,
            max_value=2000.0,
            help="Default exposure time in seconds. 10s is a good "
            "starting point for deep sky. Use shorter (0.01-1s) "
            "for planets, longer (30-120s) for faint nebulae.",
        )
        save_dir = st.text_input(
            "Save Directory",
            value=_get("imaging", "save_directory", "./captures"),
            help="Directory where captured images are saved. "
            "Relative paths are relative to the app's working "
            "directory. Use an absolute path for a custom location.",
        )

        st.subheader("UI")
        refresh = st.slider(
            "Dashboard Refresh Interval (s)",
            2,
            60,
            _get("ui", "refresh_interval_seconds", 2),
            help="How often the Dashboard's auto-refresh re-reads telescope, "
            "camera and event data when you tick 'Auto-refresh'. Lower is more "
            "responsive; each tick is ~10 ALPACA round trips. Other pages set "
            "their own cadence (Conditions 60s, Live Status 2s) because they "
            "poll different things.",
        )

        if st.form_submit_button("Save Settings", type="primary"):
            _set("seestar", "ip_address", ip)
            _set("seestar", "alpaca_port", int(port))
            _set("seestar", "auto_connect", auto_connect)
            _set("seestar", "autodiscover", discover)
            _set("stellarium", "host", st_host)
            _set("stellarium", "port", int(st_port))
            _set("imaging", "default_gain", int(default_gain))
            _set("imaging", "default_exposure_seconds", float(default_exp))
            _set("imaging", "save_directory", save_dir)
            _set("ui", "refresh_interval_seconds", refresh)
            _set("seestar", "alp_host", alp_host)
            _set("seestar", "alp_port", int(alp_port))
            _set("seestar", "img_port", int(img_port))
            _set("site", "name", site_name)
            _set("site", "latitude", float(site_lat))
            _set("site", "longitude", float(site_lon))
            _set("site", "elevation_m", float(site_elev))

            # Write to config.toml. /app/config.toml is bind-mounted from the
            # repo, so it survives a container recreate — which also means a bad
            # write lands in the working tree instead of evaporating with the
            # container.
            #
            # This used to be toml.dump(config._data). That re-serialises the
            # whole document and discards every comment: config.toml is 57 lines,
            # 30 of them "#", holding the notes that explain why autodiscover
            # exists, that the site must match .env, and what each port does. One
            # click of Save Settings deleted all 30 and 22 lines of structure.
            # Now only the keys edited here are rewritten; comments, inline
            # comments, blank lines and section order are preserved.
            config_path = Path(__file__).parent.parent / "config.toml"
            try:
                write_config_values(
                    config_path,
                    {
                        "seestar": {
                            "ip_address": ip,
                            "alpaca_port": int(port),
                            "auto_connect": auto_connect,
                            "autodiscover": discover,
                            "alp_host": alp_host,
                            "alp_port": int(alp_port),
                            "img_port": int(img_port),
                        },
                        "stellarium": {"host": st_host, "port": int(st_port)},
                        "imaging": {
                            "default_gain": int(default_gain),
                            "default_exposure_seconds": float(default_exp),
                            "save_directory": save_dir,
                        },
                        "ui": {"refresh_interval_seconds": refresh},
                        "site": {
                            "name": site_name,
                            "latitude": float(site_lat),
                            "longitude": float(site_lon),
                            "elevation_m": float(site_elev),
                        },
                    },
                )
                # Drop cached Stellarium client so it picks up the new host/port
                # on next rerun (app.py recreates it from config when missing).
                st.session_state.pop("stellarium", None)
                # The AlpacaClient and config are cached in session_state, so a
                # save does not take effect until they are rebuilt. Without this
                # the page said "saved" while the running app kept the old IP.
                st.session_state.pop("alpaca", None)
                st.session_state.pop("config", None)
                st.session_state.pop("connected", None)
                st.success(
                    "Settings saved to portal/config.toml. Devices reconnect on "
                    "the next page load. Backend-side settings (site, scope IP) "
                    "come from .env and need `docker compose up -d` to apply."
                )
            except Exception as e:
                st.error(f"Failed to save: {e}")

    st.divider()
    st.subheader("Find the Scope")
    st.caption(
        "The S50 takes a DHCP lease, so its address can change out from under "
        "config.toml. This sweeps the local /24 for an ALPACA server that names "
        "itself a Seestar. It reports what it finds — it does not save."
    )
    if st.button("\U0001f50d Scan the network now", type="primary"):
        from clients.discovery import find_seestar

        with st.spinner("Sweeping the local /24 for ALPACA servers..."):
            hit = find_seestar(known_ip=_get("seestar", "ip_address", None))
        if hit:
            configured = _get("seestar", "ip_address", "")
            st.success(f"\u2705 {hit.label}")
            if hit.ip != configured:
                st.warning(
                    f"\u21b3 config.toml says `{configured}`, which is stale. "
                    f"Enter `{hit.ip}` above and Save, and update `.env` plus "
                    "`alp-config/config.toml` so the bridge agrees."
                )
            else:
                st.caption("config.toml already matches what is on the network.")
        else:
            st.error(
                "No Seestar answered ALPACA on port 32323 on this network. "
                "Check the scope is powered and ALPACA is enabled in the "
                "Seestar app."
            )

    st.divider()
    st.subheader("Connection Tests")
    st.caption("Verify connectivity to ALPACA and Stellarium before starting an imaging session.")
    col1, col2 = st.columns(2)
    with col1:
        if st.button(
            "Test ALPACA",
            help="Send a test request to the ALPACA server "
            "to verify the Seestar is reachable and responding.",
        ):
            try:
                import requests

                r = requests.get(
                    f"http://{ip}:{port}/management/v1/description",
                    timeout=5,
                )
                if r.status_code == 200:
                    info = r.json().get("Value", {})
                    st.success(
                        f"Connected! Server: {info.get('ServerName')} "
                        f"v{info.get('ManufacturerVersion')}"
                    )
                else:
                    st.error(f"HTTP {r.status_code}")
            except Exception as e:
                st.error(f"Failed: {e}")
    with col2:
        if st.button(
            "Test Stellarium",
            help="Check if Stellarium's Remote Control "
            "plugin is running and accepting connections.",
        ):
            if stellarium and stellarium.is_available():
                st.success("Stellarium Remote Control is available!")
            else:
                # Fallback: direct HTTP test with form values
                try:
                    import requests

                    r = requests.get(
                        f"http://{st_host}:{st_port}/api/main/status",
                        timeout=5,
                    )
                    if r.status_code == 200:
                        st.success("Stellarium Remote Control is available!")
                    else:
                        st.error("Stellarium not responding")
                except Exception:
                    st.error("Stellarium not responding")

    st.divider()
    st.subheader("ALPACA Device Info")
    st.caption("Query each ALPACA device for its name, description, and driver version.")
    if st.button(
        "Fetch Device Info",
        help="Reads identification info from all 5 "
        "configured devices: telescope, camera, focuser, filter wheel, and switch.",
    ):
        import requests

        base = f"http://{ip}:{port}/api/v1"
        devices = ["telescope", "camera", "focuser", "filterwheel", "switch"]
        for device in devices:
            try:
                name_resp = requests.get(f"{base}/{device}/0/name", timeout=5)
                desc_resp = requests.get(f"{base}/{device}/0/description", timeout=5)
                drv_resp = requests.get(f"{base}/{device}/0/driverversion", timeout=5)
                name = (
                    name_resp.json().get("Value", "N/A") if name_resp.status_code == 200 else "N/A"
                )
                desc = (
                    desc_resp.json().get("Value", "N/A") if desc_resp.status_code == 200 else "N/A"
                )
                drv = drv_resp.json().get("Value", "N/A") if drv_resp.status_code == 200 else "N/A"
                # The switch device reports its driver as "Alpaca Switch
                # Simulator", which reads like fake hardware. It is not: the
                # firmware implements that one channel as the dew heater, and
                # getswitchname says so. Show the channel name so the row is
                # not mistaken for a stub.
                extra = ""
                if device == "switch":
                    try:
                        ch = requests.get(
                            f"{base}/switch/0/getswitchname",
                            params={"Id": 0, "ClientID": 1, "ClientTransactionID": 4},
                            timeout=5,
                        ).json().get("Value")
                        if ch:
                            extra = f"  ->  channel 0: {ch}"
                    except Exception:
                        pass
                st.text(f"{device.title():15s}  {name}  |  {desc}  |  Driver: {drv}{extra}")
            except requests.exceptions.RequestException:
                st.text(f"{device.title():15s}  (not reachable)")
