"""Pass-through to LM Studio's local OpenAI server, for Handy models named lmstudio/<id>.

Dictated text goes to LM Studio in the request body only. Errors carry status codes, never text.
"""
import http.client
import json
from urllib.parse import urlsplit

import claude_runner

URL = "http://127.0.0.1:1234/v1"  # 127.0.0.1, not localhost: Windows tries ::1 first and waits ~2 s
PREFIX = "lmstudio/"
CONNECT_TIMEOUT = 0.25  # Windows retries a refused loopback connect for ~2 s; a live server accepts in < 1 ms


def _request(url, method, path, body=None, timeout=claude_runner.DEADLINE):
    u = urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=CONNECT_TIMEOUT)
    try:
        try:
            conn.connect()
        except TimeoutError:  # nothing listening, not a slow model: report unreachable, not timeout
            raise ConnectionRefusedError from None
        conn.sock.settimeout(timeout)
        conn.request(method, u.path + path, body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def models(url=URL):
    """lmstudio/<id> for each model LM Studio offers; [] when it isn't running."""
    try:
        status, data = _request(url, "GET", "/models", timeout=2)
        return [PREFIX + m["id"] for m in json.loads(data)["data"]] if status == 200 else []
    except (OSError, ValueError, KeyError, TypeError):
        return []


def run(preset, req, url=URL):
    """Send Handy's request on to LM Studio as-is, with the lmstudio/ prefix taken off the model."""
    body = json.dumps(dict(req, model=preset[len(PREFIX):], stream=False)).encode("utf-8")
    try:
        status, data = _request(url, "POST", "/chat/completions", body)
    except TimeoutError:
        raise claude_runner.ClaudeTimeout(claude_runner.DEADLINE) from None
    except OSError:
        raise claude_runner.ClaudeError("failed", "[lmstudio:unreachable]") from None
    if status != 200:
        raise claude_runner.ClaudeError("failed", f"[lmstudio:http-{status}]")
    try:
        reply = json.loads(data)
        text = reply["choices"][0]["message"]["content"]
        usage = reply.get("usage") or {}
    except (ValueError, KeyError, IndexError, TypeError):
        raise claude_runner.ClaudeError("failed", "[lmstudio:bad-reply]") from None
    if not isinstance(text, str) or not text.strip():
        raise claude_runner.ClaudeError("failed", "[lmstudio:blank]")
    return claude_runner.Result(text=text, model=reply.get("model") or preset[len(PREFIX):],
                                input_tokens=usage.get("prompt_tokens", 0),
                                output_tokens=usage.get("completion_tokens", 0),
                                cache_read=0, cache_write=0, thinking_tokens=0, cost_usd=0.0)
