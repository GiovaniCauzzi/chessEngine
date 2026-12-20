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
            Exponential: fun to watch, slow beyond depth 3-4.
Alpha-Beta  negamax with alpha-beta pruning, iterative deepening, move
            ordering (TT move, MVV-LVA, killers, history), a transposition
            table, check extension and quiescence search.  Much stronger
            per second than plain minimax.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Dict, NamedTuple, Optional, Type

from .board import WHITE, Board, Move
from .evaluation import (MATE_SCORE, MATE_THRESHOLD, PIECE_VALUES, evaluate,
                         evaluate_relative)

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
    uses_depth = False      # does the "depth" setting mean anything?
    default_depth = 0

    def search(self, board: Board, stop_event: Optional[threading.Event] = None) -> SearchResult:
        raise NotImplementedError

    def choose_move(self, board: Board, stop_event: Optional[threading.Event] = None) -> Optional[Move]:
        return self.search(board, stop_event).move

    @property
    def label(self) -> str:
        return self.name

    def __str__(self) -> str:
        return self.label


class _CountingSearch(Player):
    """Shared node counting and cancellation checks."""

    _CHECK_EVERY = 1024  # nodes between checks of the clock / stop flag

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

    def __init__(self, depth: int = 3, seed: Optional[int] = None):
        if depth < 1:
            raise ValueError("depth must be at least 1")
        self.depth = depth
        self.rng = random.Random(seed)

    @property
    def label(self):
        return f"{self.name} (depth {self.depth})"

    def search(self, board, stop_event=None):
        self._begin(stop_event)
        board = board.copy()
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        maximizing = board.turn == WHITE
        best_score, best_moves = None, []
        try:
            for m in moves:
                board.push(m)
                score = self._minimax(board, self.depth - 1, 1)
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

    def _minimax(self, board: Board, depth: int, ply: int) -> int:
        """Score from White's point of view (White maximises, Black minimises)."""
        self._tick()
        if depth <= 0:
            if board.is_check() and not board.has_legal_moves():
                return self._mated(board, ply)
            return evaluate(board)
        if board.halfmove_clock >= 100 or board.repetition_count() >= 2:
            return 0
        moves = board.legal_moves()
        if not moves:
            return self._mated(board, ply) if board.is_check() else 0
        if board.turn == WHITE:
            best = -INF
            for m in moves:
                board.push(m)
                value = self._minimax(board, depth - 1, ply + 1)
                board.pop()
                if value > best:
                    best = value
        else:
            best = INF
            for m in moves:
                board.push(m)
                value = self._minimax(board, depth - 1, ply + 1)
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
    description = ("Negamax with alpha-beta pruning, iterative deepening, move "
                   "ordering, transposition table and quiescence search.")
    uses_depth = True
    default_depth = 5

    def __init__(self, depth: int = 5, time_limit: Optional[float] = 5.0,
                 seed: Optional[int] = None):
        if depth < 1:
            raise ValueError("depth must be at least 1")
        self.depth = depth
        self.time_limit = time_limit  # seconds; None or 0 = depth only
        self.rng = random.Random(seed)
        self._tt: Dict[int, tuple] = {}

    @property
    def label(self):
        if self.time_limit:
            return f"{self.name} (depth {self.depth}, {self.time_limit:g}s)"
        return f"{self.name} (depth {self.depth})"

    # ------------------------------------------------------------ driver

    def search(self, board, stop_event=None):
        self._begin(stop_event, self.time_limit)
        self._killers = [[None, None] for _ in range(_MAX_PLY + 2)]
        self._history: Dict[tuple, int] = {}
        if len(self._tt) > _TT_MAX_ENTRIES:
            self._tt.clear()

        board = board.copy()
        moves = board.legal_moves()
        if not moves:
            return SearchResult(None)
        # Shuffle so that equally good moves are chosen at random (the sort
        # used for move ordering is stable).
        self.rng.shuffle(moves)
        if len(moves) == 1:
            return SearchResult(moves[0], evaluate_relative(board), 0, 0, self._elapsed())

        best_move, best_score, completed = moves[0], 0, 0
        for depth in range(1, self.depth + 1):
            self._allow_timeout = depth > 1  # always finish depth 1
            self._root_best = None
            try:
                best_score, best_move = self._search_root(board, moves, depth, best_move)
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

    def _search_root(self, board, moves, depth, pv_move):
        alpha, beta = -INF, INF
        ordered = self._order(board, moves, pv_move, 0)
        best_move = ordered[0]
        for m in ordered:
            board.push(m)
            score = -self._negamax(board, depth - 1, -beta, -alpha, 1)
            board.pop()
            if score > alpha:
                alpha, best_move = score, m
                self._root_best = (m, score)
        return alpha, best_move

    # ------------------------------------------------------------ search

    def _negamax(self, board: Board, depth: int, alpha: int, beta: int, ply: int) -> int:
        self._tick()
        if board.halfmove_clock >= 100 or board.repetition_count() >= 2:
            return 0
        if ply >= _MAX_PLY:
            return evaluate_relative(board)

        in_check = board.is_check()
        if in_check:
            depth += 1  # check extension: never stop the search while in check
        if depth <= 0:
            return self._quiesce(board, alpha, beta, ply)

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

        moves = board.legal_moves()
        if not moves:
            return -(MATE_SCORE - ply) if in_check else 0

        squares = board.squares
        best, best_move = -INF, None
        for m in self._order(board, moves, tt_move, ply):
            quiet = squares[m.to_sq] is None and m.promotion is None
            board.push(m)
            score = -self._negamax(board, depth - 1, -beta, -alpha, ply + 1)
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

    def _quiesce(self, board: Board, alpha: int, beta: int, ply: int) -> int:
        """Search captures only, so the evaluation is not taken mid-exchange."""
        self._tick()
        stand_pat = evaluate_relative(board)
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
            board.push(m)
            score = -self._quiesce(board, -beta, -alpha, ply + 1)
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
                  seed: Optional[int] = None) -> Player:
    """Build a player by algorithm name (see ``ALGORITHMS``)."""
    canonical = _ALIASES.get(name.lower().replace(" ", ""), name)
    if canonical not in ALGORITHMS:
        raise ValueError(f"unknown algorithm {name!r}; choose from {', '.join(ALGORITHMS)}")
    cls = ALGORITHMS[canonical]
    kwargs = {"seed": seed}
    if cls.uses_depth:
        kwargs["depth"] = depth if depth else cls.default_depth
    if cls is AlphaBetaPlayer and time_limit is not None:
        kwargs["time_limit"] = time_limit
    return cls(**kwargs)


def player_from_spec(spec: str, time_limit: Optional[float] = None,
                     seed: Optional[int] = None) -> Player:
    """Parse ``"name[:depth]"``, e.g. ``"minimax:3"`` or ``"alphabeta:5"``."""
    name, _, depth = spec.partition(":")
    return create_player(name, int(depth) if depth else None, time_limit, seed)
