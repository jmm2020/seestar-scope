"""Observing conditions page — astronomy + weather dashboard.

Reads from /api/conditions/{current,forecast}. Astronomy data renders even
when the weather API is unreachable (graceful degradation).
"""

import logging
import os
from datetime import datetime, timezone

import plotly.graph_objects as go
import requests
import streamlit as st

logger = logging.getLogger(__name__)

BACKEND_URL = os.environ.get("BACKEND_URL", "http://seestar-portal-backend:8503")


def _check_backend_reachable() -> bool:
    try:
        resp = requests.get(f"{BACKEND_URL}/health", timeout=2)
        return resp.status_code == 200
    except Exception as e:
        logger.debug(f"Backend health check failed: {e}")
        return False


@st.cache_data(ttl=60, show_spinner=False)
def _fetch_current() -> dict | None:
    try:
        resp = requests.get(f"{BACKEND_URL}/api/conditions/current", timeout=10)
        if resp.status_code == 200:
            return resp.json()
        logger.warning(f"/api/conditions/current returned {resp.status_code}")
    except Exception as e:
        logger.warning(f"Failed to fetch current conditions: {e}")
    return None


@st.cache_data(ttl=300, show_spinner=False)
def _fetch_forecast(hours: int = 12) -> list[dict]:
    try:
        resp = requests.get(
            f"{BACKEND_URL}/api/conditions/forecast",
            params={"hours": hours},
            timeout=10,
        )
        if resp.status_code == 200:
            return resp.json()
        logger.warning(f"/api/conditions/forecast returned {resp.status_code}")
    except Exception as e:
        logger.warning(f"Failed to fetch forecast: {e}")
    return []


def _twilight_label(astro: dict) -> tuple[str, str]:
    """Return (label, color) for twilight state."""
    if astro.get("is_astronomical_night"):
        return ("Astronomical Night", "#22c55e")  # green — best
    if astro.get("is_nautical_twilight"):
        return ("Nautical Twilight", "#facc15")  # yellow
    if astro.get("is_civil_twilight"):
        return ("Civil Twilight", "#fb923c")  # orange
    if (astro.get("sun_altitude_deg") or 0) >= 0:
        return ("Daytime", "#ef4444")  # red — no observing
    return ("Pre-dark", "#fb923c")


def _moon_phase_label(illumination_pct: float) -> str:
    if illumination_pct < 5:
        return "New Moon"
    if illumination_pct < 40:
        return "Crescent"
    if illumination_pct < 60:
        return "Quarter"
    if illumination_pct < 95:
        return "Gibbous"
    return "Full Moon"


def _forecast_times(forecast: list[dict]) -> list[str]:
    """Short local HH:MM labels for each forecast point.

    The backend returns hourly points with real timestamps; the chart used to
    plot them against bare list indices labelled "Hours from now", which was
    wrong as soon as the first point was not exactly now.
    """
    labels = []
    for point in forecast:
        raw = point.get("timestamp")
        if not raw:
            labels.append("")
            continue
        try:
            dt = datetime.fromisoformat(raw).astimezone()
            labels.append(dt.strftime("%H:%M"))
        except ValueError:
            labels.append("")
    return labels


def render_conditions(config):
    """Main entry point — render observing conditions page."""
    from views.theme import render_page_header

    current = _fetch_current()
    # The backend owns the coordinates it computed against, so quote it rather
    # than the UI copy: the two read different config sources and had silently
    # diverged (UI showed Concord NH while the backend used the 37.12/-123.45
    # placeholder, so the sky on screen was the wrong sky).
    site_name = (current or {}).get("site_name") or getattr(config, "site_name", "Unknown site")
    ui_lat = getattr(config, "site_latitude", 0)
    ui_lon = getattr(config, "site_longitude", 0)
    render_page_header(
        "\U0001f324️ Observing Conditions",
        f"Site: {site_name} ({ui_lat:.4f}°, {ui_lon:.4f}°)",
    )

    col_a, col_b = st.columns([3, 1])
    with col_a:
        auto_refresh = st.checkbox("Auto-refresh every 60 seconds", value=False)
    with col_b:
        if st.button("\U0001f504 Refresh Now", use_container_width=True):
            _fetch_current.clear()
            _fetch_forecast.clear()
            st.rerun()

    st.divider()

    if not _check_backend_reachable():
        st.error(
            f"\u26a0\ufe0f Backend API is not reachable at {BACKEND_URL}. "
            "Start it with `docker compose up -d seestar-portal-backend`."
        )
        return

    if auto_refresh:
        # A fragment re-runs just this section on a timer. The previous
        # time.sleep(60) + st.rerun() froze the whole session — sidebar, nav
        # and every other page — for a minute at a time.
        @st.fragment(run_every=60)
        def _live_section():
            _render_conditions_body(_fetch_current())

        _live_section()
    else:
        _render_conditions_body(current)


def _render_conditions_body(current: dict | None = None) -> None:
    if current is None:
        current = _fetch_current()
    if current is None:
        st.error("Could not fetch current conditions from backend.")
        return

    weather = current.get("weather") or {}
    astro = current.get("astro") or {}

    if not weather.get("weather_api_ok", False):
        st.warning("⚠️ Open-Meteo weather API unreachable — showing astronomical data only.")

    _render_weather_panel(weather)
    st.divider()
    _render_astro_panel(astro)
    st.divider()
    _render_forecast_panel()


def _render_weather_panel(weather: dict) -> None:
    st.subheader("Current Conditions")
    w1, w2, w3, w4 = st.columns(4)

    cloud = weather.get("cloud_cover_pct")
    wind = weather.get("wind_speed_ms")
    humidity = weather.get("humidity_pct")
    temp = weather.get("temperature_c")

    w1.metric(
        "Cloud Cover",
        f"{cloud}%" if cloud is not None else "—",
        help="Lower is better — <20% is excellent for imaging",
    )
    w2.metric(
        "Wind",
        f"{wind:.1f} m/s" if wind is not None else "—",
        help="Wind speed at 10m above ground",
    )
    w3.metric(
        "Humidity",
        f"{humidity}%" if humidity is not None else "—",
        help="High humidity (>80%) increases dew risk",
    )
    w4.metric(
        "Temperature",
        f"{temp:.1f} °C" if temp is not None else "—",
        help=f"Local time {datetime.now(timezone.utc).astimezone().strftime('%H:%M')}",
    )


def _render_astro_panel(astro: dict) -> None:
    st.subheader("Astronomy")
    a1, a2, a3, a4 = st.columns(4)

    sun_alt = astro.get("sun_altitude_deg")
    moon_alt = astro.get("moon_altitude_deg")
    moon_ill = astro.get("moon_illumination_pct")
    label, color = _twilight_label(astro)

    a1.metric(
        "Sun Altitude",
        f"{sun_alt:.1f}°" if sun_alt is not None else "—",
        help="Sun position. Astronomical night begins at -18°.",
    )
    moon_alt_label = (
        "Below horizon" if moon_alt is not None and moon_alt < 0 else f"{moon_alt:.1f}°"
        if moon_alt is not None
        else "—"
    )
    a2.metric(
        "Moon Altitude",
        moon_alt_label,
        help="Moon position. Below horizon = no light pollution from moon.",
    )
    a3.metric(
        "Moon Phase",
        (f"{moon_ill:.0f}% — {_moon_phase_label(moon_ill)}" if moon_ill is not None else "—"),
        help="Moon illumination percentage",
    )
    a4.metric("Twilight", label, help="Astronomical Night = darkest sky for deep-sky imaging")

    # Twilight badge with color
    st.markdown(
        f'<div style="padding:6px 14px;display:inline-block;border-radius:8px;'
        f"background:{color}22;border:1px solid {color}66;color:{color};"
        f'font-weight:600;letter-spacing:1px;">{label.upper()}</div>',
        unsafe_allow_html=True,
    )


def _render_forecast_panel() -> None:
    st.subheader("12-Hour Cloud Cover Forecast")
    forecast = _fetch_forecast(hours=12)
    if not forecast:
        st.info("Forecast unavailable.")
        return

    if not any(p.get("weather", {}).get("weather_api_ok") for p in forecast):
        st.warning("Open-Meteo forecast unreachable.")
        return

    labels = _forecast_times(forecast)
    # None means "no data", not "clear sky" — the old `or 0` drew a gap-free
    # line pretending every missing hour was perfectly clear.
    cloud = [p.get("weather", {}).get("cloud_cover_pct") for p in forecast]
    wind = [p.get("weather", {}).get("wind_speed_ms") for p in forecast]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=cloud,
            mode="lines+markers",
            fill="tozeroy",
            line=dict(color="#00c8ff", width=2),
            connectgaps=False,
            name="Cloud cover %",
        )
    )
    fig.add_hline(
        y=20,
        line=dict(color="#22c55e", width=1, dash="dash"),
        annotation_text="20% (excellent)",
        annotation_position="top right",
    )
    fig.update_layout(
        xaxis_title="Hour (local)",
        yaxis_title="Cloud cover (%)",
        yaxis=dict(range=[0, 100]),
        height=280,
        margin=dict(l=40, r=20, t=10, b=40),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(10,20,40,0.4)",
        font=dict(color="#c0d8ff"),
        hovermode="x unified",
    )
    fig.update_traces(
        customdata=[[w] for w in wind],
        hovertemplate="Cloud %{y}<br>Wind %{customdata[0]:.1f} m/s<extra></extra>",
    )
    st.plotly_chart(fig, use_container_width=True)
