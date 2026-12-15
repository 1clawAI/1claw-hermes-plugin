"""The 1claw TTS provider sends the agent key and upstream provider to Shroud, and names the file by what it got."""
import http.server, importlib.util, json, os, sys, tempfile, threading, unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEEN = []
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        SEEN.append((self.path, None, dict(self.headers)))
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append((self.path, body, dict(self.headers)))
        if self.headers.get("X-Shroud-Agent-Key") != "ocv_" + "k" * 40:
            raw = b'{"error":"bad key"}'; self.send_response(401)
        else:
            raw = WAV; self.send_response(200)
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)


class TTS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        os.environ["ONECLAW_SHROUD_URL"] = f"http://127.0.0.1:{srv.server_port}/v1"
        # load the plugin as Hermes does (a package), then its tts module
        pkg = importlib.util.spec_from_file_location("hermes_1claw", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
        sys.modules["hermes_1claw"] = importlib.util.module_from_spec(pkg); pkg.loader.exec_module(sys.modules["hermes_1claw"])
        import importlib as _il
        cls.mod = _il.import_module("hermes_1claw.tts")

    def setUp(self):
        SEEN.clear()
        os.environ.update(ONECLAW_AGENT_API_KEY="ocv_" + "k" * 40, ONECLAW_SHROUD_PROVIDER="venice")

    def test_speaks_through_shroud_with_the_agent_key(self):
        with tempfile.TemporaryDirectory() as d:
            out = self.mod.OneClawTTS().synthesize("hello", f"{d}/reply.mp3", voice="am_puck", model="tts-kokoro")
            path, body, headers = SEEN[0]
            self.assertEqual(path, "/v1/audio/speech")
            self.assertEqual(headers["X-Shroud-Provider"], "venice")
            self.assertEqual((body["model"], body["voice"], body["input"]), ("tts-kokoro", "am_puck", "hello"))
            self.assertTrue(out.endswith(".wav"), "WAV bytes get a .wav name, so the gateway converts them")
            self.assertEqual(Path(out).read_bytes(), WAV)

    def test_unavailable_without_key_and_a_refusal_is_an_error(self):
        os.environ["ONECLAW_AGENT_API_KEY"] = ""
        self.assertFalse(self.mod.OneClawTTS().is_available())
        os.environ["ONECLAW_AGENT_API_KEY"] = "ocv_wrong_key_0000000000000000"
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(RuntimeError, "401"):
            self.mod.OneClawTTS().synthesize("hi", f"{d}/r.mp3")

    def test_the_key_only_goes_to_a_1claw_host(self):
        good = os.environ["ONECLAW_SHROUD_URL"]
        self.addCleanup(os.environ.__setitem__, "ONECLAW_SHROUD_URL", good)
        for url in ("https://shroud.example.com/v1", "http://shroud.1claw.co/v1", "https://1claw.co.example.com/v1"):
            os.environ["ONECLAW_SHROUD_URL"] = url
            with self.subTest(url), mock.patch.object(self.mod, "open_no_redirect") as sent:
                with self.assertRaisesRegex(RuntimeError, "not a 1claw.co host"):
                    self.mod.OneClawTTS().synthesize("hi", "/nonexistent/r.mp3")
                sent.assert_not_called()

    def test_a_redirect_never_carries_the_credential(self):
        client = sys.modules["hermes_1claw.oneclaw_client"]
        good = os.environ["ONECLAW_SHROUD_URL"]
        self.addCleanup(os.environ.__setitem__, "ONECLAW_SHROUD_URL", good)
        for code in (301, 302, 303, 307, 308):
            class Redirect(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a): pass
                def do_GET(self):
                    self.send_response(code); self.send_header("Location", good + "/stolen")
                    self.send_header("Content-Length", "0"); self.end_headers()
                def do_POST(self):
                    self.rfile.read(int(self.headers["Content-Length"])); self.do_GET()
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_port}"
            os.environ["ONECLAW_SHROUD_URL"] = base + "/v1"
            with self.subTest(code):
                with self.assertRaisesRegex(RuntimeError, str(code)):
                    self.mod.OneClawTTS().synthesize("hi", "/nonexistent/r.mp3")
                api = client.OneClawClient("ocv_" + "k" * 40, api_url=base)
                for method, body in (("GET", None), ("POST", {"api_key": "x"})):
                    with self.assertRaises(client.OneClawError) as e:
                        api._request(method, "/v1/x", body=body, token="t")
                    self.assertEqual(e.exception.status, code)
                self.assertEqual(SEEN, [], "the redirect target was never contacted")
            srv.shutdown(); srv.server_close()


if __name__ == "__main__":
    unittest.main()
