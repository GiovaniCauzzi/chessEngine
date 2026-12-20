"""Measure search speed on a fixed set of positions (no time limit).

Examples::

    python benchmark.py                                   # alphabeta:5 and minimax:3, both back ends
    python benchmark.py alphabeta:10 --backend native     # deeper, C engine only
    python benchmark.py alphabeta:10 --backend native --threads 1
    python benchmark.py minimax:4 --backend native -v     # one line per position

Player spec: ``minimax[:depth]`` or ``alphabeta[:depth]``.
"""

from __future__ import annotations

import argparse
import sys
import time

from chess_engine import Board, native, player_from_spec

POSITIONS = {
    "start": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
    "italian": "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3",
    "kiwipete": "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
    "middlegame": "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
    "endgame": "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
}


def run(spec: str, backend: str, threads, verbose: bool):
    total_nodes, total_time = 0, 0.0
    for name, fen in POSITIONS.items():
        # A fresh player per position, so no transposition table carries over.
        player = player_from_spec(spec, time_limit=0, seed=1, threads=threads, backend=backend)
        board = Board(fen)
        start = time.perf_counter()
        result = player.search(board)
        elapsed = time.perf_counter() - start
        total_nodes += result.nodes
        total_time += elapsed
        if verbose:
            print(f"    {name:11} {board.san(result.move):7} depth {result.depth:2}  "
                  f"{result.nodes:>12,} nodes  {elapsed:8.3f}s")
    rate = total_nodes / total_time if total_time else 0.0
    print(f"  {spec:13} {player.engine_info:22} {total_nodes:>13,} nodes  "
          f"{total_time:8.3f}s  {rate:>12,.0f} nodes/s")
    return total_time


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("specs", nargs="*", default=["alphabeta:5", "minimax:3"],
                        help="players to time (default: alphabeta:5 minimax:3)")
    parser.add_argument("--backend", choices=["both", "python", "native"], default="both")
    parser.add_argument("--threads", type=int, default=None,
                        help="threads for the C engine (default: all cores)")
    parser.add_argument("--verbose", "-v", action="store_true", help="one line per position")
    args = parser.parse_args(argv)

    backends = ["python", "native"] if args.backend == "both" else [args.backend]
    if "native" in backends and not native.available():
        print(f"C engine not available: {native.unavailable_reason()}")
        if args.backend == "native":
            return 1
        backends.remove("native")

    print(f"{len(POSITIONS)} positions, fixed depth, no time limit\n")
    for spec in args.specs:
        times = {}
        for backend in backends:
            # Seeded players default to one thread; ask for all cores explicitly.
            threads = args.threads or (native.default_threads() if backend == "native" else None)
            times[backend] = run(spec, backend, threads, args.verbose)
        if len(times) == 2 and times["native"] > 0:
            print(f"  -> C engine is {times['python'] / times['native']:,.0f}x faster\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
