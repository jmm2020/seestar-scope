"""Local/dev auth-gate bypass controlled by the AUTH_DISABLED env flag.

Secure by default: the flag must be set to an explicit truthy value to disable
the gate. Unset, empty, or any other value keeps authentication required.
This reads the environment only; it does not touch Supabase provider or session
state.
"""

import os

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def is_auth_disabled() -> bool:
    """Return True only when AUTH_DISABLED is set to an explicit truthy value."""
    return os.environ.get("AUTH_DISABLED", "").strip().lower() in _TRUTHY


def account_gate_required(authenticated: bool) -> bool:
    """Return True when the account-page gate should block access.

    The gate blocks only an unauthenticated visitor while the bypass is off.
    """
    return not authenticated and not is_auth_disabled()
