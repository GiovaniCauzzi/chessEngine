"""Headless game playing and PGN export (no UI needed).

Useful for computer-vs-computer experiments and automated tests::

    from chess_engine import play_game, player_from_spec
    record = play_game(player_from_spec("alphabeta:3"), player_from_spec("greedy"))
    print(record.outcome, record.pgn())
"""

from __future__ import annotations

import datetime
from typing import Callable, Dict, List, NamedTuple, Optional

from .board import BLACK, STARTING_FEN, WHITE, Board, Move, Outcome
from .players import Player, SearchResult


class GameRecord(NamedTuple):
    start_fen: str
    moves: List[Move]
    san: List[str]
    outcome: Outcome
    white: str
    black: str

    @property
    def result(self) -> str:
        return self.outcome.result

    def pgn(self, event: str = "Casual game") -> str:
        return export_pgn(self.start_fen, self.san, self.result,
                          {"Event": event, "White": self.white, "Black": self.black,
                           "Termination": self.outcome.termination})


def play_game(white: Player, black: Player, board: Optional[Board] = None,
              max_plies: int = 400,
              on_move: Optional[Callable[[Board, Move, str, SearchResult], None]] = None
              ) -> GameRecord:
    """Play a full game between two players and return the record.

    ``on_move(board, move, san, result)`` is called after each move.  If the
    game reaches ``max_plies`` it is adjudicated as a draw.
    """
    board = board.copy() if board is not None else Board()
    start_fen = board.fen()
    players = {WHITE: white, BLACK: black}
    moves: List[Move] = []
    sans: List[str] = []
    outcome = board.outcome()
    while outcome is None:
        if len(moves) >= max_plies:
            outcome = Outcome("move limit", None)
            break
        result = players[board.turn].search(board)
        move = result.move
        if move is None or move not in board.legal_moves():
            raise RuntimeError(f"{players[board.turn]} returned an illegal move: {move}")
        san = board.san(move)
        board.push(move)
        moves.append(move)
        sans.append(san)
        if on_move is not None:
            on_move(board, move, san, result)
        outcome = board.outcome()
    return GameRecord(start_fen, moves, sans, outcome, white.label, black.label)


def format_movetext(start_fen: str, san_moves: List[str]) -> str:
    """``1. e4 e5 2. Nf3 ...`` (handles positions where Black moves first)."""
    parts = start_fen.split()
    turn = parts[1] if len(parts) > 1 else WHITE
    number = int(parts[5]) if len(parts) > 5 else 1
    tokens = []
    for i, san in enumerate(san_moves):
        if turn == WHITE:
            tokens.append(f"{number}. {san}")
        else:
            tokens.append(f"{number}... {san}" if i == 0 else san)
            number += 1
        turn = BLACK if turn == WHITE else WHITE
    return " ".join(tokens)


def export_pgn(start_fen: str, san_moves: List[str], result: str = "*",
               headers: Optional[Dict[str, str]] = None) -> str:
    tags = {
        "Event": "Casual game",
        "Site": "Python Chess",
        "Date": datetime.date.today().strftime("%Y.%m.%d"),
        "Round": "-",
        "White": "?",
        "Black": "?",
        "Result": result,
    }
    if headers:
        tags.update(headers)
    tags["Result"] = result
    if start_fen != STARTING_FEN:
        tags["SetUp"] = "1"
        tags["FEN"] = start_fen
    head = "\n".join(f'[{k} "{v}"]' for k, v in tags.items())
    body = format_movetext(start_fen, san_moves)
    body = f"{body} {result}".strip()
    # Wrap the movetext at ~80 characters.
    lines, line = [], ""
    for token in body.split(" "):
        if line and len(line) + 1 + len(token) > 80:
            lines.append(line)
            line = token
        else:
            line = f"{line} {token}" if line else token
    lines.append(line)
    return head + "\n\n" + "\n".join(lines) + "\n"
