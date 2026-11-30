"""OpenAI-compatible endpoint for Handy's Custom post-processing provider (127.0.0.1 only).

Handy 0.10.2 calls GET /v1/models and POST /v1/chat/completions. Error bodies never hold
dictated text, because Handy copies them into its own log.
"""
import hmac
import json
import socket
import socketserver
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import claude_runner
import lmstudio

HOST, PORT = "127.0.0.1", 8484
MAX_BODY = 1 << 20  # 1 MiB


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, token, runner=claude_runner.run, on_event=None, port=PORT, lmstudio_url=lmstudio.URL):
        self.token = token.encode("utf-8")
        self.runner = runner
        self.lmstudio_url = lmstudio_url
        self.on_event = on_event or (lambda name, **data: None)
        super().__init__((HOST, port), Handler)

    def server_bind(self):
        # Exclusive: no other socket (even with SO_REUSEADDR) can share the port, and a second bridge fails.
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)  # skips HTTPServer's slow reverse-DNS lookup
        self.server_name, self.server_port = HOST, self.server_address[1]

    def handle_error(self, request, client_address):
        # e.g. Handy hung up mid-reply: no traceback on the dashboard console.
        self.on_event("server_error", error=sys.exc_info()[0].__name__)


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # seconds per socket read/write: slow or stuck clients are dropped
    server_version = "handy-bridge"
    sys_version = ""

    def log_message(self, format, *args):
        pass  # silent: nothing on stderr, nothing drawn over the dashboard

    def do_GET(self):
        if not self._allowed():
            return
        if self.path != "/v1/models":
            return self._fail(404, "not_found", "Unknown path")
        self.server.on_event("models")
        self._json(200, {"object": "list", "data": [
            {"id": p, "object": "model", "created": 0, "owned_by": "handy-bridge"}
            for p in [*claude_runner.PRESETS, *lmstudio.models(self.server.lmstudio_url)]]})

    def do_POST(self):
        if not self._allowed():
            return
        if self.path != "/v1/chat/completions":
            return self._fail(404, "not_found", "Unknown path")
        body = self._body()
        if body is None:
            return
        try:
            req = json.loads(body)
            preset = req.get("model")
            prompt = "\n\n".join(m["content"] for m in req["messages"] if m.get("role") == "user")
        except (ValueError, KeyError, TypeError, AttributeError):
            return self._fail(400, "invalid_request_error", "Malformed request body")
        is_local = isinstance(preset, str) and preset.startswith(lmstudio.PREFIX)
        if not is_local and (not isinstance(preset, str) or preset not in claude_runner.PRESETS):
            return self._fail(404, "model_not_found", "Unknown model: pick a handy-bridge preset")

        self.server.on_event("start", preset=preset)
        start = time.monotonic()
        try:
            if is_local:
                result = lmstudio.run(preset, req, self.server.lmstudio_url)
            else:
                result = self.server.runner(preset, prompt)
        except claude_runner.ClaudeError as e:
            self.server.on_event("fail", preset=preset, kind=e.kind, seconds=time.monotonic() - start)
            return self._fail(504 if isinstance(e, claude_runner.ClaudeTimeout) else 502, e.kind, str(e))
        except Exception:
            self.server.on_event("fail", preset=preset, kind="failed", seconds=time.monotonic() - start)
            return self._fail(502, "failed", "handy-bridge could not run claude")
        self.server.on_event("done", preset=preset, result=result, seconds=time.monotonic() - start)
        prompt_tokens = result.input_tokens + result.cache_read + result.cache_write
        self._json(200, {
            "id": f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion", "created": int(time.time()),
            "model": preset,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": result.text},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": result.output_tokens,
                      "total_tokens": prompt_tokens + result.output_tokens}})

    def _allowed(self):
        """Loopback Host only (blocks DNS rebinding), no browser requests, valid Bearer token."""
        if self.headers.get("Host") != f"{HOST}:{self.server.server_port}":
            self._fail(403, "forbidden", "Host not allowed")
            return False
        if "Origin" in self.headers or any(k.lower().startswith("sec-fetch-") for k in self.headers.keys()):
            self._fail(403, "forbidden", "Browser requests are not allowed")
            return False
        auth = self.headers.get("Authorization", "")
        given = auth[7:].encode("utf-8", "replace") if auth.startswith("Bearer ") else b""
        if not hmac.compare_digest(given, self.server.token):
            if auth:  # a wrong token is worth flagging; a token-less probe (e.g. bridge.is_bridge) is not
                self.server.on_event("rejected", status=401)
            self._fail(401, "invalid_api_key", "Invalid or missing token")
            return False
        return True

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            self._fail(411, "length_required", "Content-Length required")
            return None
        if length > MAX_BODY:
            self._fail(413, "too_large", "Request body over 1 MiB")
            return None
        return self.rfile.read(length)

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _fail(self, code, kind, message):
        self._json(code, {"error": {"message": message, "type": kind, "code": code}})
