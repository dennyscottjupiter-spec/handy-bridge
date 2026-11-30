# handy-bridge

Localhost OpenAI-compatible bridge: Handy 0.10.x post-processing → `claude -p` on the Pro plan. User docs in README.md.

## Commands
- Python is always `py -3.12 -X utf8` (rich output crashes on cp1252 without `-X utf8`). Tests also need `hypothesis`.
- Tests, from the repo root: `python -X utf8 -m unittest discover tests`. `tests/` has no `__init__.py`, so `-m unittest tests.test_x` fails to import; use `discover tests -p "test_x.py"`. They use `tests/fake_claude.py`, never the real CLI.
- Live check without Handy: run `server.Server(token)` on 8484 and `curl.exe` it with `Authorization: Bearer …` and `Host: 127.0.0.1:8484`. The bind is exclusive, so it fails while the real bridge runs: stop the bridge or pass `port=0`.
- `setup_handy.py` force-quits the user's Handy and rewrites its settings, then opens the bridge window. Run it only on purpose. It is idempotent, and a backup lands in `%APPDATA%\handy-bridge\backups`.
- Changing `claude_runner.DEFAULT_PRESET` doesn't move an existing install: `setup_handy.patch` keeps any valid preset already in Handy. Switch a live Handy's `post_process_models.custom` separately (stop Handy first).

## Handy contract (verified in Handy 0.10.2 source, `llm_client.rs`/`settings.rs`)
- Handy resets `supports_structured_output=false` for the Custom provider on every launch, so requests are always legacy mode: one user message (the template with `${output}` filled) plus `reasoning_effort:"none"`.
- Handy retries a 400/422 once. Claude failures must return 502/504, never 400/422.
- Handy logs non-2xx bodies verbatim. Error bodies must never contain dictated text.
- After 60 s Handy pastes the raw text. `claude_runner.DEADLINE = 55` keeps that margin. A blank reply also means raw paste.
- Handy sends no `Origin`/`Sec-Fetch-*` headers, and Host is `127.0.0.1:8484`. Keep the exact Host check: it is the DNS-rebinding guard.
- Closing Handy's window only hides it to the tray, and Handy rewrites `%APPDATA%\com.pais.handy\settings_store.json` on exit. Edit that file only after `taskkill /F` + polling until no `handy.exe` remains (`setup_handy.stop_handy`). Never print its values: it holds API keys in plain text.
- Handy's log is `%LOCALAPPDATA%\com.pais.handy\logs\handy.log`, not APPDATA. Timestamps are UTC. It is discarded once it passes 500 KB (`RotationStrategy::KeepOne`), so read it right after a test. Success line: `LLM post-processing succeeded for provider 'custom'`.

## claude CLI gotchas
- Never use `--bare`: it refuses Pro OAuth. `--exclude-dynamic-system-prompt-sections` is ignored when `--system-prompt` is set.
- The child env strips every `ANTHROPIC*`/`CLAUDE*` var. A Claude Code session leaks about 12 of them (e.g. `CLAUDE_EFFORT`), and `ANTHROPIC_API_KEY` would switch billing to the API.
- Success requires rc 0, `is_error` false, `subtype == "success"` and a non-blank `result`. Take the real model id from `modelUsage`.

## Privacy invariants (tests enforce them, keep it that way)
- Dictated text travels through stdin only: never argv, disk, logs, dashboard or error messages. `ClaudeError` messages carry codes and `[claude-code:…]` tags only.
- `Handler.log_message` stays a no-op. `Server.handle_error` emits only the exception class name.

## Testing gotchas
- Claude Code exports `NO_COLOR=1`, and rich then strips every colour, even with `force_terminal`. A bridge window started from a Claude Code session inherits it, so drop it first: `setup_handy.main` does, and colour tests clear it.
- Dashboard screenshots: `Console(record=True).export_svg()` loads a web font from cdnjs and hangs offline. Strip `@font-face`, use Cascadia Mono, and run Playwright on Brave via `executable_path`.
- Real end-to-end dictation with Windows TTS:
  - Handy's `mute_while_recording` silences the speakers while it records. Turn it off temporarily, then restore it.
  - `handy.exe --toggle-post-process` steals focus. Re-focus the target app (Alt tap + `WScript.Shell.AppActivate`) before the paste happens.
  - SendKeys/AppActivate go to whatever window the user is in. Confirm they're hands-off first; a stray Ctrl+W can close their tab.
- Bitdefender flags inline `Add-Type` Win32 snippets that query foreground windows. Don't fight it; use UI Automation (`UIAutomationClient`) to read app text.
