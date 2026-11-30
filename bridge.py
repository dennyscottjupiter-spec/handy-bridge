"""handy-bridge entry point: claim 127.0.0.1:8484, make sure Handy runs, show the live dashboard.

Run:  python -X utf8 bridge.py   (Handy × Claude.cmd does this inside Windows Terminal)
"""
import http.client
import os
import subprocess
import sys
import threading
import time

from rich.console import Console
from rich.live import Live

import claude_runner
import server
from dashboard import Dashboard

TOKEN_FILE = os.path.join(os.environ["APPDATA"], "handy-bridge", "token")
HANDY_EXE = os.path.join(os.environ["LOCALAPPDATA"], "Handy", "handy.exe")


def read_token(path=TOKEN_FILE):
    try:
        with open(path, encoding="utf-8") as f:
            token = f.read().strip()
    except FileNotFoundError:
        token = ""
    if len(token) < 32:  # an empty token would let any local request through
        print("No valid token yet. Run this once first:  python -X utf8 setup_handy.py")
        sys.exit(1)
    return token


def is_bridge(port):
    """Is the program holding the port a handy-bridge? (no token sent)"""
    try:
        conn = http.client.HTTPConnection(server.HOST, port, timeout=3)
        conn.request("GET", "/v1/models")
        return (conn.getresponse().getheader("Server") or "").startswith("handy-bridge")
    except (OSError, http.client.HTTPException):
        return False


def handy_running():
    # Bytes, not text: a non-English tasklist answers in the OEM codepage ("INFORMAÇÕES"), which -X utf8 can't decode.
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq handy.exe", "/NH"], capture_output=True,
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return b"handy.exe" in out.lower()


def start_handy():
    if os.path.exists(HANDY_EXE):
        # Detached: Handy keeps running (raw-text mode) if this window is closed.
        subprocess.Popen([HANDY_EXE, "--start-hidden"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def main():
    token = read_token()
    dash = Dashboard(f"{server.HOST}:{server.PORT}", spare_age=claude_runner.spare_age)
    try:
        srv = server.Server(token, on_event=dash.event, port=server.PORT)
    except OSError:
        say = Console(soft_wrap=True).print
        if is_bridge(server.PORT):
            if not handy_running():
                start_handy()
            say(f"[#30D158]●[/] handy-bridge is already running on [bold]{server.HOST}:{server.PORT}[/]. "
                "[#8E8E93]This window can close.[/]")
            time.sleep(6)
            return 0
        say(f"[bold #FF9F0A]⚠ {server.HOST}:{server.PORT} is held by another program, not handy-bridge.[/] "
            "Handy would send your dictation there: close that program, then start Handy × Claude again.")
        time.sleep(6)
        return 1
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if not handy_running():
        start_handy()
    try:
        with Live(get_renderable=dash.render, console=Console(), screen=True, refresh_per_second=8):
            while True:
                claude_runner.warm()  # keeps one booted claude ready: ~1 s less per dictation
                dash.set_handy_running(handy_running())
                time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        srv.server_close()
        claude_runner.discard_spare()
    return 0


if __name__ == "__main__":
    sys.exit(main())
