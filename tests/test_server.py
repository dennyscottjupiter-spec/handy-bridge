import contextlib
import http.client
import io
import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import claude_runner as cr
import server

TOKEN = "test-token-abc"
SECRET = "segredo dictated text"


def handy_headers(token=TOKEN):
    """Exactly what Handy 0.10.2 sends (llm_client.rs build_headers)."""
    return {"Content-Type": "application/json", "Referer": "https://github.com/cjpais/Handy",
            "User-Agent": "Handy/1.0 (+https://github.com/cjpais/Handy)", "X-Title": "Handy",
            "Authorization": f"Bearer {token}"}


def handy_body(model="haiku-low", content=SECRET):
    """Handy's legacy-mode body: one user message + reasoning_effort none."""
    return json.dumps({"model": model, "messages": [{"role": "user", "content": content}], "stream": False,
                       "response_format": None, "reasoning_effort": "none"})


def ok_result(text="Cleaned text."):
    return cr.Result(text=text, model="claude-haiku-5-5", input_tokens=3, output_tokens=5, cache_read=7,
                     cache_write=11, thinking_tokens=0, cost_usd=0.0012)


class Base(unittest.TestCase):
    lmstudio_url = "http://127.0.0.1:9/v1"  # nothing listens: LM Studio "not running", even if the real one is

    def setUp(self):
        self.calls, self.events = [], []
        self.reply = ok_result()
        self.srv = server.Server(TOKEN, runner=self.runner, on_event=self.on_event, port=0,
                                 lmstudio_url=self.lmstudio_url)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, args=(0.05,), daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def runner(self, preset, prompt):
        self.calls.append((preset, prompt))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def on_event(self, name, **data):
        self.events.append((name, data))

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=handy_headers() if headers is None else headers)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8")
        conn.close()
        return resp.status, data

    def chat(self, **kw):
        return self.request("POST", "/v1/chat/completions", handy_body(**kw))

    def raw(self, payload, wait=5):
        with socket.create_connection(("127.0.0.1", self.port), timeout=wait) as s:
            s.sendall(payload)
            chunks = []
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    return b"".join(chunks).decode("latin-1")
                chunks.append(chunk)


class HandyContract(Base):
    def test_models_lists_nine_presets(self):
        status, body = self.request("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual([m["id"] for m in json.loads(body)["data"]], list(cr.PRESETS))
        self.assertEqual(self.events[0][0], "models")

    def test_chat_returns_openai_shape_handy_parses(self):
        status, body = self.chat()
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["choices"][0]["message"]["content"], "Cleaned text.")
        self.assertEqual(data["choices"][0]["finish_reason"], "stop")
        self.assertEqual(data["usage"]["completion_tokens"], 5)
        self.assertEqual(self.calls, [("haiku-low", SECRET)])

    def test_preset_comes_from_model_field(self):
        self.chat(model="opus-high")
        self.assertEqual(self.calls[0][0], "opus-high")

    def test_user_messages_joined_and_system_ignored(self):
        body = json.dumps({"model": "haiku-low", "messages": [
            {"role": "system", "content": "be a pirate"}, {"role": "user", "content": "one"},
            {"role": "user", "content": "two"}]})
        self.assertEqual(self.request("POST", "/v1/chat/completions", body)[0], 200)
        self.assertEqual(self.calls[0][1], "one\n\ntwo")

    def test_events_report_start_and_done_without_text(self):
        self.chat()
        names = [e[0] for e in self.events]
        self.assertEqual(names, ["start", "done"])
        self.assertEqual(self.events[1][1]["result"].output_tokens, 5)
        self.assertGreaterEqual(self.events[1][1]["seconds"], 0)
        self.assertNotIn(SECRET, repr(self.events[0]))

    def test_unknown_model_is_404_and_claude_not_called(self):
        self.assertEqual(self.chat(model="gpt-4o")[0], 404)
        self.assertEqual(self.calls, [])

    def test_non_string_model_is_404_not_a_dropped_connection(self):
        for model in (["haiku-low"], {"x": 1}, None):
            body = json.dumps({"model": model, "messages": [{"role": "user", "content": "x"}]})
            self.assertEqual(self.request("POST", "/v1/chat/completions", body)[0], 404, model)
        self.assertEqual(self.calls, [])

    def test_unknown_path_is_404(self):
        self.assertEqual(self.request("GET", "/v1/nope")[0], 404)

    def test_malformed_json_is_400(self):
        self.assertEqual(self.request("POST", "/v1/chat/completions", "{not json")[0], 400)


class ClaudeFailures(Base):
    def test_claude_error_is_502_without_dictated_text(self):
        self.reply = cr.ClaudeError("failed", "exit 1")
        status, body = self.chat()
        self.assertEqual(status, 502)
        self.assertNotIn("segredo", body)
        self.assertEqual(self.events[-1][0], "fail")
        self.assertEqual(self.events[-1][1]["kind"], "failed")

    def test_timeout_is_504(self):
        self.reply = cr.ClaudeTimeout(55)
        self.assertEqual(self.chat()[0], 504)
        self.assertEqual(self.events[-1][1]["kind"], "timeout")

    def test_unexpected_runner_crash_is_502_without_details(self):
        self.reply = FileNotFoundError(f"claude.exe missing {SECRET}")
        status, body = self.chat()
        self.assertEqual(status, 502)
        self.assertNotIn("segredo", body)

    def test_never_400_or_422_for_claude_failures(self):
        for exc in (cr.ClaudeError("auth"), cr.ClaudeError("limit"), cr.ClaudeTimeout(55)):
            self.reply = exc
            self.assertNotIn(self.chat()[0], (400, 422))


class FakeLMStudio(BaseHTTPRequestHandler):
    """Stands in for LM Studio's OpenAI server; records what it was sent."""
    seen, status, reply = [], 200, None

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._send(200, {"object": "list", "data": [{"id": "my/gemma"}, {"id": "qwen-3"}]})

    def do_POST(self):
        FakeLMStudio.seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self._send(FakeLMStudio.status, FakeLMStudio.reply)

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class LMStudio(Base):
    def setUp(self):
        FakeLMStudio.seen, FakeLMStudio.status = [], 200
        FakeLMStudio.reply = {"model": "my/gemma", "choices": [{"message": {"content": "Local text."}}],
                              "usage": {"prompt_tokens": 4, "completion_tokens": 2}}
        self.lm = ThreadingHTTPServer(("127.0.0.1", 0), FakeLMStudio)
        threading.Thread(target=self.lm.serve_forever, args=(0.05,), daemon=True).start()
        self.lmstudio_url = f"http://127.0.0.1:{self.lm.server_address[1]}/v1"
        super().setUp()

    def tearDown(self):
        super().tearDown()
        self.lm.shutdown()
        self.lm.server_close()

    def test_models_lists_presets_then_lmstudio_models(self):
        ids = [m["id"] for m in json.loads(self.request("GET", "/v1/models")[1])["data"]]
        self.assertEqual(ids, list(cr.PRESETS) + ["lmstudio/my/gemma", "lmstudio/qwen-3"])

    def test_lmstudio_model_goes_to_lmstudio_not_claude(self):
        status, body = self.chat(model="lmstudio/my/gemma")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["choices"][0]["message"]["content"], "Local text.")
        path, sent = FakeLMStudio.seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual((sent["model"], sent["messages"][0]["content"]), ("my/gemma", SECRET))
        self.assertEqual(sent["reasoning_effort"], "none")  # Handy's own fields pass through unchanged
        self.assertFalse(sent["stream"])
        self.assertEqual(self.calls, [])
        self.assertEqual([e[0] for e in self.events], ["start", "done"])
        self.assertEqual(self.events[1][1]["result"].output_tokens, 2)

    def test_lmstudio_error_is_502_without_dictated_text(self):
        FakeLMStudio.status, FakeLMStudio.reply = 500, {"error": f"model crashed on: {SECRET}"}
        status, body = self.chat(model="lmstudio/my/gemma")
        self.assertEqual(status, 502)
        self.assertNotIn("segredo", body)
        self.assertEqual(self.events[-1][1]["kind"], "failed")

    def test_blank_lmstudio_reply_is_502(self):
        FakeLMStudio.reply = {"choices": [{"message": {"content": "  "}}]}
        self.assertEqual(self.chat(model="lmstudio/my/gemma")[0], 502)


class LMStudioDown(Base):
    def test_models_lists_only_presets(self):
        ids = [m["id"] for m in json.loads(self.request("GET", "/v1/models")[1])["data"]]
        self.assertEqual(ids, list(cr.PRESETS))

    def test_chat_is_502_not_400(self):
        status, body = self.chat(model="lmstudio/my/gemma")
        self.assertEqual(status, 502)
        self.assertNotIn("segredo", body)

    def test_lmstudio_off_costs_no_2s_connect_wait(self):
        # Windows retries a refused loopback connect for ~2 s; Handy's Model list must not wait for that.
        start = time.monotonic()
        self.request("GET", "/v1/models")
        self.chat(model="lmstudio/my/gemma")
        self.assertLess(time.monotonic() - start, 1.0)


class Gatekeeping(Base):
    def test_missing_or_wrong_token_is_401(self):
        for token in ("", "wrong", "test-token-abd", "ç-non-ascii"):
            h = handy_headers(token)
            self.assertEqual(self.request("GET", "/v1/models", headers=h)[0], 401, token)
        h = handy_headers()
        del h["Authorization"]
        self.assertEqual(self.request("GET", "/v1/models", headers=h)[0], 401)
        self.assertEqual(self.calls, [])

    def test_only_wrong_tokens_count_as_rejected(self):
        h = handy_headers()
        h.pop("Authorization")
        self.request("GET", "/v1/models", headers=h)
        self.assertNotIn("rejected", [e[0] for e in self.events])
        self.request("GET", "/v1/models", headers=handy_headers("wrong"))
        self.assertIn("rejected", [e[0] for e in self.events])

    def test_auth_checked_before_routing(self):
        self.assertEqual(self.request("GET", "/v1/nope", headers=handy_headers("wrong"))[0], 401)

    def test_foreign_host_header_is_403_dns_rebinding(self):
        for host in ("evil.example:8484", f"localhost:{self.port}", "127.0.0.1"):
            h = dict(handy_headers(), Host=host)
            self.assertEqual(self.request("GET", "/v1/models", headers=h)[0], 403, host)

    def test_browser_requests_are_403(self):
        for extra in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                      {"Sec-Fetch-Mode": "no-cors"}):
            self.assertEqual(self.request("POST", "/v1/chat/completions", handy_body(),
                                          headers=dict(handy_headers(), **extra))[0], 403, extra)
        self.assertEqual(self.calls, [])

    def test_missing_or_bad_content_length_is_411(self):
        auth = f"Host: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {TOKEN}\r\n"
        for cl in ("", "Content-Length: abc\r\n", "Content-Length: -5\r\n"):
            reply = self.raw(f"POST /v1/chat/completions HTTP/1.1\r\n{auth}{cl}Connection: close\r\n\r\n".encode())
            self.assertIn(" 411 ", reply.split("\r\n")[0], cl)

    def test_body_over_1_mib_is_413_without_reading(self):
        auth = f"Host: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {TOKEN}\r\n"
        reply = self.raw(f"POST /v1/chat/completions HTTP/1.1\r\n{auth}Content-Length: 2000000\r\n\r\n".encode())
        self.assertIn(" 413 ", reply.split("\r\n")[0])
        self.assertEqual(self.calls, [])

    def test_slow_client_is_dropped(self):
        auth = f"Host: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {TOKEN}\r\n"
        with mock.patch.object(server.Handler, "timeout", 1):
            start = time.monotonic()
            self.raw(f"POST /v1/chat/completions HTTP/1.1\r\n{auth}Content-Length: 50\r\n\r\n{{".encode(), wait=8)
            self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(self.calls, [])

    def test_nothing_logged_to_stderr(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.chat()
            self.request("GET", "/v1/models", headers=handy_headers("wrong"))
            self.request("GET", "/v1/nope")
        self.assertEqual(buf.getvalue(), "")


class ExclusiveBind(unittest.TestCase):
    def test_second_server_and_reuseaddr_hijack_both_fail(self):
        first = server.Server(TOKEN, runner=None, port=0)
        try:
            port = first.server_address[1]
            with self.assertRaises(OSError):
                server.Server(TOKEN, runner=None, port=port)
            hijack = socket.socket()
            hijack.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with self.assertRaises(OSError):
                hijack.bind(("127.0.0.1", port))
            hijack.close()
        finally:
            first.server_close()

    def test_binds_loopback_8484_by_default(self):
        self.assertEqual((server.HOST, server.PORT), ("127.0.0.1", 8484))


if __name__ == "__main__":
    unittest.main()
