# Python Chess

A chess game in Python (standard library only) with a simple Tkinter GUI.
It supports human vs human, human vs computer and computer vs computer, with four
computer algorithms. An optional C engine, compiled automatically with gcc the first
time it is needed, runs the Minimax and Alpha-Beta searches roughly 75 to 200 times
faster than pure Python, on all CPU cores. Without a compiler everything runs in pure Python.

![The GUI: White (human) has selected the bishop on b5, dots mark its legal moves; Black's Alpha-Beta reply searched 12 plies in 0.38 s](docs/images/gui-play.png)

## Quick start

Requires Python 3.8+ (developed and tested on 3.15) with Tkinter, which comes with the
standard Windows installer. The C engine also needs a C compiler on the `PATH` (`gcc`,
`cc` or `clang`, or the one named by `CC`); on Windows, MSYS2's UCRT64 gcc works. Nothing
needs installing with pip.

```
python chess_gui.py                             # play in the GUI
python play_match.py alphabeta greedy -v        # watch a game in the terminal
python play_match.py alphabeta:8 minimax:3 --games 4 --time 0.5   # a 4-game match
python benchmark.py                             # search speed: pure Python vs the C engine
python -m chess_engine.native                   # rebuild and check the C engine
python -m unittest -v                           # tests (about 7 s)
```

## GUI

```
python chess_gui.py
```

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
- Under each computer move the panel shows the depth reached, positions searched, time,
  evaluation and whether the C engine or Python did the work.

Draws by threefold repetition and the 50-move rule are applied automatically (no claim needed).

![Computer vs computer: Alpha-Beta (White) has just mated Greedy with Bf6#; the mated king is shown in red](docs/images/gui-mate.png)

## Command-line games

`play_match.py` plays computer-vs-computer games in the terminal, with no window.

```
python play_match.py PLAYER1 PLAYER2 [options]
```

A player is `random`, `greedy`, `minimax[:depth]` or `alphabeta[:depth]`, for example
`alphabeta:8` or `minimax:3`. Without a depth the default is used (Alpha-Beta 12 with the C
engine, 5 in Python; Minimax 4 with the C engine, 3 in Python). Player 1 is White in the
first game.

| Option | What it does | Default |
|---|---|---|
| `--games N` | Play N games; the players swap colours every game | 1 |
| `--time SEC` | Time limit per move for Alpha-Beta, in seconds | 5 |
| `--max-plies N` | Call the game a draw after N half-moves | 400 |
| `--fen FEN` | Start from this position instead of the usual one | start position |
| `--seed S` | Random seed: the same games on every run (Alpha-Beta then uses one thread) | random |
| `--pgn FILE` | Append the games to a PGN file | none |
| `--backend B` | `auto`, `native` (C engine) or `python` | `auto` |
| `--threads N` | Threads per C-engine search | all cores (1 with `--seed`) |
| `-v`, `--verbose` | Print every move with depth, positions searched, time and evaluation | off |

In verbose mode `eval` is the score from the point of view of the side that moved, in pawns
(`+0.40`), or `#2` for "mate in 2".

### Examples

A single game, with the result only:

```
$ python play_match.py alphabeta greedy
Alpha-Beta (depth 12, 5s): C engine, 4 threads
Game 1: Alpha-Beta (depth 12, 5s) (W) vs Greedy (B): 1-0 by checkmate after 45 plies [38.1s]

Final score:
  Alpha-Beta (depth 12, 5s)                1 / 1
  Greedy                                   0 / 1
```

Every move, with what each engine found (`-v`), stopping after 10 plies:

```
$ python play_match.py alphabeta:10 minimax:4 --time 0.5 --max-plies 10 -v
Alpha-Beta (depth 10, 0.5s): C engine, 4 threads
Minimax (depth 4): C engine, 4 threads
    1. White e4        (depth 10, 978,016 nodes, 0.06s, eval +0.20)
    2. Black Nc6       (depth 4, 419,165 nodes, 0.01s, eval -0.70)
    3. White d4        (depth 10, 1,457,161 nodes, 0.10s, eval +0.25)
    4. Black e6        (depth 4, 765,642 nodes, 0.01s, eval -0.65)
    5. White d5        (depth 10, 2,567,419 nodes, 0.13s, eval +0.40)
    6. Black exd5      (depth 4, 1,679,738 nodes, 0.03s, eval -0.35)
    7. White exd5      (depth 10, 1,453,125 nodes, 0.09s, eval +0.30)
    8. Black Bb4+      (depth 4, 1,282,672 nodes, 0.03s, eval -0.45)
    9. White c3        (depth 10, 1,676,119 nodes, 0.16s, eval +1.66)
   10. Black Bc5       (depth 4, 1,456,733 nodes, 0.03s, eval -2.65)
Game 1: Alpha-Beta (depth 10, 0.5s) (W) vs Minimax (depth 4) (B): 1/2-1/2 by move limit after 10 plies [0.7s]
```

A two-game match, saving the games to a PGN file you can open in any chess program:

```
$ python play_match.py alphabeta:8 minimax:3 --games 2 --time 0.2 --pgn games.pgn
Alpha-Beta (depth 8, 0.2s): C engine, 4 threads
Minimax (depth 3): C engine, 4 threads
Game 1: Alpha-Beta (depth 8, 0.2s) (W) vs Minimax (depth 3) (B): 1-0 by checkmate after 53 plies [0.9s]
Game 2: Minimax (depth 3) (W) vs Alpha-Beta (depth 8, 0.2s) (B): 0-1 by checkmate after 54 plies [0.8s]

Final score:
  Alpha-Beta (depth 8, 0.2s)               2 / 2
  Minimax (depth 3)                        0 / 2
```

```
[Event "play_match game 1"]
[Site "Python Chess"]
[Date "2026.12.20"]
[Round "-"]
[White "Alpha-Beta (depth 8, 0.2s)"]
[Black "Minimax (depth 3)"]
[Result "1-0"]
[Termination "checkmate"]

1. e4 Nf6 2. e5 Ne4 3. d3 Nc5 4. d4 Ne6 5. f4 Nc6 6. d5 Nxf4 7. Bxf4 Nb4 8. a3
g5 9. Bxg5 Rg8 10. Nf3 Nxd5 11. Qxd5 c6 12. Qd3 Qa5+ 13. Bd2 Qc7 14. Qxh7 Rg7
...
```

A puzzle from a FEN position (mate in two with the rooks):

```
$ python play_match.py alphabeta greedy --fen "7k/8/8/8/8/8/R7/1R4K1 w - - 0 1" -v
Alpha-Beta (depth 12, 5s): C engine, 4 threads
    1. White Rb7       (depth 3, 6,533 nodes, 0.00s, eval #2)
    2. Black Kg8       (depth 1, 1 nodes, 0.00s, eval -10.05)
    3. White Ra8#      (depth 1, 71 nodes, 0.00s, eval #1)
Game 1: Alpha-Beta (depth 12, 5s) (W) vs Greedy (B): 1-0 by checkmate after 3 plies [0.0s]
```

The same game on every run, in pure Python (`--seed` makes it repeatable, `--backend python`
skips the C engine):

```
$ python play_match.py alphabeta minimax:3 --backend python --seed 1 --max-plies 6 -v
Alpha-Beta (depth 5, 5s): Python
Minimax (depth 3): Python
    1. White Nc3       (depth 5, 7,149 nodes, 0.14s, eval +0.40)
    2. Black Nc6       (depth 3, 10,215 nodes, 0.08s, eval +0.00)
    3. White Nf3       (depth 5, 8,644 nodes, 0.17s, eval +0.20)
    4. Black d5        (depth 3, 13,116 nodes, 0.12s, eval +0.20)
    5. White e3        (depth 5, 23,725 nodes, 0.56s, eval +0.20)
    6. Black Bg4       (depth 3, 28,050 nodes, 0.28s, eval +2.05)
Game 1: Alpha-Beta (depth 5, 5s) (W) vs Minimax (depth 3) (B): 1/2-1/2 by move limit after 6 plies [1.4s]
```

More ideas:

```
python play_match.py random random --games 100                  # how often do random players mate?
python play_match.py alphabeta:6 alphabeta:4 --games 10 --time 1   # does depth pay off?
python play_match.py minimax:3 greedy --games 20 --seed 7 --pgn minimax_vs_greedy.pgn
python play_match.py alphabeta alphabeta --threads 1 --time 2   # single-threaded C engine
```

### Play against the computer in a terminal

The engine has no UI code, so a text game is a few lines. Save this as `console_game.py`
next to `chess_engine/` and run `python console_game.py`. You play White and type moves in
standard notation (`e4`, `Nf3`, `exd5`, `O-O`, `e8=Q`):

```python
from chess_engine import WHITE, Board, create_player

board = Board()
computer = create_player("Alpha-Beta", time_limit=2)  # plays Black
while board.outcome() is None:
    if board.turn == WHITE:
        print(board, "\n")
        try:
            board.push_san(input("Your move (e.g. e4, Nf3, O-O): "))
        except ValueError:
            print("Not a legal move, try again.")
    else:
        reply = computer.search(board)
        print("Computer plays", board.san(reply.move))
        board.push(reply.move)
print(board, "\n")
print(board.outcome().describe())
```

```
Your move (e.g. e4, Nf3, O-O): e4
Computer plays e5
8 r n b q k b n r
7 p p p p . p p p
6 . . . . . . . .
5 . . . . p . . .
4 . . . . P . . .
3 . . . . . . . .
2 P P P P . P P P
1 R N B Q K B N R
  a b c d e f g h

Your move (e.g. e4, Nf3, O-O): Ke3
Not a legal move, try again.
```

### Scripting

Any front end (GUI, console, tests, a bot) uses the engine the same way:

```python
from chess_engine import Board, create_player, play_game

board = Board()                       # or Board("<FEN>")
board.push_san("e4")                  # also push_uci("e7e5") or push(Move(...))
ai = create_player("Alpha-Beta", depth=8, time_limit=2)
result = ai.search(board)             # SearchResult(move, score, depth, nodes, elapsed)
board.push(result.move)
print(board.outcome())                # None while the game is still going

# A whole game without a UI, as PGN:
record = play_game(create_player("Alpha-Beta", time_limit=0.5), create_player("Greedy"))
print(record.result, record.outcome.termination)
print(record.pgn())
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
The charts are drawn by `docs/make_charts.py` from the numbers in the tables below.

### Original code vs now

![How much faster than the original code: pure Python now 3.2x (Alpha-Beta) and 1.8x (Minimax); C engine on 1 thread 168x and 162x; C engine on 4 threads 253x and 389x](docs/images/speedup.svg)

The original code is commit `77d26b6`. Each column was run back to back, three rounds;
the table shows the fastest round (the rounds were within 5% of each other). The C engine on
one thread is the fastest of five runs. Times are totals for the five positions.

| Search | Original code | Pure Python now | C engine, 1 thread | C engine, 4 threads |
|---|---|---|---|---|
| Alpha-Beta, depth 5 | 6.0 | 1.85 | 0.036 | 0.024 |
| Minimax, depth 3 | 2.5 | 1.35 | 0.015 | 0.006 |

Speed-ups:

| Search | Pure Python now vs original | C, 1 thread vs Python now | C, 4 threads vs Python now | C, 1 thread vs original | C, 4 threads vs original |
|---|---|---|---|---|---|
| Alpha-Beta, depth 5 | 3.2x | 52x | 78x | 168x | 253x |
| Minimax, depth 3 | 1.8x | 88x | 211x | 162x | 389x |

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

![Alpha-Beta speed-up over one thread at depth 11: 1.65x on 2 threads and 2.29x on 4, against 4x for perfect scaling](docs/images/threads.svg)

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

## Tests

```
python -m unittest -v                  # everything, about 7 s
python -m unittest tests.test_native   # only the C engine checks
```

The player tests run twice, with the default back end and in pure Python. To run the whole
suite with the C engine switched off, set `CHESS_ENGINE_BACKEND=python` first
(`$env:CHESS_ENGINE_BACKEND="python"` in PowerShell, `set CHESS_ENGINE_BACKEND=python` in
cmd). The C engine tests are skipped when the engine cannot be built.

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
| `play_match.py` | Command-line runner for computer-vs-computer games and matches |
| `benchmark.py` | Times the search algorithms on fixed positions, on either back end |
| `docs/` | README images: GUI screenshots and benchmark charts (`make_charts.py` redraws the charts) |
| `tests/` | Unit tests for the rules (including perft against reference counts), the evaluation, the players (on both back ends) and the C engine |
