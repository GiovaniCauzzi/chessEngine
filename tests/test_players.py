"""Tests for the computer players and the headless game runner.

The search tests run twice: with the default back end (the C engine when it
can be built) and, in the ``...PythonBackend`` subclasses, in pure Python.
"""

import os
import threading
import time
import unittest

from chess_engine import (ALGORITHMS, AlphaBetaPlayer, Board, GreedyPlayer,
                          MinimaxPlayer, RandomPlayer, create_player, export_pgn,
                          format_score, native, play_game, player_from_spec)

MATE_IN_ONE = "6k1/5ppp/8/8/8/8/8/3R2K1 w - - 0 1"          # Rd8#
MATE_IN_TWO = "7k/8/8/8/8/8/R7/1R4K1 w - - 0 1"             # 1.Rb7 Kg8 2.Ra8#
HANGING_QUEEN = "4k3/8/8/3q4/8/8/3R4/4K3 w - - 0 1"         # Rxd5
CHECKMATED = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"
DOWN_A_ROOK = "r5k1/5ppp/8/8/8/8/5PPP/6K1 w - - 0 1"


class PythonBackend:
    """Mixin: run the inherited tests with the pure-Python search."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._saved_backend = os.environ.get("CHESS_ENGINE_BACKEND")
        os.environ["CHESS_ENGINE_BACKEND"] = "python"

    @classmethod
    def tearDownClass(cls):
        if cls._saved_backend is None:
            os.environ.pop("CHESS_ENGINE_BACKEND", None)
        else:
            os.environ["CHESS_ENGINE_BACKEND"] = cls._saved_backend
        super().tearDownClass()


def all_players():
    return [RandomPlayer(seed=1), GreedyPlayer(seed=1), MinimaxPlayer(depth=2, seed=1),
            AlphaBetaPlayer(depth=3, time_limit=None, seed=1)]


def is_forced_mate_in_two(board, move):
    """After ``move``, every reply must allow a mate in one."""
    board = board.copy()
    board.push(move)
    replies = board.legal_moves()
    if not replies:
        return board.is_checkmate()
    for reply in replies:
        board.push(reply)
        mates = False
        for m in board.legal_moves():
            board.push(m)
            mates = board.is_checkmate()
            board.pop()
            if mates:
                break
        board.pop()
        if not mates:
            return False
    return True


class BasicContractTest(unittest.TestCase):
    def test_returns_legal_move_and_leaves_board_alone(self):
        for fen in [Board().fen(), MATE_IN_TWO,
                    "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"]:
            for player in all_players():
                with self.subTest(player=player.label, fen=fen):
                    board = Board(fen)
                    before = board.fen()
                    result = player.search(board)
                    self.assertIn(result.move, board.legal_moves())
                    self.assertEqual(board.fen(), before)

    def test_no_move_when_game_is_over(self):
        board = Board(CHECKMATED)
        self.assertTrue(board.is_checkmate())
        for player in all_players():
            with self.subTest(player=player.label):
                self.assertIsNone(player.choose_move(board))


class TacticsTest(unittest.TestCase):
    def test_mate_in_one(self):
        players = [GreedyPlayer(seed=2), MinimaxPlayer(depth=1, seed=2),
                   MinimaxPlayer(depth=2, seed=2), AlphaBetaPlayer(depth=2, time_limit=None)]
        for player in players:
            with self.subTest(player=player.label):
                board = Board(MATE_IN_ONE)
                result = player.search(board)
                board.push(result.move)
                self.assertTrue(board.is_checkmate(), f"played {result.move}")

    def test_mate_in_two(self):
        board = Board(MATE_IN_TWO)
        for player in [MinimaxPlayer(depth=3, seed=3), AlphaBetaPlayer(depth=4, time_limit=None)]:
            with self.subTest(player=player.label):
                result = player.search(board)
                self.assertTrue(is_forced_mate_in_two(board, result.move), f"played {result.move}")
                self.assertEqual(format_score(result.score), "#2")

    def test_captures_hanging_queen(self):
        for player in [GreedyPlayer(), MinimaxPlayer(depth=2), AlphaBetaPlayer(depth=3)]:
            with self.subTest(player=player.label):
                board = Board(HANGING_QUEEN)
                self.assertEqual(board.san(player.choose_move(board)), "Rxd5")

    def test_repetition_counts_as_draw(self):
        # White is a rook down; repeating the position is worth a draw.
        board = Board(DOWN_A_ROOK)
        for uci in ["g1h1", "g8h8", "h1g1", "h8g8"]:
            board.push_uci(uci)
        for player in [MinimaxPlayer(depth=2), AlphaBetaPlayer(depth=4, time_limit=None)]:
            with self.subTest(player=player.label):
                result = player.search(board)
                self.assertEqual(result.move.uci(), "g1h1")
                self.assertEqual(result.score, 0)

    def test_scores_reflect_material_gain(self):
        # Winning a queen for nothing should score well above +4 pawns.
        board = Board(HANGING_QUEEN)
        mm = MinimaxPlayer(depth=2).search(board)
        ab = AlphaBetaPlayer(depth=2, time_limit=None).search(board)
        self.assertGreater(mm.score, 400)
        self.assertGreater(ab.score, 400)


class StoppingTest(unittest.TestCase):
    def test_stop_event_aborts_search(self):
        stop = threading.Event()
        stop.set()
        for player in [MinimaxPlayer(depth=8), AlphaBetaPlayer(depth=30, time_limit=None)]:
            with self.subTest(player=player.label):
                start = time.perf_counter()
                player.search(Board(), stop)
                self.assertLess(time.perf_counter() - start, 2.0)

    def test_time_limit(self):
        player = AlphaBetaPlayer(depth=30, time_limit=0.5)
        board = Board()
        start = time.perf_counter()
        result = player.search(board)
        self.assertLess(time.perf_counter() - start, 3.0)
        self.assertIn(result.move, board.legal_moves())
        self.assertGreaterEqual(result.depth, 1)


class FactoryTest(unittest.TestCase):
    def test_create_player(self):
        self.assertIsInstance(create_player("Minimax", depth=4), MinimaxPlayer)
        self.assertEqual(create_player("Minimax", depth=4).depth, 4)
        self.assertEqual(create_player("Alpha-Beta", depth=3, time_limit=1).time_limit, 1)
        for name in ALGORITHMS:
            self.assertIsNotNone(create_player(name))
        with self.assertRaises(ValueError):
            create_player("stockfish")

    def test_player_from_spec(self):
        self.assertIsInstance(player_from_spec("random"), RandomPlayer)
        self.assertEqual(player_from_spec("minimax:2").depth, 2)
        self.assertEqual(player_from_spec("alphabeta:6").depth, 6)

    def test_backend_selection(self):
        self.assertEqual(create_player("Alpha-Beta", backend="python").backend, "python")
        self.assertEqual(create_player("Random").backend, "python")
        forced_python = os.environ.get("CHESS_ENGINE_BACKEND", "").lower() == "python"
        expected = "native" if native.available() and not forced_python else "python"
        self.assertEqual(create_player("Minimax").backend, expected)
        with self.assertRaises(ValueError):
            create_player("Minimax", backend="gpu")
        # Default depth follows the back end.
        self.assertEqual(create_player("Alpha-Beta", backend="python").depth,
                         AlphaBetaPlayer.default_depth)


class PlayGameTest(unittest.TestCase):
    def test_random_vs_random_finishes(self):
        def check(board, move, san, result):
            self.assertEqual(board.hash, board._compute_hash())

        record = play_game(RandomPlayer(seed=7), RandomPlayer(seed=8), max_plies=500, on_move=check)
        self.assertIsNotNone(record.outcome)
        self.assertEqual(len(record.moves), len(record.san))
        # Replaying the recorded SAN must reproduce the game.
        board = Board(record.start_fen)
        for san in record.san:
            board.push_san(san)
        self.assertEqual(board.move_stack, record.moves)

    def test_alphabeta_beats_random(self):
        record = play_game(AlphaBetaPlayer(depth=3, time_limit=None, seed=1),
                           RandomPlayer(seed=1), max_plies=300)
        self.assertEqual(record.result, "1-0", record.outcome)

    def test_pgn_export(self):
        board = Board()
        sans = []
        for san in ["e4", "e5", "Nf3"]:
            sans.append(san)
            board.push_san(san)
        pgn = export_pgn(Board().fen(), sans, "*", {"White": "A", "Black": "B"})
        self.assertIn('[White "A"]', pgn)
        self.assertIn("1. e4 e5 2. Nf3 *", pgn)
        black_first = export_pgn("4k3/8/8/8/8/8/8/R3K3 b - - 0 10", ["Kd7", "Ra7+"], "*")
        self.assertIn('[FEN "4k3/8/8/8/8/8/8/R3K3 b - - 0 10"]', black_first)
        self.assertIn("10... Kd7 11. Ra7+", black_first)


class BasicContractPythonBackend(PythonBackend, BasicContractTest):
    pass


class TacticsPythonBackend(PythonBackend, TacticsTest):
    pass


class StoppingPythonBackend(PythonBackend, StoppingTest):
    pass


class PlayGamePythonBackend(PythonBackend, PlayGameTest):
    def test_backend_is_python(self):
        self.assertEqual(AlphaBetaPlayer().backend, "python")
        self.assertEqual(MinimaxPlayer().backend, "python")


if __name__ == "__main__":
    unittest.main()
