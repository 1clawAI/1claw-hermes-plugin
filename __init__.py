"""hermes-1claw: Hermes uses keys through 1Claw instead of holding them.

What this plugin registers (the ``1claw`` model provider ships beside it, in
``model-providers/1claw``, and installs as its own plugin):

* ``oneclaw_call`` / ``oneclaw_bindings`` (API calls made by 1Claw with a stored credential),
* the ``oneclaw`` secret source (loads mapped secrets into the environment at startup),
* the ``1claw`` text-to-speech provider (voice through Shroud, like the model traffic).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def register(ctx):
    from . import tools
    from .source import OneClawSource

    ctx.register_secret_source(OneClawSource())
    try:
        from .tts import OneClawTTS

        ctx.register_tts_provider(OneClawTTS())
    except Exception:  # older Hermes without plugin TTS
        logger.debug("hermes-1claw: TTS provider not registered", exc_info=True)
    for name, schema, handler, emoji, short in tools.TOOLS:
        ctx.register_tool(name=name, toolset="oneclaw", schema=dict(schema, name=name), handler=handler,
                          check_fn=tools.available, description=short, emoji=emoji)
    try:
        # Agent keys must never reach a transcript or a log.
        ctx.register_redaction_patterns([r"ocv_[A-Za-z0-9_\-]{16,}"])
    except Exception:
        logger.debug("hermes-1claw: redaction pattern not registered", exc_info=True)
