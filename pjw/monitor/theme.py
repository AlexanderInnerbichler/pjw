"""Colours, type and spacing for the monitor.

One place, so a panel cannot invent its own grey. The palette is semantic
rather than decorative: a number is teal when it is fine, amber when it is
worth a look and red when it is not, and nothing else uses those three. That
only works if they are never spent on ordinary chrome, which is what DIM,
FAINT and GRID are for.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# --- surfaces -------------------------------------------------------------
BG = "#16161c"
CARD = "#20202a"
CARD_HI = "#2a2a36"
PLOT = "#1b1b23"
GRID = "#2e2e3a"

# --- text -----------------------------------------------------------------
FG = "#e8e8ee"
DIM = "#8a8a99"
FAINT = "#5a5a68"

# --- state. Reserved for meaning; never for decoration. -------------------
OK = "#4ec9b0"
WARN = "#e0a458"
BAD = "#e0575b"

#: Live data is teal, replayed data is amber, everywhere it appears. Mistaking
#: a recording for the board is the one error this window must never invite.
LIVE = OK
REPLAY = WARN

#: Player actions on the timeline. A spin is common and should stay quiet; a
#: win is the thing you scrub to find, so it gets the one colour used nowhere
#: else in the window.
SPIN = "#7a7a8c"
WIN = "#ffd166"
MARK = "#ffffff"

# --- type -----------------------------------------------------------------
F_TITLE = ("Segoe UI", 13, "bold")
F_HEAD = ("Segoe UI", 10, "bold")
F_LABEL = ("Segoe UI", 9)
F_VALUE = ("Consolas", 16, "bold")
F_MONO = ("Consolas", 9)
F_TINY = ("Consolas", 8)

# --- spacing. An 8-px grid; use these rather than ad-hoc padding. ---------
S1, S2, S3, S4 = 4, 8, 12, 16


def dpi_aware() -> None:
    """Stop Windows scaling the window as a bitmap, which looks blurry."""
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:                                    # noqa: BLE001
        pass                                             # not Windows, or too old


def apply_ttk(root: tk.Misc) -> None:
    """Drag ttk's widgets into the same palette as the hand-drawn ones."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:                                  # pragma: no cover
        return

    style.configure("T.Treeview", background=CARD, foreground=FG,
                    fieldbackground=CARD, borderwidth=0, rowheight=24,
                    font=F_MONO)
    style.configure("T.Treeview.Heading", background=CARD_HI, foreground=DIM,
                    borderwidth=0, font=F_LABEL)
    style.map("T.Treeview", background=[("selected", "#3a3a4a")],
              foreground=[("selected", FG)])

    style.configure("T.TNotebook", background=BG, borderwidth=0, tabmargins=0)
    style.configure("T.TNotebook.Tab", background=BG, foreground=DIM,
                    padding=(S3, S2), borderwidth=0, font=F_LABEL)
    style.map("T.TNotebook.Tab",
              background=[("selected", CARD)],
              foreground=[("selected", FG)])

    style.configure("T.Horizontal.TScale", background=BG, troughcolor=CARD_HI,
                    borderwidth=0)


def button(parent: tk.Misc, text: str, command, accent: str = "") -> tk.Button:
    """A flat button. `accent` tints the label for the primary action."""
    return tk.Button(parent, text=text, command=command,
                     bg=CARD_HI, fg=accent or FG, relief="flat",
                     padx=S3, pady=6, font=F_LABEL,
                     activebackground="#3a3a4a", activeforeground=FG,
                     highlightthickness=0, bd=0, cursor="hand2")


def caption(parent: tk.Misc, text: str, **kw) -> tk.Label:
    return tk.Label(parent, text=text, bg=kw.pop("bg", BG), fg=kw.pop("fg", DIM),
                    font=kw.pop("font", F_LABEL), justify="left", **kw)
