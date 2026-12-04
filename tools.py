"""Brokered API calls: the agent names a binding, 1Claw makes the call.

The credential behind a binding stays in the vault. 1Claw checks the agent's
policy and limits, adds the credential, calls the upstream API and returns the
response. Nothing in these tools can return the credential itself.
"""

from __future__ import annotations

import json
import os
from typing import Any

from .oneclaw_client import KEY_ENV, OneClawError, client_from_env

_MAX_REPLY = 60_000

CALL_SCHEMA = {
    "description": (
        "Call an external API through 1Claw without holding its key. Name a binding (see oneclaw_bindings) and "
        "give the method and path; 1Claw adds the credential, enforces this agent's limits and returns the "
        "response. A reply with status 'awaiting_approval' means a person has been asked: do not retry, poll "
        "with oneclaw_bindings or tell the user."
    ),
    "parameters": {
        "type": "object",
        "required": ["binding", "path"],
        "properties": {
            "binding": {"type": "string", "description": "Binding name, for example 'stripe-api'"},
            "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"], "description": "Default GET"},
            "path": {"type": "string", "description": "Path and query on the bound API, for example '/v1/customers?limit=3'"},
            "body": {"description": "JSON body for POST, PUT and PATCH"},
            "headers": {"type": "object", "description": "Extra request headers. Never an Authorization header: 1Claw adds it."},
        },
    },
}

BINDINGS_SCHEMA = {
    "description": "List the API bindings this agent may call through 1Claw, with the host each one reaches.",
    "parameters": {"type": "object", "properties": {}},
}

_FORBIDDEN_HEADERS = {"authorization", "x-api-key", "proxy-authorization", "cookie"}


def _err(message: str, **extra: Any) -> str:
    return json.dumps({"error": str(message)[:600], **extra}, ensure_ascii=False)


def available() -> bool:
    return bool(os.environ.get(KEY_ENV, "").strip())


def oneclaw_bindings(args: dict, **_: Any) -> str:
    try:
        rows = client_from_env().list_bindings()
    except OneClawError as e:
        return _err(e, kind=e.kind)
    keep = ("name", "binding_type", "type", "base_url", "allowed_hosts", "allowed_methods", "allowed_paths", "enabled", "description")
    return json.dumps({"bindings": [{k: r[k] for k in keep if k in r} for r in rows]}, ensure_ascii=False)


def oneclaw_call(args: dict, **_: Any) -> str:
    binding = str(args.get("binding") or "").strip()
    path = str(args.get("path") or "").strip()
    if not binding or not path:
        return _err("binding and path are both needed")
    if not path.startswith("/"):
        return _err("path must start with '/': give the path on the bound API, not a full URL")
    headers = args.get("headers") if isinstance(args.get("headers"), dict) else None
    if headers and any(str(k).lower() in _FORBIDDEN_HEADERS for k in headers):
        return _err("do not send credentials in headers: 1Claw adds the binding's credential itself")
    try:
        out = client_from_env().execute(binding, method=str(args.get("method") or "GET"), path=path,
                                        headers=headers, body=args.get("body"))
    except OneClawError as e:
        if e.status == 403:
            return _err(e, kind="denied", hint="The agent's policy or limits refused this call. Do not retry it unchanged.")
        return _err(e, kind=e.kind)
    text = json.dumps(out, ensure_ascii=False)
    if len(text) > _MAX_REPLY:
        return json.dumps({"truncated": True, "bytes": len(text), "head": text[:_MAX_REPLY]}, ensure_ascii=False)
    return text


TOOLS = (
    ("oneclaw_call", CALL_SCHEMA, oneclaw_call, "🔐", "Call an API through 1Claw without holding its key."),
    ("oneclaw_bindings", BINDINGS_SCHEMA, oneclaw_bindings, "🗂️", "List the APIs this agent may call through 1Claw."),
)
