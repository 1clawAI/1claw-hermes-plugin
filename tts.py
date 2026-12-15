"""The ``1claw`` text-to-speech provider: Hermes speaks through Shroud, so the voice provider's key stays in 1Claw.

Configure it like any plugin voice:

    tts:
      provider: 1claw
      providers:
        1claw:
          model: tts-kokoro      # the upstream provider's TTS model
          voice: am_puck

The upstream provider is ``ONECLAW_SHROUD_PROVIDER`` (the same one the ``1claw`` model provider uses), and the
agent signs in with ``ONECLAW_AGENT_API_KEY``. ``ONECLAW_TTS_MODEL`` / ``ONECLAW_TTS_VOICE`` set defaults.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from ._secrets import secret
from .oneclaw_client import is_1claw_host, open_no_redirect

try:
    from agent.tts_provider import TTSProvider
except Exception:  # outside Hermes (tests): a stand-in with the same shape
    class TTSProvider:  # type: ignore[no-redef]
        pass

def _shroud_url() -> str:
    return (secret("ONECLAW_SHROUD_URL") or "https://shroud.1claw.co/v1").rstrip("/")
KEY_ENV = "ONECLAW_AGENT_API_KEY"
_TIMEOUT = 90
# What the bytes are, whatever the extension asked for. Some upstream TTS models answer WAV for any format.
_MAGIC = ((b"RIFF", "wav"), (b"OggS", "ogg"), (b"fLaC", "flac"), (b"ID3", "mp3"), (b"\xff\xfb", "mp3"),
          (b"\xff\xf3", "mp3"), (b"\xff\xf2", "mp3"))


def _sniff(data: bytes) -> Optional[str]:
    return next((ext for magic, ext in _MAGIC if data.startswith(magic)), None)


class OneClawTTS(TTSProvider):
    name = "1claw"

    @property
    def display_name(self) -> str:
        return "1Claw (through Shroud)"

    def is_available(self) -> bool:
        return bool(secret(KEY_ENV, "") and secret("ONECLAW_SHROUD_PROVIDER", ""))

    def list_models(self) -> list[dict[str, Any]]:
        m = secret("ONECLAW_TTS_MODEL", "tts-kokoro")
        return [{"id": m, "display": m}]

    def list_voices(self) -> list[dict[str, Any]]:
        v = secret("ONECLAW_TTS_VOICE", "")
        return [{"id": v}] if v else []

    @property
    def voice_compatible(self) -> bool:
        return True  # the gateway converts to Opus for voice bubbles

    def synthesize(self, text: str, output_path: str, *, voice: Optional[str] = None, model: Optional[str] = None,
                   speed: Optional[float] = None, format: str = "mp3", **extra: Any) -> str:
        key = secret(KEY_ENV, "")
        upstream = secret("ONECLAW_SHROUD_PROVIDER", "")
        if not key or not upstream:
            raise RuntimeError(f"1claw TTS needs {KEY_ENV} and ONECLAW_SHROUD_PROVIDER")
        base = _shroud_url()
        if not is_1claw_host(base):
            raise RuntimeError("1claw TTS: refusing to send the agent key: ONECLAW_SHROUD_URL is not a 1claw.co host")
        body: dict[str, Any] = {"model": model or self.list_models()[0]["id"], "input": text,
                                "voice": voice or secret("ONECLAW_TTS_VOICE", ""), "response_format": format or "mp3"}
        if speed:
            body["speed"] = speed
        req = urllib.request.Request(
            f"{base}/audio/speech", data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "hermes-1claw",
                     "X-Shroud-Agent-Key": key, "X-Shroud-Provider": upstream})
        try:
            with open_no_redirect(req, timeout=_TIMEOUT) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace")
            raise RuntimeError(f"1claw TTS: Shroud answered {e.code}: {detail}") from None
        if not data:
            raise RuntimeError("1claw TTS: empty audio")
        out = Path(output_path)
        real = _sniff(data)
        if real and out.suffix.lower().lstrip(".") not in (real, "oga" if real == "ogg" else real):
            out = out.with_suffix("." + real)
        out.write_bytes(data)
        return str(out)
