"""Dashboard look: palette, labels and small text helpers (gradient title, latency colours, sparkline)."""
import re

from rich.text import Text

# Apple dark palette. Status colours (green/orange/red) only mark state, always with an icon + word.
BLUE, GREEN, ORANGE, RED, PURPLE = "#0A84FF", "#30D158", "#FF9F0A", "#FF453A", "#BF5AF2"
INK, MUTED, BORDER, ZEBRA = "#F5F5F7", "#8E8E93", "#3A3A3C", "on #1C1C1E"
FAIL_LABELS = {"timeout": ("✗ timeout", ORANGE, "raw text pasted"),
               "auth": ("✗ auth", RED, "run claude /login"),
               "limit": ("✗ limit", RED, "Pro limit reached"),
               "failed": ("✗ failed", RED, "raw text pasted")}
BARS = "▁▂▃▄▅▆▇█"


def preset_label(preset):
    if preset.startswith("lmstudio/"):
        return "LM Studio"
    model, _, effort = preset.partition("-")
    return f"{model.capitalize()} · {effort}"


def model_label(model_id):
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)", model_id)
    return f"{m[1].capitalize()} {m[2]}.{m[3]}" if m else model_id


def latency_colour(seconds):
    # Warm spare answers in ~1-2 s; a cold boot adds ~1 s more; past 6 s something is slow.
    return GREEN if seconds < 2.5 else ORANGE if seconds < 6 else RED


def gradient(text, start=PURPLE, end=BLUE, style="bold"):
    a, b = [tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (start, end)]
    out = Text()
    for i, ch in enumerate(text):
        t = i / max(len(text) - 1, 1)
        out.append(ch, f"{style} #" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(a, b)))
    return out


def sparkline(values):
    """One coloured bar per latency, scaled to the slowest one."""
    top = max(values, default=0) or 1
    return Text.assemble(*((BARS[min(int(v / top * len(BARS)), len(BARS) - 1)], latency_colour(v)) for v in values))
