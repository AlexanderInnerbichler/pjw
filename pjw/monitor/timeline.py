"""The timeline: where you are in a session, and how to get somewhere else.

The track is drawn rather than being a `ttk.Scale`, because the interesting
thing about a capture is not the position but *where the data is*. Painting the
emotion band and face coverage into the track turns the scrubber into a map:
the 60 s baseline shows one solid block of colour in the first ten seconds and
nothing after, which is the whole story of that recording, visible before you
click anything.

Works live as well as on a file. Scrubbing back does not disconnect the board -
rows keep arriving, and `now` catches back up.
"""
from __future__ import annotations

import tkinter as tk

from .. import report
from .. import telemetry as T
from . import theme as th
from .state import FILE, LIVE, State

SPEEDS = (("1x", 1.0), ("4x", 4.0), ("16x", 16.0), ("max", 0.0))
TRACK_H = 38
BAND_H = 22                          # emotion colour per frame
LANE_Y = BAND_H + 2                  # spins, wins and markers below it
HANDLE_W = 3


class Timeline(tk.Frame):
    def __init__(self, parent: tk.Misc, on_change=None, on_segment=None):
        super().__init__(parent, bg=th.CARD)
        self.on_change = on_change or (lambda: None)
        self.on_segment = on_segment or (lambda _slot: None)
        self.playing = False
        self.speed = 4.0
        self._state: State | None = None
        self._dragging = False
        self._sig: tuple = ()               # what the track was drawn from

        bar = tk.Frame(self, bg=th.CARD)
        bar.pack(fill="x", padx=th.S2, pady=(th.S2, 0))

        self.btn_play = th.button(bar, "▶", self.toggle_play)
        self.btn_play.pack(side="left")
        th.button(bar, "◂", lambda: self.step(-1)).pack(side="left", padx=(th.S1, 0))
        th.button(bar, "▸", lambda: self.step(1)).pack(side="left", padx=(2, 0))

        self.speed_var = tk.StringVar(value="4x")
        for name, _mult in SPEEDS:
            tk.Radiobutton(bar, text=name, value=name, variable=self.speed_var,
                           command=self._set_speed, bg=th.CARD, fg=th.DIM,
                           selectcolor=th.CARD_HI, activebackground=th.CARD,
                           activeforeground=th.FG, font=th.F_TINY,
                           indicatoron=False, bd=0, padx=6, pady=3
                           ).pack(side="left", padx=(th.S2 if name == "1x" else 1, 0))

        # Sending the segment under the cursor to a comparison slot. Only
        # meaningful once a recording has markers in it, so it stays quiet
        # until then.
        self.btn_seg_b = th.button(bar, "→B", lambda: self.on_segment("B"))
        self.btn_seg_b.pack(side="right", padx=(2, 0))
        self.btn_seg_a = th.button(bar, "seg →A", lambda: self.on_segment("A"))
        self.btn_seg_a.pack(side="right", padx=(th.S2, 0))

        self.btn_now = th.button(bar, "⤓ now", self.follow, th.LIVE)
        self.btn_now.pack(side="right")
        self.lbl_pos = tk.Label(bar, text="--", bg=th.CARD, fg=th.DIM,
                                font=th.F_MONO)
        self.lbl_pos.pack(side="right", padx=th.S2)
        self.lbl_events = tk.Label(bar, text="", bg=th.CARD, fg=th.DIM,
                                   font=th.F_TINY)
        self.lbl_events.pack(side="right", padx=th.S2)

        self.track = tk.Canvas(self, height=TRACK_H, bg=th.PLOT,
                               highlightthickness=0, cursor="sb_h_double_arrow")
        self.track.pack(fill="x", padx=th.S2, pady=(th.S1, th.S2))
        for event in ("<Button-1>", "<B1-Motion>"):
            self.track.bind(event, self._on_click)
        self.track.bind("<ButtonRelease-1>", self._on_release)

    # --- transport --------------------------------------------------------
    def attach(self, state: State) -> None:
        self._state = state
        self._sig = ()                      # force a repaint of the track

    def toggle_play(self) -> None:
        st = self._state
        if st and self.playing is False and st.at_end and st.mode == FILE:
            st.seek(0)                      # play at the end replays
        self.playing = not self.playing
        self._refresh_buttons()

    def step(self, delta: int) -> None:
        self.playing = False
        if self._state:
            self._state.step(delta)
        self.on_change()
        self._refresh_buttons()

    def follow(self) -> None:
        if self._state:
            self._state.follow()
        self.playing = False
        self.on_change()

    def _set_speed(self) -> None:
        self.speed = dict(SPEEDS)[self.speed_var.get()]

    def advance(self, dt: float) -> None:
        """Move the cursor on by `dt` seconds of wall clock, if playing."""
        st = self._state
        if not (self.playing and st and st.rows):
            return
        if self.speed == 0.0:                       # max: as fast as we redraw
            st.step(60)
        else:
            period = (st.current.get("loop_us", 66_000) or 66_000) / 1e6
            st.step(max(1, int(dt * self.speed / period)))
        if st.at_end:
            self.playing = False
        self.on_change()

    # --- scrubbing --------------------------------------------------------
    def _index_at(self, x: int) -> int:
        st = self._state
        w = max(self.track.winfo_width(), 1)
        return int(max(0.0, min(1.0, x / w)) * max(st.total - 1, 0)) if st else 0

    def _on_click(self, event) -> None:
        if not (self._state and self._state.rows):
            return
        self._dragging = True
        self.playing = False
        self._state.seek(self._index_at(event.x))
        self.on_change()

    def _on_release(self, _event) -> None:
        self._dragging = False
        self._refresh_buttons()

    # --- painting ---------------------------------------------------------
    def refresh(self) -> None:
        st = self._state
        if not st:
            return
        self._paint_track(st)
        self._paint_handle(st)
        self._refresh_buttons()

        if st.rows:
            total_s = st.elapsed(st.total - 1)
            note = st.mark_near(st.cursor)
            self.lbl_pos.config(
                text=f"{st.cursor + 1}/{st.total}   "
                     f"{_clock(st.elapsed())} / {_clock(total_s)}"
                     + (f"   ▲ {note}" if note else ""),
                fg=th.MARK if note else (th.FG if not st.following else th.DIM))
        else:
            self.lbl_pos.config(text="no data", fg=th.FAINT)

    def _paint_track(self, st: State) -> None:
        """The map: emotion colour per frame, greyed where no face was found.

        Repainted only when the data changes, not every tick - it is O(width)
        but it is also the background of a widget that updates six times a
        second."""
        w = max(self.track.winfo_width(), 1)
        sig = (st.total, w, st.source_name, st.mode)
        if sig == self._sig:
            return
        self._sig = sig
        self.track.delete("map")
        if not st.rows or w < 8:
            return

        # One column of pixels per screen position, sampling the session, so
        # cost depends on the widget rather than on the length of the capture.
        n = st.total
        for x in range(w):
            row = st.rows[min(int(x / w * n), n - 1)]
            e = row.get("emotion", -1)
            colour = (report.EMO_COLOURS[e] if 0 <= e < len(report.EMO_COLOURS)
                      else th.GRID)
            self.track.create_line(x, 2, x, BAND_H, fill=colour, tags="map")

        self._paint_events(st, w)

    def _paint_events(self, st: State, w: int) -> None:
        """Every spin, every win, and any marker stamped while recording.

        This is what the timeline is for in an experiment: the emotion band
        says what the model saw, and this lane says what the player did about
        it. Wins are drawn last and in the one colour reserved for them, so
        scrubbing to "the moment it paid out" is a glance rather than a hunt.
        """
        span = max(st.total - 1, 1)

        def x_of(index: int) -> float:
            return (index / span) * w

        events = T.events(st.rows)
        for i in events["spin"]:
            x = x_of(i)
            self.track.create_line(x, LANE_Y, x, LANE_Y + 6, fill=th.SPIN,
                                   tags="map")
        for i in events["win"]:
            x = x_of(i)
            self.track.create_line(x, LANE_Y - 2, x, TRACK_H, fill=th.WIN,
                                   width=2, tags="map")

        # Markers carry a note, so they get a shape rather than a tick.
        for index in st.mark_indices():
            x = x_of(index)
            self.track.create_polygon(x - 4, TRACK_H, x + 4, TRACK_H, x,
                                      TRACK_H - 7, fill=th.MARK, outline="",
                                      tags="map")

        self.lbl_events.config(
            text=f"▍spin {len(events['spin'])}    ▍win {len(events['win'])}"
                 + (f"    ▲ {len(st.marks)} marks" if st.marks else ""))

    def _paint_handle(self, st: State) -> None:
        self.track.delete("handle")
        if not st.rows:
            return
        w = max(self.track.winfo_width(), 1)
        x = (st.cursor / max(st.total - 1, 1)) * w
        self.track.create_rectangle(x - HANDLE_W / 2, 0, x + HANDLE_W / 2,
                                    TRACK_H, fill=th.FG, outline="",
                                    tags="handle")

    def _refresh_buttons(self) -> None:
        st = self._state
        self.btn_play.config(text="❚❚" if self.playing else "▶")
        following = bool(st and st.following)
        # Only meaningful when there is a live stream to catch up with.
        self.btn_now.config(fg=th.FAINT if following or (st and st.mode != LIVE)
                            else th.LIVE)
        has_segments = bool(st and st.segments())
        for btn in (self.btn_seg_a, self.btn_seg_b):
            btn.config(fg=th.FG if has_segments else th.FAINT)


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60:d}:{int(seconds) % 60:02d}"
