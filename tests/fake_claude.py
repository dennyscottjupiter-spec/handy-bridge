"""Stand-in for claude.exe in tests: no network, no Pro usage.

FAKE_CLAUDE_MODE picks the behaviour; the prompt arrives on stdin like the real CLI.
"""
import json
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
mode = os.environ.get("FAKE_CLAUDE_MODE", "echo")
raw = "" if mode == "noread" else sys.stdin.buffer.read().decode("utf-8")
if mode != "noread" and not raw.strip():  # stdin closed with no message: exit quietly, like the real CLI
    sys.exit(0)
prompt = json.loads(raw)["message"]["content"] if raw else ""  # stream-json input: one user message line
OPT_OUTS = ("ENABLE_CLAUDEAI_MCP_SERVERS", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_TELEMETRY",
            "DISABLE_ERROR_REPORTING", "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY")


def emit(result, is_error=False, rc=0, subtype="success", status=None):
    print(json.dumps({
        "type": "result",
        "subtype": subtype,
        "is_error": is_error,
        "api_error_status": status,
        "result": result,
        "terminal_reason": "api_error" if is_error else "completed",
        "total_cost_usd": 0.0012,
        "usage": {"input_tokens": 3, "output_tokens": 5, "cache_read_input_tokens": 7,
                  "cache_creation_input_tokens": 11, "output_tokens_details": {"thinking_tokens": 2}},
        "modelUsage": {"claude-sonnet-5-5": {"outputTokens": 1}, "claude-haiku-5-5": {"outputTokens": 5}},
    }))
    sys.exit(rc)


if mode == "echo":
    emit(prompt)
elif mode == "argv":
    emit(json.dumps(sys.argv[1:]))
elif mode == "env":
    leaked = sorted(k for k in os.environ
                    if k.upper().startswith(("ANTHROPIC", "CLAUDE")) and k.upper() not in OPT_OUTS)
    emit(json.dumps({"leaked": leaked, "opt_outs": {k: os.environ.get(k) for k in OPT_OUTS},
                     "systemroot_kept": "SYSTEMROOT" in os.environ}))
elif mode == "cwd":
    emit(os.getcwd())
elif mode == "pid":
    emit(str(os.getpid()))
elif mode == "error":
    print("[claude-code:unrecognized_model]", file=sys.stderr)
    emit("There's an issue with the selected model.", is_error=True, rc=1, subtype="success")
elif mode == "auth":
    emit("Invalid API key · Please run /login", is_error=True, rc=1, status=401)
elif mode == "limit":
    emit("Claude AI usage limit reached", is_error=True, rc=1, status=429)
elif mode == "leaky":
    print(f"failed while handling: {prompt}", file=sys.stderr)
    emit(f"could not process: {prompt}", is_error=True, rc=1)
elif mode == "iserror0":
    emit("something went wrong", is_error=True, rc=0)
elif mode == "maxturns":
    emit("partial", subtype="error_max_turns")
elif mode == "garbage":
    print("this is not json")
elif mode == "stream":  # what the real CLI prints: events before the result line
    print(json.dumps({"type": "system", "subtype": "init"}))
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": prompt}]}}))
    emit(prompt)
elif mode == "empty":
    emit("  \n ")
elif mode == "noread":  # stuck before reading stdin
    time.sleep(30)
elif mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(os.environ["FAKE_CLAUDE_PIDFILE"], "w") as f:
        f.write(f"{os.getpid()} {child.pid}")
    time.sleep(120)
