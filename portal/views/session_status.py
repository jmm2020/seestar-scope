"""Shared Seestar view-state vocabulary.

The Dashboard and the Imaging page both translate the raw strings the scope
reports (`mode`, `stage`) into human labels. Those mappings used to be written
out twice — once inline in views/dashboard.py and once as module constants in
views/imaging.py — so they had already started to drift.
"""

MODE_LABELS = {
    "star": "Deep Sky",
    "moon": "Lunar",
    "sun": "Solar",
    "scenery": "Scenery",
    "planet": "Planetary",
}

STAGE_LABELS = {
    "ContinuousExposure": "Live Preview",
    "Stack": "Stacking",
    "RTSP": "Video Stream",
    "AutoGoto": "Slewing",
    "3PPA": "Plate Solving",
}

STATE_LABELS = {
    "working": "Working",
    "idle": "Idle",
}


def mode_label(mode: str) -> str:
    return MODE_LABELS.get(mode, mode.title()) if mode else "Unknown"


def stage_label(stage: str) -> str:
    return STAGE_LABELS.get(stage, stage) if stage else "Unknown"


def state_label(state: str) -> str:
    return STATE_LABELS.get(state, state.title()) if state else "Unknown"


def elapsed_label(lapse_ms) -> str | None:
    """Format session elapsed time, or None when there is no session yet."""
    if not lapse_ms or lapse_ms <= 0:
        return None
    mins = lapse_ms / 60000
    return f"{mins / 60:.1f}h" if mins >= 60 else f"{mins:.0f}m"
