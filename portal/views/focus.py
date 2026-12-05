"""Focuser control page."""

import logging
import time

import streamlit as st

logger = logging.getLogger(__name__)

# Position tolerance in steps. The focuser reports integer positions and a
# move can settle one step off, so anything tighter invites false failures.
_POSITION_TOLERANCE = 1
_MOVE_TIMEOUT_S = 20
_FLASH_KEY = "focus_flash"


def _clamp(target: int, max_step: int) -> int:
    """Keep absolute moves inside the focuser's travel.

    The step buttons used to send current_pos +/- 100 with no bounds, so from a
    low starting position they issued negative absolute positions, which the
    firmware rejects with a bare Invalid value error.
    """
    if not isinstance(max_step, int) or max_step <= 0:
        max_step = 2600
    return max(0, min(int(target), max_step))


def _set_flash(message: str) -> None:
    st.session_state[_FLASH_KEY] = message


def _render_flash() -> None:
    message = st.session_state.pop(_FLASH_KEY, None)
    if message:
        st.success(message)


def _move_and_verify(alpaca, target: int, max_step: int) -> None:
    """Dispatch an absolute move, then confirm the focuser got there.

    ALPACA accepts a Move as soon as it is queued, so resp.success only proves
    the command reached the bridge — the same dispatch-vs-execution gap that
    made the mount buttons report green while the scope did nothing.
    """
    target = _clamp(target, max_step)
    resp = alpaca.move_focuser(target)
    if not resp.success:
        st.error(f"Move to {target} refused: {resp.error_message or f'error {resp.error_number}'}")
        return

    deadline = time.time() + _MOVE_TIMEOUT_S
    last = None
    while time.time() < deadline:
        try:
            last = alpaca.get_focuser_status().get("position")
        except Exception as exc:  # transient read failure: keep polling
            logger.debug("focus verify read failed: %s", exc)
            last = None
        if last is not None and abs(int(last) - target) <= _POSITION_TOLERANCE:
            _set_flash(f"\u2705 Focuser at {last} (requested {target}).")
            st.rerun()
        time.sleep(1)

    st.warning(
        f"Move to {target} accepted but the focuser reports "
        f"{last if last is not None else 'no position'} after {_MOVE_TIMEOUT_S}s. "
        "It may still be travelling — refresh to check."
    )


def render_focus(alpaca):
    """Render focuser controls."""
    from views.theme import render_page_header

    render_page_header(
        "\U0001f52d Focuser",
        "Manual step moves. For an automated sweep use Autofocus.",
    )
    _render_flash()

    try:
        status = alpaca.get_focuser_status()
        current_pos = status.get("position")
        temperature = status.get("temperature")
        max_step = status.get("maxstep") or 2600
    except Exception as e:
        st.error(f"Failed to read focuser status: {e}")
        return

    if current_pos is None:
        st.info(
            f"\U0001f50c No focuser position from `{alpaca.host}:{alpaca.port}`. "
            "Power on the scope and press **\u26a1 Reconnect All** — controls are "
            "disabled until it answers."
        )

    col_pos, col_temp = st.columns(2)
    with col_pos:
        pos_str = f"{current_pos} / {max_step}" if current_pos is not None else "N/A"
        st.metric(
            "Current Position",
            pos_str,
            help=f"Focuser step position (range: 0\u2013{max_step}). "
            f"0 = lens closest to sensor (infinity focus direction), "
            f"{max_step} = lens furthest out. Best star focus is "
            f"typically in the lower-to-middle range.",
        )
        if current_pos is not None:
            st.progress(min(1.0, max(0.0, current_pos / max_step)))
    with col_temp:
        temp_str = (
            f"{temperature:.1f}\u00b0C / {temperature * 9 / 5 + 32:.1f}\u00b0F"
            if temperature is not None
            else "N/A"
        )
        st.metric(
            "Temperature",
            temp_str,
            help="Focuser/sensor temperature. Focus drifts as temperature changes "
            "\u2014 re-focus if temp shifts more than 2-3\u00b0C.",
        )

    st.divider()

    st.subheader("Step Adjustment")
    st.caption(
        "Fine (\u00b110) for dialing in sharp focus, coarse (\u00b1100) for large moves. "
        "Point at a bright star, take short exposures, and adjust until the star "
        "is the smallest, sharpest pinpoint."
    )
    _render_step_buttons(alpaca, current_pos, max_step)

    st.divider()

    _render_position_input(alpaca, current_pos, max_step)


def _render_step_buttons(alpaca, current_pos, max_step: int) -> None:
    disabled = current_pos is None
    cols = st.columns([1, 1, 1, 1, 2])
    deltas = [(-100, "<< -100"), (-10, "< -10"), (10, "> +10"), (100, ">> +100")]
    for col, (delta, label) in zip(cols, deltas):
        with col:
            if st.button(
                label,
                use_container_width=True,
                disabled=disabled,
                key=f"focus_step_{delta}",
            ):
                # Label says what it asks for; the helper clamps to travel limits.
                _move_and_verify(alpaca, current_pos + delta, max_step)


def _render_position_input(alpaca, current_pos, max_step: int) -> None:
    st.subheader("Move to Position")
    st.caption("Enter an exact focuser position to move to directly.")
    col_input, col_btn = st.columns([3, 1], vertical_alignment="bottom")
    with col_input:
        target = st.number_input(
            "Target Position",
            min_value=0,
            max_value=int(max_step),
            value=int(current_pos) if current_pos is not None else 0,
            step=10,
            help=f"Absolute focuser step position (0\u2013{max_step}). "
            f"If you know your best focus from a previous session, "
            f"enter it here to return quickly.",
        )
    with col_btn:
        if st.button(
            "Move",
            type="primary",
            use_container_width=True,
            disabled=current_pos is None or not alpaca.connected_devices.get("focuser"),
        ):
            _move_and_verify(alpaca, int(target), max_step)
