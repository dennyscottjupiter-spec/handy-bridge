"""Live terminal dashboard: counts and timings only, never dictated or cleaned text."""
import threading
import time
from collections import deque
from dataclasses import dataclass

from rich import box
from rich.console import Group
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from theme import (BLUE, BORDER, FAIL_LABELS, GREEN, INK, MUTED, ORANGE, PURPLE, RED, ZEBRA, gradient,
                   latency_colour, model_label, preset_label, sparkline)

LIMIT = 60  # Handy's own post-processing timeout
BOOT = 3.5  # seconds a spare claude takes to boot (measured 3.1-3.5 s on this PC)


@dataclass
class Row:
    when: str
    preset: str
    model: str
    seconds: float
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    kind: str = "ok"


class Dashboard:
    def __init__(self, address="127.0.0.1:8484", spare_age=lambda: None):
        self.address = address
        self.spare_age = spare_age  # seconds since the warm claude started, None when there is none
        self.lock = threading.Lock()
        self.rows = deque(maxlen=8)
        self.latencies = deque(maxlen=16)  # successful requests, for the sparkline (fits a tile)
        self.active = []  # [(preset, start)]
        self.handy_running = None
        self.last_contact = None
        self.rejected = 0
        self.spinner = Spinner("dots")  # one instance: it animates from its own start time
        self.started = time.strftime("%H:%M")
        self.totals = {"ok": 0, "failed": 0, "ok_seconds": 0.0, "tokens_in": 0, "tokens_out": 0,
                       "tokens_cache": 0, "cost_usd": 0.0}

    # ---- events (called from server threads) ----
    def event(self, name, **data):
        with self.lock:
            if name == "models":
                self.last_contact = time.strftime("%H:%M:%S")
            elif name == "rejected":
                self.rejected += 1
            elif name == "start":
                self.last_contact = time.strftime("%H:%M:%S")
                self.active.append((data["preset"], time.monotonic()))
            elif name in ("done", "fail"):
                self._finish(name, data)

    def _finish(self, name, data):
        for i, (preset, _) in enumerate(self.active):
            if preset == data["preset"]:
                del self.active[i]
                break
        row = Row(time.strftime("%H:%M:%S"), data["preset"], "—", data["seconds"])
        if name == "done":
            r = data["result"]
            row.model, row.cost = model_label(r.model), r.cost_usd
            row.tokens_in, row.tokens_out = r.input_tokens + r.cache_read + r.cache_write, r.output_tokens
            t = self.totals
            t["ok"] += 1
            t["ok_seconds"] += data["seconds"]
            t["tokens_in"] += row.tokens_in
            t["tokens_out"] += r.output_tokens
            t["tokens_cache"] += r.cache_read + r.cache_write
            t["cost_usd"] += r.cost_usd
            self.latencies.append(data["seconds"])
        else:
            row.kind = data["kind"]
            self.totals["failed"] += 1
        self.rows.append(row)

    def set_handy_running(self, running):
        with self.lock:
            self.handy_running = running

    def stats(self):
        with self.lock:
            return self._stats()

    def _stats(self):
        t = self.totals
        requests = t["ok"] + t["failed"]
        return {"requests": requests, "ok": t["ok"], "failed": t["failed"],
                "success_pct": round(100 * t["ok"] / requests) if requests else None,
                "avg_seconds": t["ok_seconds"] / t["ok"] if t["ok"] else None,
                "tokens_in": t["tokens_in"], "tokens_out": t["tokens_out"], "tokens_cache": t["tokens_cache"],
                "cost_usd": t["cost_usd"]}

    # ---- rendering (called by rich.Live on the main thread) ----
    def render(self):
        with self.lock:
            return Group(self._header(), self._now(), self._recent(), self._tiles(self._stats()), self._footer())

    def _header(self):
        grid = Table.grid(expand=True)
        grid.add_column()
        grid.add_column(justify="right")
        title = Text.assemble(("✦ ", f"bold {PURPLE}"), gradient("Handy × Claude"))
        pill = Text.assemble(self._spare_badge(), ("   ● ", GREEN), ("Ready · ", f"bold {INK}"), (self.address, INK))
        sub = Text(f"Dictation polish via Claude Code · Pro plan · since {self.started}", MUTED)
        if self.handy_running is False:
            handy = Text.assemble(("○ ", ORANGE), ("Handy not running", INK))
        else:
            handy = Text.assemble(("● ", GREEN), ("Handy running", INK))
        if self.last_contact:
            handy.append(f" · Handy connected {self.last_contact}", MUTED)
        if self.rejected:
            handy.append(f" · ⚠ {self.rejected} rejected", ORANGE)
        grid.add_row(title, pill)
        grid.add_row(sub, handy)
        return Panel(grid, box=box.ROUNDED, border_style=PURPLE, padding=(0, 2))

    def _spare_badge(self):
        age = self.spare_age()
        if age is None:
            return Text("○ Claude cold", MUTED)
        if age < BOOT:  # ponytail: boot time is estimated, the CLI gives no ready signal on stdout
            return Text("◌ Claude warming", ORANGE)
        return Text("⚡ Claude warm", f"bold {GREEN}")

    def _now(self):
        if not self.active:
            waiting = Text.assemble(("○  ", MUTED), ("Waiting for a dictation…", INK),
                                    ("   use Handy's Transcribe with Post-Processing shortcut", MUTED))
            last = self.rows[-1] if self.rows else None
            if last is None:
                tail = Text("   Speak, and the polished text is pasted where your cursor is.", MUTED)
            elif last.kind == "ok":
                tail = Text.assemble(("   Last  ", MUTED), ("✓ ", GREEN), (f"{last.seconds:.1f} s",
                                     f"bold {latency_colour(last.seconds)}"),
                                     (f" · {last.model} · {last.when}", MUTED))
            else:
                label, colour, hint = FAIL_LABELS.get(last.kind, FAIL_LABELS["failed"])
                tail = Text.assemble(("   Last  ", MUTED), (label, colour), (f" · {hint} · {last.when}", MUTED))
            body = Group(waiting, tail)
            border = BORDER
        else:
            preset, start = self.active[-1]
            elapsed = time.monotonic() - start
            colour = BLUE if elapsed < 30 else ORANGE if elapsed < 50 else RED
            line = Table.grid(expand=True)
            line.add_column(width=2)
            line.add_column()
            line.add_column(justify="right")
            more = f"  +{len(self.active) - 1} more" if len(self.active) > 1 else ""
            self.spinner.style = colour
            line.add_row(self.spinner,
                         Text.assemble(("Polishing with ", INK), (preset_label(preset), f"bold {INK}"), (more, MUTED)),
                         Text(f"{elapsed:4.1f} s of {LIMIT} s", MUTED))
            bar = ProgressBar(total=LIMIT, completed=min(elapsed, LIMIT), complete_style=colour,
                              finished_style=RED, style=BORDER)
            body = Group(line, bar)
            border = colour
        return Panel(body, title=Text(" Now ", MUTED), title_align="left", box=box.ROUNDED,
                     border_style=border, padding=(0, 2))

    def _recent(self):
        table = Table(box=box.SIMPLE_HEAD, expand=True, header_style=f"bold {MUTED}", border_style=BORDER,
                      pad_edge=False, row_styles=["", ZEBRA])
        # Numbers keep their width; only the text columns shrink in a narrow window.
        for name, justify, min_width in (("Time", "left", 8), ("Preset", "left", None), ("Model", "left", None),
                                         ("Latency", "right", 7), ("In → out", "right", 11),
                                         ("Est. cost", "right", 9), ("Status", "left", None)):
            table.add_column(name, justify=justify, no_wrap=True, min_width=min_width)
        if not self.rows:
            table.add_row(Text("No requests yet", MUTED), *[""] * 6)
        for r in reversed(self.rows):
            if r.kind == "ok":
                status = Text("✓ ok", GREEN)
                tokens, cost = f"{r.tokens_in:,} → {r.tokens_out:,}", f"${r.cost:.4f}"
                latency = Text(f"{r.seconds:.1f} s", latency_colour(r.seconds))
            else:
                label, colour, hint = FAIL_LABELS.get(r.kind, FAIL_LABELS["failed"])
                status = Text.assemble((label, colour), (f" · {hint}", MUTED))
                tokens, cost, latency = "—", "—", Text(f"{r.seconds:.1f} s", MUTED)
            table.add_row(Text(r.when, MUTED), preset_label(r.preset), r.model, latency, tokens, cost,
                          status, style=INK)
        return Panel(table, title=Text(" Recent ", MUTED), title_align="left", box=box.ROUNDED,
                     border_style=BORDER, padding=(0, 2))

    def _tiles(self, s):
        def tile(label, value, sub, dot=None, colour=INK):
            head = Text(label, MUTED)
            if dot:
                head = Text.assemble((label + "  ", MUTED), ("●", dot))
            sub = sub if isinstance(sub, Text) else Text(sub, MUTED)
            return Panel(Group(head, Text(value, f"bold {colour}"), sub), box=box.ROUNDED,
                         border_style=BORDER, padding=(0, 2))

        pct, avg = s["success_pct"], s["avg_seconds"]
        dot = None if pct is None else GREEN if pct >= 95 else ORANGE if pct >= 80 else RED
        grid = Table.grid(expand=True, padding=(0, 1))
        for _ in range(5):
            grid.add_column(ratio=1)
        grid.add_row(
            tile("Requests", f"{s['requests']}", f"{s['ok']} ok · {s['failed']} ✗"),
            tile("Success", "—" if pct is None else f"{pct}%", "all requests", dot),
            tile("Avg latency", "—" if avg is None else f"{avg:.1f} s",
                 sparkline(self.latencies) if self.latencies else "successful only",
                 colour=INK if avg is None else latency_colour(avg)),
            tile("Tokens in → out", f"{s['tokens_in']:,} → {s['tokens_out']:,}", f"{s['tokens_cache']:,} cached"),
            tile("API-equiv. cost", f"${s['cost_usd']:.4f}", "$0 extra on Pro"))
        return grid

    def _footer(self):
        key = f"bold {INK} on {BORDER}"
        return Text.assemble(("  ", ""), (" Ctrl+C ", key), (" stop  ", MUTED), (" ✕ ", key),
                             (" close window  ", MUTED), ("· Handy then pastes your raw text", MUTED))
