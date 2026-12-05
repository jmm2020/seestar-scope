"""Sky Map view — embedded Stellarium Web for visual planning.

Iframes stellarium-web.org so the user can browse the sky, search objects,
and pick targets in a familiar interface. No portal↔Stellarium wiring;
the user just reads off the object name and types it into GoTo.

Because the embedded map is a separate site, it starts at *its* default
location, not the observing site configured for the portal. The Conditions page
had the same class of bug with real consequences, so this page states the site
coordinates up front instead of letting the user plan against the wrong sky.
"""

import streamlit as st

STELLARIUM_WEB_URL = "https://stellarium-web.org/"


def render_skymap(config=None):
    from views.theme import render_page_header

    default_site = "your observing site"
    site_name = getattr(config, "site_name", default_site) if config else default_site
    lat = getattr(config, "site_latitude", None) if config else None
    lon = getattr(config, "site_longitude", None) if config else None

    if lat is not None and lon is not None:
        site_line = f"{site_name} ({lat:.4f}°, {lon:.4f}°)"
        lat_str, lon_str = f"{lat:.6f}", f"{lon:.6f}"
    else:
        site_line = site_name
        lat_str = lon_str = ""

    render_page_header(
        "\U0001f30c Sky Map",
        "Plan visually on stellarium-web.org, then type the object name into GoTo.",
    )

    if lat is not None and lon is not None:
        st.info(
            f"\U0001f4cd Your observing site is **{site_line}**. The embedded map "
            "opens on *its own* default location, so before planning set it in "
            "Stellarium via **Location → Search** using the coordinates below."
        )
        c1, c2 = st.columns(2)
        # st.code renders a copy button; a disabled text input does not.
        with c1:
            st.caption("Latitude")
            st.code(lat_str, language=None)
        with c2:
            st.caption("Longitude")
            st.code(lon_str, language=None)
    else:
        st.caption(
            "Set `SITE_LAT` / `SITE_LON` in `.env` so this page can show which "
            "sky you should be planning against."
        )

    st.caption(
        "Powered by [stellarium-web.org](https://stellarium-web.org/) — needs "
        "internet access from your browser, and is not connected to the scope."
    )

    st.iframe(
        src=STELLARIUM_WEB_URL,
        height=860,
        alt="Stellarium Web sky map",
    )
