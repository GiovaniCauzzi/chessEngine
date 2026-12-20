"""Tests for the C engine (skipped when it cannot be built).

The pure-Python modules are the reference: the C rules, evaluation and
minimax must give exactly the same answers.
"""

import random
import threading
import time
import unittest

from chess_engine import (AlphaBetaPlayer, Board, MinimaxPlayer, evaluate, format_score,
                          native, play_game)

SKIP_REASON = "C engine not available: {}".format(native.unavailable_reason())

# Reference counts from https://www.chessprogramming.org/Perft_Results
DEEP_PERFT = [
    ("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 5, 4865609),
    ("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 4, 4085603),
    ("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 5, 674624),
    ("r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 4, 422333),
    ("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 3, 62379),
    ("r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 3, 89890),
]

MATE_IN_TWO = "7k/8/8/8/8/8/R7/1R4K1 w - - 0 1"


def random_positions(count, seed=1):
    rng = random.Random(seed)
    board = Board()
    for _ in range(count):
        moves = board.legal_moves()
        if not moves or board.halfmove_clock >= 100:
            board = Board()
            continue
        board.push(rng.choice(moves))
        yield board


@unittest.skipUnless(native.available(), SKIP_REASON)
class NativeRulesTest(unittest.TestCase):
    def test_perft(self):
        for fen, depth, expected in DEEP_PERFT:
            with self.subTest(fen=fen, depth=depth):
                self.assertEqual(native.perft(fen, depth), expected)

    def test_evaluation_matches_python(self):
        for board in random_positions(3000):
            self.assertEqual(native.evaluate(board), evaluate(board), board.fen())

    def test_invalid_fen(self):
        with self.assertRaises(native.NativeError):
            native.perft("8/8/8/8/8/8/8/8 w - - 0 1", 1)


@unittest.skipUnless(native.available(), SKIP_REASON)
class NativeSearchTest(unittest.TestCase):
    def test_minimax_matches_python(self):
        """Same move, score and node count as the Python minimax."""
        repetition = Board("r5k1/5ppp/8/8/8/8/5PPP/6K1 w - - 0 1")
        for uci in ["g1h1", "g8h8", "h1g1", "h8g8"]:
            repetition.push_uci(uci)
        cases = [(Board(), 3), (repetition, 3),
                 (Board("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"), 2),
                 (Board("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8"), 2),
                 (Board("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 b - - 0 1"), 3)]
        for board, depth in cases:
            expected = MinimaxPlayer(depth, seed=5, backend="python").search(board)
            for threads in (1, 4):
                with self.subTest(fen=board.fen(), depth=depth, threads=threads):
                    got = MinimaxPlayer(depth, seed=5, threads=threads,
                                        backend="native").search(board)
                    self.assertEqual((got.move, got.score, got.nodes),
                                     (expected.move, expected.score, expected.nodes))

    def test_alphabeta_with_threads_finds_mate(self):
        board = Board(MATE_IN_TWO)
        result = AlphaBetaPlayer(depth=8, time_limit=None, threads=4,
                                 backend="native").search(board)
        self.assertEqual(format_score(result.score), "#2")

    def test_stop_event_cancels_quickly(self):
        stop = threading.Event()
        timer = threading.Timer(0.2, stop.set)
        timer.start()
        try:
            start = time.perf_counter()
            result = AlphaBetaPlayer(depth=40, time_limit=None, threads=2,
                                     backend="native").search(Board(), stop)
            elapsed = time.perf_counter() - start
        finally:
            timer.cancel()
        self.assertLess(elapsed, 1.0)
        self.assertIn(result.move, Board().legal_moves())

    def test_time_limit_with_threads(self):
        start = time.perf_counter()
        result = AlphaBetaPlayer(depth=40, time_limit=0.3, threads=4,
                                 backend="native").search(Board())
        self.assertLess(time.perf_counter() - start, 1.5)
        self.assertGreaterEqual(result.depth, 5)

    def test_thread_defaults(self):
        cores = native.default_threads()
        self.assertEqual(AlphaBetaPlayer(backend="native").threads, cores)
        self.assertEqual(AlphaBetaPlayer(seed=1, backend="native").threads, 1)
        self.assertEqual(AlphaBetaPlayer(seed=1, threads=3, backend="native").threads, 3)
        self.assertEqual(MinimaxPlayer(seed=1, backend="native").threads, cores)
        self.assertEqual(AlphaBetaPlayer(backend="python").threads, 1)

    def test_game_between_threaded_players(self):
        white = AlphaBetaPlayer(depth=20, time_limit=0.02, threads=2, backend="native")
        black = AlphaBetaPlayer(depth=20, time_limit=0.02, threads=2, backend="native")
        record = play_game(white, black, max_plies=24)  # raises on an illegal move
        self.assertEqual(len(record.moves), len(record.san))

    def test_search_does_not_change_board(self):
        board = Board("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1")
        board.push_san("Nxf7")
        before = (board.fen(), list(board.move_stack), board.hash)
        AlphaBetaPlayer(depth=6, time_limit=None, threads=2, backend="native").search(board)
        MinimaxPlayer(depth=2, backend="native").search(board)
        self.assertEqual((board.fen(), list(board.move_stack), board.hash), before)


if __name__ == "__main__":
    unittest.main()
