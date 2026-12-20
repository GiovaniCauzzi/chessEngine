"""Computer players.

Every player implements ``search(board, stop_event=None) -> SearchResult``
(and the shortcut ``choose_move``).  Players never modify the board they are
given, so they can safely run in a background thread on a copy.  Setting
``stop_event`` (a ``threading.Event``) makes the search return early with the
best move found so far (``None`` if it had not finished any move yet).

Algorithms
----------
Random      picks any legal move.
Greedy      looks one ply ahead and grabs the best immediate material /
            position gain (it does not see the reply).
Minimax     textbook minimax, *no pruning*, searching exactly N plies.
            Exponential: fun to watch, slow beyond depth 3-4 in Python.
Alpha-Beta  negamax with alpha-beta pruning, iterative deepening, principal
            variation search, null-move pruning, late move reductions, move
            ordering (TT move, MVV-LVA, killers, history), a transposition
            table, check extension and quiescence search.  Much stronger
            per second than plain minimax.

Back ends
---------
Minimax and Alpha-Beta run in C when the native library is available (see
``native.py``: it is built with gcc on first use), otherwise in pure Python.
Both back ends implement the same algorithms; the C one is far faster and
uses several CPU cores.  Pass ``backend="python"`` or ``"native"`` to choose.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Dict, NamedTuple, Optional, Type

from . import native
from .board import WHITE, Board, Move
from .evaluation import (MATE_SCORE, MATE_THRESHOLD, PIECE_VALUES, evaluate_relative,
                         evaluate_terms, incremental_terms, move_delta)

INF = 10 ** 9


class SearchCancelled(Exception):
    """Raised inside a search when it must stop (cancel request or time out)."""


class SearchResult(NamedTuple):
    move: Optional[Move]
    score: int = 0          # centipawns, from the side to move's point of view
    depth: int = 0          # plies fully searched
    nodes: int = 0
    elapsed: float = 0.0    # seconds


class Player:
    """Base class for computer players."""

    name = "Player"
    description = ""
    uses_depth = False          # does the "depth" setting mean anything?
    default_depth = 0           # default depth in pure Python
    native_default_depth = 0    # default depth with the C engine (0 = same)
    backend = "python"          # "python" or "native" (set per instance)
    threads = 1

    @classmethod
    def suggested_depth(cls, backend: Optional[str] = "auto") -> int:
        """Default depth for this algorithm on the given back end."""
        if cls.native_default_depth and native.resolve_backend(backend) == "native":
            return cls.native_default_depth
        return cls.default_depth

    def search(self, board: Board, stop_event: Optional[threading.Event] = None) -> SearchResult:
        raise NotImplementedError

    def choose_move(self, board: Board, stop_event: Optional[threading.Event] = None) -> Optional[Move]:
        return self.search(board, stop_event).move

    @property
    def label(self) -> str:
        return self.name

    @property
    def engine_info(self) -> str:
        """Short description of how the search runs, e.g. ``C engine, 4 threads``."""
        if self.backend != "native":
            return "Python"
        return f"C engine, {self.threads} thread{'s' if self.threads != 1 else ''}"

    def __str__(self) -> str:
        return self.label


class _CountingSearch(Player):
    """Shared node counting, cancellation checks and back-end selection."""

    _CHECK_EVERY = 1024  # nodes between checks of the clock / stop flag

    def _setup(self, depth, seed, threads, backend, deterministic_threads):
        if depth is None:
            depth = self.suggested_depth(backend)
        if depth < 1:
            raise ValueError("depth must be at least 1")
        self.depth = depth
        self.rng = random.Random(seed)
        self.backend = native.resolve_backend(backend)
        if self.backend != "native":
            self.threads = 1
        elif threads:
            self.threads = max(1, int(threads))
        elif seed is not None and not deterministic_threads:
            self.threads = 1  # keep seeded games reproducible
        else:
            self.threads = native.default_threads()

    def _begin(self, stop_event, time_limit=None):
        self._nodes = 0
        self._stop = stop_event
        self._start = time.perf_counter()
        self._deadline = self._start + time_limit if time_limit else None
        self._allow_timeout = True

    def _tick(self):
        self._nodes += 1
        if self._nodes % self._CHECK_EVERY == 0:
            if self._stop is not None and self._stop.is_set():
                raise SearchCancelled
            if (self._deadline is not None and self._allow_timeout
                    and time.perf_counter() > self._deadline):
                raise SearchCancelled

    def _elapsed(self) -> float:
        return time.perf_counter() - self._start


# --------------------------------------------------------------------------
# Random
# --------------------------------------------------------------------------

class RandomPlayer(Player):
    name = "Random"
    description = "Plays a random legal move."

    def __init__(self, seed: Optional[int] = None):
        self.rng = random.Random(seed)

    def search(self, board, stop_event=None):
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        return SearchResult(self.rng.choice(moves), 0, 0, len(moves), 0.0)


# --------------------------------------------------------------------------
# Greedy (one ply)
# --------------------------------------------------------------------------

class GreedyPlayer(Player):
    name = "Greedy"
    description = "Looks one move ahead and takes the best immediate gain."

    def __init__(self, seed: Optional[int] = None):
        self.rng = random.Random(seed)

    def search(self, board, stop_event=None):
        start = time.perf_counter()
        board = board.copy()
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        best, best_moves = -INF, []
        for m in moves:
            board.push(m)
            if not board.has_legal_moves():
                score = MATE_SCORE - 1 if board.is_check() else 0
            else:
                score = -evaluate_relative(board)
            board.pop()
            if score > best:
                best, best_moves = score, [m]
            elif score == best:
                best_moves.append(m)
        return SearchResult(self.rng.choice(best_moves), best, 1, len(moves),
                            time.perf_counter() - start)


# --------------------------------------------------------------------------
# Plain minimax (no pruning)
# --------------------------------------------------------------------------

class MinimaxPlayer(_CountingSearch):
    name = "Minimax"
    description = ("Classic minimax without pruning, exactly N plies deep. "
                   "Every extra ply multiplies the work by ~30.")
    uses_depth = True
    default_depth = 3
    native_default_depth = 4

    def __init__(self, depth: Optional[int] = None, seed: Optional[int] = None,
                 threads: Optional[int] = None, backend: Optional[str] = "auto"):
        # The C version shares out the root moves between threads; the result
        # does not depend on the number of threads.
        self._setup(depth, seed, threads, backend, deterministic_threads=True)

    @property
    def label(self):
        return f"{self.name} (depth {self.depth})"

    def search(self, board, stop_event=None):
        if self.backend == "native":
            return self._search_native(board, stop_event)
        self._begin(stop_event)
        board = board.copy()
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        maximizing = board.turn == WHITE
        psq, phase = incremental_terms(board)
        best_score, best_moves = None, []
        try:
            for m in moves:
                d, dp = move_delta(board, m)
                board.push(m)
                score = self._minimax(board, self.depth - 1, 1, psq + d, phase + dp)
                board.pop()
                if best_score is None or (score > best_score if maximizing else score < best_score):
                    best_score, best_moves = score, [m]
                elif score == best_score:
                    best_moves.append(m)
        except SearchCancelled:
            if not best_moves:
                return SearchResult(None, 0, 0, self._nodes, self._elapsed())
        relative = best_score if maximizing else -best_score
        return SearchResult(self.rng.choice(best_moves), relative, self.depth,
                            self._nodes, self._elapsed())

    def _search_native(self, board, stop_event):
        start = time.perf_counter()
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        res = native.search(board, moves, native.MINIMAX, self.depth,
                            threads=self.threads, stop_event=stop_event)
        maximizing = board.turn == WHITE
        best_score, best_moves = None, []
        for m, score, done in zip(moves, res.root_scores, res.root_done):
            if not done:
                continue  # cancelled before this move was finished
            if best_score is None or (score > best_score if maximizing else score < best_score):
                best_score, best_moves = score, [m]
            elif score == best_score:
                best_moves.append(m)
        elapsed = time.perf_counter() - start
        if not best_moves:
            return SearchResult(None, 0, 0, res.nodes, elapsed)
        relative = best_score if maximizing else -best_score
        return SearchResult(self.rng.choice(best_moves), relative, self.depth, res.nodes, elapsed)

    def _minimax(self, board: Board, depth: int, ply: int, psq: int, phase: int) -> int:
        """Score from White's point of view (White maximises, Black minimises).

        ``psq`` and ``phase`` are the running evaluation totals (see
        evaluation.move_delta), so leaves are scored without a board scan.
        """
        self._tick()
        if depth <= 0:
            if board.is_check() and not board.has_legal_moves():
                return self._mated(board, ply)
            return evaluate_terms(board, psq, phase)
        if board.halfmove_clock >= 100 or board.repetition_count() >= 2:
            return 0
        moves = board.legal_moves()
        if not moves:
            return self._mated(board, ply) if board.is_check() else 0
        if board.turn == WHITE:
            best = -INF
            for m in moves:
                d, dp = move_delta(board, m)
                board.push(m)
                value = self._minimax(board, depth - 1, ply + 1, psq + d, phase + dp)
                board.pop()
                if value > best:
                    best = value
        else:
            best = INF
            for m in moves:
                d, dp = move_delta(board, m)
                board.push(m)
                value = self._minimax(board, depth - 1, ply + 1, psq + d, phase + dp)
                board.pop()
                if value < best:
                    best = value
        return best

    @staticmethod
    def _mated(board: Board, ply: int) -> int:
        """Score when the side to move is checkmated (sooner mates score higher)."""
        return -(MATE_SCORE - ply) if board.turn == WHITE else MATE_SCORE - ply


# --------------------------------------------------------------------------
# Alpha-beta
# --------------------------------------------------------------------------

_EXACT, _LOWER, _UPPER = 0, 1, 2
_MAX_PLY = 64
_TT_MAX_ENTRIES = 1_000_000
_ORDER_VALUE = {"p": 100, "n": 320, "b": 330, "r": 500, "q": 900, "k": 1000}


class AlphaBetaPlayer(_CountingSearch):
    name = "Alpha-Beta"
    description = ("Negamax with alpha-beta pruning, iterative deepening, PVS, "
                   "null-move pruning, late move reductions, move ordering, "
                   "transposition table and quiescence search.")
    uses_depth = True
    default_depth = 5
    native_default_depth = 12

    def __init__(self, depth: Optional[int] = None, time_limit: Optional[float] = 5.0,
                 seed: Optional[int] = None, threads: Optional[int] = None,
                 backend: Optional[str] = "auto", hash_mb: int = 32):
        # With the C engine, several threads share the transposition table
        # (Lazy SMP).  That makes the result timing-dependent, so a seeded
        # player uses one thread unless ``threads`` says otherwise.
        self._setup(depth, seed, threads, backend, deterministic_threads=False)
        self.time_limit = time_limit  # seconds; None or 0 = depth only
        self.hash_mb = hash_mb
        self._tt: Dict[int, tuple] = {}
        self._native_tt: Optional[native.TranspositionTable] = None

    @property
    def label(self):
        if self.time_limit:
            return f"{self.name} (depth {self.depth}, {self.time_limit:g}s)"
        return f"{self.name} (depth {self.depth})"

    # ------------------------------------------------------------ driver

    def search(self, board, stop_event=None):
        self._begin(stop_event, self.time_limit)
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        # Shuffle so that equally good moves are chosen at random (the sort
        # used for move ordering is stable).
        self.rng.shuffle(moves)
        if len(moves) == 1:
            return SearchResult(moves[0], evaluate_relative(board), 0, 0, self._elapsed())
        if self.backend == "native":
            if self._native_tt is None:
                self._native_tt = native.TranspositionTable(self.hash_mb)
            res = native.search(board, moves, native.ALPHABETA, self.depth, self.time_limit,
                                self.threads, stop_event, self._native_tt)
            return SearchResult(moves[res.best], res.score, res.depth, res.nodes, self._elapsed())

        self._killers = [[None, None] for _ in range(_MAX_PLY + 2)]
        self._history: Dict[tuple, int] = {}
        if len(self._tt) > _TT_MAX_ENTRIES:
            self._tt.clear()
        board = board.copy()
        psq, phase = incremental_terms(board)
        best_move, best_score, completed = moves[0], 0, 0
        for depth in range(1, self.depth + 1):
            self._allow_timeout = depth > 1  # always finish depth 1
            self._root_best = None
            try:
                best_score, best_move = self._search_root(board, moves, depth, best_move,
                                                          psq, phase)
                completed = depth
            except SearchCancelled:
                # The previous best move is searched first, so a move that beat
                # it in the unfinished iteration is a safe improvement.
                if self._root_best is not None:
                    best_move, best_score = self._root_best
                break
            if abs(best_score) >= MATE_THRESHOLD:
                break  # forced mate found; deeper search will not change it
        return SearchResult(best_move, best_score, completed, self._nodes, self._elapsed())

    def _search_root(self, board, moves, depth, pv_move, psq, phase):
        alpha, beta = -INF, INF
        ordered = self._order(board, moves, pv_move, 0)
        best_move = ordered[0]
        for i, m in enumerate(ordered):
            d, dp = move_delta(board, m)
            board.push(m)
            if i == 0:
                score = -self._negamax(board, depth - 1, -beta, -alpha, 1, psq + d, phase + dp)
            else:
                score = -self._negamax(board, depth - 1, -alpha - 1, -alpha, 1,
                                       psq + d, phase + dp)
                if alpha < score < beta:
                    score = -self._negamax(board, depth - 1, -beta, -alpha, 1,
                                           psq + d, phase + dp)
            board.pop()
            if score > alpha:
                alpha, best_move = score, m
                self._root_best = (m, score)
        return alpha, best_move

    # ------------------------------------------------------------ search

    def _negamax(self, board: Board, depth: int, alpha: int, beta: int, ply: int,
                 psq: int, phase: int, allow_null: bool = True) -> int:
        self._tick()
        if board.halfmove_clock >= 100 or board.repetition_count() >= 2:
            return 0
        if ply >= _MAX_PLY:
            score = evaluate_terms(board, psq, phase)
            return score if board.turn == WHITE else -score

        in_check = board.is_check()
        if in_check:
            depth += 1  # check extension: never stop the search while in check
        if depth <= 0:
            return self._quiesce(board, alpha, beta, ply, psq, phase)

        alpha_orig = alpha
        key = board.hash
        tt_move = None
        entry = self._tt.get(key)
        if entry is not None:
            e_depth, e_score, e_flag, tt_move = entry
            if e_depth >= depth:
                score = _score_from_tt(e_score, ply)
                if e_flag == _EXACT:
                    return score
                if e_flag == _LOWER and score >= beta:
                    return score
                if e_flag == _UPPER and score <= alpha:
                    return score

        # Null-move pruning: if passing the turn still beats beta, a real move
        # almost certainly will too.  Not in check (passing would be illegal)
        # and not with only pawns left (zugzwang is common there).
        if (allow_null and not in_check and depth >= 3
                and -MATE_THRESHOLD < beta < MATE_THRESHOLD
                and _has_non_pawn_material(board)):
            static = evaluate_terms(board, psq, phase)
            if board.turn != WHITE:
                static = -static
            if static >= beta:
                r = 3 if depth >= 6 else 2
                board.push_null()
                score = -self._negamax(board, depth - 1 - r, -beta, -beta + 1, ply + 1,
                                       psq, phase, False)
                board.pop_null()
                if score >= beta:
                    return beta if score >= MATE_THRESHOLD else score

        moves = board.legal_moves()
        if not moves:
            return -(MATE_SCORE - ply) if in_check else 0

        squares = board.squares
        killer1, killer2 = self._killers[ply]
        best, best_move = -INF, None
        for i, m in enumerate(self._order(board, moves, tt_move, ply)):
            quiet = squares[m.to_sq] is None and m.promotion is None
            d, dp = move_delta(board, m)
            board.push(m)
            if i == 0:
                score = -self._negamax(board, depth - 1, -beta, -alpha, ply + 1,
                                       psq + d, phase + dp)
            else:
                # Late move reductions: a quiet move late in the ordering is
                # searched one or two plies shallower first ...
                r = 0
                if (depth >= 3 and i >= 3 and quiet and not in_check
                        and m != killer1 and m != killer2 and not board.is_check()):
                    r = 2 if (i >= 6 and depth >= 5) else 1
                # ... and principal variation search: prove the move is no
                # better than the best so far with a null window, and only
                # search it properly when that proof fails.
                score = -self._negamax(board, depth - 1 - r, -alpha - 1, -alpha, ply + 1,
                                       psq + d, phase + dp)
                if r and score > alpha:
                    score = -self._negamax(board, depth - 1, -alpha - 1, -alpha, ply + 1,
                                           psq + d, phase + dp)
                if alpha < score < beta:
                    score = -self._negamax(board, depth - 1, -beta, -alpha, ply + 1,
                                           psq + d, phase + dp)
            board.pop()
            if score > best:
                best, best_move = score, m
                if score > alpha:
                    alpha = score
                    if alpha >= beta:
                        if quiet:
                            killers = self._killers[ply]
                            if killers[0] != m:
                                killers[1], killers[0] = killers[0], m
                            hkey = (m.from_sq, m.to_sq)
                            self._history[hkey] = self._history.get(hkey, 0) + depth * depth
                        break

        if best <= alpha_orig:
            flag = _UPPER
        elif best >= beta:
            flag = _LOWER
        else:
            flag = _EXACT
        self._tt[key] = (depth, _score_to_tt(best, ply), flag, best_move)
        return best

    def _quiesce(self, board: Board, alpha: int, beta: int, ply: int,
                 psq: int, phase: int) -> int:
        """Search captures only, so the evaluation is not taken mid-exchange."""
        self._tick()
        stand_pat = evaluate_terms(board, psq, phase)
        if board.turn != WHITE:
            stand_pat = -stand_pat
        if stand_pat >= beta:
            return stand_pat
        if stand_pat > alpha:
            alpha = stand_pat
        if ply >= _MAX_PLY:
            return stand_pat

        squares = board.squares
        captures = [m for m in board.legal_moves(captures_only=True)
                    if m.promotion is None or m.promotion == "q"]
        for m in self._order(board, captures, None, ply):
            victim = squares[m.to_sq]
            gain = PIECE_VALUES[victim.lower()] if victim is not None else 100
            if m.promotion is None and stand_pat + gain + 200 < alpha:
                continue  # delta pruning: even winning this piece cannot help
            d, dp = move_delta(board, m)
            board.push(m)
            score = -self._quiesce(board, -beta, -alpha, ply + 1, psq + d, phase + dp)
            board.pop()
            if score >= beta:
                return score
            if score > alpha:
                alpha = score
        return alpha

    def _order(self, board: Board, moves, tt_move, ply):
        squares = board.squares
        killer1, killer2 = self._killers[ply] if ply < len(self._killers) else (None, None)
        history = self._history

        def key(m):
            if m == tt_move:
                return -10_000_000
            victim = squares[m.to_sq]
            if victim is not None:  # MVV-LVA: big victim, small attacker first
                attacker = squares[m.from_sq]
                return -(1_000_000 + 10 * _ORDER_VALUE[victim.lower()]
                         - _ORDER_VALUE[attacker.lower()])
            if m.promotion:
                return -900_000 - _ORDER_VALUE[m.promotion]
            if m == killer1 or m == killer2:
                return -800_000
            return -min(history.get((m.from_sq, m.to_sq), 0), 700_000)

        return sorted(moves, key=key)


def _has_non_pawn_material(board: Board) -> bool:
    """Does the side to move have a knight, bishop, rook or queen?"""
    s = board.squares
    if board.turn == WHITE:
        return "Q" in s or "R" in s or "B" in s or "N" in s
    return "q" in s or "r" in s or "b" in s or "n" in s


def _score_to_tt(score: int, ply: int) -> int:
    """Store mate scores relative to the node, not the root."""
    if score >= MATE_THRESHOLD:
        return score + ply
    if score <= -MATE_THRESHOLD:
        return score - ply
    return score


def _score_from_tt(score: int, ply: int) -> int:
    if score >= MATE_THRESHOLD:
        return score - ply
    if score <= -MATE_THRESHOLD:
        return score + ply
    return score


# --------------------------------------------------------------------------
# Registry / factory
# --------------------------------------------------------------------------

ALGORITHMS: Dict[str, Type[Player]] = {
    "Random": RandomPlayer,
    "Greedy": GreedyPlayer,
    "Minimax": MinimaxPlayer,
    "Alpha-Beta": AlphaBetaPlayer,
}

_ALIASES = {
    "random": "Random",
    "greedy": "Greedy",
    "minimax": "Minimax",
    "alphabeta": "Alpha-Beta",
    "alpha-beta": "Alpha-Beta",
    "ab": "Alpha-Beta",
}


def create_player(name: str, depth: Optional[int] = None,
                  time_limit: Optional[float] = None,
                  seed: Optional[int] = None,
                  threads: Optional[int] = None,
                  backend: Optional[str] = "auto") -> Player:
    """Build a player by algorithm name (see ``ALGORITHMS``).

    ``threads`` and ``backend`` only matter for Minimax and Alpha-Beta.
    """
    canonical = _ALIASES.get(name.lower().replace(" ", ""), name)
    if canonical not in ALGORITHMS:
        raise ValueError(f"unknown algorithm {name!r}; choose from {', '.join(ALGORITHMS)}")
    cls = ALGORITHMS[canonical]
    kwargs = {"seed": seed}
    if cls.uses_depth:
        kwargs.update(depth=depth or None, threads=threads, backend=backend)
    if cls is AlphaBetaPlayer and time_limit is not None:
        kwargs["time_limit"] = time_limit
    return cls(**kwargs)


def player_from_spec(spec: str, time_limit: Optional[float] = None,
                     seed: Optional[int] = None, threads: Optional[int] = None,
                     backend: Optional[str] = "auto") -> Player:
    """Parse ``"name[:depth]"``, e.g. ``"minimax:3"`` or ``"alphabeta:5"``."""
    name, _, depth = spec.partition(":")
    return create_player(name, int(depth) if depth else None, time_limit, seed,
                         threads, backend)
