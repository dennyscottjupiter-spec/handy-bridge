# ---
# purpose: one property test per bug ever fixed (git log "fix" commits), so none can come back
# exports: unittest classes, one per fix commit
# depends: hypothesis (dev only), test_server.Base, fake_claude.py
# gotcha: subprocess-backed properties use few examples: each one starts a real process
# ---
import contextlib
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from hypothesis import HealthCheck, Phase, assume, given, settings, strategies as st

import bridge
import claude_runner as cr
import lmstudio
import server
import setup_handy as sh
import test_server as ts
import test_setup_handy as tsh

FAKE = [sys.executable, os.path.join(os.path.dirname(__file__), "fake_claude.py")]
N = int(os.environ.get("PROPERTY_EXAMPLES", "20"))  # quick by default; set e.g. 300 for a deep run
FAST = settings(max_examples=N, deadline=None, suppress_health_check=[HealthCheck.too_slow])
# Each example starts a process, so no shrinking: a failure shows its raw input instead of running for minutes.
SLOW = settings(max_examples=max(3, N // 10), deadline=None, phases=[Phase.explicit, Phase.reuse, Phase.generate])
header_text = st.text(st.characters(min_codepoint=0x21, max_codepoint=0x7E), max_size=60)
json_values = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(),
                           lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(), c, max_size=3), max_leaves=8)


class Fix212f1e2_SecurityHardening(ts.Base):
    """Empty token, port squatter, bad model."""

    @FAST
    @given(token=header_text)
    def test_any_wrong_token_is_401_and_claude_never_runs(self, token):
        assume(token != ts.TOKEN)
        self.assertEqual(self.request("GET", "/v1/models", headers=ts.handy_headers(token))[0], 401)
        self.assertEqual(self.request("POST", "/v1/chat/completions", ts.handy_body(),
                                      headers=ts.handy_headers(token))[0], 401)
        self.assertEqual(self.calls, [])

    @FAST
    @given(content=st.text(max_size=40))
    def test_any_token_file_under_32_chars_refuses_to_start(self, content):
        assume(len(content.strip()) < 32)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "token")
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                bridge.read_token(path)

    @FAST
    @given(model=json_values)
    def test_any_non_preset_model_is_404_never_a_dropped_connection(self, model):
        assume(not (isinstance(model, str) and (model in cr.PRESETS or model.startswith(lmstudio.PREFIX))))
        body = json.dumps({"model": model, "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(self.request("POST", "/v1/chat/completions", body)[0], 404)
        self.assertEqual(self.calls, [])

    @FAST
    @given(server_header=st.text(max_size=30))
    def test_port_squatter_is_never_mistaken_for_a_bridge(self, server_header):
        assume(not server_header.startswith("handy-bridge"))
        resp = mock.Mock(getheader=lambda name: server_header)
        with mock.patch.object(http.client, "HTTPConnection") as conn:
            conn.return_value.getresponse.return_value = resp
            self.assertFalse(bridge.is_bridge(8484))


class Fixd9b760e_DeadlineDuringBigWrite(unittest.TestCase):
    @SLOW
    @given(size=st.integers(0, 1 << 18))
    def test_deadline_holds_for_any_prompt_size(self, size):
        start = time.monotonic()
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "noread"}), self.assertRaises(cr.ClaudeTimeout):
            cr.run("haiku-low", "x" * size, cmd=FAKE, timeout=1)
        self.assertLess(time.monotonic() - start, 4)


class Fix60c2ff3_OnlyWrongTokensRejected(ts.Base):
    @FAST
    @given(token=st.one_of(st.none(), header_text))
    def test_rejected_count_equals_wrong_tokens_sent(self, token):
        self.events.clear()
        h = ts.handy_headers() if token is None else ts.handy_headers(token)
        if token is None:
            del h["Authorization"]
        self.request("GET", "/v1/models", headers=h)
        rejected = [e for e in self.events if e[0] == "rejected"]
        wrong = token is not None and token != ts.TOKEN
        self.assertEqual(len(rejected), 1 if wrong else 0)


class Fix22ed7c9_SecondLaunchRestartsHandy(unittest.TestCase):
    def test_start_handy_iff_not_running_exhaustive(self):  # finite domain: checking all = proof
        first = server.Server("t" * 43, runner=None, port=0)
        threading.Thread(target=first.serve_forever, args=(0.05,), daemon=True).start()
        try:
            for running in (True, False):
                with mock.patch.object(bridge, "read_token", return_value="t" * 43), \
                        mock.patch.object(server, "PORT", first.server_address[1]), \
                        mock.patch.object(bridge.time, "sleep"), contextlib.redirect_stdout(io.StringIO()), \
                        mock.patch.object(bridge, "handy_running", return_value=running), \
                        mock.patch.object(bridge, "start_handy") as start:
                    self.assertEqual(bridge.main(), 0)
                self.assertEqual(start.call_count, 0 if running else 1, running)
        finally:
            first.shutdown()
            first.server_close()


class Fix60a2e2c_SetupRestartsHandyOnFailure(unittest.TestCase):
    @FAST
    @given(exc=st.sampled_from([SystemExit("x"), OSError("x"), ValueError("x"), KeyboardInterrupt(),
                                subprocess.CalledProcessError(1, "powershell")]),
           failing=st.sampled_from(["apply_settings", "create_shortcuts"]))
    def test_any_failure_restarts_handy_once_and_still_raises(self, exc, failing):
        with mock.patch.object(sh, "load_or_create_token", return_value="t" * 43), \
                mock.patch.object(sh, "stop_handy"), mock.patch.object(sh, "apply_settings"), \
                mock.patch.object(sh, "create_shortcuts"), mock.patch.object(sh.os, "startfile", create=True), \
                mock.patch.object(sh, failing, side_effect=exc), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(sh.bridge, "start_handy") as start:
            with self.assertRaises(type(exc)):
                sh.main()
        start.assert_called_once()


class FixToday_LMStudioOffIsFast(unittest.TestCase):
    @SLOW
    @given(port=st.integers(20000, 60000))
    def test_closed_port_answers_fast(self, port):
        start = time.monotonic()
        lmstudio.models(f"http://127.0.0.1:{port}/v1")
        self.assertLess(time.monotonic() - start, 1.0)


class FixToday_Setup(unittest.TestCase):
    @FAST
    @given(content=st.text(max_size=80))
    def test_any_token_file_yields_a_token_the_bridge_accepts(self, content):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "token")
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
            token = sh.load_or_create_token(path)
            self.assertEqual(bridge.read_token(path), token)

    @FAST
    @given(picked=json_values)
    def test_valid_pick_kept_anything_else_becomes_default(self, picked):
        doc = tsh.handy_settings()
        doc["settings"]["post_process_models"]["custom"] = picked
        sh.patch(doc, "t" * 43)
        valid = isinstance(picked, str) and (picked in cr.PRESETS or picked.startswith(lmstudio.PREFIX))
        self.assertEqual(doc["settings"]["post_process_models"]["custom"], picked if valid else cr.DEFAULT_PRESET)


class FixToday_ShortcutViaStockPowerShell(unittest.TestCase):
    """Real powershell.exe run: any repo path or arguments survive quoting into the .lnk unchanged."""
    readable = st.characters(blacklist_categories=("Cc", "Cs"))

    @SLOW
    @given(name=st.text(st.characters(blacklist_categories=("Cc", "Cs"), blacklist_characters='<>:"/\\|?*'),
                        min_size=1, max_size=15),
           args=st.text(readable, max_size=40))
    def test_shortcut_round_trips_any_name_and_args(self, name, args):
        assume(name == name.rstrip(" .") and name.strip())  # Windows drops trailing dots and spaces
        assume(fits_ansi(name) and fits_ansi(args))  # the rest is refused by setup, see the next test
        with tempfile.TemporaryDirectory() as d:
            lnk, out = os.path.join(d, name + ".lnk"), os.path.join(d, "readback.txt")
            q = lambda v: "'" + v.replace("'", "''") + "'"  # noqa: E731
            script = sh.shortcut_script(lnk, r"C:\Windows\notepad.exe", args, d) + (
                f"$r = (New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)})\n"
                f"[IO.File]::WriteAllText({q(out)}, $r.Arguments, (New-Object Text.UTF8Encoding($false)))\n")
            ps1 = os.path.join(d, "s.ps1")
            with open(ps1, "w", encoding="utf-8-sig") as f:
                f.write(script)
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1], check=True,
                           capture_output=True)
            self.assertTrue(os.path.exists(lnk))
            with open(out, encoding="utf-8") as f:
                self.assertEqual(f.read(), args)

    @FAST
    @given(folder=st.text(readable, min_size=1, max_size=10))
    def test_path_a_shortcut_would_mangle_is_refused_not_written(self, folder):
        assume(not fits_ansi(folder))
        with mock.patch.object(sh.os.path, "abspath", return_value=rf"C:\{folder}\setup_handy.py"), \
                mock.patch.object(sh.subprocess, "run") as run, self.assertRaises(SystemExit):
            sh.create_shortcuts()
        run.assert_not_called()


def fits_ansi(text):
    try:
        text.encode("mbcs", "strict")
        return True
    except UnicodeEncodeError:
        return False


if __name__ == "__main__":
    unittest.main()
