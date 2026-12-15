# hermes-1claw

Let Hermes use API keys and model providers without holding them.

Hermes keeps one credential: its own 1Claw agent key. Model traffic and API
calls go through 1Claw, which adds the real key, applies the limits you set for
that agent, and records the call. Revoke the agent and nothing else needs
rotating.

Status: 0.1.0, tested against Hermes Agent 0.23.0. Pure Python, no dependencies.

## What it adds

| Piece | What Hermes holds | Where the real key is |
|---|---|---|
| `1claw` model provider | the agent key | in the vault; Shroud adds it |
| `1claw` voice (TTS) provider | the agent key | in the vault; Shroud adds it |
| `oneclaw_call`, `oneclaw_bindings` tools | the agent key | in the vault; 1Claw makes the call |
| `oneclaw` secret source | the mapped values, in its environment | copied from the vault at startup |

The first three are brokered: the key never reaches the agent. The third is the
same convenience the Bitwarden and 1Password sources give, for values Hermes
itself must read (a Telegram bot token, for example). Use it for those, and the
brokered pieces for everything else.

## Install

Two plugins from this repository: `hermes-1claw` (tools, voice, secret source)
and `1claw-provider` (the `1claw` model provider). Install the ones you use.

```bash
hermes plugins install 1clawAI/1claw-hermes-plugin
hermes plugins install "1clawAI/1claw-hermes-plugin#model-providers/1claw"
```

```yaml
# ~/.hermes/config.yaml
plugins:
  enabled:
    - hermes-1claw
```

```bash
# ~/.hermes/.env
ONECLAW_AGENT_API_KEY=ocv_...
```

The model provider is active as soon as it is installed; restart Hermes and
`1claw` is offered as a provider.

## Model traffic through Shroud

```yaml
model:
  provider: 1claw
  default: kimi-k2-6        # the model id as the upstream names it
```

```bash
ONECLAW_SHROUD_PROVIDER=venice   # openai, anthropic, google, venice, openrouter, ...
```

In 1Claw: enable Shroud on the agent, store the provider's key in the vault,
and set the agent's allowed models and daily budget. A model outside the list is
refused with `403 model '…' not in agent's allowed models`.

Give this agent **no policy to read the provider key's path**. Shroud reads it;
the agent does not need to, and should not be able to.

## Voice replies through Shroud

The same agent speaks through Shroud too, so voice replies need no provider key either:

```yaml
tts:
  provider: 1claw
  model: tts-kokoro   # the upstream provider's TTS model
  voice: am_puck
```

It uses `ONECLAW_SHROUD_PROVIDER` as the upstream, like the model provider. Replies are
voice-bubble compatible, so Telegram and other gateways deliver them as voice messages.

## API calls through a binding

Create a binding in the 1Claw dashboard (for example `stripe-api`, pointing at
`https://api.stripe.com`) and enable Execution Intents on the agent. Then the
agent can call:

```
oneclaw_bindings()
oneclaw_call(binding="stripe-api", method="GET", path="/v1/customers?limit=3")
```

A refusal comes back as `{"error": …, "kind": "denied"}`. The tools reject a
full URL in `path` and any credential header, so the model cannot redirect a
binding or smuggle its own key.

## Secrets at startup

```yaml
secrets:
  oneclaw:
    enabled: true
    map:
      TELEGRAM_BOT_TOKEN: hermes/telegram-bot-token
```

`ONECLAW_AGENT_API_KEY` is protected: no secret source can overwrite it.

## Safety properties

- The agent key is sent only to HTTPS hosts on `1claw.co`. Pointing the provider
  or the API URL elsewhere sends no credential.
- Agent keys are added to Hermes's redaction patterns.
- Errors carry the HTTP status and 1Claw's reason, never a secret value.

## Tests

```bash
python3 -m unittest discover -s tests
```

Runs against a fake 1Claw API and the two Hermes interface files
(`agent/secret_sources/base.py`, `providers/base.py`) copied from 0.23.0.

## What it touches

- **Network:** `https://api.1claw.co` (token exchange, bindings, brokered calls,
  secret reads for the secret source) and `https://shroud.1claw.co` (model and
  voice traffic). `ONECLAW_API_URL` and `ONECLAW_SHROUD_URL` change
  these hosts, within `1claw.co` (or localhost). Redirects are refused, so the
  agent key only reaches the host you set.
- **Credentials:** one, the agent key in `ONECLAW_AGENT_API_KEY`, which the plugin gets
  from Hermes (`agent.secret_scope`) rather than reading the environment itself,
  so a gateway serving several agents always uses the right key. The model
  provider sends it only to 1Claw hosts. Agent
  keys are added to Hermes's log redaction.
- **Secret source:** when you enable it, the values you map are read from the
  vault at startup and placed in Hermes's environment, as the Bitwarden and
  1Password sources do.
- **Nothing else:** no files written outside Hermes's normal plugin install, no
  shell commands, no background processes, no telemetry, no self-update.

