"""1Claw as a Hermes secret source.

This is the simple mode: at startup Hermes reads the secrets you map and puts
them in its environment, as the Bitwarden and 1Password sources do. The agent
process holds those values. For anything the agent should use without holding,
prefer the ``1claw`` model provider and the ``oneclaw_call`` tool.

    secrets:
      oneclaw:
        enabled: true
        map:
          TELEGRAM_BOT_TOKEN: hermes/telegram-bot-token
"""

from __future__ import annotations

from pathlib import Path

from agent.secret_sources.base import ErrorKind, FetchResult, SecretSource, get_source_environment, is_valid_env_name

from .oneclaw_client import KEY_ENV, OneClawError, client_from_env

_KINDS = {"auth": ErrorKind.AUTH_FAILED, "network": ErrorKind.NETWORK, "not_found": ErrorKind.REF_INVALID,
          "denied": ErrorKind.AUTH_FAILED}


class OneClawSource(SecretSource):
    name = "oneclaw"
    label = "1Claw"
    shape = "mapped"
    scheme = "oneclaw"
    token_env_key = "token_env"
    default_token_env = KEY_ENV
    remediation_hints = {
        ErrorKind.NOT_CONFIGURED: "Put the agent key in {token_env} in ~/.hermes/.env and list the secrets "
                                  "under secrets.oneclaw.map in config.yaml.",
        ErrorKind.AUTH_FAILED: "1Claw rejected {token_env}, or the agent's policy does not allow reading one of "
                               "the mapped paths. Check the agent and its policies in the 1Claw dashboard.",
        ErrorKind.REF_INVALID: "A mapped path does not exist in the vault. Check secrets.oneclaw.map.",
    }

    def config_schema(self) -> dict:
        return {
            "enabled": {"description": "Master switch", "default": False},
            "map": {"description": "ENV_NAME: vault/path pairs to load at startup", "default": {}},
            "vault_id": {"description": "Vault to read from; found automatically when the agent has one", "default": ""},
            "token_env": {"description": "Env var holding the 1Claw agent key", "default": KEY_ENV},
            "api_url": {"description": "1Claw API base URL", "default": "https://api.1claw.co"},
            "override_existing": {"description": "Vault values replace .env/shell values", "default": False},
        }

    def fetch(self, cfg: dict, home_path: Path) -> FetchResult:
        result = FetchResult()
        try:
            cfg = cfg if isinstance(cfg, dict) else {}
            mapping = cfg.get("map")
            if not isinstance(mapping, dict) or not mapping:
                return result.fail("secrets.oneclaw.map is empty: nothing to load", ErrorKind.NOT_CONFIGURED)
            env = get_source_environment()
            token_env = self.token_env(cfg)
            if not str(env.get(token_env) or "").strip():
                return result.fail(f"{token_env} is not set", ErrorKind.NOT_CONFIGURED)
            client = client_from_env(env, key_env=token_env, api_url=str(cfg.get("api_url") or ""),
                                     vault_id=str(cfg.get("vault_id") or ""))
            for var, ref in mapping.items():
                var, ref = str(var), str(ref or "").strip()
                if ref.startswith("oneclaw://"):
                    ref = ref[len("oneclaw://"):]
                if not is_valid_env_name(var) or not ref:
                    result.warnings.append(f"skipped {var!r}: not a valid name or path")
                    continue
                try:
                    value = client.get_secret(ref)
                except OneClawError as e:
                    if e.kind in ("auth", "network"):
                        # Nothing else will work either; fail the whole source so Hermes can report it once.
                        return result.fail(str(e), _KINDS[e.kind])
                    result.warnings.append(f"{var}: {e}")
                    continue
                if not value:
                    result.warnings.append(f"{var}: the vault returned an empty value")
                    continue
                result.secrets[var] = value
            if not result.secrets:
                return result.fail("none of the mapped secrets could be read: " + "; ".join(result.warnings)[:300],
                                   ErrorKind.REF_INVALID)
            return result
        except Exception as e:  # the contract: never raise
            return result.fail(f"unexpected {type(e).__name__}", ErrorKind.INTERNAL)
