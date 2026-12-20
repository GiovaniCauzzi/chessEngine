# Python Chess

A chess game in Python (standard library only) with a simple Tkinter GUI.
It supports human vs human, human vs computer and computer vs computer, with four
computer algorithms. An optional C engine, compiled automatically with gcc the first
time it is needed, runs the Minimax and Alpha-Beta searches roughly 75 to 200 times
faster than pure Python, on all CPU cores. Without a compiler everything runs in pure Python.

```
python chess_gui.py                     # the GUI
python play_match.py alphabeta:4 minimax:2 --games 4 -v   # headless matches
python benchmark.py                     # search speed: pure Python vs the C engine
python -m chess_engine.native           # rebuild and check the C engine
python -m unittest -v                   # tests (about 7 s)
```

Requires Python 3.8+ (developed and tested on 3.15) with Tkinter, which comes with the
standard Windows installer. The C engine also needs a C compiler on the `PATH` (`gcc`,
`cc` or `clang`, or the one named by `CC`); on Windows, MSYS2's UCRT64 gcc works.

## Layout

| Path | What it is |
|---|---|
| `chess_engine/board.py` | Rules only: board, legal moves (castling, en passant, promotion), check/mate/stalemate, 50-move rule, threefold repetition, insufficient material, FEN, SAN, Zobrist hashing, `perft` |
| `chess_engine/evaluation.py` | Static evaluation: material + piece-square tables, king table tapered by game phase |
| `chess_engine/players.py` | Computer players and the `create_player` / `player_from_spec` factory |
| `chess_engine/native.py` | Builds and loads the C engine with `ctypes`; falls back to Python if it cannot |
| `chess_engine/_native/engine.c` | The C engine: bitboard move generation, the same evaluation and search algorithms, multi-threaded |
| `chess_engine/match.py` | `play_game()` to run a full game with no UI, plus PGN export |
| `chess_gui.py` | Tkinter UI. It only uses the public API of `chess_engine` |
| `play_match.py` | Command-line runner for computer-vs-computer matches |
| `benchmark.py` | Times the search algorithms on fixed positions, on either back end |
| `tests/` | Unit tests for the rules (including perft against reference counts), the evaluation, the players (on both back ends) and the C engine |

The engine has no UI code. Any front end (GUI, console, tests, a bot) uses it the same way:

```python
from chess_engine import Board, create_player

board = Board()                       # or Board("<FEN>")
board.push_san("e4")                  # also push_uci("e7e5") or push(Move(...))
ai = create_player("Alpha-Beta", depth=4, time_limit=2)
result = ai.search(board)             # SearchResult(move, score, depth, nodes, elapsed)
board.push(result.move)
print(board.outcome())                # None while the game is still going
```

## Computer players

Depth is counted in **plies** (one side's move). Depth 4 = two moves for each side.

| Algorithm | How it works | Strength / speed |
|---|---|---|
| Random | Any legal move | Useful as a baseline |
| Greedy | Looks one ply ahead and takes the best immediate gain; ignores the reply | Grabs material, hangs pieces |
| Minimax | Textbook minimax with **no pruning**, exactly *N* plies, user-settable depth | Python: depth 3 under 1 s, depth 4 up to ~30 s. C: depth 4 under 0.1 s, depth 5 up to ~4 s |
| Alpha-Beta | Negamax + alpha-beta, iterative deepening, principal variation search, null-move pruning, late move reductions, transposition table, move ordering (MVV-LVA, killers, history), check extension, quiescence search; stops at the depth **or** the time limit | Python: depth 5 in under 1 s on average (default depth 5). C: depth 10 in about 0.2 s, depth 12 in about 1 s on average (default depth 12); the strongest of the four |

Timings were measured with Python 3.15 on the development PC (see [Speed](#speed)); older
Python versions are slower. Equally good moves are chosen at random, so computer-vs-computer
games vary. Pass `seed=` to get the same games every time.

## Speed

All results were measured on the development PC: Intel Core i5-7300HQ (4 cores, 4 threads),
Windows 10, Python 3.15.3, gcc 16.2 (MSYS2 UCRT64), with the machine otherwise idle.
`benchmark.py` searches five positions (the start position, an Italian opening, "Kiwipete",
a middlegame and a rook endgame) at a fixed depth with no time limit. Times are in seconds.

### Original code vs now

The original code is commit `77d26b6`. Each column was run back to back, three rounds;
the table shows the fastest round (the rounds were within 5% of each other). The C engine on
one thread is the fastest of five runs. Times are totals for the five positions.

| Search | Original code | Pure Python now | C engine, 1 thread | C engine, 4 threads |
|---|---|---|---|---|
| Alpha-Beta, depth 5 | 6.0 | 1.85 | 0.036 | 0.024 |
| Minimax, depth 3 | 2.5 | 1.35 | 0.015 | 0.006 |

Speed-ups:

| Search | Pure Python now vs original | C, 1 thread vs Python now | C, 4 threads vs Python now | C, 4 threads vs original |
|---|---|---|---|---|
| Alpha-Beta, depth 5 | 3.2x | 52x | 78x | 253x |
| Minimax, depth 3 | 1.8x | 88x | 211x | 389x |

At depth 5 the Python alpha-beta now visits 130,362 positions instead of 434,910 (70% fewer).
Minimax visits exactly the same positions as before (236,374) and gets the same scores; it
is only faster.

### Per position

One run of `python benchmark.py -v` (depth 5 / 3, both back ends) and of
`python benchmark.py alphabeta:10 alphabeta:12 minimax:4 minimax:5 --backend native -v`.
"C" means the C engine with 4 threads.

| Search | Start | Italian | Kiwipete | Middlegame | Endgame | Total | Positions/s |
|---|---|---|---|---|---|---|---|
| Alpha-Beta 5, Python | 0.092 | 0.240 | 1.142 | 0.318 | 0.070 | 1.863 | 70,000 |
| Alpha-Beta 5, C | 0.002 | 0.005 | 0.013 | 0.005 | 0.002 | 0.027 | 10.8 M |
| Alpha-Beta 10, C | 0.065 | 0.206 | 0.471 | 0.271 | 0.017 | 1.031 | 16.6 M |
| Alpha-Beta 12, C | 0.199 | 0.575 | 2.100 | 0.989 | 0.035 | 3.898 | 18.3 M |
| Minimax 3, Python | 0.052 | 0.182 | 0.599 | 0.541 | 0.021 | 1.394 | 170,000 |
| Minimax 3, C | 0.001 | 0.001 | 0.002 | 0.002 | 0.001 | 0.008 | 29 M |
| Minimax 4, C | 0.004 | 0.019 | 0.070 | 0.067 | 0.001 | 0.162 | 59 M |
| Minimax 5, C | 0.080 | 0.587 | 3.625 | 2.738 | 0.015 | 7.045 | 57 M |

With 4 threads the C alpha-beta counts the helper threads' positions too, so it reports
more positions than the Python search at the same depth (287,108 vs 130,362 at depth 5).

### Several cores

Alpha-Beta at depth 11 in the C engine, total for the five positions, five runs per setting:

| Threads | Median | Fastest | Speed-up (median) |
|---|---|---|---|
| 1 | 3.83 | 3.76 | 1.00x |
| 2 | 2.33 | 2.28 | 1.65x |
| 4 | 1.67 | 1.54 | 2.29x |

Multi-threaded alpha-beta timings vary from run to run, which is why this uses the median.
Background load matters even more: with another program using the CPU, the same searches
took up to five times longer, so compare results taken on an idle machine.

To repeat these measurements: `python benchmark.py` (add `-v` for one line per position,
`--threads N` to choose the number of threads, `--backend native` or `python` for one back
end only).

### What made the difference

1. **Incremental evaluation** (both back ends). The search keeps running totals of material,
   piece-square score and game phase, updated per move with `evaluation.move_delta`, instead
   of scanning all 64 squares at every node. Same scores, 1.8x faster minimax.
2. **Smarter alpha-beta** (both back ends): principal variation search, null-move pruning and
   late move reductions. At the same depth the search visits 70% fewer positions.
3. **The C engine** (`chess_engine/_native/engine.c`): the same rules, evaluation and
   algorithms with bitboards, 52x (Alpha-Beta) to 88x (Minimax) faster than the Python code
   on a single core.
4. **Several cores** (C engine). Minimax shares out the root moves between threads, so the
   result is the same for any number of threads. Alpha-Beta uses *Lazy SMP*: all threads
   search the same tree and share the transposition table.

A GPU would not help here: alpha-beta is sequential by nature (what it prunes depends on
moves already searched) and each position costs microseconds, less than one round trip to
a graphics card.

### Using the C engine

- It is built the first time a Minimax or Alpha-Beta player is created (1-2 s), into
  `chess_engine/_native/chess_native.dll` (`.so` on Linux, `.dylib` on macOS), and rebuilt
  when `engine.c` changes. `python -m chess_engine.native` forces a rebuild and runs a check.
  The Python side only uses `ctypes`, so no packages need installing.
- Players take `backend="auto"` (default: C if available), `"native"` (error if not) or
  `"python"`. The environment variable `CHESS_ENGINE_BACKEND=python` changes what `auto`
  means. `player.engine_info` says what a player uses; the GUI shows it under each move.
- `threads=N` sets the number of search threads (default: all cores). A seeded Alpha-Beta
  player uses one thread unless told otherwise, because a multi-threaded alpha-beta
  depends on timing; Minimax gives the same answer with any number of threads.
- The Python modules stay the reference implementation. The tests check that the C engine
  gives the same perft counts, the same evaluations and the same minimax results (move,
  score and node count) as Python.

## GUI

- Pick **Human** or an algorithm for each side, with its depth. You can change this mid-game,
  for example to let the computer finish a game you started. The default depths follow the
  back end (Alpha-Beta: 12 with the C engine, 5 in Python).
- Click a piece, then a target square. Dots show legal moves; promotion opens a piece picker.
- **Undo** takes back your last move (and the computer's reply). In computer-vs-computer mode
  it pauses the game.
- **Pause/Resume** stops or restarts the computer. A move delay makes computer-vs-computer
  games easy to watch.
- **Game** menu: load a position from FEN, copy FEN, copy the game as PGN.
- The computer thinks in a background thread, so the window stays responsive. New game, undo
  and setting changes cancel the search.

Draws by threefold repetition and the 50-move rule are applied automatically (no claim needed).

## Match runner

```
python play_match.py PLAYER1 PLAYER2 [--games N] [--time SEC] [--max-plies N]
                     [--fen FEN] [--seed S] [--pgn FILE] [--backend auto|native|python]
                     [--threads N] [-v]
```

Player specs: `random`, `greedy`, `minimax[:depth]`, `alphabeta[:depth]`. Colours swap every game.
