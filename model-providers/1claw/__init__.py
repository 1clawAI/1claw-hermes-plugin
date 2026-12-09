"""1Claw as a Hermes model provider: model traffic goes through Shroud.

Hermes holds only its 1Claw agent key. The model provider's own key (OpenAI,
Anthropic, Venice and so on) stays in the vault; Shroud adds it, applies the
agent's model limits and spend caps, and redacts secrets in the traffic.

    model:
      provider: 1claw
      default: <model id as the upstream names it>

    # ~/.hermes/.env
    ONECLAW_AGENT_API_KEY=ocv_...
    ONECLAW_SHROUD_PROVIDER=venice     # which upstream Shroud should call

This file is self-contained on purpose: Hermes imports provider plugins on their
own, outside the plugin that ships them.
"""

from __future__ import annotations

import os
import urllib.parse

from providers import register_provider
from providers.base import ProviderProfile

try:  # honours the active profile, so a multi-agent gateway never sends another agent's key
    from agent.secret_scope import get_secret as _get_secret
except ImportError:  # Hermes before secret scopes
    _get_secret = None


def _secret(name: str) -> str:
    val = _get_secret(name, "") if _get_secret is not None else os.environ.get(name, "")
    return (val or "").strip()

KEY_ENV = "ONECLAW_AGENT_API_KEY"
SHROUD_URL = "https://shroud.1claw.co/v1"

# Used only when ONECLAW_SHROUD_PROVIDER is unset. First match wins.
_GUESS = (
    (("claude",), "anthropic"),
    (("gpt-", "o1", "o3", "o4", "chatgpt"), "openai"),
    (("gemini",), "google"),
    (("mistral", "codestral"), "mistral"),
    (("command-",), "cohere"),
)


def _is_1claw(url: str) -> bool:
    try:
        u = urllib.parse.urlsplit(url or "")
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    return u.scheme == "https" and (host == "1claw.co" or host.endswith(".1claw.co"))


def upstream_for(model: str = "") -> str:
    explicit = _secret("ONECLAW_SHROUD_PROVIDER").lower()
    if explicit:
        return explicit
    m = (model or "").lower()
    if "/" in m:  # "anthropic/claude-..." style ids name their upstream
        return m.split("/", 1)[0]
    for needles, name in _GUESS:
        if any(n in m for n in needles):
            return name
    return ""


class OneClawProfile(ProviderProfile):
    """Shroud speaks the OpenAI chat-completions wire and needs two extra headers."""

    def client_headers(self, *, base_url: str, api_key: str = "", has_images: bool = False):
        # The agent key goes only to 1Claw. If someone points this provider at another
        # host, send nothing extra rather than hand that host the agent's credential.
        if not _is_1claw(base_url):
            return {}
        key = (api_key or _secret(KEY_ENV)).strip()
        headers = {"X-Shroud-Agent-Key": key} if key else {}
        up = upstream_for()
        if up:
            headers["X-Shroud-Provider"] = up
        return headers

    def request_headers(self, *, base_url: str, model: str = "", user_initiated: bool = False):
        if not _is_1claw(base_url):
            return {}
        up = upstream_for(model)
        return {"X-Shroud-Provider": up} if up else {}

    def request_rejection_hint(self, *, status_code, base_url: str):
        if status_code == 400:
            return ("Shroud needs to know the upstream: set ONECLAW_SHROUD_PROVIDER (for example venice, openai, anthropic).",)
        if status_code in (401, 403):
            return ("1Claw refused this request. Check that the agent has Shroud enabled, that its policy allows "
                    "this model, and that the provider's key is stored in the vault.",)
        if status_code == 429:
            return ("The agent has reached a limit set in 1Claw (requests or daily spend).",)
        return ()

    def missing_credentials_hint(self):
        return f"Put this agent's 1Claw key in {KEY_ENV} in ~/.hermes/.env."


oneclaw = OneClawProfile(
    name="1claw",
    aliases=("oneclaw", "shroud"),
    display_name="1Claw (Shroud)",
    description="1Claw: model traffic through Shroud, provider keys stay in the vault",
    signup_url="https://1claw.co",
    env_vars=(KEY_ENV, "ONECLAW_SHROUD_URL"),
    base_url=SHROUD_URL,
    supports_health_check=False,
    supports_model_listing=False,
)

register_provider(oneclaw)
