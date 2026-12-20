"""Static position evaluation shared by the search algorithms.

Material plus piece-square tables (Tomasz Michniewski's "Simplified
Evaluation Function"), with the king table blended between middlegame and
endgame according to how much material is left.
"""

from __future__ import annotations

from .board import WHITE, Board

PIECE_VALUES = {"p": 100, "n": 320, "b": 330, "r": 500, "q": 900, "k": 0}

MATE_SCORE = 100_000
MATE_THRESHOLD = MATE_SCORE - 1_000  # scores beyond this mean "forced mate"

# Tables are written as seen from White's side, rank 8 on top.
_PST = {
    "p": [
        0, 0, 0, 0, 0, 0, 0, 0,
        50, 50, 50, 50, 50, 50, 50, 50,
        10, 10, 20, 30, 30, 20, 10, 10,
        5, 5, 10, 25, 25, 10, 5, 5,
        0, 0, 0, 20, 20, 0, 0, 0,
        5, -5, -10, 0, 0, -10, -5, 5,
        5, 10, 10, -20, -20, 10, 10, 5,
        0, 0, 0, 0, 0, 0, 0, 0,
    ],
    "n": [
        -50, -40, -30, -30, -30, -30, -40, -50,
        -40, -20, 0, 0, 0, 0, -20, -40,
        -30, 0, 10, 15, 15, 10, 0, -30,
        -30, 5, 15, 20, 20, 15, 5, -30,
        -30, 0, 15, 20, 20, 15, 0, -30,
        -30, 5, 10, 15, 15, 10, 5, -30,
        -40, -20, 0, 5, 5, 0, -20, -40,
        -50, -40, -30, -30, -30, -30, -40, -50,
    ],
    "b": [
        -20, -10, -10, -10, -10, -10, -10, -20,
        -10, 0, 0, 0, 0, 0, 0, -10,
        -10, 0, 5, 10, 10, 5, 0, -10,
        -10, 5, 5, 10, 10, 5, 5, -10,
        -10, 0, 10, 10, 10, 10, 0, -10,
        -10, 10, 10, 10, 10, 10, 10, -10,
        -10, 5, 0, 0, 0, 0, 5, -10,
        -20, -10, -10, -10, -10, -10, -10, -20,
    ],
    "r": [
        0, 0, 0, 0, 0, 0, 0, 0,
        5, 10, 10, 10, 10, 10, 10, 5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        -5, 0, 0, 0, 0, 0, 0, -5,
        0, 0, 0, 5, 5, 0, 0, 0,
    ],
    "q": [
        -20, -10, -10, -5, -5, -10, -10, -20,
        -10, 0, 0, 0, 0, 0, 0, -10,
        -10, 0, 5, 5, 5, 5, 0, -10,
        -5, 0, 5, 5, 5, 5, 0, -5,
        0, 0, 5, 5, 5, 5, 0, -5,
        -10, 5, 5, 5, 5, 5, 0, -10,
        -10, 0, 5, 0, 0, 0, 0, -10,
        -20, -10, -10, -5, -5, -10, -10, -20,
    ],
}

_KING_MIDDLEGAME = [
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -20, -30, -30, -40, -40, -30, -30, -20,
    -10, -20, -20, -20, -20, -20, -20, -10,
    20, 20, 0, 0, 0, 0, 20, 20,
    20, 30, 10, 0, 0, 10, 30, 20,
]

_KING_ENDGAME = [
    -50, -40, -30, -20, -20, -30, -40, -50,
    -30, -20, -10, 0, 0, -10, -20, -30,
    -30, -10, 20, 30, 30, 20, -10, -30,
    -30, -10, 30, 40, 40, 30, -10, -30,
    -30, -10, 30, 40, 40, 30, -10, -30,
    -30, -10, 20, 30, 30, 20, -10, -30,
    -30, -30, 0, 0, 0, 0, -30, -30,
    -50, -30, -30, -30, -30, -30, -30, -50,
]


def _signed_tables(table, value=0):
    """Per-square scores for a white and a black piece (black negated).

    The visual table has rank 8 first, so a white piece on square ``sq``
    reads entry ``sq ^ 56`` and a black piece (mirror image) reads ``sq``.
    """
    white = [value + table[sq ^ 56] for sq in range(64)]
    black = [-(value + table[sq]) for sq in range(64)]
    return white, black


# PIECE_SQUARE[piece][sq]: material + position, positive for White.
PIECE_SQUARE = {}
for _kind, _table in _PST.items():
    PIECE_SQUARE[_kind.upper()], PIECE_SQUARE[_kind] = _signed_tables(_table, PIECE_VALUES[_kind])
KING_MG = dict(zip("Kk", _signed_tables(_KING_MIDDLEGAME)))
KING_EG = dict(zip("Kk", _signed_tables(_KING_ENDGAME)))

# Game phase: 24 with all minor/major pieces on the board, 0 with none.
PHASE_WEIGHT = {"N": 1, "B": 1, "R": 2, "Q": 4, "n": 1, "b": 1, "r": 2, "q": 4}
MAX_PHASE = 24


def evaluate(board: Board) -> int:
    """Static score in centipawns from White's point of view."""
    score = 0
    phase = 0
    pst = PIECE_SQUARE
    weights = PHASE_WEIGHT
    for sq, p in enumerate(board.squares):
        if p is None or p == "K" or p == "k":
            continue
        score += pst[p][sq]
        phase += weights.get(p, 0)
    if phase > MAX_PHASE:
        phase = MAX_PHASE
    wk, bk = board.king_squares["w"], board.king_squares["b"]
    mg = KING_MG["K"][wk] + KING_MG["k"][bk]
    eg = KING_EG["K"][wk] + KING_EG["k"][bk]
    score += (mg * phase + eg * (MAX_PHASE - phase)) // MAX_PHASE
    return score


def evaluate_relative(board: Board) -> int:
    """Static score from the point of view of the side to move."""
    score = evaluate(board)
    return score if board.turn == WHITE else -score


def format_score(score: int) -> str:
    """Human-readable score: ``+0.35`` (pawns) or ``#3`` / ``#-2`` (mate in N moves)."""
    if score >= MATE_THRESHOLD:
        return f"#{(MATE_SCORE - score + 1) // 2}"
    if score <= -MATE_THRESHOLD:
        return f"#-{(MATE_SCORE + score + 1) // 2}"
    return f"{score / 100:+.2f}"
