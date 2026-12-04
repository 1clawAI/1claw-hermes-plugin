"""hermes-1claw: Hermes uses keys through 1Claw instead of holding them.

Three pieces, each usable alone:

* the ``1claw`` model provider (model traffic through Shroud; the provider key stays in the vault),
* ``oneclaw_call`` / ``oneclaw_bindings`` (API calls made by 1Claw with a stored credential),
* the ``oneclaw`` secret source (loads mapped secrets into the environment at startup),
* the ``1claw`` text-to-speech provider (voice through Shroud, like the model traffic).
"""

from __future__ import annotations

import filecmp
import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)
_HERE = Path(__file__).parent


def install_model_provider(hermes_home: Path) -> bool:
    """Put the provider profile where Hermes looks for it. True when files were written.

    Hermes loads model providers from ``<home>/plugins/model-providers/<name>/``, not from
    inside another plugin, so the profile is copied there and kept in step with this plugin.
    """
    src = _HERE / "model-providers" / "1claw"
    dst = Path(hermes_home) / "plugins" / "model-providers" / "1claw"
    changed = False
    dst.mkdir(parents=True, exist_ok=True)
    for f in ("__init__.py", "plugin.yaml"):
        if not (dst / f).exists() or not filecmp.cmp(src / f, dst / f, shallow=False):
            shutil.copyfile(src / f, dst / f)
            changed = True
    return changed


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
    try:
        from hermes_constants import get_hermes_home

        if install_model_provider(Path(get_hermes_home())):
            try:  # let this process see it too, where provider lookup happens after plugins load
                import providers

                providers.refresh_bound_home()
            except Exception:
                pass
            logger.info("hermes-1claw: installed the 1claw model provider (restart Hermes if it is not listed yet)")
    except Exception:
        logger.warning("hermes-1claw: could not install the model provider profile", exc_info=True)
