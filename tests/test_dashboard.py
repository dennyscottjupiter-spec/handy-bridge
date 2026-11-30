import io
import os
import time
import unittest
from unittest import mock

from rich.console import Console

import claude_runner as cr
import dashboard


def result(text="Cleaned.", out=5, cost=0.0012, model="claude-haiku-5-5"):
    return cr.Result(text=text, model=model, input_tokens=3, output_tokens=out, cache_read=7, cache_write=11,
                     thinking_tokens=0, cost_usd=cost)


def screen(dash, width=120):
    console = Console(record=True, width=width, file=io.StringIO(), color_system="truecolor")
    console.print(dash.render())
    return console.export_text()


class Idle(unittest.TestCase):
    def test_header_status_and_waiting_card(self):
        text = screen(dashboard.Dashboard())
        for needle in ("Handy × Claude", "Ready", "127.0.0.1:8484", "Waiting for a dictation",
                       "Transcribe with Post-Processing"):
            self.assertIn(needle, text)

    def test_handy_running_flag(self):
        dash = dashboard.Dashboard()
        dash.set_handy_running(False)
        self.assertIn("Handy not running", screen(dash))
        dash.set_handy_running(True)
        self.assertIn("Handy running", screen(dash))


class Requests(unittest.TestCase):
    def test_running_request_shows_preset_and_elapsed(self):
        dash = dashboard.Dashboard()
        dash.event("start", preset="sonnet-medium")
        text = screen(dash)
        self.assertIn("Polishing with Sonnet · medium", text)
        self.assertIn("of 60 s", text)

    def test_spinner_animates_between_frames(self):
        dash = dashboard.Dashboard()
        dash.event("start", preset="haiku-low")

        def glyph():
            line = next(l for l in screen(dash).splitlines() if "Polishing" in l)
            return line.strip("│ ")[0]
        first = glyph()
        time.sleep(0.35)
        self.assertNotEqual(glyph(), first)

    def test_done_row_and_session_stats(self):
        dash = dashboard.Dashboard()
        dash.event("start", preset="haiku-low")
        dash.event("done", preset="haiku-low", result=result(), seconds=1.62)
        text = screen(dash)
        for needle in ("Haiku · low", "Haiku 5.5", "1.6 s", "21 → 5", "$0.0012", "✓ ok", "100%"):
            self.assertIn(needle, text)
        self.assertIn("Waiting for a dictation", text)

    def test_failure_kinds_have_plain_hints(self):
        dash = dashboard.Dashboard()
        for kind in ("timeout", "auth", "limit", "failed"):
            dash.event("start", preset="opus-high")
            dash.event("fail", preset="opus-high", kind=kind, seconds=2.0)
        text = screen(dash, width=160)
        for needle in ("✗ timeout", "run claude /login", "Pro limit reached", "✗ failed"):
            self.assertIn(needle, text)

    def test_success_rate_tokens_latency_and_cost(self):
        dash = dashboard.Dashboard()
        for secs in (1.0, 2.0, 3.0):
            dash.event("done", preset="haiku-low", result=result(cost=0.001), seconds=secs)
        dash.event("fail", preset="haiku-low", kind="failed", seconds=9.0)
        stats = dash.stats()
        self.assertEqual((stats["requests"], stats["ok"], stats["failed"]), (4, 3, 1))
        self.assertEqual(stats["success_pct"], 75)
        self.assertAlmostEqual(stats["avg_seconds"], 2.0)  # successful requests only
        self.assertEqual((stats["tokens_in"], stats["tokens_out"], stats["tokens_cache"]), (63, 15, 54))
        self.assertAlmostEqual(stats["cost_usd"], 0.003)
        self.assertIn("API-equiv. cost", screen(dash))

    def test_only_last_8_rows_kept(self):
        dash = dashboard.Dashboard()
        for i in range(12):
            dash.event("done", preset="haiku-low", result=result(out=100 + i), seconds=1.0)
        text = screen(dash)
        self.assertNotIn("→ 103", text)
        self.assertIn("→ 104", text)
        self.assertIn("→ 111", text)
        self.assertEqual(dash.stats()["requests"], 12)

    def test_never_shows_dictated_or_cleaned_text(self):
        dash = dashboard.Dashboard()
        dash.event("done", preset="haiku-low", result=result(text="SEGREDO-XYZ cleaned"), seconds=1.0)
        self.assertNotIn("SEGREDO", screen(dash))

    def test_handy_contact_and_rejected_requests_visible(self):
        dash = dashboard.Dashboard()
        dash.event("models")
        dash.event("rejected", status=401)
        dash.event("rejected", status=401)
        text = screen(dash)
        self.assertIn("Handy connected", text)
        self.assertIn("2 rejected", text)

    def test_last_result_sparkline_and_warm_badge(self):
        ages = [None, 1.0, 9.0]
        dash = dashboard.Dashboard(spare_age=lambda: ages.pop(0) if len(ages) > 1 else ages[0])
        self.assertIn("Claude cold", screen(dash))
        self.assertIn("Claude warming", screen(dash))
        for secs in (1.2, 4.0, 9.5):
            dash.event("done", preset="haiku-low", result=result(), seconds=secs)
        text = screen(dash)
        self.assertIn("Claude warm", text)
        self.assertIn("Last  ✓ 9.5 s · Haiku 5.5", text)
        self.assertIn("▂▄█", text)  # one bar per latency, scaled to the slowest
        dash.event("fail", preset="haiku-low", kind="limit", seconds=1.0)
        self.assertIn("Last  ✗ limit · Pro limit reached", screen(dash, width=160))

    def test_colours_reach_the_screen(self):
        dash = dashboard.Dashboard()
        dash.event("done", preset="haiku-low", result=result(), seconds=1.0)
        with mock.patch.dict(os.environ):
            os.environ.pop("NO_COLOR", None)  # set when the suite runs inside Claude Code; rich then drops colour
            console = Console(file=io.StringIO(), width=120, color_system="truecolor", force_terminal=True)
        console.print(dash.render())
        out = console.file.getvalue()
        self.assertIn("\x1b[38;2;48;209;88m", out)  # green, the fast-latency colour
        self.assertIn("\x1b[1;38;2;191;90;242m", out)  # purple start of the gradient title

    def test_unknown_events_are_ignored(self):
        dash = dashboard.Dashboard()
        dash.event("server_error", error="ConnectionAbortedError")
        screen(dash)


if __name__ == "__main__":
    unittest.main()
