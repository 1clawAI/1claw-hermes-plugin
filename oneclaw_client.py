"""A small 1Claw API client for the Hermes plugin. Standard library only.

It does three things: exchange the agent key for a short-lived token, read a
secret, and ask 1Claw to make an HTTP call through a binding. Secret values and
keys are never logged, and error messages carry the HTTP status and 1Claw's own
reason, not the request.
"""

from __future__ import annotations

import base64
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from ._secrets import secret

DEFAULT_API = "https://api.1claw.co"
KEY_ENV = "ONECLAW_AGENT_API_KEY"
_TIMEOUT = 20.0
_CTX = ssl.create_default_context()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so a 30x can never carry the agent key or token to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib then raises HTTPError with the 30x status


_OPENER = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_CTX))


def open_no_redirect(req: urllib.request.Request, *, timeout: float):
    """``urlopen`` for requests that carry a credential: the answer comes from the host we asked, or it is an error."""
    return _OPENER.open(req, timeout=timeout)


class OneClawError(Exception):
    """A failed 1Claw call. ``kind`` is auth | denied | not_found | network | approval | other."""

    def __init__(self, message: str, *, kind: str = "other", status: int = 0, body: Any = None):
        super().__init__(message)
        self.kind, self.status, self.body = kind, status, body


def is_1claw_host(url: str) -> bool:
    """True when *url* is HTTPS on 1claw.co (or loopback, for tests and local daemons).

    The agent key is only ever sent to a host that passes this check, so a
    mistyped or hostile base URL cannot collect it.
    """
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    return u.scheme == "https" and (host == "1claw.co" or host.endswith(".1claw.co"))


def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


class OneClawClient:
    """One agent's connection to 1Claw. Thread-safe; the token is cached until shortly before it expires."""

    def __init__(self, api_key: str, *, api_url: str = "", vault_id: str = "", timeout: float = _TIMEOUT):
        self._key = (api_key or "").strip()
        self.api_url = (api_url or secret("ONECLAW_API_URL") or DEFAULT_API).rstrip("/")
        self._vault_id = (vault_id or "").strip()
        self._timeout = timeout
        self._lock = threading.Lock()
        self._token = ""
        self._token_exp = 0.0
        self._claims: dict = {}
        self._vault_ids: list[str] = []

    # -- plumbing ---------------------------------------------------------

    def _request(self, method: str, path: str, *, body: Any = None, token: str = "", timeout: Optional[float] = None) -> Any:
        if not is_1claw_host(self.api_url):
            raise OneClawError(f"refusing to send the agent credential to {self.api_url}: not a 1claw.co host", kind="auth")
        headers = {"Accept": "application/json", "User-Agent": "hermes-1claw"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.api_url + path, data=data, headers=headers, method=method)
        try:
            with open_no_redirect(req, timeout=timeout or self._timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            try:
                parsed = json.loads(e.read() or b"{}")
            except Exception:
                parsed = {}
            detail = str(parsed.get("detail") or parsed.get("title") or parsed.get("error") or e.reason)[:400]
            kind = {401: "auth", 403: "denied", 404: "not_found"}.get(e.code, "other")
            e.close()
            raise OneClawError(f"1Claw answered {e.code}: {detail}", kind=kind, status=e.code, body=parsed) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise OneClawError(f"could not reach 1Claw: {type(e).__name__}", kind="network") from None
        except json.JSONDecodeError:
            raise OneClawError("1Claw sent a reply that was not JSON", kind="other") from None

    def token(self, *, force: bool = False) -> str:
        with self._lock:
            if self._token and not force and time.time() < self._token_exp - 30:
                return self._token
            if not self._key:
                raise OneClawError(f"{KEY_ENV} is not set", kind="auth")
            out = self._request("POST", "/v1/auth/agent-token", body={"api_key": self._key})
            tok = str(out.get("access_token") or "")
            if not tok:
                raise OneClawError("1Claw returned no access token", kind="auth")
            self._claims = _jwt_claims(tok)
            exp = self._claims.get("exp")
            ttl = out.get("expires_in")
            self._token_exp = float(exp) if isinstance(exp, (int, float)) else time.time() + float(ttl or 300)
            self._vault_ids = [str(v) for v in (out.get("vault_ids") or self._claims.get("vault_ids") or [])]
            self._agent_id_hint = str(out.get("agent_id") or "")
            self._token = tok
            return tok

    def _authed(self, method: str, path: str, *, body: Any = None, timeout: Optional[float] = None) -> Any:
        try:
            return self._request(method, path, body=body, token=self.token(), timeout=timeout)
        except OneClawError as e:
            if e.status != 401:
                raise
        return self._request(method, path, body=body, token=self.token(force=True), timeout=timeout)

    # -- identity ---------------------------------------------------------

    def agent_id(self) -> str:
        self.token()
        explicit = secret("ONECLAW_AGENT_ID")
        claims = self._claims
        sub = str(claims.get("agent_id") or claims.get("sub") or "")
        for prefix in ("agent:", "agent_"):
            if sub.startswith(prefix):
                sub = sub[len(prefix):]
        found = explicit or getattr(self, "_agent_id_hint", "") or sub
        if not found:
            raise OneClawError("could not work out this agent's id; set ONECLAW_AGENT_ID", kind="auth")
        return found

    def vault_id(self) -> str:
        if self._vault_id:
            return self._vault_id
        self.token()
        env = secret("ONECLAW_VAULT_ID")
        if env:
            return env
        if len(self._vault_ids) == 1:
            return self._vault_ids[0]
        if not self._vault_ids:
            raise OneClawError("this agent has no vault; set vault_id", kind="denied")
        raise OneClawError(f"this agent can reach {len(self._vault_ids)} vaults; set vault_id to choose one", kind="other")

    # -- secrets ----------------------------------------------------------

    def get_secret(self, path: str, *, vault_id: str = "") -> str:
        vid = vault_id or self.vault_id()
        out = self._authed("GET", f"/v1/vaults/{urllib.parse.quote(vid, safe='')}/secrets/{urllib.parse.quote(path, safe='')}")
        value = out.get("value")
        if not isinstance(value, str):
            raise OneClawError(f"secret {path!r} has no readable value", kind="other")
        return value

    # -- brokered calls ---------------------------------------------------

    def list_bindings(self) -> list[dict]:
        out = self._authed("GET", f"/v1/agents/{self.agent_id()}/bindings")
        rows = out.get("bindings") if isinstance(out, dict) else out
        return [r for r in (rows or []) if isinstance(r, dict)]

    def execute(self, binding: str, *, method: str = "GET", path: str = "/", headers: Optional[dict] = None,
                body: Any = None, mode: str = "", timeout: float = 60.0) -> dict:
        """Ask 1Claw to make one HTTP call with the binding's credential. The credential never comes back."""
        params: dict[str, Any] = {"method": method.upper(), "path": path}
        if headers:
            params["headers"] = headers
        if body is not None:
            params["body"] = body
        payload: dict[str, Any] = {"binding": binding, "intent_type": "http", "params": params}
        if mode:
            payload["execution_mode"] = mode
        return self._authed("POST", f"/v1/agents/{self.agent_id()}/execute", body=payload, timeout=timeout)


_CLIENTS: dict[tuple, OneClawClient] = {}
_CLIENTS_LOCK = threading.Lock()


def client_from_env(environ: Optional[dict] = None, *, key_env: str = KEY_ENV, api_url: str = "", vault_id: str = "") -> OneClawClient:
    """The shared client for this key and API, so the token is exchanged once per process."""
    if environ is not None:  # the secret source passes the environment Hermes gave it
        key = str(environ.get(key_env) or "").strip()
        api = (api_url or environ.get("ONECLAW_API_URL") or DEFAULT_API).rstrip("/")
    else:
        key = secret(key_env)
        api = (api_url or secret("ONECLAW_API_URL") or DEFAULT_API).rstrip("/")
    ident = (key, api, vault_id)
    with _CLIENTS_LOCK:
        c = _CLIENTS.get(ident)
        if c is None:
            c = _CLIENTS[ident] = OneClawClient(key, api_url=api, vault_id=vault_id)
        return c
