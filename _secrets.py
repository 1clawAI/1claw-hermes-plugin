"""Read settings and keys the way Hermes asks plugins to.

``agent.secret_scope.get_secret`` honours the active profile, so a gateway serving
several agents never hands this plugin another agent's 1Claw key. Hermes releases
without it fall back to the process environment.
"""

from __future__ import annotations

import os

try:
    from agent.secret_scope import get_secret as _get_secret
except ImportError:  # Hermes before secret scopes
    _get_secret = None


def secret(name: str, default: str = "") -> str:
    if _get_secret is not None:
        val = _get_secret(name, default)
    else:
        val = os.environ.get(name, default)
    return (val if val is not None else default).strip()
