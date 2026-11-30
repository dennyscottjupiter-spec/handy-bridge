"""One-time setup (safe to re-run): token, Handy settings patch, Start-menu shortcut.

Run:  python -X utf8 setup_handy.py
Prints field names and ✓ only, never values. Undo: copy the newest file from
%APPDATA%\\handy-bridge\\backups back over %APPDATA%\\com.pais.handy\\settings_store.json (Handy closed).
"""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import bridge
import claude_runner
import lmstudio

SETTINGS = os.path.join(os.environ["APPDATA"], "com.pais.handy", "settings_store.json")
BACKUPS = os.path.join(os.environ["APPDATA"], "handy-bridge", "backups")
BASE_URL = "http://127.0.0.1:8484/v1"
WT = os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "WindowsApps", "wt.exe")
PROGRAMS = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs")
SHORTCUT_NAME = "Handy × Claude.lnk"


def load_or_create_token(path=bridge.TOKEN_FILE):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if len(f.read().strip()) >= 32:  # an empty or cut token is replaced, else setup would loop on itself
                return bridge.read_token(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    token = secrets.token_urlsafe(32)
    with open(path, "w", encoding="utf-8") as f:
        f.write(token)
    return token


def patch(doc, token):
    """Point Handy's Custom provider at the bridge. Returns the names of the fields it changed."""
    s = doc["settings"]
    changed = []

    def put(container, key, value, name):
        if container.get(key) != value:
            container[key] = value
            changed.append(name)

    put(s, "post_process_enabled", True, "post_process_enabled")
    put(s, "post_process_provider_id", "custom", "post_process_provider_id")
    put(s, "autostart_enabled", False, "autostart_enabled")  # the launcher starts Handy instead
    custom = next((p for p in s.get("post_process_providers", []) if p.get("id") == "custom"), None)
    if custom is None:
        sys.exit("Handy has no Custom post-processing provider. Open Handy once, close it, and re-run.")
    put(custom, "base_url", BASE_URL, "post_process_providers.custom.base_url")
    put(custom, "api_format", "openai", "post_process_providers.custom.api_format")
    put(s.setdefault("post_process_api_keys", {}), "custom", token, "post_process_api_keys.custom")
    models = s.setdefault("post_process_models", {})
    picked = models.get("custom")
    if not (isinstance(picked, str) and (picked in claude_runner.PRESETS or picked.startswith(lmstudio.PREFIX))):
        # keep a preset or LM Studio model the user already picked
        put(models, "custom", claude_runner.DEFAULT_PRESET, "post_process_models.custom")
    if not s.get("post_process_selected_prompt_id"):
        put(s, "post_process_selected_prompt_id", "default_improve_transcriptions", "post_process_selected_prompt_id")
    return changed


def apply_settings(token, path=SETTINGS, backups=BACKUPS):
    with open(path, "rb") as f:
        original = f.read()
    doc = json.loads(original)
    changed = patch(doc, token)
    if not changed:
        print("✓ Handy settings already set, nothing written")
    else:
        os.makedirs(backups, exist_ok=True)
        backup = os.path.join(backups, f"settings_store.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copyfile(path, backup)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".handy-bridge-")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        print(f"✓ Backup saved in {backups}")
        for name in changed:
            print(f"  ✓ {name}")
    binding = (doc["settings"].get("bindings") or {}).get("transcribe_with_post_process") or {}
    print(f"→ Dictate with Handy's \"{binding.get('name') or 'Transcribe with Post-Processing'}\" shortcut "
          f"({binding.get('current_binding') or 'not set yet: pick one in Handy\'s settings'}). "
          "The plain Transcribe shortcut skips Claude.")
    if doc["settings"].get("show_tray_icon") is False:
        print("⚠ Handy's tray icon is off, so Handy's window will pop up at sign-in. "
              "Turn on Settings → Show tray icon in Handy to keep it hidden.")


def stop_handy():
    """Closing Handy's window only hides it, so force-quit it and wait until it is really gone."""
    if not bridge.handy_running():
        return
    subprocess.run(["taskkill", "/F", "/IM", "handy.exe"], capture_output=True)
    for _ in range(50):
        if not bridge.handy_running():
            return
        time.sleep(0.1)
    sys.exit("Handy did not quit. Quit it from its tray icon and re-run.")


def launcher(repo, python):
    args = f'-w handy-bridge --size 120,34 --title "Handy × Claude" -d "{repo}" "{python}" -X utf8 "{repo}\\bridge.py"'
    return WT, args, repo


def shortcut_script(lnk, target, args, workdir, icon=bridge.HANDY_EXE):
    def q(value):  # PowerShell single-quoted literal
        return "'" + value.replace("'", "''") + "'"
    return (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)})\n"
            f"$s.TargetPath = {q(target)}\n$s.Arguments = {q(args)}\n$s.WorkingDirectory = {q(workdir)}\n"
            f"$s.IconLocation = {q(icon + ',0')}\n$s.Description = 'Handy post-processing through Claude Code'\n"
            "$s.Save()\n")


def create_shortcuts():
    target, args, workdir = launcher(os.path.dirname(os.path.abspath(__file__)), sys.executable)
    lnk = os.path.join(PROGRAMS, SHORTCUT_NAME)
    try:  # WScript.Shell shortcuts store ANSI only: "Ā" silently becomes "A", so the link would point nowhere
        for value in (lnk, target, args, workdir):
            value.encode("mbcs", "strict")
    except UnicodeEncodeError:
        sys.exit("A folder path has characters a Windows shortcut can't hold. Skip the Start-menu shortcut: "
                 "start with \"Handy × Claude.cmd\" in this folder, or move the repo to a plain-letters path.")
    script =os.path.join(tempfile.gettempdir(), "handy-bridge-shortcuts.ps1")  # paths only, overwritten each run
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(shortcut_script(lnk, target, args, workdir))
    # Windows PowerShell ships with every Windows; PowerShell 7 (pwsh) often isn't installed.
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script], check=True,
                   capture_output=True)
    print("✓ Shortcut: Start menu (not started at sign-in)")
    return lnk


def main():
    token = load_or_create_token()
    print("✓ Token ready")
    stop_handy()
    try:
        apply_settings(token)
        start_menu = create_shortcuts()
    except BaseException:
        bridge.start_handy()  # don't leave the user without the Handy we just quit
        raise
    print("→ Starting Handy × Claude now…")
    os.environ.pop("NO_COLOR", None)  # Claude Code sets it; the bridge window would inherit it and lose all colour
    os.startfile(start_menu)


if __name__ == "__main__":
    main()
