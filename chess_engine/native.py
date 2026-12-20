"""Optional native (C) back end for the computer players.

``_native/engine.c`` implements the same rules, evaluation and search
algorithms as the pure-Python modules, much faster and on several CPU cores.
It is compiled into a shared library the first time it is needed (with
``gcc``, ``cc`` or ``clang``, or the compiler named by the ``CC`` environment
variable) and loaded with :mod:`ctypes`, so nothing outside the standard
library is needed at run time.  Without a compiler everything still works in
pure Python.

Choosing the back end:

* players take ``backend="auto"`` (the default), ``"native"`` or ``"python"``;
* the environment variable ``CHESS_ENGINE_BACKEND=python`` (or ``native``)
  changes what ``"auto"`` means;
* ``python -m chess_engine.native`` rebuilds the library and checks it.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import weakref
from typing import List, NamedTuple, Optional, Sequence

from .board import Board, Move
from .evaluation import (KING_EG, KING_MG, MATE_SCORE, MATE_THRESHOLD, MAX_PHASE,
                         PHASE_WEIGHT, PIECE_SQUARE, PIECE_VALUES)

ABI_VERSION = 1          # must match ABI_VERSION in engine.c
MAX_DEPTH = 64           # MAX_PLY in engine.c
MAX_REPLAY = 1000        # moves of history sent for repetition detection
MINIMAX, ALPHABETA = 0, 1

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_native")
SOURCE = os.path.join(_DIR, "engine.c")
if sys.platform == "win32":
    LIBRARY = os.path.join(_DIR, "chess_native.dll")
elif sys.platform == "darwin":
    LIBRARY = os.path.join(_DIR, "libchess_native.dylib")
else:
    LIBRARY = os.path.join(_DIR, "libchess_native.so")

_ERRORS = {
    -1: "invalid FEN",
    -2: "a move in the game history is not legal",
    -3: "game history too long",
    -4: "invalid root move",
    -5: "the C move generator disagrees with board.py",
    -6: "missing transposition table",
    -7: "unknown algorithm",
    -10: "library not initialised",
    -11: "out of memory",
    -12: "could not start the search threads",
}


class NativeError(RuntimeError):
    """The native library is missing, could not be built, or failed."""


class NativeResult(NamedTuple):
    best: int                    # alpha-beta: index of the best root move
    score: int                   # alpha-beta: side to move's view
    depth: int                   # plies completed
    nodes: int
    root_scores: List[int]       # minimax: White's view, per root move
    root_done: List[bool]        # minimax: which root moves finished


_lock = threading.Lock()
_lib = None
_tried = False
_error: Optional[str] = None


# --------------------------------------------------------------------------
# Building and loading
# --------------------------------------------------------------------------

def find_compiler() -> Optional[str]:
    """Path of the C compiler to use, or None."""
    for name in (os.environ.get("CC"), "gcc", "cc", "clang"):
        if name:
            path = shutil.which(name)
            if path:
                return path
    return None


def build() -> str:
    """Compile engine.c into the shared library and return its path."""
    compiler = find_compiler()
    if compiler is None:
        raise NativeError("no C compiler found (install gcc, or set CC)")
    tmp = f"{LIBRARY}.{os.getpid()}.tmp"
    cmd = [compiler, "-O3", "-std=c11", "-Wall", "-Wextra", "-shared", "-o", tmp, SOURCE]
    flags = 0
    if sys.platform == "win32":
        cmd.append("-static-libgcc")       # no MinGW runtime DLLs needed
        flags = 0x08000000                 # CREATE_NO_WINDOW (no console flash in the GUI)
    else:
        cmd[1:1] = ["-fPIC", "-pthread"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    except OSError as exc:
        raise NativeError(f"could not run {compiler}: {exc}") from exc
    if proc.returncode != 0:
        _remove(tmp)
        raise NativeError(f"compiling {SOURCE} failed:\n{proc.stderr.strip()}")
    try:
        os.replace(tmp, LIBRARY)
    except OSError as exc:
        _remove(tmp)
        raise NativeError(f"could not write {LIBRARY} (is it in use?): {exc}") from exc
    return LIBRARY


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _is_stale() -> bool:
    if not os.path.exists(LIBRARY):
        return True
    try:
        return os.path.getmtime(SOURCE) > os.path.getmtime(LIBRARY)
    except OSError:
        return False


def _declare(lib) -> None:
    c_int_p = ctypes.POINTER(ctypes.c_int)
    lib.ce_version.restype = ctypes.c_int
    lib.ce_version.argtypes = []
    lib.ce_init.restype = ctypes.c_int
    lib.ce_init.argtypes = [c_int_p, c_int_p, c_int_p, c_int_p, c_int_p,
                            ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.ce_perft.restype = ctypes.c_longlong
    lib.ce_perft.argtypes = [ctypes.c_char_p, ctypes.c_int]
    lib.ce_evaluate.restype = ctypes.c_int
    lib.ce_evaluate.argtypes = [ctypes.c_char_p, c_int_p]
    lib.ce_tt_new.restype = ctypes.c_void_p
    lib.ce_tt_new.argtypes = [ctypes.c_int]
    lib.ce_tt_clear.restype = None
    lib.ce_tt_clear.argtypes = [ctypes.c_void_p]
    lib.ce_tt_free.restype = None
    lib.ce_tt_free.argtypes = [ctypes.c_void_p]
    lib.ce_search.restype = ctypes.c_int
    lib.ce_search.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,  # fen, history, root moves
        ctypes.c_int, ctypes.c_int, ctypes.c_double,       # algorithm, depth, time limit
        ctypes.c_int, c_int_p, ctypes.c_void_p,            # threads, stop flag, TT
        c_int_p, c_int_p, c_int_p,                         # best, score, depth
        ctypes.POINTER(ctypes.c_longlong), c_int_p, c_int_p,  # nodes, root scores, done
    ]


def _initialise(lib) -> None:
    """Send the evaluation tables of evaluation.py to the C side."""
    order = "PNBRQKpnbrqk"
    ints = lambda values: (ctypes.c_int * len(values))(*values)  # noqa: E731
    psq = [0 if p in "Kk" else PIECE_SQUARE[p][sq] for p in order for sq in range(64)]
    king_mg = KING_MG["K"] + KING_MG["k"]
    king_eg = KING_EG["K"] + KING_EG["k"]
    phase = [PHASE_WEIGHT.get(p, 0) for p in order]
    values = [PIECE_VALUES[p.lower()] for p in order]
    rc = lib.ce_init(ints(psq), ints(king_mg), ints(king_eg), ints(phase), ints(values),
                     MAX_PHASE, MATE_SCORE, MATE_THRESHOLD)
    if rc != 0:
        raise NativeError(f"ce_init failed ({rc})")


def load(rebuild: bool = False):
    """Load the library, building it first if needed.  Raises NativeError."""
    global _lib, _tried, _error
    with _lock:  # other threads wait here while the library is being built
        if _lib is not None and not rebuild:
            return _lib
        if _lib is not None:
            raise NativeError("the library is already loaded; restart Python to rebuild it")
        if _tried and not rebuild:
            raise NativeError(_error)  # an earlier attempt failed; do not retry
        _tried = True
        try:
            if rebuild or _is_stale():
                if find_compiler() is not None or not os.path.exists(LIBRARY):
                    build()
            lib = ctypes.CDLL(LIBRARY)
            _declare(lib)
            version = lib.ce_version()
            if version != ABI_VERSION:
                raise NativeError(f"{LIBRARY} is version {version}, expected {ABI_VERSION}; "
                                  "rebuild it with: python -m chess_engine.native")
            _initialise(lib)
        except (OSError, NativeError) as exc:
            _error = str(exc)
            raise NativeError(_error) from exc
        _lib = lib
        _error = None
        return lib


def available() -> bool:
    """True if the native library is (or can be made) ready to use."""
    if _lib is not None:
        return True
    try:
        load()
    except NativeError:
        return False
    return True


def unavailable_reason() -> Optional[str]:
    """Why the native back end cannot be used (None if it can)."""
    return None if available() else _error


def resolve_backend(requested: Optional[str] = "auto") -> str:
    """Turn ``"auto"``/``"native"``/``"python"`` into the back end to use."""
    requested = (requested or "auto").lower()
    if requested == "auto":
        env = os.environ.get("CHESS_ENGINE_BACKEND", "").lower()
        requested = env if env in ("native", "python") else "auto"
    if requested == "python":
        return "python"
    if requested not in ("auto", "native"):
        raise ValueError(f"unknown backend {requested!r}; use auto, native or python")
    if available():
        return "native"
    if requested == "native":
        raise NativeError(f"native back end unavailable: {_error}")
    return "python"


def default_threads() -> int:
    return max(1, min(os.cpu_count() or 1, 64))


# --------------------------------------------------------------------------
# Wrappers
# --------------------------------------------------------------------------

class TranspositionTable:
    """A transposition table owned by the C side (freed with this object)."""

    def __init__(self, megabytes: int = 32):
        lib = load()
        self._lib = lib
        self.handle = lib.ce_tt_new(int(megabytes))
        if not self.handle:
            raise MemoryError("could not allocate the transposition table")
        self._finalizer = weakref.finalize(self, lib.ce_tt_free, self.handle)

    def clear(self) -> None:
        self._lib.ce_tt_clear(self.handle)


def perft(board_or_fen, depth: int) -> int:
    """Leaf count of the legal move tree, computed in C."""
    fen = board_or_fen.fen() if isinstance(board_or_fen, Board) else board_or_fen
    result = load().ce_perft(fen.encode(), depth)
    if result < 0:
        raise NativeError(_ERRORS.get(result, f"error {result}"))
    return result


def evaluate(board_or_fen) -> int:
    """Static evaluation (White's view) computed in C."""
    fen = board_or_fen.fen() if isinstance(board_or_fen, Board) else board_or_fen
    out = ctypes.c_int()
    rc = load().ce_evaluate(fen.encode(), ctypes.byref(out))
    if rc != 0:
        raise NativeError(_ERRORS.get(rc, f"error {rc}"))
    return out.value


def _history(board: Board):
    """FEN plus the moves since the last capture or pawn move.

    The C side replays them so it can detect repetitions exactly like
    ``Board.repetition_count``.
    """
    n = min(board.halfmove_clock, len(board.move_stack), MAX_REPLAY)
    if n == 0:
        return board.fen(), ""
    start = board.copy()
    for _ in range(n):
        start.pop()
    return start.fen(), " ".join(m.uci() for m in board.move_stack[-n:])


def search(board: Board, root_moves: Sequence[Move], algorithm: int, depth: int,
           time_limit: Optional[float] = None, threads: int = 1,
           stop_event: Optional[threading.Event] = None,
           tt: Optional[TranspositionTable] = None) -> NativeResult:
    """Search ``board`` in C.  ``root_moves`` must be all its legal moves;
    equal moves are preferred in that order."""
    lib = load()
    n = len(root_moves)
    fen, history = _history(board)
    stop = ctypes.c_int(1 if stop_event is not None and stop_event.is_set() else 0)
    finished = threading.Event()
    if stop_event is not None and not stop.value:
        def watch():  # copy the threading.Event into the flag the C code polls
            while not finished.is_set():
                if stop_event.wait(0.01):
                    stop.value = 1
                    return
        threading.Thread(target=watch, name="chess-native-stop", daemon=True).start()

    best, score, done_depth = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
    nodes = ctypes.c_longlong()
    scores = (ctypes.c_int * max(n, 1))()
    done = (ctypes.c_int * max(n, 1))()
    try:
        rc = lib.ce_search(fen.encode(), history.encode(),
                           " ".join(m.uci() for m in root_moves).encode(),
                           algorithm, max(1, min(depth, MAX_DEPTH)),
                           float(time_limit or 0.0), max(1, int(threads)),
                           ctypes.byref(stop), tt.handle if tt is not None else None,
                           ctypes.byref(best), ctypes.byref(score), ctypes.byref(done_depth),
                           ctypes.byref(nodes), scores, done)
    finally:
        finished.set()
    if rc != 0:
        raise NativeError(f"native search failed: {_ERRORS.get(rc, f'error {rc}')}")
    return NativeResult(best.value, score.value, done_depth.value, nodes.value,
                        list(scores[:n]), [bool(d) for d in done[:n]])


# --------------------------------------------------------------------------
# python -m chess_engine.native
# --------------------------------------------------------------------------

def _main() -> int:
    print(f"source:   {SOURCE}")
    print(f"library:  {LIBRARY}")
    print(f"compiler: {find_compiler() or 'not found'}")
    try:
        load(rebuild=find_compiler() is not None)
    except NativeError as exc:
        print(f"\nnot available: {exc}")
        return 1
    print("built and loaded.\n")
    fen = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
    t0 = time.perf_counter()
    count = perft(fen, 4)
    dt = time.perf_counter() - t0
    status = "ok" if count == 4085603 else "WRONG (expected 4085603)"
    print(f"perft(kiwipete, 4) = {count:,} in {dt:.2f}s  [{status}]")
    return 0 if count == 4085603 else 1


if __name__ == "__main__":
    sys.exit(_main())
