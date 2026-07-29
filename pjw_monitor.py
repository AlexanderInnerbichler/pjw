#!/usr/bin/env python3
"""
PJW Monitor - live telemetry dashboard for the STM32N6570-DK FER firmware
=============================================================================
Keep this open on the laptop while the board runs. It reads the CSV rows that
MSM_PerfCsv() streams over the ST-LINK virtual COM port (USART1 / PE5-PE6, which
UM3300 confirms is the VCP) and shows them live, with running statistics grouped
by face count and a strip chart.

    python tools/pjw_monitor.py [--port COMx] [--baud 115200]

The board must be RUNNING (boot-from-flash, switch LEFT). The port is
auto-detected, and it reconnects on its own if the board is reset or re-plugged.

Expected input, one row per frame:
    frame,faces,det_us,crop_us,emo_us,ui_us,loop_us,fps_x100,
    emotion,conf,chance,spins,wins

Columns are matched by NAME against the header the board emits, not by
position. An earlier version indexed them and silently reported ui_us as
loop_us once ui_us was inserted ahead of it.

"Record CSV" writes exactly what arrives, so the file is usable as raw
measurement data for the thesis. "Save summary" writes the aggregated markdown
table (mean +/- sd per face count) ready to paste into the report.
=============================================================================
"""
from __future__ import annotations

import argparse
import queue
import statistics
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    raise SystemExit("pyserial missing - run with the model-zoo venv python")

REPO = Path(__file__).resolve().parent.parent
DATA_DIR = REPO / "docs" / "data"

BG = "#1e1e24"
FG = "#e6e6e6"
DIM = "#8a8a99"
ACC = "#4ec9b0"
WARN = "#e0a458"
GRID = "#33333d"
CARD = "#26262e"
BTN = "#33333d"

FIELDS = ("frame", "faces", "det_us", "crop_us", "emo_us", "ui_us", "loop_us",
          "fps_x100", "emotion", "conf", "chance", "spins", "wins")

EMO_NAMES = ("angry", "disgust", "fear", "happy", "sad", "surprise", "neutral")
EMO_COLS = ("#e0575b", "#a86fd0", "#8e7cc3", "#4ec9b0",
            "#5a8ad6", "#e0a458", "#6f6f7d")


def find_vcp() -> str | None:
    for p in list_ports.comports():
        d = (p.description or "") + (p.manufacturer or "")
        if "STLink" in d or "ST-LINK" in d or "STMicro" in d:
            return p.device
    return None


class Reader(threading.Thread):
    """Serial reader; pushes raw lines onto a queue and reconnects as needed."""

    def __init__(self, q: queue.Queue, port: str | None, baud: int):
        super().__init__(daemon=True)
        self.q = q
        self.port = port
        self.baud = baud
        self.stop_flag = threading.Event()

    def run(self):
        while not self.stop_flag.is_set():
            port = self.port or find_vcp()
            if not port:
                self.q.put(("status", "no ST-LINK VCP found - is the board plugged in?"))
                time.sleep(1.5)
                continue
            try:
                with serial.Serial(port, self.baud, timeout=1) as ser:
                    self.q.put(("status", f"connected {port} @{self.baud}"))
                    while not self.stop_flag.is_set():
                        raw = ser.readline()
                        if not raw:
                            continue
                        self.q.put(("line", raw.decode("ascii", errors="replace").strip()))
            except Exception as e:  # noqa: BLE001 - surface it in the UI
                self.q.put(("status", f"{type(e).__name__}: {e}"))
                time.sleep(1.5)


class Monitor(tk.Tk):
    MAXPTS = 240          # strip-chart history, frames

    def __init__(self, port: str | None, baud: int):
        super().__init__()
        self.title("PJW Monitor - STM32N6570-DK FER telemetry")
        self.configure(bg=BG)
        self.geometry("900x640")
        self.minsize(780, 570)

        self.q: queue.Queue = queue.Queue()
        self.reader = Reader(self.q, port, baud)

        self.last: dict[str, int] = {}
        self.groups: dict[int, list[tuple[int, int, int, int]]] = {}
        self.hist_loop: list[int] = []
        self.hist_emo: list[int] = []
        self.hist_class: list[int] = []     # emotion index per frame, -1 = none
        self.hist_chance: list[int] = []
        self.cols: tuple[str, ...] = FIELDS  # replaced when a header arrives
        self.recording = False
        self.rec_file = None
        self.rec_path: Path | None = None
        self.rec_rows = 0
        self.last_rx = 0.0
        self.conn_text = "starting..."

        self._build_ui()
        self.reader.start()
        self.after(100, self._pump)
        self.after(500, self._tick_health)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------- UI ----------------
    def _build_ui(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("T.Treeview", background=CARD, foreground=FG,
                        fieldbackground=CARD, borderwidth=0, rowheight=23)
        style.configure("T.Treeview.Heading", background="#32323c", foreground=DIM)
        style.map("T.Treeview", background=[("selected", "#3a3a46")])

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(top, text="STM32N6570-DK  |  two-stage FER telemetry",
                 bg=BG, fg=FG, font=("Segoe UI", 13, "bold")).pack(side="left")
        self.lbl_status = tk.Label(top, text=self.conn_text, bg=BG, fg=DIM,
                                   font=("Consolas", 9))
        self.lbl_status.pack(side="right")

        cards = tk.Frame(self, bg=BG)
        cards.pack(fill="x", padx=12, pady=6)
        self.cards: dict[str, tk.Label] = {}
        for key, label in (("det_us", "detector"), ("emo_us", "emotion"),
                           ("ui_us", "render"), ("loop_us", "loop"),
                           ("fps", "FPS"), ("mood", "reads"),
                           ("chance", "win chance"), ("winrate", "win rate")):
            f = tk.Frame(cards, bg=CARD, padx=12, pady=8)
            f.pack(side="left", expand=True, fill="both", padx=3)
            tk.Label(f, text=label, bg=CARD, fg=DIM,
                     font=("Segoe UI", 9)).pack(anchor="w")
            v = tk.Label(f, text="--", bg=CARD, fg=ACC,
                         font=("Consolas", 17, "bold"))
            v.pack(anchor="w")
            self.cards[key] = v

        chart_box = tk.Frame(self, bg=BG)
        chart_box.pack(fill="x", padx=12, pady=(6, 2))
        tk.Label(chart_box,
                 text="loop (teal) and emotion inference (orange), last %d frames"
                      % self.MAXPTS,
                 bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w")
        self.canvas = tk.Canvas(chart_box, height=110, bg="#22222a",
                                highlightthickness=0)
        self.canvas.pack(fill="x")

        emo_box = tk.Frame(self, bg=BG)
        emo_box.pack(fill="x", padx=12, pady=(8, 2))
        legend = tk.Frame(emo_box, bg=BG)
        legend.pack(anchor="w")
        tk.Label(legend, text="emotion over time, win chance in white",
                 bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(side="left", padx=(0, 10))
        for name, col in zip(EMO_NAMES, EMO_COLS):
            tk.Label(legend, text=" " + name, bg=BG, fg=col,
                     font=("Consolas", 8)).pack(side="left")
        self.emo_canvas = tk.Canvas(emo_box, height=104, bg="#22222a",
                                    highlightthickness=0)
        self.emo_canvas.pack(fill="x")

        mid = tk.Frame(self, bg=BG)
        mid.pack(fill="both", expand=True, padx=12, pady=(8, 4))
        tk.Label(mid, text="running statistics by face count   (mean ms +/- sd)",
                 bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w")
        cols = ("faces", "n", "det", "crop", "emo", "loop", "fps")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings",
                                 style="T.Treeview", height=5)
        widths = {"faces": 60, "n": 70, "det": 135, "crop": 135,
                  "emo": 135, "loop": 135, "fps": 90}
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=widths[c], anchor="center")
        self.tree.pack(fill="both", expand=True, pady=(2, 0))

        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=12, pady=(4, 12))

        def mkbtn(txt, cmd):
            b = tk.Button(bar, text=txt, command=cmd, bg=BTN, fg=FG, relief="flat",
                          padx=14, pady=6, activebackground="#44444f",
                          activeforeground=FG)
            b.pack(side="left", padx=(0, 6))
            return b

        self.btn_rec = mkbtn("Record CSV", self._toggle_record)
        mkbtn("Save summary", self._save_summary)
        mkbtn("Reset stats", self._reset)
        self.lbl_rec = tk.Label(bar, text="", bg=BG, fg=WARN, font=("Consolas", 9))
        self.lbl_rec.pack(side="right")

    # ---------------- data ----------------
    def _pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "status":
                    self.conn_text = payload
                    self.lbl_status.config(text=payload, fg=DIM)
                else:
                    self._on_line(payload)
        except queue.Empty:
            pass
        self.after(80, self._pump)

    def _on_line(self, line: str):
        if not line:
            return
        if line.startswith("frame"):
            # the board announces its own layout; trust it over our constant
            self.cols = tuple(c.strip() for c in line.split(","))
            return
        parts = line.split(",")
        if len(parts) < 7:
            return
        try:
            vals = [int(x) for x in parts]
        except ValueError:
            return

        d = dict(zip(self.cols, vals))
        if "loop_us" not in d:
            return
        self.last = d
        self.last_rx = time.time()

        faces = d["faces"]
        self.groups.setdefault(faces, []).append(
            (d["det_us"], d["crop_us"], d["emo_us"], d["loop_us"]))
        self.hist_loop.append(d["loop_us"])
        self.hist_emo.append(d["emo_us"])
        self.hist_class.append(d.get("emotion", -1))
        self.hist_chance.append(d.get("chance", 0))
        for h in (self.hist_loop, self.hist_emo, self.hist_class, self.hist_chance):
            del h[:-self.MAXPTS]

        if self.recording and self.rec_file:
            self.rec_file.write(line + "\n")
            self.rec_rows += 1
            self.lbl_rec.config(text=f"recording... {self.rec_rows} rows")

        self._refresh()

    def _cell(self, g, idx):
        xs = [x[idx] / 1000 for x in g]
        sd = statistics.pstdev(xs) if len(xs) > 1 else 0.0
        return f"{statistics.mean(xs):.2f} +/- {sd:.2f}"

    def _refresh(self):
        d = self.last
        if not d:
            return
        for k in ("det_us", "emo_us", "ui_us", "loop_us"):
            if k in d:
                self.cards[k].config(text=f"{d[k]/1000:.2f} ms")
        self.cards["fps"].config(text=f"{d['fps_x100']/100:.2f}")

        e = d.get("emotion", -1)
        if e >= 0:
            self.cards["mood"].config(text=f"{EMO_NAMES[e][:8]} {d.get('conf', 0)}%",
                                      fg=EMO_COLS[e])
        else:
            self.cards["mood"].config(text="--", fg=DIM)

        self.cards["chance"].config(text=f"{d.get('chance', 0)}%")
        spins, wins = d.get("spins", 0), d.get("wins", 0)
        self.cards["winrate"].config(
            text=f"{100.0*wins/spins:.0f}%  {wins}/{spins}" if spins else "--")

        for i in self.tree.get_children():
            self.tree.delete(i)
        for faces in sorted(self.groups):
            g = self.groups[faces]
            loop_mean = statistics.mean(x[3] / 1000 for x in g)
            self.tree.insert("", "end", values=(
                faces, len(g), self._cell(g, 0), self._cell(g, 1),
                self._cell(g, 2), self._cell(g, 3),
                f"{1000/loop_mean:.2f}" if loop_mean else "--"))
        self._draw_chart()

    def _draw_chart(self):
        c = self.canvas
        c.delete("all")
        w = max(c.winfo_width(), 100)
        h = max(c.winfo_height(), 60)
        if not self.hist_loop:
            return
        top = max(max(self.hist_loop), max(self.hist_emo), 1) * 1.15
        for frac in (0.25, 0.5, 0.75):
            y = h - frac * h
            c.create_line(0, y, w, y, fill=GRID)
            c.create_text(4, y - 7, anchor="w", fill=DIM,
                          font=("Consolas", 7), text=f"{top*frac/1000:.0f}ms")

        def plot(series, colour):
            if len(series) < 2:
                return
            step = w / (self.MAXPTS - 1)
            offset = self.MAXPTS - len(series)
            pts = []
            for i, v in enumerate(series):
                pts += [(i + offset) * step, h - (v / top) * h]
            c.create_line(*pts, fill=colour, width=2)

        plot(self.hist_loop, ACC)
        plot(self.hist_emo, WARN)
        self._draw_emotion()

    def _draw_emotion(self):
        """Emotion as a colour band per frame, win chance as a line over it.

        A band rather than a line because the value is categorical - drawing
        class indices on an axis would imply that 'sad' sits between 'happy'
        and 'surprise', which it does not."""
        c = self.emo_canvas
        c.delete("all")
        w = max(c.winfo_width(), 100)
        h = max(c.winfo_height(), 40)
        if not self.hist_class:
            return

        step = w / (self.MAXPTS - 1)
        offset = self.MAXPTS - len(self.hist_class)
        band_h = h - 26

        for i, e in enumerate(self.hist_class):
            if e < 0 or e >= len(EMO_COLS):
                continue
            x = (i + offset) * step
            c.create_rectangle(x, 0, x + step + 1, band_h,
                               fill=EMO_COLS[e], outline="")

        for pct in (25, 50, 75):
            y = h - (pct / 100.0) * h
            c.create_line(0, y, w, y, fill=GRID)
            c.create_text(4, y - 7, anchor="w", fill=DIM,
                          font=("Consolas", 7), text=f"{pct}%")

        if len(self.hist_chance) > 1:
            pts = []
            for i, v in enumerate(self.hist_chance):
                pts += [(i + offset) * step, h - (max(0, min(100, v)) / 100.0) * h]
            c.create_line(*pts, fill="#ffffff", width=2)
            c.create_text(w - 6, 8, anchor="e", fill="#ffffff",
                          font=("Consolas", 9),
                          text=f"chance {self.hist_chance[-1]}%")

    def _tick_health(self):
        stale = self.last_rx and (time.time() - self.last_rx) > 2.0
        for lbl in self.cards.values():
            lbl.config(fg=DIM if stale else ACC)
        if stale:
            self.lbl_status.config(
                text=self.conn_text + "  |  NO DATA - board in boot-from-flash (LEFT)?",
                fg=WARN)
        elif self.last_rx:
            self.lbl_status.config(text=self.conn_text + "  |  streaming", fg=ACC)
        self.after(500, self._tick_health)

    # ---------------- actions ----------------
    def _toggle_record(self):
        if self.recording:
            self.recording = False
            if self.rec_file:
                self.rec_file.close()
            self.btn_rec.config(text="Record CSV")
            name = self.rec_path.name if self.rec_path else "?"
            self.lbl_rec.config(text=f"saved {self.rec_rows} rows -> {name}")
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.rec_path = DATA_DIR / f"perf_{stamp}.csv"
        self.rec_file = self.rec_path.open("w", newline="", encoding="utf-8")
        self.rec_file.write(",".join(FIELDS) + "\n")
        self.rec_rows = 0
        self.recording = True
        self.btn_rec.config(text="Stop recording")
        self.lbl_rec.config(text=f"recording -> {self.rec_path.name}")

    def _save_summary(self):
        if not self.groups:
            self.lbl_rec.config(text="nothing to summarise yet")
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        p = DATA_DIR / f"summary_{stamp}.md"
        lines = ["| faces | n | det (ms) | crop (ms) | emo (ms) | loop (ms) | FPS |",
                 "|---|---|---|---|---|---|---|"]
        for faces in sorted(self.groups):
            g = self.groups[faces]
            loop_mean = statistics.mean(x[3] / 1000 for x in g)
            lines.append(
                f"| {faces} | {len(g)} | {self._cell(g, 0)} | {self._cell(g, 1)} | "
                f"{self._cell(g, 2)} | {self._cell(g, 3)} | {1000/loop_mean:.2f} |")
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.lbl_rec.config(text=f"summary -> {p.name}")

    def _reset(self):
        self.groups.clear()
        self.hist_loop.clear()
        self.hist_emo.clear()
        self._refresh()
        self.lbl_rec.config(text="stats reset")

    def _on_close(self):
        self.reader.stop_flag.set()
        if self.rec_file:
            self.rec_file.close()
        self.destroy()


def main():
    ap = argparse.ArgumentParser(description="Live FER telemetry monitor")
    ap.add_argument("--port", help="serial port (default: auto-detect ST-LINK VCP)")
    ap.add_argument("--baud", type=int, default=115200)
    a = ap.parse_args()
    Monitor(a.port, a.baud).mainloop()


if __name__ == "__main__":
    main()
