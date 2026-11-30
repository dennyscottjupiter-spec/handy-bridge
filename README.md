# Handy × Claude

Polish every [Handy](https://github.com/cjpais/Handy) dictation with Claude, using your **Claude Pro subscription** through Claude Code (`claude -p`). There are no API keys and no per-request bills.

```
you speak → Handy transcribes → http://127.0.0.1:8484 (this bridge) → claude -p (Pro) → cleaned text pasted
```

Handy's **Post-Processing → Custom** provider talks to this bridge as if it were an OpenAI server. The bridge runs each request through Claude and shows a live dashboard.

## Setup (once)

```bash
py -3.12 -X utf8 setup_handy.py
```

(`py -3.12` picks the Python 3.12 that has `rich`; a bare `python` may be another install.)

What it does (it prints field names only, never values):

1. Creates a private access token in `%APPDATA%\handy-bridge\token`.
2. Quits Handy, backs up its settings to `%APPDATA%\handy-bridge\backups\`, then switches Post-Processing to the Custom provider at `http://127.0.0.1:8484/v1` with the default preset `sonnet-low`. A preset or prompt you already picked is kept.
3. Turns off Handy's own autostart and adds a **Handy × Claude** shortcut to the Start menu. That one shortcut starts the bridge and Handy together; nothing starts at sign-in.
4. Starts it.

Requirements: Windows 11, Windows Terminal, Python 3.12 with `rich`, Handy 0.10.x, Claude Code logged in with a Pro account (`claude /login`).

## Daily use

- **Open Handy the usual way** (taskbar, Start menu, Desktop): the bridge window opens with it. Manual start: double-click `Handy × Claude.cmd` in this folder. Neither starts at sign-in.
  - That's because `link_handy.ps1` points Handy's own shortcuts at the `.cmd`. Re-run it (as admin) after a Handy update, or run it with `-Undo` to point them back at `handy.exe`.
- Dictate with Handy's **Transcribe with Post-Processing** shortcut (Ctrl+Shift+Space by default; setup prints yours). The cleaned text is pasted wherever your cursor is. Handy's plain Transcribe shortcut skips Claude and pastes the raw text.
- **Pick the model and effort** in Handy › Settings › Post Processing › Model. All 9 presets were measured through the bridge with Handy's default prompt:

| Preset | Avg latency | | Preset | Avg latency | | Preset | Avg latency |
|---|---|---|---|---|---|---|---|
| `haiku-low` | 1.7 s | | `sonnet-low` ★ | 1.5 s | | `opus-low` | 1.3 s |
| `haiku-medium` | 2.8 s | | `sonnet-medium` | 3.0 s | | `opus-medium` | 1.5 s |
| `haiku-high` | 1.6 s | | `sonnet-high` | 2.5 s | | `opus-high` | 2.3 s |

  ★ = default. On a 1-minute rambling dictation and a messy raw transcript (36 runs), `sonnet-low` kept the meaning every time and was the fastest (~2 s). `haiku-low` once "applied" a spoken correction and dropped a number, and Haiku at medium/high effort took 6–7 s. Sonnet and Opus use more of your Pro limits than Haiku.
- **LM Studio models** sit in the same Model list as `lmstudio/<name>` (e.g. `lmstudio/my/gemma-4-26b-unsloth-64k`) whenever LM Studio's local server runs on `127.0.0.1:1234`. Picking one sends the dictation to LM Studio instead of Claude, with Handy's request unchanged; pick a Claude preset to switch back. Load the model in LM Studio first: a cold load can pass Handy's 60 s limit, and then Handy pastes the raw text.
- **Speed:** the bridge keeps one Claude process booted and waiting (about 200 MB of RAM, no dictation in it), so each dictation skips ~1 s of startup: 1.85 s → 0.99 s on `haiku-low` on a slow laptop. The spare is rebooted every 30 min and closed with the bridge.
- **Dashboard** (the Windows Terminal window): status, whether a warm Claude is waiting (⚡ warm · ◌ warming · ○ cold), the request in progress against Handy's 60 s limit, the last result, the last 8 requests (model, latency coloured green/orange/red, tokens, cost), a latency sparkline and session totals. "API-equiv. cost" is what the same tokens would cost on the paid API; on Pro you pay nothing extra.
- **Stop it:** press Ctrl+C or close the window. Handy keeps working and pastes your raw text until the bridge is back.

## When something goes wrong

Handy never loses a dictation. If Claude fails or takes longer than 55 s, Handy pastes the raw transcript. The dashboard shows why:

| Status | Meaning | Fix |
|---|---|---|
| `✗ auth · run claude /login` | Claude Code is logged out | run `claude /login` |
| `✗ limit · Pro limit reached` | Pro usage limit hit | wait for the reset or pick a Haiku preset |
| `✗ timeout` | no answer within 55 s | pick a lower effort |
| `⚠ … held by another program` | something else holds port 8484 | close that program |

## Privacy and security

- **The bridge stores no dictated text.** It isn't written to disk, logs, the screen or error messages; the dashboard shows counts only. The text reaches `claude` through stdin only (never the command line), and a canary test found **0 copies on disk** afterwards.
- **What stays outside the bridge's control:** Handy keeps its own history and recordings (Handy › History), LM Studio may keep its own request logs, the clipboard (Win+V) can hold pasted text, and Anthropic processes the text under your claude.ai account's data settings.
- **Locked-down Claude:** each call is a single turn with **no tools**, no MCP servers or connectors, no settings, hooks, skills or slash commands, and no saved session. A fixed system prompt treats your speech as text to clean, never as instructions. "Ignore previous instructions…" or "delete the file…" comes back cleaned, not obeyed (tested on all 9 presets).
- **Network:**
  - It listens on `127.0.0.1:8484` only, with an exclusive port bind, so while the bridge runs no other program can share or hijack the port.
  - Requests need the Bearer token, which is compared in constant time.
  - Requests from web pages are refused (Host, Origin and `Sec-Fetch-*` checks), which blocks DNS rebinding and CSRF.
  - Requests have a 1 MiB size cap and a 10 s read timeout.
- Claude runs with telemetry and error reporting off, and with every `ANTHROPIC*`/`CLAUDE*` environment variable removed, so billing stays on Pro.
- Scope: a single-user bridge for Handy, not a general OpenAI proxy.

## Undo

1. Quit the bridge and Handy (tray › Quit).
2. Copy the newest file from `%APPDATA%\handy-bridge\backups\` back to `%APPDATA%\com.pais.handy\settings_store.json`.
3. Run `link_handy.ps1 -Undo` as admin, delete `Handy × Claude.lnk` from the Start menu, and turn Handy's own autostart back on if you want it.

## Development

```bash
py -3.12 -m pip install hypothesis              # dev only: property tests
py -3.12 -X utf8 -m unittest discover tests   # 133 tests, ~30 s, no network, no Pro usage (fake claude stub)
```

`tests/test_properties_*.py` are property tests (Hypothesis): one per bug ever fixed, plus the invariants (privacy, status codes, the bridge always answers). They run 20 random inputs each by default; set `PROPERTY_EXAMPLES=300` for a deep run.

| File | Role |
|---|---|
| `bridge.py` | entry point: exclusive bind → start Handy if needed → dashboard |
| `server.py` | OpenAI-compatible endpoint and request checks |
| `lmstudio.py` | `lmstudio/<id>` models → pass-through to LM Studio on 127.0.0.1:1234 |
| `claude_runner.py` | preset → locked-down `claude -p` call → result or classified error |
| `dashboard.py` | `rich` live UI (counts only) |
| `theme.py` | dashboard palette, labels, gradient title, latency sparkline |
| `setup_handy.py` | token, Handy settings patch, shortcuts |

## License

[MIT](LICENSE)
