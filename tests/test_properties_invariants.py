# ---
# purpose: property tests for the bridge's implicit invariants (privacy, status codes, totality, state)
# exports: unittest classes, one per invariant
# depends: hypothesis (dev only), test_server.Base, fake_claude.py
# gotcha: SECRET-style markers are generated so they can't collide with fixed error strings
# ---
import json
import os
import sys
import unittest
from unittest import mock

from hypothesis import assume, given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

import claude_runner as cr
import dashboard
import lmstudio
import setup_handy as sh
import test_server as ts
import test_dashboard
import test_setup_handy as tsh

FAKE = [sys.executable, os.path.join(os.path.dirname(__file__), "fake_claude.py")]
N = int(os.environ.get("PROPERTY_EXAMPLES", "20"))  # quick by default; set e.g. 300 for a deep run
FAST = settings(max_examples=N, deadline=None)
secrets_ = st.text(st.characters(min_codepoint=0x41, max_codepoint=0x5A), min_size=6, max_size=12).map(lambda s: "Q" + s)
json_values = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(),
                           lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(), c, max_size=3), max_leaves=8)
claude_errors = st.sampled_from([cr.ClaudeError("auth"), cr.ClaudeError("limit"), cr.ClaudeError("failed", "x"),
                                 cr.ClaudeTimeout(55)])


class I1_DictationNeverInRunnerErrors(unittest.TestCase):
    @settings(max_examples=max(3, N // 4), deadline=None)
    @given(secret=secrets_, mode=st.sampled_from(["error", "auth", "limit", "leaky", "iserror0", "maxturns",
                                                   "garbage", "empty"]))
    def test_any_failure_mode(self, secret, mode):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": mode}), self.assertRaises(cr.ClaudeError) as ctx:
            cr.run("haiku-low", f"my note {secret} end", cmd=FAKE)
        self.assertNotIn(secret, str(ctx.exception) + repr(ctx.exception.args))


class I2_FailuresAre502Or504WithoutText(ts.Base):
    @FAST
    @given(exc=st.one_of(claude_errors, st.builds(lambda s: RuntimeError(s), secrets_)), secret=secrets_)
    def test_status_and_body(self, exc, secret):
        self.reply = exc
        status, body = self.chat(content=secret)
        self.assertEqual(status, 504 if isinstance(exc, cr.ClaudeTimeout) else 502)
        self.assertNotIn(secret, body)


class I3_ParseIsTotal(unittest.TestCase):
    """_parse returns a Result with int counts, or raises ClaudeError: nothing else, whatever claude prints."""

    @FAST
    @given(rc=st.integers(-1, 2), event=st.dictionaries(
        st.sampled_from(["type", "subtype", "is_error", "result", "usage", "modelUsage", "total_cost_usd",
                         "api_error_status"]), json_values),
        good=st.booleans())
    def test_any_result_event(self, rc, event, good):
        if good:  # bias towards events that pass the success checks, so the field parsing is reached
            event.update(type="result", subtype="success", is_error=False, result="ok")
            rc = 0
        try:
            r = cr._parse(rc, (json.dumps(event) + "\n").encode(), "", "haiku-low")
        except cr.ClaudeError:
            return
        for n in (r.input_tokens, r.output_tokens, r.cache_read, r.cache_write, r.thinking_tokens):
            self.assertIs(type(n), int)
        self.assertIsInstance(r.cost_usd, float)
        self.assertIsInstance(r.model, str)

    @FAST
    @given(out=st.binary(max_size=200))
    def test_any_bytes(self, out):
        try:
            cr._parse(0, out, "", "haiku-low")
        except cr.ClaudeError:
            pass


class I4_ServerAlwaysAnswers(ts.Base):
    @FAST
    @given(body=json_values)
    def test_any_json_body_gets_an_http_answer(self, body):
        status, _ = self.request("POST", "/v1/chat/completions", json.dumps(body))
        self.assertIn(status, (200, 400, 404))

    @FAST
    @given(messages=json_values, preset=st.sampled_from(list(cr.PRESETS)))
    def test_any_messages_shape(self, messages, preset):
        status, _ = self.request("POST", "/v1/chat/completions", json.dumps({"model": preset, "messages": messages}))
        self.assertIn(status, (200, 400))

    @FAST
    @given(body=st.binary(max_size=300))
    def test_any_bytes_body(self, body):
        self.assertIn(self.request("POST", "/v1/chat/completions", body)[0], (200, 400, 404))


class I5_OnlyExactLoopbackHost(ts.Base):
    @FAST
    @given(host=st.text(st.characters(min_codepoint=0x21, max_codepoint=0x7E), min_size=1, max_size=30))
    def test_any_other_host_is_403(self, host):
        assume(host != f"127.0.0.1:{self.port}")
        self.assertEqual(self.request("GET", "/v1/models", headers=dict(ts.handy_headers(), Host=host))[0], 403)


class I6_ChildEnvNeverLeaks(unittest.TestCase):
    @FAST
    @given(keys=st.lists(st.text(st.characters(min_codepoint=0x41, max_codepoint=0x7A), min_size=1, max_size=12)
                         .map(lambda k: k.replace("=", "")).filter(bool), max_size=6),
           prefix=st.sampled_from(["ANTHROPIC", "anthropic_", "Claude", "CLAUDE_CODE_", ""]))
    def test_no_anthropic_or_claude_var_survives(self, keys, prefix):
        planted = {prefix + k: "v" for k in keys}
        with mock.patch.dict(os.environ, planted):
            env = cr.child_env()
        for k in env:
            if k.upper().startswith(("ANTHROPIC", "CLAUDE")):
                self.assertIn(k, cr.CHILD_ENV)
        kept = {k.upper() for k in env}  # Windows env names are case-insensitive
        for k in planted:
            if not k.upper().startswith(("ANTHROPIC", "CLAUDE")):
                self.assertIn(k.upper(), kept)


class I7_LMStudioErrorsNeverHoldText(unittest.TestCase):
    @FAST
    @given(status=st.integers(100, 599), reply=st.binary(max_size=80), secret=secrets_)
    def test_any_reply(self, status, reply, secret):
        with mock.patch.object(lmstudio, "_request", return_value=(status, reply + secret.encode())):
            try:
                lmstudio.run("lmstudio/m", {"messages": [{"role": "user", "content": secret}]})
            except cr.ClaudeError as e:
                self.assertNotIn(secret, str(e))


class I8_SetupPatchIdempotentAndLocal(unittest.TestCase):
    @FAST
    @given(model=json_values, prompt=json_values, enabled=json_values, extra=st.dictionaries(st.text(), json_values))
    def test_second_patch_changes_nothing_and_unrelated_keys_survive(self, model, prompt, enabled, extra):
        doc = tsh.handy_settings(post_process_selected_prompt_id=prompt, post_process_enabled=enabled)
        doc["settings"]["post_process_models"]["custom"] = model
        extra = {"x_" + k: v for k, v in extra.items()}
        doc["settings"].update(extra)
        sh.patch(doc, "t" * 43)
        self.assertEqual(sh.patch(doc, "t" * 43), [])
        for k, v in extra.items():
            self.assertEqual(doc["settings"][k], v)


class DashboardMachine(RuleBasedStateMachine):
    """I9: any interleaving of server events keeps the dashboard consistent and text-free."""

    def __init__(self):
        super().__init__()
        self.dash, self.starts, self.finishes, self.ok_secs = dashboard.Dashboard(), [], 0, []

    presets = st.sampled_from(list(cr.PRESETS) + ["lmstudio/my/gemma"])

    @rule(preset=presets)
    def start(self, preset):
        self.dash.event("start", preset=preset)
        self.starts.append(preset)

    @precondition(lambda self: self.starts)
    @rule(data=st.data(), ok=st.booleans(), secs=st.floats(0, 70))
    def finish(self, data, ok, secs):
        preset = data.draw(st.sampled_from(self.starts))
        self.starts.remove(preset)
        self.finishes += 1
        if ok:
            r = cr.Result("QSECRETQ", "claude-haiku-5-5", 1, 2, 3, 4, 0, 0.001)
            self.dash.event("done", preset=preset, result=r, seconds=secs)
            self.ok_secs.append(secs)
        else:
            self.dash.event("fail", preset=preset, kind=data.draw(st.sampled_from(list(dashboard.FAIL_LABELS))),
                            seconds=secs)

    @rule(name=st.sampled_from(["models", "rejected", "server_error", "unknown"]))
    def other(self, name):
        self.dash.event(name, status=401, error="X")

    @invariant()
    def consistent(self):
        s = self.dash.stats()
        assert len(self.dash.active) == len(self.starts)
        assert len(self.dash.rows) <= 8
        assert s["requests"] == self.finishes
        if self.ok_secs:
            assert abs(s["avg_seconds"] - sum(self.ok_secs) / len(self.ok_secs)) < 1e-9
        assert "QSECRETQ" not in test_dashboard.screen(self.dash)


DashboardMachine.TestCase.settings = settings(max_examples=N, stateful_step_count=12, deadline=None)
I9_Dashboard = DashboardMachine.TestCase


class SpareMachine(RuleBasedStateMachine):
    """I10: a booted spare serves at most one dictation, and only one with the same preset."""

    def __init__(self):
        super().__init__()
        self.seen = set()
        self.env = mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "pid"})
        self.env.start()

    def teardown(self):
        cr.discard_spare()
        self.env.stop()

    presets = st.sampled_from(["haiku-low", "opus-high"])

    @rule(preset=presets)
    def warm(self, preset):
        before = cr._spare
        cr.warm(preset, cmd=FAKE)
        if before and before[1].poll() is None and cr.PRESETS[preset][0] in before[0][0]:
            assert cr._spare is before, "a ready spare was thrown away and rebooted"
        assert cr._spare is None or cr._spare[0][0][len(FAKE) + 4] == cr.PRESETS[preset][1]

    @rule(preset=presets)
    def run(self, preset):
        spare = cr._spare
        pid = int(cr.run(preset, "hi", cmd=FAKE).text)
        assert pid not in self.seen, "a claude process served two dictations"
        self.seen.add(pid)
        if spare and spare[1].pid == pid:
            assert cr.PRESETS[preset][0] in spare[0][0]

    @rule()
    def discard(self):
        cr.discard_spare()
        assert cr._spare is None


SpareMachine.TestCase.settings = settings(max_examples=max(3, N // 4), stateful_step_count=6, deadline=None)
I10_Spare = SpareMachine.TestCase


if __name__ == "__main__":
    unittest.main()
