"""UI-independent chess engine: rules, evaluation, computer players.

Typical use::

    from chess_engine import Board, Move, create_player

    board = Board()
    board.push_san("e4")
    ai = create_player("Alpha-Beta", depth=3)
    reply = ai.choose_move(board)
    board.push(reply)

Minimax and Alpha-Beta run in C when the optional native library can be
built (see ``chess_engine.native``), otherwise in pure Python.
"""

from .board import (BLACK, STARTING_FEN, WHITE, Board, Move, Outcome, opposite,
                    parse_square, perft, piece_color, square, square_file,
                    square_name, square_rank)
from .evaluation import MATE_SCORE, evaluate, evaluate_relative, format_score
from .match import GameRecord, export_pgn, format_movetext, play_game
from . import native
from .players import (ALGORITHMS, AlphaBetaPlayer, GreedyPlayer, MinimaxPlayer,
                      Player, RandomPlayer, SearchCancelled, SearchResult,
                      create_player, player_from_spec)

__all__ = [
    "BLACK", "WHITE", "STARTING_FEN", "Board", "Move", "Outcome", "opposite",
    "parse_square", "perft", "piece_color", "square", "square_file",
    "square_name", "square_rank",
    "MATE_SCORE", "evaluate", "evaluate_relative", "format_score",
    "GameRecord", "export_pgn", "format_movetext", "play_game",
    "ALGORITHMS", "AlphaBetaPlayer", "GreedyPlayer", "MinimaxPlayer", "Player",
    "RandomPlayer", "SearchCancelled", "SearchResult", "create_player",
    "player_from_spec", "native",
]
