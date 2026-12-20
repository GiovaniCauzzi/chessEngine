"""Run computer-vs-computer matches from the command line (no GUI).

Examples::

    python play_match.py alphabeta:3 greedy
    python play_match.py minimax:2 alphabeta:4 --games 4 --time 2 --verbose
    python play_match.py random random --games 20 --seed 1 --pgn games.pgn

Player spec: ``random``, ``greedy``, ``minimax[:depth]``, ``alphabeta[:depth]``.
With ``--games`` > 1 the players swap colours every game.  Minimax and
Alpha-Beta use the C engine when it is available (``--backend python`` to
force pure Python).
"""

from __future__ import annotations

import argparse
import sys
import time

from chess_engine import Board, format_score, play_game, player_from_spec


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("player1", help="spec of the first player (White in game 1)")
    parser.add_argument("player2", help="spec of the second player")
    parser.add_argument("--games", type=int, default=1)
    parser.add_argument("--time", type=float, default=None,
                        help="time limit per move for alpha-beta (seconds)")
    parser.add_argument("--max-plies", type=int, default=400,
                        help="adjudicate a draw after this many half-moves")
    parser.add_argument("--fen", default=None, help="starting position")
    parser.add_argument("--seed", type=int, default=None, help="random seed")
    parser.add_argument("--pgn", default=None, help="append the games to this PGN file")
    parser.add_argument("--backend", choices=["auto", "native", "python"], default="auto",
                        help="C engine or pure Python (default: C engine if available)")
    parser.add_argument("--threads", type=int, default=None,
                        help="threads per C search (default: all cores; 1 with --seed)")
    parser.add_argument("--verbose", "-v", action="store_true", help="print every move")
    args = parser.parse_args(argv)

    seed = args.seed
    p1 = player_from_spec(args.player1, args.time, seed, args.threads, args.backend)
    p2 = player_from_spec(args.player2, args.time, None if seed is None else seed + 1,
                          args.threads, args.backend)
    for player in (p1, p2):
        if player.uses_depth:
            print(f"{player.label}: {player.engine_info}")
    start = Board(args.fen) if args.fen else Board()
    points = {p1.label: 0.0, p2.label: 0.0}
    if p1.label == p2.label:  # same settings on both sides
        p1_name, p2_name = p1.label + " #1", p2.label + " #2"
        points = {p1_name: 0.0, p2_name: 0.0}
    else:
        p1_name, p2_name = p1.label, p2.label

    for game in range(1, args.games + 1):
        swap = game % 2 == 0
        white, black = (p2, p1) if swap else (p1, p2)
        white_name, black_name = (p2_name, p1_name) if swap else (p1_name, p2_name)

        def on_move(board, move, san, result):
            if args.verbose:
                mover = "Black" if board.turn == "w" else "White"
                extra = ""
                if result.depth:
                    extra = (f"  (depth {result.depth}, {result.nodes:,} nodes, "
                             f"{result.elapsed:.2f}s, eval {format_score(result.score)})")
                print(f"  {len(board.move_stack):3}. {mover:5} {san:8}{extra}")

        t0 = time.perf_counter()
        record = play_game(white, black, start, args.max_plies, on_move)
        elapsed = time.perf_counter() - t0
        if record.result == "1-0":
            points[white_name] += 1
        elif record.result == "0-1":
            points[black_name] += 1
        else:
            points[white_name] += 0.5
            points[black_name] += 0.5
        print(f"Game {game}: {white_name} (W) vs {black_name} (B): {record.result} "
              f"by {record.outcome.termination} after {len(record.moves)} plies "
              f"[{elapsed:.1f}s]")
        if args.pgn:
            record = record._replace(white=white_name, black=black_name)
            with open(args.pgn, "a", encoding="utf-8") as fh:
                fh.write(record.pgn(event=f"play_match game {game}") + "\n")

    print("\nFinal score:")
    for name, score in points.items():
        print(f"  {name:40} {score:g} / {args.games}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
