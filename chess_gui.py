"""Tkinter GUI for the chess engine.

Run with ``python chess_gui.py``.

The GUI only talks to the engine through the public API of the
``chess_engine`` package (Board, Move, players).  Computer players run in a
background thread on a *copy* of the board; their result is handed back to
the Tk main loop through a queue.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, simpledialog, ttk
from typing import Dict, List, Optional

from chess_engine import (ALGORITHMS, BLACK, WHITE, AlphaBetaPlayer, Board, Move,
                          Player, SearchResult, create_player, export_pgn,
                          format_score, native)
from chess_engine.board import FILES, RANKS

HUMAN = "Human"
MAX_DEPTH = 30

LIGHT_SQ = "#f0d9b5"
DARK_SQ = "#b58863"
LAST_LIGHT = "#cdd26a"
LAST_DARK = "#aaa23a"
SELECTED_SQ = "#8fb35a"
CHECK_SQ = "#e5534b"
HINT = "#55702e"
COORD = "#d8cbb8"
BOARD_BG = "#312e2b"

# Solid glyphs are used as the body of every piece; for White the outline
# glyph is drawn on top in black so the white body gets a dark border.
SOLID = {"K": "\u265a", "Q": "\u265b", "R": "\u265c", "B": "\u265d", "N": "\u265e", "P": "\u265f"}
OUTLINE = {"K": "\u2654", "Q": "\u2655", "R": "\u2656", "B": "\u2657", "N": "\u2658", "P": "\u2659"}


def _pick_piece_font(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    for name in ("Segoe UI Symbol", "DejaVu Sans", "Noto Sans Symbols2",
                 "Arial Unicode MS", "FreeSerif", "Symbola"):
        if name in available:
            return name
    return "TkDefaultFont"


class ChessApp:
    SQ = 72        # square size in pixels
    MARGIN = 24    # room for coordinates

    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Python Chess")
        root.resizable(False, False)

        self.board = Board()
        self.start_fen = self.board.fen()
        self.san_history: List[str] = []
        self.flipped = False
        self.selected: Optional[int] = None
        self.legal: List[Move] = []
        self.paused = False
        self.players: Dict[str, Optional[Player]] = {WHITE: None, BLACK: None}
        self._configs: Dict[str, tuple] = {}
        self._outcome = None

        # Background search bookkeeping.
        self._results: "queue.Queue[tuple]" = queue.Queue()
        self._generation = 0
        self._pending: Optional[int] = None       # generation of the running search
        self._stop_event: Optional[threading.Event] = None
        self._ai_thread: Optional[threading.Thread] = None
        self._ai_job: Optional[str] = None

        self.piece_font = tkfont.Font(root=root, family=_pick_piece_font(root),
                                      size=-int(self.SQ * 0.78))
        self.coord_font = tkfont.Font(root=root, size=9, weight="bold")

        self._build_menu()
        self._build_widgets()
        self._apply_players()
        self._set_position(Board())
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(40, self._poll_results)

    # ================================================================ layout

    def _build_menu(self):
        menubar = tk.Menu(self.root)
        game = tk.Menu(menubar, tearoff=False)
        game.add_command(label="New game", accelerator="Ctrl+N", command=self.new_game)
        game.add_command(label="Undo move", accelerator="Ctrl+Z", command=self.undo)
        game.add_command(label="Flip board", accelerator="Ctrl+F", command=self.flip)
        game.add_command(label="Pause / resume computer", accelerator="Ctrl+P",
                         command=self.toggle_pause)
        game.add_separator()
        game.add_command(label="Load position (FEN)...", command=self.load_fen)
        game.add_command(label="Copy FEN", command=self.copy_fen)
        game.add_command(label="Copy PGN", command=self.copy_pgn)
        game.add_separator()
        game.add_command(label="Quit", command=self._on_close)
        menubar.add_cascade(label="Game", menu=game)
        self.root.config(menu=menubar)
        self.root.bind("<Control-n>", lambda e: self.new_game())
        self.root.bind("<Control-z>", lambda e: self.undo())
        self.root.bind("<Control-f>", lambda e: self.flip())
        self.root.bind("<Control-p>", lambda e: self.toggle_pause())

    def _build_widgets(self):
        size = self.SQ * 8 + 2 * self.MARGIN
        self.canvas = tk.Canvas(self.root, width=size, height=size, bg=BOARD_BG,
                                highlightthickness=0)
        self.canvas.grid(row=0, column=0, padx=(10, 6), pady=10)
        self.canvas.bind("<Button-1>", self._on_click)

        side = ttk.Frame(self.root, padding=(4, 10, 10, 10))
        side.grid(row=0, column=1, sticky="nsew")
        self.root.rowconfigure(0, weight=1)

        # --- players -----------------------------------------------------
        box = ttk.LabelFrame(side, text="Players", padding=8)
        box.pack(fill="x")
        choices = [HUMAN] + list(ALGORITHMS)
        defaults = {WHITE: HUMAN, BLACK: "Alpha-Beta"}
        self.kind_vars: Dict[str, tk.StringVar] = {}
        self.depth_vars: Dict[str, tk.StringVar] = {}
        self.depth_spins: Dict[str, ttk.Spinbox] = {}
        for row, color in enumerate((WHITE, BLACK)):
            ttk.Label(box, text="White" if color == WHITE else "Black").grid(
                row=row, column=0, sticky="w", pady=2)
            kind = tk.StringVar(value=defaults[color])
            combo = ttk.Combobox(box, textvariable=kind, values=choices,
                                 state="readonly", width=11)
            combo.grid(row=row, column=1, padx=4)
            combo.bind("<<ComboboxSelected>>", lambda e, c=color: self._on_kind_changed(c))
            ttk.Label(box, text="depth").grid(row=row, column=2, padx=(6, 2))
            cls = ALGORITHMS.get(defaults[color])
            depth = tk.StringVar(value=str(cls.suggested_depth() if cls else 3))
            spin = ttk.Spinbox(box, from_=1, to=MAX_DEPTH, textvariable=depth, width=4,
                               command=self._on_settings_changed)
            spin.grid(row=row, column=3)
            spin.bind("<Return>", self._on_settings_changed)
            spin.bind("<FocusOut>", self._on_settings_changed)
            self.kind_vars[color] = kind
            self.depth_vars[color] = depth
            self.depth_spins[color] = spin

        ttk.Label(box, text="Alpha-Beta time limit (s)").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(8, 2))
        self.time_var = tk.StringVar(value="5")
        time_spin = ttk.Spinbox(box, from_=0.5, to=600, increment=0.5,
                                textvariable=self.time_var, width=4,
                                command=self._on_settings_changed)
        time_spin.grid(row=2, column=3, pady=(8, 2))
        time_spin.bind("<Return>", self._on_settings_changed)
        time_spin.bind("<FocusOut>", self._on_settings_changed)

        ttk.Label(box, text="Delay between computer moves (ms)").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=2)
        self.delay_var = tk.StringVar(value="300")
        ttk.Spinbox(box, from_=0, to=5000, increment=100, textvariable=self.delay_var,
                    width=4).grid(row=3, column=3, pady=2)

        if native.available():
            engine_note = ("Searches run in the C engine on all CPU cores. Plain Minimax "
                           "explores every line: depth 5 takes a few seconds, 6+ "
                           "minutes.")
        else:
            reason = (native.unavailable_reason() or "unknown error").splitlines()[0]
            engine_note = ("Searches run in pure Python (C engine unavailable: "
                           f"{reason}). Plain Minimax explores every line: depth 4 takes "
                           "a while, 5+ can take minutes.")
        ttk.Label(box, foreground="#666", wraplength=270, justify="left",
                  text="Depth is counted in plies (one side's move). " + engine_note +
                       " Alpha-Beta stops at the depth or the time limit, whichever "
                       "comes first.").grid(
            row=4, column=0, columnspan=4, sticky="w", pady=(8, 0))

        # --- buttons -----------------------------------------------------
        buttons = ttk.Frame(side, padding=(0, 8))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="New game", command=self.new_game).pack(side="left")
        ttk.Button(buttons, text="Undo", command=self.undo).pack(side="left", padx=4)
        ttk.Button(buttons, text="Flip", command=self.flip).pack(side="left")
        self.pause_button = ttk.Button(buttons, text="Pause", command=self.toggle_pause)
        self.pause_button.pack(side="left", padx=4)

        # --- status ------------------------------------------------------
        self.status = tk.Label(side, text="", anchor="w", justify="left",
                               font=("Segoe UI", 12, "bold"), wraplength=290)
        self.status.pack(fill="x", pady=(4, 2))
        self.info_var = tk.StringVar()
        tk.Label(side, textvariable=self.info_var, anchor="w", justify="left",
                 fg="#555", wraplength=290).pack(fill="x")

        # --- move list ---------------------------------------------------
        moves_frame = ttk.LabelFrame(side, text="Moves", padding=4)
        moves_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.moves_text = tk.Text(moves_frame, width=30, height=14, font=("Consolas", 10),
                                  state="disabled", relief="flat", bg="#fbfaf7")
        scroll = ttk.Scrollbar(moves_frame, command=self.moves_text.yview)
        self.moves_text.configure(yscrollcommand=scroll.set)
        self.moves_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    # ============================================================== settings

    @staticmethod
    def _read_number(var: tk.StringVar, default, lo, hi, cast):
        try:
            value = cast(float(var.get()))
        except ValueError:
            var.set(str(default))
            return default
        clamped = min(max(value, lo), hi)
        if clamped != value:
            var.set(str(clamped))
        return clamped

    def _apply_players(self) -> bool:
        """Rebuild players from the controls.  Returns True if anything changed."""
        time_limit = self._read_number(self.time_var, 5.0, 0.1, 600.0, float)
        changed = False
        for color in (WHITE, BLACK):
            kind = self.kind_vars[color].get()
            cls = ALGORITHMS.get(kind)
            uses_depth = cls is not None and cls.uses_depth
            self.depth_spins[color].configure(state="normal" if uses_depth else "disabled")
            depth = self._read_number(self.depth_vars[color],
                                      cls.suggested_depth() if uses_depth else 1, 1,
                                      MAX_DEPTH, int)
            config = (kind, depth if uses_depth else None,
                      time_limit if cls is AlphaBetaPlayer else None)
            if self._configs.get(color) != config:
                self._configs[color] = config
                self.players[color] = (None if cls is None else
                                       create_player(kind, depth=depth, time_limit=time_limit))
                changed = True
        return changed

    def _on_kind_changed(self, color):
        cls = ALGORITHMS.get(self.kind_vars[color].get())
        if cls is not None and cls.uses_depth:
            self.depth_vars[color].set(str(cls.suggested_depth()))
        self._on_settings_changed()

    def _on_settings_changed(self, *_):
        if self._apply_players():
            self._cancel_ai()
            self.selected = None
            self._refresh()
            self._schedule_ai()

    def _player_label(self, color) -> str:
        player = self.players[color]
        return HUMAN if player is None else player.label

    # ================================================================ actions

    def new_game(self):
        self._cancel_ai()
        self._set_position(Board())

    def _set_position(self, board: Board):
        self.board = board
        self.start_fen = board.fen()
        self.san_history = []
        self.selected = None
        self.paused = False
        self.info_var.set("")
        # Turn the board so the human player sits at the bottom.
        if self.players[WHITE] is None and self.players[BLACK] is not None:
            self.flipped = False
        elif self.players[BLACK] is None and self.players[WHITE] is not None:
            self.flipped = True
        self._update_pause_button()
        self._refresh()
        self._schedule_ai()

    def undo(self):
        self._cancel_ai()
        if not self.board.move_stack:
            self._refresh()
            return
        self._pop_one()
        if self.players[WHITE] is None or self.players[BLACK] is None:
            # Take back the computer's reply too, so it is a human's turn again.
            while self.board.move_stack and self.players[self.board.turn] is not None:
                self._pop_one()
        else:
            self.paused = True  # computer vs computer: stop, or it would just replay
            self._update_pause_button()
        self.selected = None
        self.info_var.set("")
        self._refresh()
        self._schedule_ai()

    def _pop_one(self):
        self.board.pop()
        if self.san_history:
            self.san_history.pop()

    def flip(self):
        self.flipped = not self.flipped
        self._draw_board()

    def toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self._cancel_ai()
        self._update_pause_button()
        self._refresh()
        self._schedule_ai()

    def _update_pause_button(self):
        self.pause_button.configure(text="Resume" if self.paused else "Pause")

    def load_fen(self):
        text = simpledialog.askstring("Load position", "FEN:", parent=self.root,
                                      initialvalue=self.board.fen())
        if not text:
            return
        try:
            board = Board(text.strip())
        except ValueError as exc:
            messagebox.showerror("Invalid FEN", str(exc), parent=self.root)
            return
        self._cancel_ai()
        self._set_position(board)

    def _copy(self, text: str, what: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.info_var.set(f"{what} copied to the clipboard.")

    def copy_fen(self):
        self._copy(self.board.fen(), "FEN")

    def copy_pgn(self):
        result = self._outcome.result if self._outcome else "*"
        headers = {"White": self._player_label(WHITE), "Black": self._player_label(BLACK)}
        if self._outcome:
            headers["Termination"] = self._outcome.termination
        self._copy(export_pgn(self.start_fen, self.san_history, result, headers), "PGN")

    def _on_close(self):
        self._cancel_ai()
        self.root.destroy()

    # ============================================================ human input

    def _on_click(self, event):
        if self._outcome is not None or self.players[self.board.turn] is not None:
            return  # game over, or it is the computer's turn
        sq = self._square_at(event.x, event.y)
        if sq is None:
            self.selected = None
            self._draw_board()
            return
        if self.selected is not None and sq != self.selected:
            candidates = [m for m in self.legal
                          if m.from_sq == self.selected and m.to_sq == sq]
            if candidates:
                move = candidates[0]
                if len(candidates) > 1:  # several moves = promotion choices
                    promo = self._ask_promotion(self.board.turn, event)
                    if promo is None:
                        return
                    move = Move(self.selected, sq, promo)
                self._play(move)
                return
        piece = self.board.piece_at(sq)
        own = piece is not None and piece.isupper() == (self.board.turn == WHITE)
        self.selected = sq if own and sq != self.selected else None
        self._draw_board()

    def _ask_promotion(self, color, event) -> Optional[str]:
        dialog = tk.Toplevel(self.root)
        dialog.title("Promote to")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.geometry(f"+{event.x_root - self.SQ}+{event.y_root}")
        choice = {"value": None}

        def pick(kind):
            choice["value"] = kind
            dialog.destroy()

        for i, kind in enumerate("QRBN"):
            piece = kind if color == WHITE else kind.lower()
            c = tk.Canvas(dialog, width=self.SQ, height=self.SQ, bg=LIGHT_SQ,
                          highlightthickness=0, cursor="hand2")
            c.grid(row=0, column=i, padx=2, pady=2)
            self._draw_piece(c, piece, self.SQ / 2, self.SQ / 2)
            c.bind("<Button-1>", lambda e, k=kind.lower(): pick(k))
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.grab_set()
        self.root.wait_window(dialog)
        return choice["value"]

    def _play(self, move: Move, result: Optional[SearchResult] = None):
        mover = self.board.turn
        san = self.board.san(move)
        self.board.push(move)
        self.san_history.append(san)
        self.selected = None
        if result is not None:
            self._show_search_info(mover, san, result)
        self._refresh()
        self._schedule_ai()

    def _show_search_info(self, mover, san, result: SearchResult):
        player = self.players[mover]
        name = player.label if player is not None else "Computer"
        text = f"{name} played {san}"
        if result.depth:
            white_score = result.score if mover == WHITE else -result.score
            text += (f"\ndepth {result.depth} | {result.nodes:,} nodes | "
                     f"{result.elapsed:.2f}s | eval {format_score(white_score)} (White's view)")
            if player is not None:
                text += f"\n{player.engine_info}"
        self.info_var.set(text)

    # ======================================================= computer players

    def _schedule_ai(self):
        """Start the computer's search (after the move delay) if it is its turn."""
        if self._ai_job is not None:
            self.root.after_cancel(self._ai_job)
            self._ai_job = None
        if self.paused or self._pending is not None or self._outcome is not None:
            return
        if self.players[self.board.turn] is None:
            return
        delay = self._read_number(self.delay_var, 300, 0, 60_000, int)
        self._ai_job = self.root.after(delay, self._start_ai)

    def _start_ai(self):
        self._ai_job = None
        if self._ai_thread is not None and self._ai_thread.is_alive():
            # A cancelled search is still unwinding; try again shortly.
            self._ai_job = self.root.after(25, self._start_ai)
            return
        player = self.players[self.board.turn]
        if player is None or self.paused or self._pending is not None or self._outcome is not None:
            return
        self._generation += 1
        generation = self._generation
        stop = threading.Event()
        snapshot = self.board.copy()

        def work():
            try:
                outcome = player.search(snapshot, stop)
            except BaseException as exc:  # report errors to the GUI thread
                outcome = exc
            self._results.put((generation, outcome))

        self._pending = generation
        self._stop_event = stop
        self._ai_thread = threading.Thread(target=work, name="chess-ai", daemon=True)
        self._ai_thread.start()
        self._update_status()

    def _cancel_ai(self):
        if self._ai_job is not None:
            self.root.after_cancel(self._ai_job)
            self._ai_job = None
        if self._stop_event is not None:
            self._stop_event.set()
            self._stop_event = None
        self._pending = None

    def _poll_results(self):
        try:
            while True:
                generation, result = self._results.get_nowait()
                if generation != self._pending:
                    continue  # stale result from a cancelled search
                self._pending = None
                self._stop_event = None
                if isinstance(result, BaseException):
                    self.paused = True
                    self._update_pause_button()
                    self._refresh()
                    messagebox.showerror("Computer player error",
                                         f"{type(result).__name__}: {result}", parent=self.root)
                elif result.move is None or result.move not in self.legal:
                    self._refresh()
                else:
                    self._play(result.move, result)
        except queue.Empty:
            pass
        finally:
            self.root.after(40, self._poll_results)

    # ================================================================ drawing

    def _refresh(self):
        self._outcome = self.board.outcome()
        self.legal = self.board.legal_moves() if self._outcome is None else []
        self._draw_board()
        self._update_status()
        self._update_move_list()

    def _origin(self, sq: int):
        file, rank = sq & 7, sq >> 3
        col, row = (7 - file, rank) if self.flipped else (file, 7 - rank)
        return self.MARGIN + col * self.SQ, self.MARGIN + row * self.SQ

    def _square_at(self, x: int, y: int) -> Optional[int]:
        col = (x - self.MARGIN) // self.SQ
        row = (y - self.MARGIN) // self.SQ
        if not (0 <= col < 8 and 0 <= row < 8):
            return None
        file, rank = (7 - col, row) if self.flipped else (col, 7 - row)
        return rank * 8 + file

    def _draw_piece(self, canvas: tk.Canvas, piece: str, cx: float, cy: float):
        kind = piece.upper()
        y = cy + self.SQ * 0.02
        if piece.isupper():
            canvas.create_text(cx, y, text=SOLID[kind], fill="#ffffff", font=self.piece_font)
            canvas.create_text(cx, y, text=OUTLINE[kind], fill="#000000", font=self.piece_font)
        else:
            canvas.create_text(cx, y, text=SOLID[kind], fill="#000000", font=self.piece_font)

    def _draw_board(self):
        c = self.canvas
        c.delete("all")
        S, M = self.SQ, self.MARGIN
        board = self.board
        last = board.move_stack[-1] if board.move_stack else None
        last_squares = (last.from_sq, last.to_sq) if last else ()
        check_sq = board.king_squares[board.turn] if board.is_check() else None
        targets = set()
        if self.selected is not None:
            targets = {m.to_sq for m in self.legal if m.from_sq == self.selected}

        for sq in range(64):
            x0, y0 = self._origin(sq)
            light = ((sq & 7) + (sq >> 3)) % 2 == 1
            fill = LIGHT_SQ if light else DARK_SQ
            if sq in last_squares:
                fill = LAST_LIGHT if light else LAST_DARK
            if sq == self.selected:
                fill = SELECTED_SQ
            if sq == check_sq:
                fill = CHECK_SQ
            c.create_rectangle(x0, y0, x0 + S, y0 + S, fill=fill, outline=fill)
            piece = board.squares[sq]
            cx, cy = x0 + S / 2, y0 + S / 2
            if piece is not None:
                self._draw_piece(c, piece, cx, cy)
            if sq in targets:
                if piece is None:
                    r = S * 0.15
                    c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=HINT, outline="")
                else:
                    c.create_oval(x0 + 3, y0 + 3, x0 + S - 3, y0 + S - 3,
                                  outline=HINT, width=4)

        for i in range(8):
            file = 7 - i if self.flipped else i
            rank = i if self.flipped else 7 - i
            c.create_text(M + i * S + S / 2, M + 8 * S + M / 2, text=FILES[file],
                          fill=COORD, font=self.coord_font)
            c.create_text(M / 2, M + i * S + S / 2, text=RANKS[rank],
                          fill=COORD, font=self.coord_font)

    def _update_status(self):
        board = self.board
        side = "White" if board.turn == WHITE else "Black"
        player = self.players[board.turn]
        if self._outcome is not None:
            text, color = f"Game over: {self._outcome.describe()} ({self._outcome.result})", "#b22222"
        elif self._pending is not None and player is not None:
            text, color = f"{side} is thinking...\n{player.label}", "#1f4e8c"
        else:
            text, color = f"{side} to move", "#222"
            if board.is_check():
                text += " - check!"
            text += " (you)" if player is None else f"\n{player.label}"
            if player is not None and self.paused:
                text += "\nComputer paused - press Resume."
        self.status.configure(text=text, fg=color)

    def _update_move_list(self):
        parts = self.start_fen.split()
        turn, number = parts[1], int(parts[5])
        sans = self.san_history
        lines = []
        i = 0
        if turn == BLACK and sans:
            lines.append(f"{number:>3}. {'...':<9}{sans[0]}")
            i, number = 1, number + 1
        while i < len(sans):
            white = sans[i]
            black = sans[i + 1] if i + 1 < len(sans) else ""
            lines.append(f"{number:>3}. {white:<9}{black}")
            i += 2
            number += 1
        if self._outcome is not None:
            lines.append(f"\n     {self._outcome.result}")
        t = self.moves_text
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", "\n".join(lines))
        t.configure(state="disabled")
        t.see("end")


def main():
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("vista")
    except tk.TclError:
        pass
    ChessApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
