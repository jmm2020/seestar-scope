"""TOML configuration loader for SeestarScope."""

import os
import toml
from pathlib import Path
from typing import Any, Optional


# Default config path relative to project root
DEFAULT_CONFIG_PATH = Path(__file__).parent / "config.toml"


def _require_env(var: str) -> str:
    """Return the value of a required environment variable, raising if unset or empty."""
    val = os.environ.get(var)
    if not val:
        raise ValueError(f"{var} is required but not set. Add it to your .env file.")
    return val


def _format_toml_value(value) -> str:
    """Render a Python value the way config.toml is written by hand."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:g}"
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'

def _comment_offset(remainder: str) -> int | None:
    """Index of the "#" that starts a trailing comment, or None.

    Skips "#" inside quoted values. The naive shortcut — "if the line has a
    quote, there is no comment" — silently dropped the annotation on
    save_directory = "./captures"      # where to save captured images.
    """
    in_str = False
    quote = ""
    skip = False
    for i, ch in enumerate(remainder):
        if skip:
            # This character is the second half of an escape pair, so it cannot
            # close the string. Handling only the backslash made \" terminate
            # the value early and mis-scanned the rest of the line.
            skip = False
            continue
        if in_str:
            if ch == "\\":
                skip = True
            elif ch == quote:
                in_str = False
            continue
        if ch in '"\'':
            in_str = True
            quote = ch
        elif ch == "#":
            return i
    return None



def update_config_text(original: str, updates: dict[str, dict[str, object]]) -> str:
    """Change values in TOML text without touching anything else.

    ``toml.dump()`` re-serialises the whole document and silently discards every
    comment and the blank lines and alignment that make the file readable. The
    Settings page used to do exactly that on every Save: 57 lines became 35 and
    all 20 comment lines disappeared — including the notes explaining why
    ``autodiscover`` exists and that the site coordinates must match ``.env``.

    Because ``portal/config.toml`` is bind-mounted from the repo (see
    docker-compose.yml), that destruction landed in the working tree rather than
    evaporating with the container, so it needed fixing rather than tolerating.

    This edits only the lines whose key is in ``updates`` (``{section: {key:
    value}}``; use ``""`` for the document root), preserving each line's leading
    whitespace and trailing comment. Keys missing from an existing section are
    appended to it; missing sections are added at the end.
    """
    lines = original.split("\n")
    out: list[str] = []
    current = ""
    handled: set[tuple[str, str]] = set()
    # Where to insert keys added to a section that already exists.
    section_end: dict[str, int] = {}

    # First pass: record the last line index belonging to each section.
    sec = ""
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            sec = stripped[1:-1].strip()
            continue
        if stripped and not stripped.startswith("#") and "=" in stripped:
            section_end[sec] = i
    if section_end:
        section_end[""] = section_end.get("", max(section_end.values()))

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            new_section = stripped[1:-1].strip()
            # Before leaving the old section, append any keys it was missing.
            for key, value in updates.get(current, {}).items():
                if (current, key) not in handled:
                    out.append(f"{key} = {_format_toml_value(value)}")
                    handled.add((current, key))
            out.append(line)
            current = new_section
            continue

        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in updates.get(current, {}) and (current, key) not in handled:
                handled.add((current, key))
                indent = line[: len(line) - len(line.lstrip())]
                remainder = stripped.split("=", 1)[1]
                hash_at = _comment_offset(remainder)
                comment = ""
                if hash_at is not None:
                    comment = remainder[hash_at:].rstrip()
                written = f"{indent}{key} = {_format_toml_value(updates[current][key])}"
                if comment:
                    # Re-anchor the trailing comment at the column it already
                    # occupied, so a save that changes no value leaves the file
                    # byte-identical instead of reflowing every aligned "#" in
                    # the section.
                    target = line.find("#")
                    if target > len(written):
                        written = written.ljust(target)
                    else:
                        written += "  "
                out.append(written + comment)
                continue

        out.append(line)

    # Keys for the section that was last open, plus any brand-new sections.
    for key, value in updates.get(current, {}).items():
        if (current, key) not in handled:
            handled.add((current, key))
            out.insert(section_end.get(current, len(out) - 1) + 1, f"{key} = {_format_toml_value(value)}")

    for sec, pairs in updates.items():
        if sec in ("", current) or sec in section_end:
            continue
        missing = {k: v for k, v in pairs.items() if (sec, k) not in handled}
        if not missing:
            continue
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{sec}]")
        for key, value in missing.items():
            out.append(f"{key} = {_format_toml_value(value)}")
            handled.add((sec, key))

    return "\n".join(out)


def write_config_values(path, updates: dict[str, dict[str, object]]) -> None:
    """Atomically apply update_config_text() to a file, preserving comments."""
    target = Path(path)
    text = target.read_text() if target.exists() else ""
    updated = update_config_text(text, updates)
    if updated == text:
        return
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(updated)
    # os.replace keeps the inode's permissions; the tmp file would otherwise be
    # created with the default mode and show up as a 100755 -> 100644 diff.
    if target.exists():
        import stat

        os.chmod(tmp, stat.S_IMODE(target.stat().st_mode))
    tmp.replace(path)


class Config:
    """Configuration wrapper with dot-access and defaults."""

    def __init__(self, data: dict):
        self._data = data

    def get(self, key: str, default: Any = None) -> Any:
        """Get a top-level config value."""
        return self._data.get(key, default)

    @property
    def seestar(self) -> dict:
        return self._data.get("seestar", {})

    @property
    def stellarium(self) -> dict:
        return self._data.get("stellarium", {})

    @property
    def ui(self) -> dict:
        return self._data.get("ui", {})

    @property
    def imaging(self) -> dict:
        return self._data.get("imaging", {})

    @property
    def catalog(self) -> dict:
        return self._data.get("catalog", {})

    @property
    def site(self) -> dict:
        return self._data.get("site", {})

    def set_discovered_ip(self, ip: str) -> None:
        """Record an address found by LAN scanning, for this config instance.

        Lives on the object rather than in os.environ: config is held in
        st.session_state, so each browser session gets its own discovery result
        instead of mutating process-wide state that every other session shares.
        """
        self._discovered_ip = ip

    @property
    def discovered_ip(self) -> Optional[str]:
        return getattr(self, "_discovered_ip", None)

    @property
    def ip_source(self) -> str:
        """Which layer won for seestar_ip — surfaced on the Settings page."""
        if getattr(self, "_discovered_ip", None):
            return "discovered"
        if os.environ.get("SEESTAR_IP"):
            return "SEESTAR_IP (.env)"
        return "portal/config.toml"

    @property
    def seestar_ip(self) -> str:
        # Precedence: a live LAN discovery result (set once per session by
        # app.py) > SEESTAR_IP from .env > portal/config.toml.
        #
        # Discovery exists because the S50's DHCP lease is not stable — it has
        # moved 192.168.0.132 -> 192.168.1.136 -> 192.168.1.137 — and each move
        # meant editing three files that all read the address separately. The
        # scanned address wins so a stale config still produces a working app.
        discovered = getattr(self, "_discovered_ip", None)
        if discovered:
            return discovered
        return os.environ.get("SEESTAR_IP", self.seestar.get("ip_address", "192.168.0.132"))

    @property
    def scope_autodiscover(self) -> bool:
        """Whether to sweep the LAN when the configured address is silent."""
        env = os.environ.get("SEESTAR_AUTODISCOVER", "").strip().lower()
        if env in ("1", "true", "yes", "on"):
            return True
        if env in ("0", "false", "no", "off"):
            return False
        return bool(self.seestar.get("autodiscover", True))

    @property
    def seestar_port(self) -> int:
        return int(os.environ.get("SEESTAR_PORT", self.seestar.get("alpaca_port", 32323)))

    @property
    def seestar_alp_host(self) -> str:
        toml_default = self.seestar.get("alp_host", "localhost")
        return os.environ.get("ALP_HOST") or os.environ.get("SEESTAR_ALP_HOST") or toml_default

    @property
    def seestar_alp_port(self) -> int:
        toml_default = self.seestar.get("alp_port", 5555)
        raw = os.environ.get("ALP_PORT") or os.environ.get("SEESTAR_ALP_PORT") or toml_default
        return int(raw)

    @property
    def seestar_img_port(self) -> int:
        toml_default = self.seestar.get("img_port", 7556)
        raw = os.environ.get("ALP_IMG_PORT") or os.environ.get("SEESTAR_IMG_PORT") or toml_default
        return int(raw)

    @property
    def stellarium_host(self) -> str:
        return os.environ.get("STELLARIUM_HOST", self.stellarium.get("host", "localhost"))

    @property
    def stellarium_port(self) -> int:
        return int(os.environ.get("STELLARIUM_PORT", self.stellarium.get("port", 8090)))

    @property
    def auto_connect(self) -> bool:
        return self.seestar.get("auto_connect", True)

    @property
    def ui_port(self) -> int:
        return self.ui.get("port", 8502)

    @property
    def theme(self) -> str:
        return self.ui.get("theme", "dark")

    @property
    def refresh_interval(self) -> int:
        return self.ui.get("refresh_interval_seconds", 2)

    @property
    def default_gain(self) -> int:
        return self.imaging.get("default_gain", 80)

    @property
    def default_exposure(self) -> float:
        return self.imaging.get("default_exposure_seconds", 10)

    @property
    def save_directory(self) -> str:
        return self.imaging.get("save_directory", "./captures")

    @property
    def auto_save(self) -> bool:
        return self.imaging.get("auto_save", False)

    @property
    def use_builtin_catalog(self) -> bool:
        return self.catalog.get("use_builtin", True)

    @property
    def use_stellarium_lookup(self) -> bool:
        return self.catalog.get("use_stellarium_lookup", True)

    @property
    def site_latitude(self) -> float:
        return float(os.environ.get("SITE_LAT", self.site.get("latitude", 37.12)))

    @property
    def site_longitude(self) -> float:
        return float(os.environ.get("SITE_LON", self.site.get("longitude", -123.45)))

    @property
    def site_elevation_m(self) -> float:
        return float(os.environ.get("SITE_ELEVATION_M", self.site.get("elevation_m", 0.0)))

    @property
    def site_name(self) -> str:
        return os.environ.get("SITE_NAME", self.site.get("name", "My Observatory"))

    # Auth + Billing (Phase 5a — Supabase + Stripe).
    # Required secrets raise ValueError on access if unset; optional price IDs return None.

    @property
    def supabase_url(self) -> str:
        return _require_env("SUPABASE_URL")

    @property
    def supabase_anon_key(self) -> str:
        return _require_env("SUPABASE_ANON_KEY")

    @property
    def supabase_service_role_key(self) -> str:
        return _require_env("SUPABASE_SERVICE_ROLE_KEY")

    @property
    def supabase_jwt_secret(self) -> str:
        return _require_env("SUPABASE_JWT_SECRET")

    @property
    def stripe_secret_key(self) -> str:
        return _require_env("STRIPE_SECRET_KEY")

    @property
    def stripe_webhook_secret(self) -> str:
        return _require_env("STRIPE_WEBHOOK_SECRET")

    @property
    def stripe_watch_price_id(self) -> str | None:
        return os.environ.get("STRIPE_WATCH_PRICE_ID") or None

    @property
    def stripe_control_price_id(self) -> str | None:
        return os.environ.get("STRIPE_CONTROL_PRICE_ID") or None


def load_config(path: str | Path | None = None) -> Config:
    """Load configuration from TOML file.

    Args:
        path: Path to config.toml. If None, uses default location.

    Returns:
        Config object with all settings.
    """
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if config_path.exists():
        data = toml.load(config_path)
    else:
        data = {}
    return Config(data)
