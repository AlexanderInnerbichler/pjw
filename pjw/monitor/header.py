"""The pinned header: what the source is, and eight numbers about it.

Kept out of the window itself because it is the one part with real display
logic - deciding when a number stops being fine - rather than wiring.

Thresholds are deliberately generous. The point is not to police the firmware,
it is that a glance should tell you whether this run resembles the others; a
render time that has doubled is worth noticing before you record ten minutes of
data with it.
"""
from __future__ import annotations

import tkinter as tk

from .. import report
from .. import telemetry as T
from . import theme as th
from .state import State
from .widgets import Card

#: (key, caption, unit, amber at or above, red at or above)
CARDS: tuple[tuple[str, str, str, float | None, float | None], ...] = (
    ("det_us", "detector", "ms", 8.0, 15.0),
    ("emo_us", "emotion", "ms", 6.0, 12.0),
    ("ui_us", "render", "ms", 30.0, 45.0),
    ("loop_us", "loop", "ms", 80.0, 110.0),
    ("fps", "fps", "", None, None),
    ("mood", "reads", "", None, None),
    ("chance", "win chance", "", None, None),
    ("winrate", "win rate", "", None, None),
)
STAGES = ("det_us", "emo_us", "ui_us", "loop_us")


class HeaderBar(tk.Frame):
    def __init__(self, parent: tk.Misc):
        super().__init__(parent, bg=th.BG)

        title = tk.Frame(self, bg=th.BG)
        title.pack(fill="x", pady=(0, th.S2))
        tk.Label(title, text="STM32N6570-DK", bg=th.BG, fg=th.FG,
                 font=th.F_TITLE).pack(side="left")
        th.caption(title, "  two-stage facial emotion recognition"
                   ).pack(side="left")
        self.lbl_source = tk.Label(title, text="", bg=th.BG, fg=th.DIM,
                                   font=th.F_MONO)
        self.lbl_source.pack(side="right")

        strip = tk.Frame(self, bg=th.BG)
        strip.pack(fill="x")
        self.cards: dict[str, Card] = {}
        for i, (key, label, _u, _a, _r) in enumerate(CARDS):
            strip.columnconfigure(i, weight=1, uniform="card")
            card = Card(strip, label, spark=key in STAGES or key == "fps")
            card.grid(row=0, column=i, sticky="nsew",
                      padx=(0 if i == 0 else th.S1, 0))
            self.cards[key] = card

    # ----------------------------------------------------------------------
    def show_source(self, mode: str, name: str, status: str) -> None:
        """Live is teal, a file is amber, offline is grey.

        Never ambiguous: mistaking a recording for the board is the one error
        this window must not invite."""
        if mode == "live":
            self.lbl_source.config(text=f"● LIVE  {status or name}", fg=th.LIVE)
        elif mode == "file":
            self.lbl_source.config(text=f"⏏ FILE  {name}", fg=th.REPLAY)
        else:
            self.lbl_source.config(text="○ OFFLINE  port released", fg=th.DIM)

    def refresh(self, st: State, live: bool) -> None:
        d = st.current
        if not d:
            return
        if live and st.stale:
            # All eight going grey together is the fastest way to see that
            # nothing is arriving any more.
            for card in self.cards.values():
                card.dim()
            return

        for key, _label, unit, amber, red in CARDS:
            card = self.cards[key]
            if key in STAGES:
                ms = d.get(key, 0) / 1000.0
                colour = th.OK
                if red is not None and ms >= red:
                    colour = th.BAD
                elif amber is not None and ms >= amber:
                    colour = th.WARN
                card.set(f"{ms:.2f} {unit}", colour)
                card.trend([v / 1000.0 for v in st.series(key, 60)], colour)
            elif key == "fps":
                fps = st.fps()
                colour = th.OK if fps >= 12 else th.WARN
                card.set(f"{fps:.1f}", colour)
                card.trend(st.series("loop_us", 60), colour)
            elif key == "mood":
                e = d.get("emotion", -1)
                if e >= 0:
                    card.set(f"{T.EMOTIONS[e][:8]} {d.get('conf', 0)}%",
                             report.EMO_COLOURS[e])
                else:
                    card.set("no face", th.FAINT)
            elif key == "chance":
                card.set(f"{d.get('chance', 0)}%", th.OK)
            elif key == "winrate":
                spins, wins = d.get("spins", 0), d.get("wins", 0)
                card.set(f"{100.0 * wins / spins:.0f}%  {wins}/{spins}"
                         if spins else "--", th.OK)
