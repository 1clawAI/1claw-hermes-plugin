"""Runs the plugin against a fake 1Claw API and Hermes's real interface files (copied from 0.23.0)."""
import base64, http.server, importlib.util, json, os, sys, threading, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests" / "_hermes"))
AGENT_KEY = "ocv_" + "t" * 40
STATE = {"exchanges": 0, "expire_next": False, "seen": []}


def _jwt(exp):
    p = base64.urlsafe_b64encode(json.dumps({"sub": "agent:11111111-2222", "exp": exp}).encode()).decode().rstrip("=")
    return f"h.{p}.s"


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}
    def do_POST(self):
        body = self._body(); STATE["seen"].append((self.path, body, dict(self.headers)))
        if self.path == "/v1/auth/agent-token":
            if body.get("api_key") != AGENT_KEY: return self._send(401, {"detail": "Invalid credentials"})
            STATE["exchanges"] += 1
            return self._send(200, {"access_token": _jwt(time.time() + 600), "vault_ids": ["vault-1"]})
        if self.path == "/v1/agents/11111111-2222/execute":
            if STATE["expire_next"]:
                STATE["expire_next"] = False; return self._send(401, {"detail": "token expired"})
            if body["binding"] == "payouts": return self._send(403, {"detail": "policy stripe/payouts denied"})
            return self._send(200, {"status": 200, "body": {"data": [{"id": "cus_1"}]}})
        self._send(404, {})
    def do_GET(self):
        STATE["seen"].append((self.path, None, dict(self.headers)))
        if not self.headers.get("Authorization", "").startswith("Bearer h."): return self._send(401, {"detail": "no token"})
        if self.path == "/v1/vaults/vault-1/secrets/hermes%2Ftelegram": return self._send(200, {"value": "tg-secret-value"})
        if self.path == "/v1/agents/11111111-2222/bindings": return self._send(200, {"bindings": [{"name": "stripe-api", "base_url": "https://api.stripe.com", "credential_path": "x", "secret": "nope"}]})
        self._send(404, {"detail": "Secret not found"})


def load_plugin():
    spec = importlib.util.spec_from_file_location("hermes_1claw", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec); sys.modules["hermes_1claw"] = mod; spec.loader.exec_module(mod)
    return mod


class Ctx:
    def __init__(self): self.sources, self.tools, self.patterns = [], {}, []
    def register_secret_source(self, s): self.sources.append(s)
    def register_tool(self, **kw): self.tools[kw["name"]] = kw
    def register_redaction_patterns(self, p): self.patterns += p; return len(p)


class PluginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        os.environ["ONECLAW_API_URL"] = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        os.environ["ONECLAW_AGENT_API_KEY"] = AGENT_KEY
        cls.plugin = load_plugin(); cls.ctx = Ctx(); cls.plugin.register(cls.ctx)

    def test_registers_everything(self):
        self.assertEqual([s.name for s in self.ctx.sources], ["oneclaw"])
        self.assertEqual(set(self.ctx.tools), {"oneclaw_call", "oneclaw_bindings"})
        import re
        self.assertTrue(re.search(self.ctx.patterns[0], AGENT_KEY))

    def test_source_passes_hermes_validation(self):
        from agent.secret_sources.base import SECRET_SOURCE_API_VERSION, SecretSource
        s = self.ctx.sources[0]
        self.assertIsInstance(s, SecretSource); self.assertEqual(s.api_version, SECRET_SOURCE_API_VERSION)
        self.assertEqual(s.protected_env_vars({}), frozenset({"ONECLAW_AGENT_API_KEY"}))

    def test_source_fetches_mapped_and_warns_on_missing(self):
        r = self.ctx.sources[0].fetch({"enabled": True, "map": {"TELEGRAM_BOT_TOKEN": "hermes/telegram", "GONE": "nope/missing", "bad name": "x"}}, Path("/tmp"))
        self.assertTrue(r.ok, r.error); self.assertEqual(r.secrets, {"TELEGRAM_BOT_TOKEN": "tg-secret-value"})
        self.assertEqual(len(r.warnings), 2); self.assertNotIn("tg-secret-value", " ".join(r.warnings))

    def test_source_never_raises(self):
        s = self.ctx.sources[0]
        self.assertEqual(s.fetch(None, Path("/tmp")).error_kind.value, "not_configured")
        self.assertEqual(s.fetch({"map": {"A": "b"}, "token_env": "UNSET_VAR"}, Path("/tmp")).error_kind.value, "not_configured")
        os.environ["BAD_KEY"] = "ocv_wrong"
        r = s.fetch({"map": {"A": "hermes/telegram"}, "token_env": "BAD_KEY"}, Path("/tmp"))
        self.assertEqual(r.error_kind.value, "auth_failed"); self.assertNotIn("ocv_wrong", r.error)

    def test_call_goes_through_binding_and_retries_once_on_expired_token(self):
        call = self.ctx.tools["oneclaw_call"]["handler"]
        STATE["expire_next"] = True; before = STATE["exchanges"]
        out = json.loads(call({"binding": "stripe-api", "path": "/v1/customers?limit=1"}))
        self.assertEqual(out["body"]["data"][0]["id"], "cus_1"); self.assertEqual(STATE["exchanges"], before + 1)
        path, body, _ = [x for x in STATE["seen"] if x[0].endswith("/execute")][-1]
        self.assertEqual(body, {"binding": "stripe-api", "intent_type": "http", "params": {"method": "GET", "path": "/v1/customers?limit=1"}})

    def test_call_refusals(self):
        call = self.ctx.tools["oneclaw_call"]["handler"]
        self.assertEqual(json.loads(call({"binding": "payouts", "path": "/v1/payouts", "method": "POST"}))["kind"], "denied")
        self.assertIn("error", json.loads(call({"binding": "stripe-api", "path": "https://evil.example/x"})))
        self.assertIn("error", json.loads(call({"binding": "stripe-api", "path": "/x", "headers": {"Authorization": "Bearer sk"}})))

    def test_bindings_list_drops_unknown_fields(self):
        out = json.loads(self.ctx.tools["oneclaw_bindings"]["handler"]({}))
        self.assertEqual(out, {"bindings": [{"name": "stripe-api", "base_url": "https://api.stripe.com"}]})

    def test_key_never_sent_to_other_hosts(self):
        from hermes_1claw.oneclaw_client import OneClawClient, OneClawError, is_1claw_host
        for bad in ("https://1claw.co.evil.com", "http://api.1claw.co", "https://evil.com/1claw.co", "not a url"):
            self.assertFalse(is_1claw_host(bad), bad)
        self.assertTrue(is_1claw_host("https://shroud.1claw.co/v1"))
        with self.assertRaises(OneClawError): OneClawClient(AGENT_KEY, api_url="https://evil.example").token()

    def test_model_provider_profile(self):
        spec = importlib.util.spec_from_file_location("oneclaw_provider", ROOT / "model-providers" / "1claw" / "__init__.py")
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        import providers
        p = providers.REGISTERED["1claw"]
        self.assertEqual(p.base_url, "https://shroud.1claw.co/v1"); self.assertEqual(p.env_vars[0], "ONECLAW_AGENT_API_KEY")
        os.environ.pop("ONECLAW_SHROUD_PROVIDER", None)
        self.assertEqual(p.request_headers(base_url=p.base_url, model="claude-sonnet-5"), {"X-Shroud-Provider": "anthropic"})
        os.environ["ONECLAW_SHROUD_PROVIDER"] = "venice"
        h = p.client_headers(base_url=p.base_url, api_key=AGENT_KEY)
        self.assertEqual(h, {"X-Shroud-Agent-Key": AGENT_KEY, "X-Shroud-Provider": "venice"})
        self.assertEqual(p.client_headers(base_url="https://evil.example/v1", api_key=AGENT_KEY), {})
        self.assertEqual(p.request_headers(base_url="https://evil.example/v1", model="x"), {})

    def test_installs_provider_into_home(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(self.plugin.install_model_provider(Path(d)))
            self.assertFalse(self.plugin.install_model_provider(Path(d)))
            self.assertTrue((Path(d) / "plugins/model-providers/1claw/plugin.yaml").exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
