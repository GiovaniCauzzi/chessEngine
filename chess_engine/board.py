"""Chess rules: board representation, legal move generation and game state.

This module knows nothing about user interfaces or AI.  It can be driven
from a GUI, a console script, a test suite or a search algorithm alike.

Conventions
-----------
* Squares are integers 0..63: ``a1 = 0, b1 = 1, ..., h1 = 7, a2 = 8, ..., h8 = 63``.
* Pieces are one-character strings, FEN style: ``"PNBRQK"`` for White,
  ``"pnbrqk"`` for Black.  Empty squares hold ``None``.
* Colours are ``WHITE = "w"`` and ``BLACK = "b"``.
"""

from __future__ import annotations

import random
from typing import Iterator, List, NamedTuple, Optional

WHITE = "w"
BLACK = "b"

FILES = "abcdefgh"
RANKS = "12345678"

STARTING_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

WHITE_PIECES = frozenset("PNBRQK")
BLACK_PIECES = frozenset("pnbrqk")


# --------------------------------------------------------------------------
# Square helpers
# --------------------------------------------------------------------------

def square(file: int, rank: int) -> int:
    """Square index from 0-based file and rank."""
    return rank * 8 + file


def square_file(sq: int) -> int:
    return sq & 7


def square_rank(sq: int) -> int:
    return sq >> 3


def square_name(sq: int) -> str:
    return FILES[sq & 7] + RANKS[sq >> 3]


def parse_square(name: str) -> int:
    if len(name) != 2 or name[0] not in FILES or name[1] not in RANKS:
        raise ValueError(f"invalid square: {name!r}")
    return square(FILES.index(name[0]), RANKS.index(name[1]))


def opposite(color: str) -> str:
    return BLACK if color == WHITE else WHITE


def piece_color(piece: str) -> str:
    return WHITE if piece.isupper() else BLACK


# --------------------------------------------------------------------------
# Precomputed geometry
# --------------------------------------------------------------------------

def _on_board(f: int, r: int) -> bool:
    return 0 <= f < 8 and 0 <= r < 8


def _jump_table(offsets):
    table = []
    for sq in range(64):
        f, r = sq & 7, sq >> 3
        table.append(tuple(square(f + df, r + dr) for df, dr in offsets
                           if _on_board(f + df, r + dr)))
    return tuple(table)


def _ray_table(directions):
    table = []
    for sq in range(64):
        f, r = sq & 7, sq >> 3
        rays = []
        for df, dr in directions:
            ray = []
            nf, nr = f + df, r + dr
            while _on_board(nf, nr):
                ray.append(square(nf, nr))
                nf += df
                nr += dr
            if ray:
                rays.append(tuple(ray))
        table.append(tuple(rays))
    return tuple(table)


KNIGHT_TARGETS = _jump_table([(1, 2), (2, 1), (2, -1), (1, -2),
                              (-1, -2), (-2, -1), (-2, 1), (-1, 2)])
KING_TARGETS = _jump_table([(1, 0), (1, 1), (0, 1), (-1, 1),
                            (-1, 0), (-1, -1), (0, -1), (1, -1)])
ROOK_RAYS = _ray_table([(1, 0), (-1, 0), (0, 1), (0, -1)])
BISHOP_RAYS = _ray_table([(1, 1), (1, -1), (-1, 1), (-1, -1)])
QUEEN_RAYS = tuple(r + b for r, b in zip(ROOK_RAYS, BISHOP_RAYS))

# Squares attacked by a pawn of the given colour standing on each square.
PAWN_ATTACKS = {
    WHITE: _jump_table([(-1, 1), (1, 1)]),
    BLACK: _jump_table([(-1, -1), (1, -1)]),
}

# ALIGNED[a][b] is True when a and b share a rank, file or diagonal.
ALIGNED = tuple(
    tuple(a != b and ((a & 7) == (b & 7) or (a >> 3) == (b >> 3)
                      or abs((a & 7) - (b & 7)) == abs((a >> 3) - (b >> 3)))
          for b in range(64))
    for a in range(64)
)

# Castling rights lost when a move starts or ends on one of these squares.
CASTLING_LOSS = {0: "Q", 7: "K", 4: "KQ", 56: "q", 63: "k", 60: "kq"}


# --------------------------------------------------------------------------
# Zobrist hashing (used for repetition detection and transposition tables)
# --------------------------------------------------------------------------

_rng = random.Random(0xC0FFEE)
ZOBRIST_PIECE = {p: [_rng.getrandbits(64) for _ in range(64)] for p in "PNBRQKpnbrqk"}
ZOBRIST_BLACK_TO_MOVE = _rng.getrandbits(64)
ZOBRIST_CASTLING = {c: _rng.getrandbits(64) for c in "KQkq"}
ZOBRIST_EP_FILE = [_rng.getrandbits(64) for _ in range(8)]


# --------------------------------------------------------------------------
# Moves and outcomes
# --------------------------------------------------------------------------

class Move(NamedTuple):
    """A move from one square to another, with optional promotion piece.

    ``promotion`` is a lowercase letter (``"q"``, ``"r"``, ``"b"``, ``"n"``)
    regardless of the side making the move.  Castling is encoded as the
    king moving two squares (e1g1, e1c1, ...).
    """

    from_sq: int
    to_sq: int
    promotion: Optional[str] = None

    def uci(self) -> str:
        return square_name(self.from_sq) + square_name(self.to_sq) + (self.promotion or "")

    @classmethod
    def from_uci(cls, text: str) -> "Move":
        text = text.strip()
        if len(text) not in (4, 5):
            raise ValueError(f"invalid UCI move: {text!r}")
        promo = text[4].lower() if len(text) == 5 else None
        if promo is not None and promo not in "qrbn":
            raise ValueError(f"invalid promotion piece in {text!r}")
        return cls(parse_square(text[:2]), parse_square(text[2:4]), promo)

    def __str__(self) -> str:
        return self.uci()


class Outcome(NamedTuple):
    """How a game ended.  ``winner`` is WHITE, BLACK or None for a draw."""

    termination: str  # checkmate, stalemate, insufficient material, ...
    winner: Optional[str]

    @property
    def result(self) -> str:
        if self.winner == WHITE:
            return "1-0"
        if self.winner == BLACK:
            return "0-1"
        return "1/2-1/2"

    def describe(self) -> str:
        if self.winner is None:
            return f"Draw by {self.termination}"
        name = "White" if self.winner == WHITE else "Black"
        return f"{self.termination.capitalize()} - {name} wins"


# --------------------------------------------------------------------------
# Board
# --------------------------------------------------------------------------

class Board:
    """A chess position plus the move history needed to undo moves.

    >>> b = Board()
    >>> b.push(Move.from_uci("e2e4"))
    >>> b.fen()
    'rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1'
    """

    def __init__(self, fen: str = STARTING_FEN):
        self.squares: List[Optional[str]] = [None] * 64
        self.turn = WHITE
        self.castling = ""          # subset of "KQkq", canonical order
        self.ep_square: Optional[int] = None
        self.halfmove_clock = 0
        self.fullmove_number = 1
        self.king_squares = {WHITE: -1, BLACK: -1}
        self.hash = 0
        self.move_stack: List[Move] = []
        self._undo: list = []
        self._history: List[int] = []  # hashes of all positions so far, current included
        self.set_fen(fen)

    # ---------------------------------------------------------------- FEN

    def set_fen(self, fen: str) -> None:
        parts = fen.split()
        if len(parts) == 4:
            parts += ["0", "1"]
        if len(parts) != 6:
            raise ValueError(f"FEN must have 6 fields: {fen!r}")
        placement, turn, castling, ep, half, full = parts

        rows = placement.split("/")
        if len(rows) != 8:
            raise ValueError("FEN placement must have 8 ranks")
        squares: List[Optional[str]] = [None] * 64
        for i, row in enumerate(rows):
            rank = 7 - i
            file = 0
            for ch in row:
                if ch.isdigit():
                    file += int(ch)
                elif ch in "PNBRQKpnbrqk":
                    if file > 7:
                        raise ValueError(f"too many squares in rank {rank + 1}")
                    squares[square(file, rank)] = ch
                    file += 1
                else:
                    raise ValueError(f"invalid character {ch!r} in FEN")
            if file != 8:
                raise ValueError(f"rank {rank + 1} does not have 8 squares")

        if squares.count("K") != 1 or squares.count("k") != 1:
            raise ValueError("each side must have exactly one king")
        if any(squares[sq] in ("P", "p") for sq in list(range(8)) + list(range(56, 64))):
            raise ValueError("pawns cannot stand on the first or last rank")
        if turn not in (WHITE, BLACK):
            raise ValueError(f"invalid side to move: {turn!r}")

        # Keep only castling rights that match the piece placement.
        rights = ""
        if castling != "-":
            for c in "KQkq":
                if c not in castling:
                    continue
                king_sq, rook_sq, king, rook = {
                    "K": (4, 7, "K", "R"), "Q": (4, 0, "K", "R"),
                    "k": (60, 63, "k", "r"), "q": (60, 56, "k", "r"),
                }[c]
                if squares[king_sq] == king and squares[rook_sq] == rook:
                    rights += c

        # Keep the en-passant square only if it is consistent.
        ep_square = None
        if ep != "-":
            sq = parse_square(ep)
            if turn == WHITE:
                ok = (sq >> 3) == 5 and squares[sq - 8] == "p" and squares[sq] is None
            else:
                ok = (sq >> 3) == 2 and squares[sq + 8] == "P" and squares[sq] is None
            if ok:
                ep_square = sq

        self.squares = squares
        self.turn = turn
        self.castling = rights
        self.ep_square = ep_square
        self.halfmove_clock = int(half)
        self.fullmove_number = max(1, int(full))
        self.king_squares = {WHITE: squares.index("K"), BLACK: squares.index("k")}
        self.move_stack = []
        self._undo = []
        self.hash = self._compute_hash()
        self._history = [self.hash]

    def fen(self) -> str:
        rows = []
        for rank in range(7, -1, -1):
            row, empty = "", 0
            for file in range(8):
                p = self.squares[square(file, rank)]
                if p is None:
                    empty += 1
                else:
                    if empty:
                        row += str(empty)
                        empty = 0
                    row += p
            if empty:
                row += str(empty)
            rows.append(row)
        ep = square_name(self.ep_square) if self.ep_square is not None else "-"
        return (f"{'/'.join(rows)} {self.turn} {self.castling or '-'} {ep} "
                f"{self.halfmove_clock} {self.fullmove_number}")

    def _compute_hash(self) -> int:
        h = 0
        for sq, p in enumerate(self.squares):
            if p is not None:
                h ^= ZOBRIST_PIECE[p][sq]
        if self.turn == BLACK:
            h ^= ZOBRIST_BLACK_TO_MOVE
        for c in self.castling:
            h ^= ZOBRIST_CASTLING[c]
        if self.ep_square is not None:
            h ^= ZOBRIST_EP_FILE[self.ep_square & 7]
        return h

    def copy(self) -> "Board":
        """Independent copy, including the move history (so it can be undone)."""
        b = Board.__new__(Board)
        b.squares = self.squares[:]
        b.turn = self.turn
        b.castling = self.castling
        b.ep_square = self.ep_square
        b.halfmove_clock = self.halfmove_clock
        b.fullmove_number = self.fullmove_number
        b.king_squares = dict(self.king_squares)
        b.hash = self.hash
        b.move_stack = self.move_stack[:]
        b._undo = self._undo[:]          # entries are never mutated
        b._history = self._history[:]
        return b

    # ------------------------------------------------------------ queries

    def piece_at(self, sq: int) -> Optional[str]:
        return self.squares[sq]

    def is_attacked(self, sq: int, by_color: str) -> bool:
        """True if any piece of ``by_color`` attacks square ``sq``."""
        s = self.squares
        if by_color == WHITE:
            pawn, knight, bishop, rook, queen, king = "PNBRQK"
            pawn_sources = PAWN_ATTACKS[BLACK][sq]
        else:
            pawn, knight, bishop, rook, queen, king = "pnbrqk"
            pawn_sources = PAWN_ATTACKS[WHITE][sq]
        for a in pawn_sources:
            if s[a] == pawn:
                return True
        for a in KNIGHT_TARGETS[sq]:
            if s[a] == knight:
                return True
        for ray in ROOK_RAYS[sq]:
            for a in ray:
                p = s[a]
                if p is not None:
                    if p == rook or p == queen:
                        return True
                    break
        for ray in BISHOP_RAYS[sq]:
            for a in ray:
                p = s[a]
                if p is not None:
                    if p == bishop or p == queen:
                        return True
                    break
        for a in KING_TARGETS[sq]:
            if s[a] == king:
                return True
        return False

    def is_check(self) -> bool:
        return self.is_attacked(self.king_squares[self.turn], opposite(self.turn))

    # ---------------------------------------------------- move generation

    def _pseudo_legal_moves(self, captures_only: bool = False) -> List[Move]:
        """Moves that obey piece movement rules but may leave the king in check.

        With ``captures_only`` only captures and promotions are generated
        (used by quiescence search).
        """
        s = self.squares
        color = self.turn
        if color == WHITE:
            own, enemy = WHITE_PIECES, BLACK_PIECES
            step, start_rank, promo_rank = 8, 1, 7
        else:
            own, enemy = BLACK_PIECES, WHITE_PIECES
            step, start_rank, promo_rank = -8, 6, 0
        ep = self.ep_square
        moves: List[Move] = []
        append = moves.append

        for sq in range(64):
            p = s[sq]
            if p is None or p not in own:
                continue
            kind = p.upper()

            if kind == "P":
                one = sq + step
                if s[one] is None:
                    if (one >> 3) == promo_rank:
                        for promo in "qrbn":
                            append(Move(sq, one, promo))
                    elif not captures_only:
                        append(Move(sq, one))
                        if (sq >> 3) == start_rank and s[one + step] is None:
                            append(Move(sq, one + step))
                for t in PAWN_ATTACKS[color][sq]:
                    q = s[t]
                    if (q is not None and q in enemy) or t == ep:
                        if (t >> 3) == promo_rank:
                            for promo in "qrbn":
                                append(Move(sq, t, promo))
                        else:
                            append(Move(sq, t))

            elif kind == "N" or kind == "K":
                for t in (KNIGHT_TARGETS[sq] if kind == "N" else KING_TARGETS[sq]):
                    q = s[t]
                    if q is None:
                        if not captures_only:
                            append(Move(sq, t))
                    elif q in enemy:
                        append(Move(sq, t))
                if kind == "K" and self.castling and not captures_only:
                    self._castling_moves(sq, color, moves)

            else:
                rays = ROOK_RAYS if kind == "R" else BISHOP_RAYS if kind == "B" else QUEEN_RAYS
                for ray in rays[sq]:
                    for t in ray:
                        q = s[t]
                        if q is None:
                            if not captures_only:
                                append(Move(sq, t))
                        else:
                            if q in enemy:
                                append(Move(sq, t))
                            break
        return moves

    def _castling_moves(self, king_sq: int, color: str, moves: List[Move]) -> None:
        s = self.squares
        opp = opposite(color)
        if color == WHITE:
            short, long_, rook, base = "K", "Q", "R", 0
        else:
            short, long_, rook, base = "k", "q", "r", 56
        if king_sq != base + 4:
            return
        if short in self.castling and s[base + 5] is None and s[base + 6] is None \
                and s[base + 7] == rook \
                and not self.is_attacked(base + 4, opp) \
                and not self.is_attacked(base + 5, opp) \
                and not self.is_attacked(base + 6, opp):
            moves.append(Move(base + 4, base + 6))
        if long_ in self.castling and s[base + 3] is None and s[base + 2] is None \
                and s[base + 1] is None and s[base] == rook \
                and not self.is_attacked(base + 4, opp) \
                and not self.is_attacked(base + 3, opp) \
                and not self.is_attacked(base + 2, opp):
            moves.append(Move(base + 4, base + 2))

    def _leaves_king_safe(self, m: Move) -> bool:
        """Make the move on the squares only, test king safety, undo."""
        s = self.squares
        color = self.turn
        fr, to = m.from_sq, m.to_sq
        piece = s[fr]
        captured = s[to]
        victim_sq = None
        victim = None
        if (piece == "P" or piece == "p") and to == self.ep_square:
            victim_sq = to - 8 if color == WHITE else to + 8
            victim = s[victim_sq]
            s[victim_sq] = None
        s[to] = piece
        s[fr] = None
        king = to if (piece == "K" or piece == "k") else self.king_squares[color]
        safe = not self.is_attacked(king, opposite(color))
        s[fr] = piece
        s[to] = captured
        if victim_sq is not None:
            s[victim_sq] = victim
        return safe

    def generate_legal_moves(self, captures_only: bool = False) -> Iterator[Move]:
        color = self.turn
        king_sq = self.king_squares[color]
        in_check = self.is_attacked(king_sq, opposite(color))
        aligned = ALIGNED[king_sq]
        ep = self.ep_square
        for m in self._pseudo_legal_moves(captures_only):
            fr = m.from_sq
            # Fast path: when not in check, a piece that is not on a line with
            # its own king cannot be pinned, so its move is always legal.
            if not in_check and fr != king_sq and not aligned[fr] and m.to_sq != ep:
                yield m
            elif self._leaves_king_safe(m):
                yield m

    def legal_moves(self, captures_only: bool = False) -> List[Move]:
        return list(self.generate_legal_moves(captures_only))

    def has_legal_moves(self) -> bool:
        for _ in self.generate_legal_moves():
            return True
        return False

    def is_legal(self, move: Move) -> bool:
        return move in self.legal_moves()

    # ----------------------------------------------------- make / unmake

    def push(self, move: Move) -> None:
        """Play ``move`` (assumed legal).  Use :meth:`pop` to undo it."""
        s = self.squares
        fr, to, promo = move
        piece = s[fr]
        if piece is None:
            raise ValueError(f"no piece on {square_name(fr)} for move {move}")
        color = self.turn
        captured = s[to]
        zp = ZOBRIST_PIECE
        h = self.hash
        old_castling = self.castling
        old_ep = self.ep_square
        changes = [(fr, piece), (to, captured)]

        self._undo.append((changes, old_castling, old_ep, self.halfmove_clock,
                           self.fullmove_number, h, self.king_squares[color]))

        s[fr] = None
        h ^= zp[piece][fr]
        if captured is not None:
            h ^= zp[captured][to]

        is_pawn = piece == "P" or piece == "p"
        if is_pawn and to == old_ep:
            victim_sq = to - 8 if color == WHITE else to + 8
            victim = s[victim_sq]
            changes.append((victim_sq, victim))
            s[victim_sq] = None
            h ^= zp[victim][victim_sq]
            captured = victim

        placed = piece
        if promo:
            placed = promo.upper() if color == WHITE else promo
        s[to] = placed
        h ^= zp[placed][to]

        if piece == "K" or piece == "k":
            self.king_squares[color] = to
            if to - fr == 2 or fr - to == 2:  # castling: move the rook too
                if to > fr:
                    rook_from, rook_to = fr + 3, fr + 1
                else:
                    rook_from, rook_to = fr - 4, fr - 1
                rook = s[rook_from]
                changes.append((rook_from, rook))
                changes.append((rook_to, s[rook_to]))
                s[rook_from] = None
                s[rook_to] = rook
                h ^= zp[rook][rook_from] ^ zp[rook][rook_to]

        if old_castling:
            new_castling = old_castling
            for sq in (fr, to):
                lost = CASTLING_LOSS.get(sq)
                if lost:
                    for c in lost:
                        new_castling = new_castling.replace(c, "")
            if new_castling != old_castling:
                for c in old_castling:
                    h ^= ZOBRIST_CASTLING[c]
                for c in new_castling:
                    h ^= ZOBRIST_CASTLING[c]
                self.castling = new_castling

        if old_ep is not None:
            h ^= ZOBRIST_EP_FILE[old_ep & 7]
        self.ep_square = None
        if is_pawn and (to - fr == 16 or fr - to == 16):
            ep = (fr + to) // 2
            # Only record the en-passant square if an enemy pawn could use it;
            # this keeps repetition detection exact.
            enemy_pawn = "p" if color == WHITE else "P"
            for a in PAWN_ATTACKS[color][ep]:
                if s[a] == enemy_pawn:
                    self.ep_square = ep
                    h ^= ZOBRIST_EP_FILE[ep & 7]
                    break

        if is_pawn or captured is not None:
            self.halfmove_clock = 0
        else:
            self.halfmove_clock += 1
        if color == BLACK:
            self.fullmove_number += 1
        self.turn = BLACK if color == WHITE else WHITE
        h ^= ZOBRIST_BLACK_TO_MOVE
        self.hash = h
        self.move_stack.append(move)
        self._history.append(h)

    def pop(self) -> Move:
        """Undo the last move and return it."""
        move = self.move_stack.pop()
        changes, castling, ep, half, full, h, king_sq = self._undo.pop()
        self._history.pop()
        s = self.squares
        for sq, p in changes:
            s[sq] = p
        self.turn = BLACK if self.turn == WHITE else WHITE
        self.king_squares[self.turn] = king_sq
        self.castling = castling
        self.ep_square = ep
        self.halfmove_clock = half
        self.fullmove_number = full
        self.hash = h
        return move

    def push_null(self) -> None:
        """Pass the turn without moving (for null-move pruning in a search).

        Undo it with :meth:`pop_null`, never :meth:`pop`.  The move list is
        not touched, and the halfmove clock restarts so that a position from
        before the null move is not counted as a repetition.
        """
        h = self.hash
        self._undo.append((None, self.castling, self.ep_square, self.halfmove_clock,
                           self.fullmove_number, h, None))
        if self.ep_square is not None:
            h ^= ZOBRIST_EP_FILE[self.ep_square & 7]
            self.ep_square = None
        self.turn = BLACK if self.turn == WHITE else WHITE
        h ^= ZOBRIST_BLACK_TO_MOVE
        self.halfmove_clock = 0
        self.hash = h
        self._history.append(h)

    def pop_null(self) -> None:
        """Undo :meth:`push_null`."""
        _, _, ep, half, _, h, _ = self._undo.pop()
        self._history.pop()
        self.turn = BLACK if self.turn == WHITE else WHITE
        self.ep_square = ep
        self.halfmove_clock = half
        self.hash = h

    def push_uci(self, text: str) -> Move:
        move = Move.from_uci(text)
        if move not in self.legal_moves():
            raise ValueError(f"illegal move: {text}")
        self.push(move)
        return move

    def push_san(self, text: str) -> Move:
        move = self.parse_san(text)
        self.push(move)
        return move

    # ------------------------------------------------------- game status

    def is_checkmate(self) -> bool:
        return self.is_check() and not self.has_legal_moves()

    def is_stalemate(self) -> bool:
        return not self.is_check() and not self.has_legal_moves()

    def is_insufficient_material(self) -> bool:
        minors = []
        for sq, p in enumerate(self.squares):
            if p is None or p in "Kk":
                continue
            if p in "PpRrQq":
                return False
            minors.append((sq, p))
        if len(minors) <= 1:
            return True  # K v K, K+minor v K
        if all(p in "Bb" for _, p in minors):
            colours = {((sq & 7) + (sq >> 3)) & 1 for sq, _ in minors}
            return len(colours) == 1  # all bishops on the same square colour
        return False

    def is_fifty_moves(self) -> bool:
        return self.halfmove_clock >= 100

    def repetition_count(self) -> int:
        """How many times the current position has occurred (1 = first time)."""
        window = self._history[-(self.halfmove_clock + 1):]
        return window.count(self.hash)

    def is_threefold_repetition(self) -> bool:
        return self.repetition_count() >= 3

    def outcome(self) -> Optional[Outcome]:
        """The game result, or None if the game is still going.

        Draws by the fifty-move rule and threefold repetition are applied
        automatically (no claim needed).
        """
        if not self.has_legal_moves():
            if self.is_check():
                return Outcome("checkmate", opposite(self.turn))
            return Outcome("stalemate", None)
        if self.is_insufficient_material():
            return Outcome("insufficient material", None)
        if self.is_fifty_moves():
            return Outcome("fifty-move rule", None)
        if self.is_threefold_repetition():
            return Outcome("threefold repetition", None)
        return None

    def is_game_over(self) -> bool:
        return self.outcome() is not None

    # ------------------------------------------------------------ notation

    def san(self, move: Move) -> str:
        """Standard Algebraic Notation for a legal move in this position."""
        s = self.squares
        piece = s[move.from_sq]
        if piece is None:
            raise ValueError(f"no piece on {square_name(move.from_sq)}")
        kind = piece.upper()
        if kind == "K" and abs(move.to_sq - move.from_sq) == 2:
            text = "O-O" if move.to_sq > move.from_sq else "O-O-O"
        elif kind == "P":
            capture = s[move.to_sq] is not None or move.to_sq == self.ep_square \
                or (move.from_sq & 7) != (move.to_sq & 7)
            text = (FILES[move.from_sq & 7] + "x") if capture else ""
            text += square_name(move.to_sq)
            if move.promotion:
                text += "=" + move.promotion.upper()
        else:
            text = kind
            others = [m.from_sq for m in self.legal_moves()
                      if m.to_sq == move.to_sq and m.from_sq != move.from_sq
                      and s[m.from_sq] == piece]
            if others:
                same_file = any((o & 7) == (move.from_sq & 7) for o in others)
                same_rank = any((o >> 3) == (move.from_sq >> 3) for o in others)
                if not same_file:
                    text += FILES[move.from_sq & 7]
                elif not same_rank:
                    text += RANKS[move.from_sq >> 3]
                else:
                    text += square_name(move.from_sq)
            if s[move.to_sq] is not None:
                text += "x"
            text += square_name(move.to_sq)

        self.push(move)
        try:
            if self.is_check():
                text += "#" if not self.has_legal_moves() else "+"
        finally:
            self.pop()
        return text

    def parse_san(self, text: str) -> Move:
        """Find the legal move written in SAN (e.g. ``Nf3``, ``exd5``, ``O-O``)."""
        wanted = text.strip().rstrip("+#!?").replace("0", "O")
        for m in self.legal_moves():
            if self.san(m).rstrip("+#") == wanted:
                return m
        raise ValueError(f"illegal or ambiguous SAN move: {text!r}")

    # ------------------------------------------------------------- display

    def __str__(self) -> str:
        lines = []
        for rank in range(7, -1, -1):
            row = " ".join(self.squares[square(f, rank)] or "." for f in range(8))
            lines.append(f"{rank + 1} {row}")
        lines.append("  a b c d e f g h")
        return "\n".join(lines)

    def __repr__(self) -> str:
        return f"Board({self.fen()!r})"


def perft(board: Board, depth: int) -> int:
    """Count leaf nodes of the legal move tree (move generator test)."""
    if depth == 0:
        return 1
    moves = board.legal_moves()
    if depth == 1:
        return len(moves)
    total = 0
    for m in moves:
        board.push(m)
        total += perft(board, depth - 1)
        board.pop()
    return total
