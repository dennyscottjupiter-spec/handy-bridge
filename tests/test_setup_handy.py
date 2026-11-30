import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import setup_handy as sh

TOKEN = "tok-" + "x" * 39


def handy_settings(**overrides):
    """Shape of Handy 0.10.2's settings_store.json (values are dummies)."""
    s = {
        "post_process_enabled": False,
        "post_process_provider_id": "openai",
        "post_process_providers": [
            {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "allow_base_url_edit": False,
             "models_endpoint": "/models", "supports_structured_output": True, "api_format": "openai"},
            {"id": "custom", "label": "Custom", "base_url": "http://localhost:11434/v1", "allow_base_url_edit": True,
             "models_endpoint": "/models", "supports_structured_output": False, "api_format": "openai"},
        ],
        "post_process_api_keys": {"openai": "sk-user-own-key", "custom": ""},
        "post_process_models": {"openai": "gpt-4o-mini", "custom": ""},
        "post_process_selected_prompt_id": None,
        "autostart_enabled": True,
        "show_tray_icon": True,
        "unrelated_setting": 42,
        "bindings": {"transcribe_with_post_process": {"id": "transcribe_with_post_process",
                     "name": "Transcribe with Post-Processing", "current_binding": "ctrl+shift+space"}},
    }
    s.update(overrides)
    return {"settings": s}


def custom(doc):
    return next(p for p in doc["settings"]["post_process_providers"] if p["id"] == "custom")


class Patch(unittest.TestCase):
    def test_sets_every_needed_field(self):
        doc = handy_settings()
        changed = sh.patch(doc, TOKEN)
        s = doc["settings"]
        self.assertTrue(s["post_process_enabled"])
        self.assertEqual(s["post_process_provider_id"], "custom")
        self.assertEqual(custom(doc)["base_url"], "http://127.0.0.1:8484/v1")
        self.assertEqual(s["post_process_api_keys"]["custom"], TOKEN)
        self.assertEqual(s["post_process_models"]["custom"], "sonnet-low")
        self.assertEqual(s["post_process_selected_prompt_id"], "default_improve_transcriptions")
        self.assertFalse(s["autostart_enabled"])
        self.assertEqual(len(changed), 7)

    def test_leaves_everything_else_alone(self):
        doc = handy_settings()
        before = copy.deepcopy(doc)
        sh.patch(doc, TOKEN)
        s, b = doc["settings"], before["settings"]
        self.assertEqual(s["post_process_providers"][0], b["post_process_providers"][0])
        self.assertEqual(s["post_process_api_keys"]["openai"], "sk-user-own-key")
        self.assertEqual(s["post_process_models"]["openai"], "gpt-4o-mini")
        self.assertEqual(s["unrelated_setting"], 42)
        self.assertFalse(custom(doc)["supports_structured_output"])

    def test_second_run_changes_nothing(self):
        doc = handy_settings()
        sh.patch(doc, TOKEN)
        self.assertEqual(sh.patch(doc, TOKEN), [])

    def test_keeps_users_preset_and_prompt_choice(self):
        doc = handy_settings(post_process_selected_prompt_id="my_prompt")
        doc["settings"]["post_process_models"]["custom"] = "sonnet-medium"
        sh.patch(doc, TOKEN)
        self.assertEqual(doc["settings"]["post_process_models"]["custom"], "sonnet-medium")
        self.assertEqual(doc["settings"]["post_process_selected_prompt_id"], "my_prompt")

    def test_keeps_users_lmstudio_model(self):
        doc = handy_settings()
        doc["settings"]["post_process_models"]["custom"] = "lmstudio/my/gemma"
        sh.patch(doc, TOKEN)
        self.assertEqual(doc["settings"]["post_process_models"]["custom"], "lmstudio/my/gemma")

    def test_custom_api_format_forced_to_openai(self):
        doc = handy_settings()
        custom(doc)["api_format"] = "anthropic"
        self.assertIn("post_process_providers.custom.api_format", sh.patch(doc, TOKEN))
        self.assertEqual(custom(doc)["api_format"], "openai")

    def test_missing_custom_provider_stops(self):
        doc = handy_settings()
        doc["settings"]["post_process_providers"].pop()
        with self.assertRaises(SystemExit):
            sh.patch(doc, TOKEN)


class Apply(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "settings_store.json")
        self.backups = os.path.join(self.dir.name, "backups")
        with open(self.path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(handy_settings(), f, indent=2)
        with open(self.path, "rb") as f:
            self.original = f.read()

    def tearDown(self):
        self.dir.cleanup()

    def apply(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sh.apply_settings(TOKEN, self.path, self.backups)
        return out.getvalue()

    def test_backup_holds_original_bytes_then_file_is_patched(self):
        self.apply()
        backups = os.listdir(self.backups)
        self.assertEqual(len(backups), 1)
        with open(os.path.join(self.backups, backups[0]), "rb") as f:
            self.assertEqual(f.read(), self.original)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["settings"]["post_process_provider_id"], "custom")
        self.assertEqual(os.listdir(self.dir.name), ["backups", "settings_store.json"])  # no temp file left

    def test_unchanged_settings_skip_backup_and_write(self):
        self.apply()
        mtime = os.path.getmtime(self.path)
        out = self.apply()
        self.assertEqual(len(os.listdir(self.backups)), 1)
        self.assertEqual(os.path.getmtime(self.path), mtime)
        self.assertIn("already set", out)

    def test_output_names_fields_but_never_values(self):
        out = self.apply()
        self.assertIn("post_process_api_keys.custom", out)
        self.assertIn("✓", out)
        for secret in (TOKEN, "sk-user-own-key", "127.0.0.1:8484/v1"):
            self.assertNotIn(secret, out)

    def test_names_the_post_processing_shortcut(self):
        out = self.apply()
        self.assertIn("Transcribe with Post-Processing", out)
        self.assertIn("ctrl+shift+space", out)

    def test_warns_when_tray_icon_hidden(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(handy_settings(show_tray_icon=False), f)
        self.assertIn("tray icon", self.apply())


class Main(unittest.TestCase):
    def test_failed_run_restarts_handy_it_stopped(self):
        with mock.patch.object(sh, "load_or_create_token", return_value=TOKEN), \
                mock.patch.object(sh, "stop_handy"), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(sh, "apply_settings", side_effect=SystemExit("broken settings")), \
                mock.patch.object(sh.bridge, "start_handy") as start:
            with self.assertRaises(SystemExit):
                sh.main()
        start.assert_called_once()

    def test_bridge_window_does_not_inherit_no_color(self):
        # Claude Code exports NO_COLOR=1; the bridge window opened from here came up colourless.
        seen = {}
        with mock.patch.object(sh, "load_or_create_token", return_value=TOKEN), \
                mock.patch.object(sh, "stop_handy"), mock.patch.object(sh, "apply_settings"), \
                mock.patch.object(sh, "create_shortcuts", return_value="x.lnk"), \
                mock.patch.dict(sh.os.environ, {"NO_COLOR": "1"}), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(sh.os, "startfile", side_effect=lambda _: seen.update(env=dict(sh.os.environ))):
            sh.main()
        self.assertNotIn("NO_COLOR", seen["env"])


class Token(unittest.TestCase):
    def test_created_once_then_reused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "token")
            first = sh.load_or_create_token(path)
            self.assertGreaterEqual(len(first), 43)
            self.assertEqual(sh.load_or_create_token(path), first)

    def test_empty_or_cut_token_is_replaced_not_a_setup_loop(self):
        for content in ("", "  \n", "short"):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "token")
                with open(path, "w") as f:
                    f.write(content)
                token = sh.load_or_create_token(path)
                self.assertGreaterEqual(len(token), 43)
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(f.read(), token)


class Launcher(unittest.TestCase):
    def test_shortcut_runs_bridge_in_named_wt_window(self):
        target, args, workdir = sh.launcher(r"C:\repo dir", r"C:\Py\python.exe")
        self.assertTrue(target.lower().endswith(r"microsoft\windowsapps\wt.exe"))
        self.assertTrue(args.startswith("-w handy-bridge "))
        self.assertIn('--title "Handy × Claude"', args)
        self.assertIn(r'-d "C:\repo dir"', args)
        self.assertTrue(args.endswith(r'"C:\Py\python.exe" -X utf8 "C:\repo dir\bridge.py"'))
        self.assertEqual(workdir, r"C:\repo dir")

    def test_shortcut_script_quotes_paths_safely(self):
        ps1 = sh.shortcut_script(r"C:\Start\Handy × Claude.lnk", r"C:\wt.exe", '-d "C:\\it\'s"', r"C:\it's")
        self.assertIn("'C:\\it''s'", ps1)
        self.assertIn("CreateShortcut", ps1)

    def test_shortcut_really_created_without_powershell_7(self):
        # Real run: Windows PowerShell only (pwsh is often missing), Start menu swapped for a temp dir.
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sh, "PROGRAMS", d), \
                contextlib.redirect_stdout(io.StringIO()):
            lnk = sh.create_shortcuts()
            self.assertEqual(os.listdir(d), ["Handy × Claude.lnk"])
            self.assertEqual(os.path.dirname(lnk), d)


if __name__ == "__main__":
    unittest.main()
