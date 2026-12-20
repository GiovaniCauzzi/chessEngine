"""Tests for the static evaluation and its incremental form."""

import random
import unittest

from chess_engine import Board, evaluate, format_score
from chess_engine.evaluation import (MATE_SCORE, evaluate_terms, incremental_terms,
                                     move_delta)


class IncrementalEvaluationTest(unittest.TestCase):
    def test_running_totals_match_full_evaluation(self):
        """Updating (psq, phase) move by move gives the same score as a rescan."""
        rng = random.Random(3)
        # Castling, en passant and promotions all occur in these games.
        for start in [Board().fen(),
                      "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
                      "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1"]:
            for _ in range(20):
                board = Board(start)
                psq, phase = incremental_terms(board)
                for _ in range(120):
                    moves = board.legal_moves()
                    if not moves:
                        break
                    move = rng.choice(moves)
                    d, dp = move_delta(board, move)
                    psq, phase = psq + d, phase + dp
                    board.push(move)
                    self.assertEqual((psq, phase), incremental_terms(board), board.fen())
                    self.assertEqual(evaluate_terms(board, psq, phase), evaluate(board))

    def test_symmetry(self):
        self.assertEqual(evaluate(Board()), 0)
        # Mirrored position (colours swapped) gives the negated score.
        white = Board("r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3")
        black = Board("rnbqkb1r/pppp1ppp/5n2/4p3/4P3/2N5/PPPP1PPP/R1BQKBNR b KQkq - 2 3")
        self.assertEqual(evaluate(white), -evaluate(black))

    def test_format_score(self):
        self.assertEqual(format_score(35), "+0.35")
        self.assertEqual(format_score(MATE_SCORE - 3), "#2")
        self.assertEqual(format_score(-(MATE_SCORE - 2)), "#-1")


if __name__ == "__main__":
    unittest.main()
