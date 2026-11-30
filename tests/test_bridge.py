import contextlib
import io
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

import bridge
import server


class Token(unittest.TestCase):
    def test_reads_token_from_appdata_file(self):
        self.assertTrue(bridge.TOKEN_FILE.lower().startswith(os.environ["APPDATA"].lower()))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "token")
            with open(path, "w") as f:
                f.write("a" * 43 + "\n")
            self.assertEqual(bridge.read_token(path), "a" * 43)

    def test_missing_token_says_run_setup(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            bridge.read_token(os.path.join(tempfile.gettempdir(), "no-such-handy-bridge-token"))
        self.assertIn("setup_handy.py", out.getvalue())

    def test_empty_or_short_token_refuses_to_start(self):
        for content in ("", "   \n", "short"):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "token")
                with open(path, "w") as f:
                    f.write(content)
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                    bridge.read_token(path)
                self.assertIn("setup_handy.py", out.getvalue())


class SingleInstance(unittest.TestCase):
    def run_main(self, port, handy_running=True, code=1):
        out = io.StringIO()
        with mock.patch.object(bridge, "read_token", return_value="t" * 43), \
                mock.patch.object(server, "PORT", port), mock.patch.object(bridge.time, "sleep"), \
                mock.patch.object(bridge, "handy_running", return_value=handy_running), \
                mock.patch.object(bridge, "start_handy") as start, contextlib.redirect_stdout(out):
            self.assertEqual(bridge.main(), code)
        self.start = start
        return out.getvalue()

    def test_second_bridge_exits_with_message_and_leaves_first_alone(self):
        first = server.Server("t" * 43, runner=None, port=0)
        threading.Thread(target=first.serve_forever, args=(0.05,), daemon=True).start()
        try:
            self.assertIn("already running", self.run_main(first.server_address[1], code=0))
            self.start.assert_not_called()
        finally:
            first.shutdown()
            first.server_close()

    def test_second_launch_starts_handy_if_it_was_quit(self):
        first = server.Server("t" * 43, runner=None, port=0)
        threading.Thread(target=first.serve_forever, args=(0.05,), daemon=True).start()
        try:
            self.run_main(first.server_address[1], handy_running=False, code=0)
            self.start.assert_called_once()
        finally:
            first.shutdown()
            first.server_close()

    def test_port_held_by_another_program_is_named_as_such(self):
        squatter = socket.socket()
        squatter.bind(("127.0.0.1", 0))
        squatter.listen()
        threading.Thread(target=lambda: squatter.accept()[0].close(), daemon=True).start()
        try:
            out = self.run_main(squatter.getsockname()[1])
            self.start.assert_not_called()
            self.assertIn("another program", out)
            self.assertNotIn("already running", out)
        finally:
            squatter.close()


class Handy(unittest.TestCase):
    def test_handy_running_survives_non_english_tasklist(self):
        # Real pt-BR tasklist output (cp850) when Handy isn't running; used to crash under -X utf8.
        info = "INFORMAÇÕES: não há tarefas em execução que correspondam aos critérios.\r\n".encode("cp850")
        for out, running in ((info, False), (b"handy.exe   1234 Console   1   80.000 K\r\n", True)):
            with mock.patch.object(bridge.subprocess, "run", return_value=mock.Mock(stdout=out)):
                self.assertIs(bridge.handy_running(), running)
        self.assertIsInstance(bridge.handy_running(), bool)  # the real tasklist, whatever this PC's language


    def test_start_handy_launches_hidden_and_detached(self):
        with mock.patch.object(bridge.subprocess, "Popen") as popen, \
                mock.patch.object(bridge.os.path, "exists", return_value=True):
            bridge.start_handy()
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].lower().endswith(r"handy\handy.exe"))
        self.assertEqual(argv[1:], ["--start-hidden"])
        self.assertTrue(popen.call_args.kwargs["creationflags"] & bridge.subprocess.DETACHED_PROCESS)


if __name__ == "__main__":
    unittest.main()
