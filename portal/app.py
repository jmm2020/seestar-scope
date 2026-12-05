"""SeestarScope - Seestar S50 Telescope Control Web Application.

Main Streamlit entry point with sidebar navigation and page routing.
"""

import logging

import streamlit as st

from config_loader import load_config
from clients.alpaca_client import AlpacaClient
from clients.stellarium_client import StellariumClient
from views.theme import (
    inject_cosmic_css,
    render_sidebar_brand,
    render_connection_status,
    render_nav_radio,
)
from auth import session as auth_session
from auth.bypass import account_gate_required, is_auth_disabled

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Page configuration - must be first Streamlit call
st.set_page_config(
    page_title="SeestarScope",
    page_icon="\U0001f52d",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Inject cosmic theme
inject_cosmic_css()

# --- Auth gate — unauthenticated visitors land on the account page ---

if is_auth_disabled():
    logger.warning(
        "AUTH_DISABLED is set — authentication gate bypassed. "
        "Intended for local development only; do not use in production."
    )

if account_gate_required(auth_session.is_authenticated()):
    from views.account import render_account

    render_account()
    st.stop()

# --- Session State Initialization ---

# Stripe redirects land on the portal root with a ?billing= hint. Surface the
# outcome once, then drop the param so a refresh does not repeat the notice.
_billing_return = st.query_params.get("billing")
if _billing_return:
    st.query_params.clear()
    _billing_messages = {
        "success": "Checkout complete.",
        "cancelled": "Checkout cancelled — no charge was made.",
        "portal": "Returned from the billing portal.",
    }
    st.toast(_billing_messages.get(_billing_return, f"Billing returned: {_billing_return}"))

if "config" not in st.session_state:
    st.session_state.config = load_config()

config = st.session_state.config

if "alpaca" not in st.session_state:
    st.session_state.alpaca = AlpacaClient(
        host=config.seestar_ip,
        port=config.seestar_port,
        alp_host=config.seestar_alp_host,
        alp_port=config.seestar_alp_port,
        img_port=config.seestar_img_port,
    )

if "stellarium" not in st.session_state:
    st.session_state.stellarium = StellariumClient(
        host=config.stellarium_host,
        port=config.stellarium_port,
    )

if "connected" not in st.session_state:
    st.session_state.connected = False

alpaca = st.session_state.alpaca
stellarium = st.session_state.stellarium

# --- Auto-connect on first load ---


def _recover_by_discovery(cfg, alp):
    """The configured address is silent — look for the scope on the LAN.

    The S50 takes a DHCP lease and has changed address more than once, while
    SEESTAR_IP (.env), portal/config.toml and alp-config/config.toml each pin it
    separately. Scanning is how the app copes without all three being edited.
    """
    from clients.discovery import find_seestar

    with st.spinner("\U0001f50d No scope at " f"`{alp.host}:{alp.port}` — sweeping the LAN..."):
        found = find_seestar(known_ip=alp.host)

    if not found:
        return False
    cfg.set_discovered_ip(found.ip)
    found.configured_ip = alp.host
    # Rebuild the client against the address that actually answered.
    st.session_state.alpaca = AlpacaClient(
        host=found.ip,
        port=found.port,
        alp_host=cfg.seestar_alp_host,
        alp_port=cfg.seestar_alp_port,
        img_port=cfg.seestar_img_port,
    )
    st.session_state["discovered_scope"] = found
    logger.warning(
        "Scope found at %s but config says %s — update .env, portal/config.toml "
        "and alp-config/config.toml, or set SEESTAR_SUBNET",
        found.ip,
        alp.host,
    )
    return True


if not st.session_state.connected and config.auto_connect:
    with st.spinner("\U0001f52d Connecting to Seestar S50..."):
        results = alpaca.connect_all()
        if (
            not any(results.values())
            and config.scope_autodiscover
            and _recover_by_discovery(config, alpaca)
        ):
            alpaca = st.session_state.alpaca
            results = alpaca.connect_all()
        success_count = sum(1 for v in results.values() if v)
        # "connected" means at least one device answered — not "we tried".
        st.session_state.connected = success_count > 0
        if success_count == 5:
            logger.info("All 5 ALPACA devices connected")
        elif success_count:
            failed = [k for k, v in results.items() if not v]
            logger.warning(f"Failed to connect: {', '.join(failed)}")
        else:
            logger.warning("No ALPACA devices reachable at %s", config.seestar_ip)

if "alpaca" in st.session_state and st.session_state.alpaca is not alpaca:
    alpaca = st.session_state.alpaca

# --- Sidebar ---

with st.sidebar:
    render_sidebar_brand()

    st.divider()

    # If we are talking to a discovered address that differs from config, say
    # so loudly. Silently papering over a stale IP would hide it until the next
    # subnet change, when there is nothing left to discover from.
    _found = st.session_state.get("discovered_scope")
    if _found is not None:
        with st.sidebar:
            st.warning(
                f"\U0001f50d **Scope found at `{_found.ip}`** but "
                f"`portal/config.toml` says `{_found.configured_ip}`.\n\n"
                "Update `.env` (SEESTAR_IP), `portal/config.toml` and "
                "`alp-config/config.toml`, or set a DHCP reservation on the "
                "router.",
                icon=None,
            )

    # Connection status with icons
    if not st.session_state.connected:
        st.warning(
            f"\U0001f50c **Scope offline** — nothing answered at "
            f"`{config.seestar_ip}:{config.seestar_port}`.\n\n"
            "Check that the S50 is powered on, on the same LAN, and that "
            "ALPACA is enabled in the Seestar app."
        )
    render_connection_status(alpaca, stellarium)

    if st.button("\u26a1 Reconnect All", use_container_width=True):
        results = alpaca.connect_all()
        up = [d for d, ok in results.items() if ok]
        st.session_state.connected = bool(up)
        if not up:
            st.error("No devices responded. Is the S50 powered on?")
        else:
            st.success(f"Connected: {', '.join(up)}")

    st.divider()

    # Page navigation with icons
    page = render_nav_radio()

# Billing is a sub-view of Account; drop it as soon as we leave Account.
if page != "Account":
    st.session_state.pop("show_billing", None)

# --- Page Routing ---

if page == "Dashboard":
    from views.dashboard import render_dashboard

    render_dashboard(alpaca, stellarium, config)

elif page == "Conditions":
    from views.conditions import render_conditions

    render_conditions(config)

elif page == "Live Status":
    from views.live_status import render_live_status

    render_live_status(alpaca)

elif page == "Sky Map":
    from views.skymap import render_skymap

    render_skymap(config)

elif page == "GoTo":
    from views.goto import render_goto

    render_goto(alpaca, stellarium)

elif page == "Imaging":
    from views.imaging import render_imaging

    render_imaging(alpaca, config)

elif page == "Stacking":
    from views.stacking import render_stacking

    render_stacking(alpaca, config)

elif page == "Focus":
    from views.focus import render_focus

    render_focus(alpaca)

elif page == "Autofocus":
    from views.autofocus import render_autofocus

    render_autofocus(alpaca)

elif page == "Plate Solve":
    from views.platesolve import render_platesolve

    render_platesolve(alpaca)

elif page == "Sequence":
    from views.sequence import render_sequence

    render_sequence(alpaca, stellarium)

elif page == "Gallery":
    from views.gallery import render_gallery

    render_gallery()

elif page == "Sessions":
    from views.sessions import render_sessions

    render_sessions()

elif page == "Settings":
    from views.settings import render_settings

    render_settings(config, alpaca, stellarium)

elif page == "Account":
    if st.session_state.get("show_billing"):
        from views.checkout import render_checkout

        render_checkout()
    else:
        from views.account import render_account

        render_account()

else:
    # Unknown nav label — surface it instead of rendering a blank page.
    st.error(f"Unknown page: {page!r}. Check NAV_ITEMS in views/theme.py.")
