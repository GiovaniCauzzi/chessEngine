# Python Chess

A chess game in pure Python (standard library only) with a simple Tkinter GUI.
It supports human vs human, human vs computer and computer vs computer, with four
computer algorithms.

```
python chess_gui.py                     # the GUI
python play_match.py alphabeta:4 minimax:2 --games 4 -v   # headless matches
python -m unittest -v                   # tests (about 3 s)
```

Requires Python 3.8+ (developed and tested on 3.15) with Tkinter, which comes with the
standard Windows installer.

## Layout

| Path | What it is |
|---|---|
| `chess_engine/board.py` | Rules only: board, legal moves (castling, en passant, promotion), check/mate/stalemate, 50-move rule, threefold repetition, insufficient material, FEN, SAN, Zobrist hashing, `perft` |
| `chess_engine/evaluation.py` | Static evaluation: material + piece-square tables, king table tapered by game phase |
| `chess_engine/players.py` | Computer players and the `create_player` / `player_from_spec` factory |
| `chess_engine/match.py` | `play_game()` to run a full game with no UI, plus PGN export |
| `chess_gui.py` | Tkinter UI. It only uses the public API of `chess_engine` |
| `play_match.py` | Command-line runner for computer-vs-computer matches |
| `tests/` | Unit tests for the rules (including perft against reference counts) and for the players |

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
| Minimax | Textbook minimax with **no pruning**, exactly *N* plies, user-settable depth | Depth 3 under 1 s, depth 4 about 10 s, depth 5 several minutes |
| Alpha-Beta | Negamax + alpha-beta, iterative deepening, transposition table, move ordering (MVV-LVA, killers, history), check extension, quiescence search; stops at the depth **or** the time limit | Depth 5 in about 1-2 s; the strongest of the four |

Timings were measured with Python 3.15 on the development PC; older Python versions are slower.
Equally good moves are chosen at random, so computer-vs-computer games vary. Pass
`seed=` to get the same games every time.

## GUI

- Pick **Human** or an algorithm for each side, with its depth. You can change this mid-game,
  for example to let the computer finish a game you started.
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
                     [--fen FEN] [--seed S] [--pgn FILE] [-v]
```

Player specs: `random`, `greedy`, `minimax[:depth]`, `alphabeta[:depth]`. Colours swap every game.
