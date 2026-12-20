"""Tests for the rules engine (no UI, no AI)."""

import random
import unittest

from chess_engine import BLACK, STARTING_FEN, WHITE, Board, Move, parse_square, perft

# Reference perft counts from https://www.chessprogramming.org/Perft_Results
PERFT_CASES = [
    ("start", STARTING_FEN, [20, 400, 8902]),
    ("kiwipete", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
     [48, 2039]),
    ("position 3", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", [14, 191, 2812]),
    ("position 4", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
     [6, 264, 9467]),
    ("position 5", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", [44, 1486]),
    ("position 6",
     "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
     [46, 2079]),
]


class PerftTest(unittest.TestCase):
    def test_perft(self):
        for name, fen, expected in PERFT_CASES:
            board = Board(fen)
            for depth, count in enumerate(expected, start=1):
                with self.subTest(position=name, depth=depth):
                    self.assertEqual(perft(board, depth), count)
            self.assertEqual(board.fen(), Board(fen).fen(), "perft must not change the board")


class FenTest(unittest.TestCase):
    def test_round_trip(self):
        for _, fen, _ in PERFT_CASES:
            with self.subTest(fen=fen):
                self.assertEqual(Board(fen).fen(), fen)

    def test_four_field_fen(self):
        self.assertEqual(Board("8/8/8/8/8/8/8/K6k w - -").fen(), "8/8/8/8/8/8/8/K6k w - - 0 1")

    def test_invalid_fen(self):
        for bad in ["", "8/8/8/8/8/8/8/8 w - - 0 1",          # no kings
                    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP w KQkq - 0 1",  # 7 ranks
                    "rnbqkbnr/pppppppp/9/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR x KQkq - 0 1",
                    "P3k3/8/8/8/8/8/8/4K3 w - - 0 1"]:  # pawn on last rank
            with self.subTest(fen=bad):
                with self.assertRaises(ValueError):
                    Board(bad)

    def test_inconsistent_castling_rights_are_dropped(self):
        board = Board("4k3/8/8/8/8/8/8/4K3 w KQkq - 0 1")
        self.assertEqual(board.castling, "")


class MakeUnmakeTest(unittest.TestCase):
    def test_push_pop_restores_everything(self):
        rng = random.Random(42)
        for _, fen, _ in PERFT_CASES:
            board = Board(fen)
            snapshots = []
            for _ in range(60):
                moves = board.legal_moves()
                if not moves:
                    break
                snapshots.append((board.fen(), board.hash))
                board.push(rng.choice(moves))
                self.assertEqual(board.hash, board._compute_hash(), "incremental hash drifted")
            while snapshots:
                board.pop()
                fen_before, hash_before = snapshots.pop()
                self.assertEqual(board.fen(), fen_before)
                self.assertEqual(board.hash, hash_before)

    def test_null_move(self):
        board = Board()
        board.push_san("e4")
        board.push_san("Nf6")
        board.push_san("e5")
        board.push_san("d5")          # en passant is possible now
        before = (board.fen(), board.hash, board.repetition_count(), list(board.move_stack))
        board.push_null()
        self.assertEqual(board.turn, BLACK)
        self.assertIsNone(board.ep_square)
        self.assertEqual(board.hash, board._compute_hash())
        self.assertEqual(board.halfmove_clock, 0)
        board.pop_null()
        self.assertEqual((board.fen(), board.hash, board.repetition_count(),
                          list(board.move_stack)), before)

    def test_copy_is_independent(self):
        board = Board()
        clone = board.copy()
        clone.push_uci("e2e4")
        self.assertEqual(board.fen(), STARTING_FEN)
        clone.pop()
        self.assertEqual(clone.fen(), STARTING_FEN)


class SpecialMovesTest(unittest.TestCase):
    def test_castling_moves_rook(self):
        board = Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        board.push_uci("e1g1")
        self.assertEqual(board.piece_at(parse_square("f1")), "R")
        self.assertIsNone(board.piece_at(parse_square("h1")))
        self.assertEqual(board.castling, "kq")
        board.push_uci("e8c8")
        self.assertEqual(board.piece_at(parse_square("d8")), "r")
        self.assertIsNone(board.piece_at(parse_square("a8")))
        self.assertEqual(board.castling, "")

    def test_cannot_castle_through_or_out_of_check(self):
        # Black rook on f8 attacks f1: no short castling; long is fine.
        board = Board("4kr2/8/8/8/8/8/8/R3K2R w KQ - 0 1")
        moves = {m.uci() for m in board.legal_moves()}
        self.assertNotIn("e1g1", moves)
        self.assertIn("e1c1", moves)
        # In check: no castling at all.
        board = Board("4k3/8/8/8/8/8/8/R3K2r w Q - 0 1")
        self.assertNotIn("e1c1", {m.uci() for m in board.legal_moves()})

    def test_castling_rights_lost_when_rook_captured(self):
        board = Board("r3k2r/8/8/8/8/8/6b1/R3K2R b KQkq - 0 1")
        board.push_uci("g2h1")
        self.assertEqual(board.castling, "Qkq")

    def test_en_passant(self):
        board = Board("4k3/3p4/8/4P3/8/8/8/4K3 b - - 0 1")
        board.push_uci("d7d5")
        self.assertEqual(board.ep_square, parse_square("d6"))
        board.push_uci("e5d6")
        self.assertIsNone(board.piece_at(parse_square("d5")), "captured pawn must be removed")
        self.assertEqual(board.piece_at(parse_square("d6")), "P")
        board.pop()
        self.assertEqual(board.piece_at(parse_square("d5")), "p")

    def test_en_passant_only_immediately(self):
        board = Board("4k3/3p4/8/4P3/8/8/8/K7 b - - 0 1")
        board.push_uci("d7d5")
        board.push_uci("a1a2")
        board.push_uci("e8e7")
        self.assertNotIn("e5d6", {m.uci() for m in board.legal_moves()})

    def test_en_passant_that_exposes_king_is_illegal(self):
        board = Board("8/8/8/K2pP2r/8/8/8/7k w - d6 0 1")
        self.assertNotIn("e5d6", {m.uci() for m in board.legal_moves()})

    def test_promotion(self):
        board = Board("8/4P3/8/8/8/8/8/k3K3 w - - 0 1")
        promos = sorted(m.promotion for m in board.legal_moves() if m.from_sq == parse_square("e7"))
        self.assertEqual(promos, ["b", "n", "q", "r"])
        board.push(Move.from_uci("e7e8n"))
        self.assertEqual(board.piece_at(parse_square("e8")), "N")
        board.pop()
        self.assertEqual(board.piece_at(parse_square("e7")), "P")

    def test_pinned_piece_cannot_move(self):
        board = Board("4k3/4r3/8/8/8/8/4B3/4K3 w - - 0 1")
        self.assertFalse(any(m.from_sq == parse_square("e2") for m in board.legal_moves()))


class GameEndTest(unittest.TestCase):
    def test_fools_mate(self):
        board = Board()
        for san in ["f3", "e5", "g4"]:
            board.push_san(san)
        self.assertEqual(board.san(board.parse_san("Qh4")), "Qh4#")
        board.push_san("Qh4")
        self.assertTrue(board.is_checkmate())
        outcome = board.outcome()
        self.assertEqual(outcome.termination, "checkmate")
        self.assertEqual(outcome.winner, BLACK)
        self.assertEqual(outcome.result, "0-1")

    def test_stalemate(self):
        board = Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
        self.assertTrue(board.is_stalemate())
        self.assertEqual(board.outcome().termination, "stalemate")
        self.assertIsNone(board.outcome().winner)

    def test_insufficient_material(self):
        cases = {
            "4k3/8/8/8/8/8/8/4K3 w - - 0 1": True,          # K v K
            "4k3/8/8/8/8/8/8/2B1K3 w - - 0 1": True,        # K+B v K
            "4k3/8/8/8/8/8/8/1N2K3 w - - 0 1": True,        # K+N v K
            "2b1k3/8/8/8/8/8/8/2B1K3 w - - 0 1": False,     # bishops on different colours
            "3bk3/8/8/8/8/8/8/2B1K3 w - - 0 1": True,       # bishops on the same colour
            "4k3/8/8/8/8/8/8/1NN1K3 w - - 0 1": False,      # K+N+N v K
            "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1": False,       # pawn
        }
        for fen, expected in cases.items():
            with self.subTest(fen=fen):
                self.assertEqual(Board(fen).is_insufficient_material(), expected)

    def test_threefold_repetition(self):
        board = Board()
        for _ in range(2):
            for san in ["Nf3", "Nf6", "Ng1", "Ng8"]:
                self.assertIsNone(board.outcome())
                board.push_san(san)
        self.assertEqual(board.repetition_count(), 3)
        self.assertEqual(board.outcome().termination, "threefold repetition")

    def test_fifty_move_rule(self):
        board = Board("4k3/8/8/8/8/8/8/R3K3 w - - 99 80")
        self.assertIsNone(board.outcome())
        board.push_uci("a1a2")
        self.assertEqual(board.outcome().termination, "fifty-move rule")

    def test_ongoing(self):
        self.assertIsNone(Board().outcome())


class NotationTest(unittest.TestCase):
    def test_uci(self):
        self.assertEqual(Move.from_uci("e7e8q"), Move(parse_square("e7"), parse_square("e8"), "q"))
        self.assertEqual(Move.from_uci("g1f3").uci(), "g1f3")
        with self.assertRaises(ValueError):
            Move.from_uci("e9e4")

    def test_san_basics(self):
        board = Board()
        self.assertEqual(board.san(Move.from_uci("e2e4")), "e4")
        self.assertEqual(board.san(Move.from_uci("g1f3")), "Nf3")

    def test_san_castling_and_promotion(self):
        board = Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        self.assertEqual(board.san(Move.from_uci("e1g1")), "O-O")
        self.assertEqual(board.san(Move.from_uci("e1c1")), "O-O-O")
        board = Board("3k4/4P3/8/8/8/8/8/4K3 w - - 0 1")
        self.assertEqual(board.san(Move.from_uci("e7e8q")), "e8=Q+")

    def test_san_disambiguation(self):
        board = Board("4k3/8/8/8/8/5N2/8/1N2K3 w - - 0 1")
        self.assertEqual(board.san(Move.from_uci("b1d2")), "Nbd2")
        self.assertEqual(board.san(Move.from_uci("f3d2")), "Nfd2")
        board = Board("4k3/8/8/R7/8/8/8/R3K3 w - - 0 1")
        self.assertEqual(board.san(Move.from_uci("a1a3")), "R1a3")
        self.assertEqual(board.san(Move.from_uci("a5a3")), "R5a3")

    def test_parse_san_round_trip(self):
        board = Board("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1")
        for m in board.legal_moves():
            self.assertEqual(board.parse_san(board.san(m)), m)
        self.assertEqual(board.parse_san("0-0"), Move.from_uci("e1g1"))
        with self.assertRaises(ValueError):
            board.parse_san("Qh8")

    def test_turn_and_counters(self):
        board = Board()
        board.push_san("e4")
        self.assertEqual(board.turn, BLACK)
        board.push_san("Nf6")
        self.assertEqual(board.turn, WHITE)
        self.assertEqual(board.fullmove_number, 2)
        self.assertEqual(board.halfmove_clock, 1)


if __name__ == "__main__":
    unittest.main()
