/*
 * engine.c - native move generator and search for the chess_engine package.
 *
 * chess_engine/native.py compiles this file into a shared library on first
 * use and loads it with ctypes, so the Python side keeps using only the
 * standard library.  It implements the same rules, evaluation and search
 * algorithms as board.py, evaluation.py and players.py:
 *
 *   - bitboard move generation (tested with perft against reference counts),
 *   - incremental evaluation with the tables handed over by evaluation.py,
 *   - plain minimax, with the root moves shared out between threads,
 *   - alpha-beta (iterative deepening, transposition table, PVS, null-move
 *     pruning, late move reductions, killers, history, check extension,
 *     quiescence search) using Lazy SMP: several threads search the same
 *     tree and share the transposition table.
 *
 * The Python modules stay the reference implementation: the tests compare
 * perft counts, evaluations and minimax results of both.
 *
 * Squares: a1 = 0 ... h8 = 63, as in board.py.
 */

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#  define WIN32_LEAN_AND_MEAN
#  include <windows.h>
#  define EXPORT __declspec(dllexport)
#else
#  include <pthread.h>
#  include <time.h>
#  define EXPORT __attribute__((visibility("default")))
#endif

#define ABI_VERSION 1

typedef uint64_t U64;
typedef int Move;

/* ------------------------------------------------------------------------
 * Pieces, moves, constants
 * ---------------------------------------------------------------------- */

enum { WP, WN, WB, WR, WQ, WK, BP, BN, BB, BR, BQ, BK, EMPTY };
enum { PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING };
enum { WHITE, BLACK };
enum { CR_WK = 1, CR_WQ = 2, CR_BK = 4, CR_BQ = 8 };

static const int PIECE_TYPE[13] = {0, 1, 2, 3, 4, 5, 0, 1, 2, 3, 4, 5, -1};
#define MKPIECE(color, type) ((color) * 6 + (type))

/* Move: from | to << 6 | promotion type << 12 | flags << 15 */
#define F_CAPTURE 1
#define F_EP 2
#define F_CASTLE 4
#define F_DOUBLE 8
#define MOVE(f, t, pr, fl) ((f) | ((t) << 6) | ((pr) << 12) | ((fl) << 15))
#define FROM(m) ((m) & 63)
#define TO(m) (((m) >> 6) & 63)
#define PROMO(m) (((m) >> 12) & 7)
#define FLAGS(m) ((m) >> 15)
#define MOVE_KEY(m) ((m) & 0x7FFF) /* from, to and promotion: what the TT keeps */

#define MAX_PLY 64          /* same as _MAX_PLY in players.py */
#define MAX_MOVES 256
#define MAX_REPLAY 1024     /* moves replayed to rebuild the repetition history */
#define HIST_SIZE (MAX_REPLAY + 2 * MAX_PLY + 16)
#define MAX_THREADS 64
#define INF 1000000000
#define THREAD_STACK (16u << 20)
#define HISTORY_CAP 700000  /* players.py caps the history ordering bonus here */

#define BIT(sq) (1ULL << (sq))
#define RANK_1 0x00000000000000FFULL
#define RANK_8 0xFF00000000000000ULL

static inline int lsb(U64 b) { return __builtin_ctzll(b); }
static inline int msb(U64 b) { return 63 - __builtin_clzll(b); }
static inline int popcount(U64 b) { return __builtin_popcountll(b); }
static inline int pop_lsb(U64 *b) { int s = lsb(*b); *b &= *b - 1; return s; }

/* ------------------------------------------------------------------------
 * Evaluation parameters (set by ce_init from evaluation.py)
 * ---------------------------------------------------------------------- */

static int PSQ[12][64];        /* material + piece-square, positive for White; kings 0 */
static int KING_MG[2][64];     /* king tables, blended by game phase */
static int KING_EG[2][64];
static int PHASE_W[13];
static int PIECE_VAL[13];      /* for delta pruning in quiescence search */
static int MAX_PHASE = 24;
static int MATE_SCORE = 100000;
static int MATE_THRESHOLD = 99000;
static int initialized = 0;

static const int ORDER_VALUE[6] = {100, 320, 330, 500, 900, 1000}; /* move ordering */

/* ------------------------------------------------------------------------
 * Geometry and Zobrist keys
 * ---------------------------------------------------------------------- */

static U64 KNIGHT_ATT[64], KING_ATT[64], PAWN_ATT[2][64];
static U64 RAYS[8][64];  /* 0 N, 1 E, 2 NE, 3 NW (towards higher squares); 4 S, 5 W, 6 SW, 7 SE */
static U64 ALIGNED[64];  /* squares sharing a rank, file or diagonal */
static int CASTLE_KEEP[64];
static U64 Z_PIECE[12][64], Z_SIDE, Z_CASTLE[16], Z_EP[8];

static const int DIR_DF[8] = {0, 1, 1, -1, 0, -1, -1, 1};
static const int DIR_DR[8] = {1, 0, 1, 1, -1, 0, -1, -1};

static U64 splitmix64(U64 *state) {
    U64 z = (*state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static int on_board(int f, int r) { return f >= 0 && f < 8 && r >= 0 && r < 8; }

static void init_tables(void) {
    static const int KN[8][2] = {{1, 2}, {2, 1}, {2, -1}, {1, -2}, {-1, -2}, {-2, -1}, {-2, 1}, {-1, 2}};
    static const int KG[8][2] = {{1, 0}, {1, 1}, {0, 1}, {-1, 1}, {-1, 0}, {-1, -1}, {0, -1}, {1, -1}};
    for (int sq = 0; sq < 64; sq++) {
        int f = sq & 7, r = sq >> 3;
        KNIGHT_ATT[sq] = KING_ATT[sq] = 0;
        for (int i = 0; i < 8; i++) {
            if (on_board(f + KN[i][0], r + KN[i][1])) KNIGHT_ATT[sq] |= BIT((r + KN[i][1]) * 8 + f + KN[i][0]);
            if (on_board(f + KG[i][0], r + KG[i][1])) KING_ATT[sq] |= BIT((r + KG[i][1]) * 8 + f + KG[i][0]);
        }
        PAWN_ATT[WHITE][sq] = PAWN_ATT[BLACK][sq] = 0;
        for (int df = -1; df <= 1; df += 2) {
            if (on_board(f + df, r + 1)) PAWN_ATT[WHITE][sq] |= BIT((r + 1) * 8 + f + df);
            if (on_board(f + df, r - 1)) PAWN_ATT[BLACK][sq] |= BIT((r - 1) * 8 + f + df);
        }
        ALIGNED[sq] = 0;
        for (int d = 0; d < 8; d++) {
            U64 ray = 0;
            for (int nf = f + DIR_DF[d], nr = r + DIR_DR[d]; on_board(nf, nr); nf += DIR_DF[d], nr += DIR_DR[d])
                ray |= BIT(nr * 8 + nf);
            RAYS[d][sq] = ray;
            ALIGNED[sq] |= ray;
        }
        CASTLE_KEEP[sq] = 15;
    }
    CASTLE_KEEP[0] &= ~CR_WQ;
    CASTLE_KEEP[7] &= ~CR_WK;
    CASTLE_KEEP[4] &= ~(CR_WK | CR_WQ);
    CASTLE_KEEP[56] &= ~CR_BQ;
    CASTLE_KEEP[63] &= ~CR_BK;
    CASTLE_KEEP[60] &= ~(CR_BK | CR_BQ);

    U64 seed = 0xC0FFEEULL;
    for (int p = 0; p < 12; p++)
        for (int sq = 0; sq < 64; sq++) Z_PIECE[p][sq] = splitmix64(&seed);
    Z_SIDE = splitmix64(&seed);
    for (int i = 0; i < 16; i++) Z_CASTLE[i] = splitmix64(&seed);
    for (int i = 0; i < 8; i++) Z_EP[i] = splitmix64(&seed);
}

static inline U64 ray_attacks(int dir, int sq, U64 occ) {
    U64 a = RAYS[dir][sq], blockers = a & occ;
    if (blockers) a ^= RAYS[dir][dir < 4 ? lsb(blockers) : msb(blockers)];
    return a;
}

static inline U64 rook_attacks(int sq, U64 occ) {
    return ray_attacks(0, sq, occ) | ray_attacks(1, sq, occ) | ray_attacks(4, sq, occ) | ray_attacks(5, sq, occ);
}

static inline U64 bishop_attacks(int sq, U64 occ) {
    return ray_attacks(2, sq, occ) | ray_attacks(3, sq, occ) | ray_attacks(6, sq, occ) | ray_attacks(7, sq, occ);
}

/* ------------------------------------------------------------------------
 * Position
 * ---------------------------------------------------------------------- */

typedef struct {
    U64 bb[12];
    U64 occ[2];
    U64 all;
    int8_t board[64];
    int side, castling, ep, halfmove, fullmove;
    int ksq[2];
    int psq;            /* material + piece-square (no kings), White's view */
    int phase;          /* game phase, not yet capped at MAX_PHASE */
    U64 hash;
    int hist_len;
    U64 hist[HIST_SIZE]; /* hashes of the positions so far, current included */
} Pos;

typedef struct {
    int captured, castling, ep, halfmove, psq, phase;
    U64 hash;
} Undo;

typedef struct {
    Move m[MAX_MOVES];
    int n;
} MoveList;

static inline void put_piece(Pos *p, int pc, int sq) {
    U64 b = BIT(sq);
    p->bb[pc] |= b;
    p->occ[pc / 6] |= b;
    p->all |= b;
    p->board[sq] = (int8_t)pc;
    p->hash ^= Z_PIECE[pc][sq];
    p->psq += PSQ[pc][sq];
    p->phase += PHASE_W[pc];
}

static inline void remove_piece(Pos *p, int pc, int sq) {
    U64 b = BIT(sq);
    p->bb[pc] ^= b;
    p->occ[pc / 6] ^= b;
    p->all ^= b;
    p->board[sq] = EMPTY;
    p->hash ^= Z_PIECE[pc][sq];
    p->psq -= PSQ[pc][sq];
    p->phase -= PHASE_W[pc];
}

/* Board-only versions for unmake (hash and scores are restored from Undo). */
static inline void raw_put(Pos *p, int pc, int sq) {
    U64 b = BIT(sq);
    p->bb[pc] |= b;
    p->occ[pc / 6] |= b;
    p->all |= b;
    p->board[sq] = (int8_t)pc;
}

static inline void raw_remove(Pos *p, int pc, int sq) {
    U64 b = BIT(sq);
    p->bb[pc] ^= b;
    p->occ[pc / 6] ^= b;
    p->all ^= b;
    p->board[sq] = EMPTY;
}

static int piece_from_char(char c) {
    static const char *letters = "PNBRQKpnbrqk";
    for (int i = 0; i < 12; i++)
        if (letters[i] == c) return i;
    return -1;
}

/* Same validation as Board.set_fen; returns 0 on success. */
static int parse_fen(Pos *p, const char *fen) {
    memset(p, 0, offsetof(Pos, hist));
    for (int sq = 0; sq < 64; sq++) p->board[sq] = EMPTY;
    const char *s = fen;
    while (*s == ' ') s++;
    int rank = 7, file = 0;
    for (; *s && *s != ' '; s++) {
        char c = *s;
        if (c == '/') {
            if (file != 8 || rank == 0) return -1;
            rank--;
            file = 0;
        } else if (c >= '1' && c <= '8') {
            file += c - '0';
            if (file > 8) return -1;
        } else {
            int pc = piece_from_char(c);
            if (pc < 0 || file > 7) return -1;
            put_piece(p, pc, rank * 8 + file);
            file++;
        }
    }
    if (rank != 0 || file != 8) return -1;
    if (popcount(p->bb[WK]) != 1 || popcount(p->bb[BK]) != 1) return -1;
    if ((p->bb[WP] | p->bb[BP]) & (RANK_1 | RANK_8)) return -1;
    p->ksq[WHITE] = lsb(p->bb[WK]);
    p->ksq[BLACK] = lsb(p->bb[BK]);

    while (*s == ' ') s++;
    if (*s == 'w') p->side = WHITE;
    else if (*s == 'b') p->side = BLACK;
    else return -1;
    s++;

    while (*s == ' ') s++;
    int cr = 0;
    if (*s == '-') {
        s++;
    } else {
        for (; *s && *s != ' '; s++) {
            switch (*s) {
            case 'K': cr |= CR_WK; break;
            case 'Q': cr |= CR_WQ; break;
            case 'k': cr |= CR_BK; break;
            case 'q': cr |= CR_BQ; break;
            default: return -1;
            }
        }
    }
    /* Keep only rights that match the piece placement. */
    if (!(p->board[4] == WK && p->board[7] == WR)) cr &= ~CR_WK;
    if (!(p->board[4] == WK && p->board[0] == WR)) cr &= ~CR_WQ;
    if (!(p->board[60] == BK && p->board[63] == BR)) cr &= ~CR_BK;
    if (!(p->board[60] == BK && p->board[56] == BR)) cr &= ~CR_BQ;
    p->castling = cr;

    while (*s == ' ') s++;
    p->ep = -1;
    if (*s == '-') {
        s++;
    } else if (s[0] >= 'a' && s[0] <= 'h' && s[1] >= '1' && s[1] <= '8') {
        int sq = (s[1] - '1') * 8 + (s[0] - 'a');
        int ok = p->side == WHITE
            ? (sq >> 3) == 5 && p->board[sq - 8] == BP && p->board[sq] == EMPTY
            : (sq >> 3) == 2 && p->board[sq + 8] == WP && p->board[sq] == EMPTY;
        if (ok) p->ep = sq;
        s += 2;
    } else {
        return -1;
    }

    p->halfmove = 0;
    p->fullmove = 1;
    while (*s == ' ') s++;
    if (*s) {
        p->halfmove = atoi(s);
        while (*s && *s != ' ') s++;
        while (*s == ' ') s++;
        if (*s) p->fullmove = atoi(s);
    }

    if (p->side == BLACK) p->hash ^= Z_SIDE;
    p->hash ^= Z_CASTLE[cr];
    if (p->ep >= 0) p->hash ^= Z_EP[p->ep & 7];
    p->hist[0] = p->hash;
    p->hist_len = 1;
    return 0;
}

/* True if a piece of colour `by` attacks `sq`. */
static inline int attacked(const Pos *p, int sq, int by) {
    if (PAWN_ATT[by ^ 1][sq] & p->bb[MKPIECE(by, PAWN)]) return 1;
    if (KNIGHT_ATT[sq] & p->bb[MKPIECE(by, KNIGHT)]) return 1;
    if (KING_ATT[sq] & p->bb[MKPIECE(by, KING)]) return 1;
    U64 bq = p->bb[MKPIECE(by, BISHOP)] | p->bb[MKPIECE(by, QUEEN)];
    if (bq && (bishop_attacks(sq, p->all) & bq)) return 1;
    U64 rq = p->bb[MKPIECE(by, ROOK)] | p->bb[MKPIECE(by, QUEEN)];
    if (rq && (rook_attacks(sq, p->all) & rq)) return 1;
    return 0;
}

static inline int in_check(const Pos *p) { return attacked(p, p->ksq[p->side], p->side ^ 1); }

static inline int has_non_pawn_material(const Pos *p, int color) {
    return (p->bb[MKPIECE(color, KNIGHT)] | p->bb[MKPIECE(color, BISHOP)] |
            p->bb[MKPIECE(color, ROOK)] | p->bb[MKPIECE(color, QUEEN)]) != 0;
}

static void make_move(Pos *p, Move m, Undo *u) {
    int from = FROM(m), to = TO(m), promo = PROMO(m), flags = FLAGS(m);
    int us = p->side, them = us ^ 1;
    int pc = p->board[from];
    int cap = p->board[to];

    u->captured = cap;
    u->castling = p->castling;
    u->ep = p->ep;
    u->halfmove = p->halfmove;
    u->psq = p->psq;
    u->phase = p->phase;
    u->hash = p->hash;

    if (p->ep >= 0) {
        p->hash ^= Z_EP[p->ep & 7];
        p->ep = -1;
    }
    if (cap != EMPTY) remove_piece(p, cap, to);
    remove_piece(p, pc, from);
    if (flags & F_EP) remove_piece(p, MKPIECE(them, PAWN), us == WHITE ? to - 8 : to + 8);
    put_piece(p, promo ? MKPIECE(us, promo) : pc, to);

    if (PIECE_TYPE[pc] == KING) {
        p->ksq[us] = to;
        if (flags & F_CASTLE) {
            int rook = MKPIECE(us, ROOK);
            int rf = to > from ? from + 3 : from - 4;
            int rt = to > from ? from + 1 : from - 1;
            remove_piece(p, rook, rf);
            put_piece(p, rook, rt);
        }
    }

    int rights = p->castling & CASTLE_KEEP[from] & CASTLE_KEEP[to];
    if (rights != p->castling) {
        p->hash ^= Z_CASTLE[p->castling] ^ Z_CASTLE[rights];
        p->castling = rights;
    }

    /* Record the en-passant square only if an enemy pawn could use it. */
    if (flags & F_DOUBLE) {
        int ep = (from + to) >> 1;
        if (PAWN_ATT[us][ep] & p->bb[MKPIECE(them, PAWN)]) {
            p->ep = ep;
            p->hash ^= Z_EP[ep & 7];
        }
    }

    p->halfmove = (PIECE_TYPE[pc] == PAWN || cap != EMPTY) ? 0 : p->halfmove + 1;
    if (us == BLACK) p->fullmove++;
    p->side = them;
    p->hash ^= Z_SIDE;
    p->hist[p->hist_len++] = p->hash;
}

static void unmake_move(Pos *p, Move m, const Undo *u) {
    int from = FROM(m), to = TO(m), flags = FLAGS(m);
    int them = p->side, us = them ^ 1;
    int placed = p->board[to];
    int pc = PROMO(m) ? MKPIECE(us, PAWN) : placed;

    p->side = us;
    p->hist_len--;
    if (us == BLACK) p->fullmove--;
    raw_remove(p, placed, to);
    raw_put(p, pc, from);
    if (u->captured != EMPTY) raw_put(p, u->captured, to);
    if (flags & F_EP) raw_put(p, MKPIECE(them, PAWN), us == WHITE ? to - 8 : to + 8);
    if (PIECE_TYPE[pc] == KING) {
        p->ksq[us] = from;
        if (flags & F_CASTLE) {
            int rook = MKPIECE(us, ROOK);
            int rf = to > from ? from + 3 : from - 4;
            int rt = to > from ? from + 1 : from - 1;
            raw_remove(p, rook, rt);
            raw_put(p, rook, rf);
        }
    }
    p->castling = u->castling;
    p->ep = u->ep;
    p->halfmove = u->halfmove;
    p->psq = u->psq;
    p->phase = u->phase;
    p->hash = u->hash;
}

/* Pass the turn (null-move pruning).  Like Board.push_null, the halfmove
 * clock restarts so repetitions are not detected across the null move. */
static void make_null(Pos *p, Undo *u) {
    u->ep = p->ep;
    u->halfmove = p->halfmove;
    u->hash = p->hash;
    if (p->ep >= 0) {
        p->hash ^= Z_EP[p->ep & 7];
        p->ep = -1;
    }
    p->side ^= 1;
    p->hash ^= Z_SIDE;
    p->halfmove = 0;
    p->hist[p->hist_len++] = p->hash;
}

static void unmake_null(Pos *p, const Undo *u) {
    p->side ^= 1;
    p->hist_len--;
    p->ep = u->ep;
    p->halfmove = u->halfmove;
    p->hash = u->hash;
}

/* Same rule as `repetition_count() >= 2` in players.py: the position already
 * occurred since the last capture or pawn move. */
static inline int is_repetition(const Pos *p) {
    int lo = p->hist_len - 1 - p->halfmove;
    if (lo < 0) lo = 0;
    for (int i = p->hist_len - 3; i >= lo; i -= 2)
        if (p->hist[i] == p->hash) return 1;
    return 0;
}

/* ------------------------------------------------------------------------
 * Move generation
 * ---------------------------------------------------------------------- */

static inline void add_move(MoveList *ml, Move m) { ml->m[ml->n++] = m; }

static inline void add_promotions(MoveList *ml, int from, int to, int flags) {
    add_move(ml, MOVE(from, to, QUEEN, flags));   /* same order as board.py: q r b n */
    add_move(ml, MOVE(from, to, ROOK, flags));
    add_move(ml, MOVE(from, to, BISHOP, flags));
    add_move(ml, MOVE(from, to, KNIGHT, flags));
}

static void add_targets(const Pos *p, MoveList *ml, int from, U64 targets) {
    while (targets) {
        int to = pop_lsb(&targets);
        add_move(ml, MOVE(from, to, 0, p->board[to] != EMPTY ? F_CAPTURE : 0));
    }
}

/* Pseudo-legal moves.  With captures_only: captures, en passant and all
 * promotions (the set Board.legal_moves(captures_only=True) produces). */
static void gen_pseudo(const Pos *p, MoveList *ml, int captures_only) {
    int us = p->side, them = us ^ 1;
    U64 enemy = p->occ[them];
    U64 targets = captures_only ? enemy : ~p->occ[us];
    int step = us == WHITE ? 8 : -8;
    int start_rank = us == WHITE ? 1 : 6;
    int promo_rank = us == WHITE ? 7 : 0;
    ml->n = 0;

    U64 pawns = p->bb[MKPIECE(us, PAWN)];
    while (pawns) {
        int from = pop_lsb(&pawns);
        int one = from + step;
        if (p->board[one] == EMPTY) {
            if ((one >> 3) == promo_rank) {
                add_promotions(ml, from, one, 0);
            } else if (!captures_only) {
                add_move(ml, MOVE(from, one, 0, 0));
                if ((from >> 3) == start_rank && p->board[one + step] == EMPTY)
                    add_move(ml, MOVE(from, one + step, 0, F_DOUBLE));
            }
        }
        U64 caps = PAWN_ATT[us][from] & enemy;
        while (caps) {
            int to = pop_lsb(&caps);
            if ((to >> 3) == promo_rank) add_promotions(ml, from, to, F_CAPTURE);
            else add_move(ml, MOVE(from, to, 0, F_CAPTURE));
        }
        if (p->ep >= 0 && (PAWN_ATT[us][from] & BIT(p->ep)))
            add_move(ml, MOVE(from, p->ep, 0, F_CAPTURE | F_EP));
    }

    U64 b = p->bb[MKPIECE(us, KNIGHT)];
    while (b) {
        int from = pop_lsb(&b);
        add_targets(p, ml, from, KNIGHT_ATT[from] & targets);
    }
    b = p->bb[MKPIECE(us, BISHOP)];
    while (b) {
        int from = pop_lsb(&b);
        add_targets(p, ml, from, bishop_attacks(from, p->all) & targets);
    }
    b = p->bb[MKPIECE(us, ROOK)];
    while (b) {
        int from = pop_lsb(&b);
        add_targets(p, ml, from, rook_attacks(from, p->all) & targets);
    }
    b = p->bb[MKPIECE(us, QUEEN)];
    while (b) {
        int from = pop_lsb(&b);
        add_targets(p, ml, from, (rook_attacks(from, p->all) | bishop_attacks(from, p->all)) & targets);
    }
    int k = p->ksq[us];
    add_targets(p, ml, k, KING_ATT[k] & targets);

    if (!captures_only && p->castling) {
        int base = us == WHITE ? 0 : 56;
        int rook = MKPIECE(us, ROOK);
        int short_right = us == WHITE ? CR_WK : CR_BK;
        int long_right = us == WHITE ? CR_WQ : CR_BQ;
        if (k == base + 4) {
            if ((p->castling & short_right) && p->board[base + 5] == EMPTY && p->board[base + 6] == EMPTY
                && p->board[base + 7] == rook && !attacked(p, base + 4, them)
                && !attacked(p, base + 5, them) && !attacked(p, base + 6, them))
                add_move(ml, MOVE(base + 4, base + 6, 0, F_CASTLE));
            if ((p->castling & long_right) && p->board[base + 3] == EMPTY && p->board[base + 2] == EMPTY
                && p->board[base + 1] == EMPTY && p->board[base] == rook && !attacked(p, base + 4, them)
                && !attacked(p, base + 3, them) && !attacked(p, base + 2, them))
                add_move(ml, MOVE(base + 4, base + 2, 0, F_CASTLE));
        }
    }
}

/* Would our king be safe after `m`?  Tested on bitboards, without making it. */
static int leaves_king_safe(const Pos *p, Move m) {
    int us = p->side, them = us ^ 1;
    int from = FROM(m), to = TO(m);
    U64 occ = (p->all ^ BIT(from)) | BIT(to);
    U64 removed = BIT(to);
    if (FLAGS(m) & F_EP) {
        int victim = us == WHITE ? to - 8 : to + 8;
        occ ^= BIT(victim);
        removed |= BIT(victim);
    }
    int k = from == p->ksq[us] ? to : p->ksq[us];
    U64 keep = ~removed;
    if (PAWN_ATT[us][k] & p->bb[MKPIECE(them, PAWN)] & keep) return 0;
    if (KNIGHT_ATT[k] & p->bb[MKPIECE(them, KNIGHT)] & keep) return 0;
    if (KING_ATT[k] & p->bb[MKPIECE(them, KING)]) return 0;
    U64 bq = (p->bb[MKPIECE(them, BISHOP)] | p->bb[MKPIECE(them, QUEEN)]) & keep;
    if (bq && (bishop_attacks(k, occ) & bq)) return 0;
    U64 rq = (p->bb[MKPIECE(them, ROOK)] | p->bb[MKPIECE(them, QUEEN)]) & keep;
    if (rq && (rook_attacks(k, occ) & rq)) return 0;
    return 1;
}

static void gen_legal(const Pos *p, MoveList *out, int captures_only) {
    MoveList pl;
    gen_pseudo(p, &pl, captures_only);
    int ksq = p->ksq[p->side];
    int check = attacked(p, ksq, p->side ^ 1);
    U64 risky = ALIGNED[ksq] | BIT(ksq);
    out->n = 0;
    for (int i = 0; i < pl.n; i++) {
        Move m = pl.m[i];
        /* When not in check, a piece off the king's lines cannot be pinned. */
        if ((!check && !(risky & BIT(FROM(m))) && !(FLAGS(m) & F_EP)) || leaves_king_safe(p, m))
            out->m[out->n++] = m;
    }
}

static int has_legal_moves(const Pos *p) {
    MoveList pl;
    gen_pseudo(p, &pl, 0);
    for (int i = 0; i < pl.n; i++)
        if (leaves_king_safe(p, pl.m[i])) return 1;
    return 0;
}

static U64 perft(Pos *p, int depth) {
    if (depth <= 0) return 1;
    MoveList ml;
    gen_legal(p, &ml, 0);
    if (depth == 1) return (U64)ml.n;
    U64 total = 0;
    for (int i = 0; i < ml.n; i++) {
        Undo u;
        make_move(p, ml.m[i], &u);
        total += perft(p, depth - 1);
        unmake_move(p, ml.m[i], &u);
    }
    return total;
}

/* ------------------------------------------------------------------------
 * Evaluation (same formula as evaluation.evaluate)
 * ---------------------------------------------------------------------- */

static inline int floor_div(int a, int b) {  /* Python's // */
    int q = a / b;
    if ((a % b != 0) && ((a < 0) != (b < 0))) q--;
    return q;
}

static inline int evaluate(const Pos *p) {
    int phase = p->phase > MAX_PHASE ? MAX_PHASE : p->phase;
    int wk = p->ksq[WHITE], bk = p->ksq[BLACK];
    int mg = KING_MG[WHITE][wk] + KING_MG[BLACK][bk];
    int eg = KING_EG[WHITE][wk] + KING_EG[BLACK][bk];
    return p->psq + floor_div(mg * phase + eg * (MAX_PHASE - phase), MAX_PHASE);
}

static inline int evaluate_relative(const Pos *p) {
    int s = evaluate(p);
    return p->side == WHITE ? s : -s;
}

/* ------------------------------------------------------------------------
 * Transposition table
 *
 * Lockless (each entry stores key ^ data, so a torn write is never trusted)
 * and organised in buckets of two entries: the first keeps the deepest
 * result of the current search, the second always takes the newest one.
 * data = move (bits 0-15) | depth (16-23) | flag (24-25) | generation
 * (26-31) | score (32-63).  The generation counts searches, so entries left
 * over from earlier moves can be replaced.
 * ---------------------------------------------------------------------- */

enum { TT_EXACT, TT_LOWER, TT_UPPER };

typedef struct {
    _Atomic U64 check;
    _Atomic U64 data;
} TTEntry;

typedef struct {
    TTEntry *entries;   /* 2 * (mask + 1) entries */
    U64 mask;           /* bucket index mask */
    int generation;
} TT;

#define TT_DEPTH(d) ((int)(((d) >> 16) & 0xFF))
#define TT_GEN(d) ((int)(((d) >> 26) & 63))

static inline U64 tt_pack(Move m, int depth, int flag, int generation, int score) {
    return (U64)MOVE_KEY(m) | ((U64)(depth & 0xFF) << 16) | ((U64)(flag & 3) << 24) |
           ((U64)(generation & 63) << 26) | ((U64)(uint32_t)score << 32);
}

static inline int tt_probe(TT *tt, U64 key, U64 *data) {
    TTEntry *bucket = &tt->entries[(key & tt->mask) * 2];
    for (int i = 0; i < 2; i++) {
        U64 d = atomic_load_explicit(&bucket[i].data, memory_order_relaxed);
        U64 c = atomic_load_explicit(&bucket[i].check, memory_order_relaxed);
        if ((c ^ d) == key) {
            *data = d;
            return 1;
        }
    }
    return 0;
}

static inline void tt_store(TT *tt, U64 key, int depth, int flag, int score, Move m) {
    TTEntry *bucket = &tt->entries[(key & tt->mask) * 2];
    U64 d0 = atomic_load_explicit(&bucket[0].data, memory_order_relaxed);
    U64 c0 = atomic_load_explicit(&bucket[0].check, memory_order_relaxed);
    TTEntry *e = bucket + 1;
    if ((c0 ^ d0) == key || TT_GEN(d0) != tt->generation || depth >= TT_DEPTH(d0)) e = bucket;
    U64 d = tt_pack(m, depth, flag, tt->generation, score);
    atomic_store_explicit(&e->data, d, memory_order_relaxed);
    atomic_store_explicit(&e->check, key ^ d, memory_order_relaxed);
}

/* Mate scores are stored relative to the node, not the root. */
static inline int score_to_tt(int score, int ply) {
    if (score >= MATE_THRESHOLD) return score + ply;
    if (score <= -MATE_THRESHOLD) return score - ply;
    return score;
}

static inline int score_from_tt(int score, int ply) {
    if (score >= MATE_THRESHOLD) return score - ply;
    if (score <= -MATE_THRESHOLD) return score + ply;
    return score;
}

/* ------------------------------------------------------------------------
 * Search state
 * ---------------------------------------------------------------------- */

enum { ALGO_MINIMAX = 0, ALGO_ALPHABETA = 1 };

typedef struct {
    TT *tt;
    atomic_int stop;
    volatile int *ext_stop;     /* set by Python to cancel the search */
    double deadline;            /* 0 = no time limit */
    atomic_int allow_timeout;   /* depth 1 always finishes, as in players.py */
    int algorithm, max_depth, n_threads;
    Move root_moves[MAX_MOVES]; /* in the order Python passed them (tie-break order) */
    int n_root;
    atomic_int next_root;       /* minimax: next root move to hand out */
    int root_scores[MAX_MOVES];
    int root_done[MAX_MOVES];
    /* alpha-beta result (main thread) */
    int best_idx, best_score, completed_depth;
} Shared;

typedef struct {
    Pos pos;
    Shared *sh;
    int id;
    U64 nodes;
    Move killers[MAX_PLY + 2][2];
    int history[64][64];
    int has_root_best, root_best_idx, root_best_score;
} Thread;

static double now_seconds(void) {
#ifdef _WIN32
    LARGE_INTEGER freq, count;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&count);
    return (double)count.QuadPart / (double)freq.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + ts.tv_nsec * 1e-9;
#endif
}

static inline int stopped(Shared *sh) {
    return atomic_load_explicit(&sh->stop, memory_order_relaxed);
}

/* Count a node; every 1024 nodes look at the cancel flag and the clock. */
static inline int tick(Thread *t) {
    Shared *sh = t->sh;
    if ((++t->nodes & 1023) == 0) {
        if (sh->ext_stop && *sh->ext_stop)
            atomic_store(&sh->stop, 1);
        else if (sh->deadline > 0 && atomic_load(&sh->allow_timeout) && now_seconds() > sh->deadline)
            atomic_store(&sh->stop, 1);
    }
    return stopped(sh);
}

/* ------------------------------------------------------------------------
 * Minimax (no pruning), White maximises - port of MinimaxPlayer._minimax
 * ---------------------------------------------------------------------- */

static inline int mated_score(const Pos *p, int ply) {
    return p->side == WHITE ? -(MATE_SCORE - ply) : MATE_SCORE - ply;
}

static int minimax(Thread *t, int depth, int ply) {
    Pos *p = &t->pos;
    if (tick(t)) return 0;
    if (depth <= 0) {
        if (in_check(p) && !has_legal_moves(p)) return mated_score(p, ply);
        return evaluate(p);
    }
    if (p->halfmove >= 100 || is_repetition(p)) return 0;
    MoveList ml;
    gen_legal(p, &ml, 0);
    if (ml.n == 0) return in_check(p) ? mated_score(p, ply) : 0;
    int white = p->side == WHITE;
    int best = white ? -INF : INF;
    for (int i = 0; i < ml.n; i++) {
        Undo u;
        make_move(p, ml.m[i], &u);
        int v = minimax(t, depth - 1, ply + 1);
        unmake_move(p, ml.m[i], &u);
        if (stopped(t->sh)) return 0;
        if (white ? v > best : v < best) best = v;
    }
    return best;
}

static void minimax_worker(Thread *t) {
    Shared *sh = t->sh;
    for (;;) {
        int i = atomic_fetch_add(&sh->next_root, 1);
        if (i >= sh->n_root || stopped(sh)) break;
        Undo u;
        make_move(&t->pos, sh->root_moves[i], &u);
        int score = minimax(t, sh->max_depth - 1, 1);
        unmake_move(&t->pos, sh->root_moves[i], &u);
        if (stopped(sh)) break;
        sh->root_scores[i] = score;
        sh->root_done[i] = 1;
    }
}

/* ------------------------------------------------------------------------
 * Alpha-beta (negamax) - same structure as AlphaBetaPlayer in players.py
 * ---------------------------------------------------------------------- */

static int order_key(const Thread *t, Move m, int tt_key, int ply) {
    const Pos *p = &t->pos;
    if (tt_key && MOVE_KEY(m) == tt_key) return 10000000;
    if (FLAGS(m) & F_CAPTURE) {  /* MVV-LVA: big victim, small attacker first */
        int victim = (FLAGS(m) & F_EP) ? PAWN : PIECE_TYPE[p->board[TO(m)]];
        int attacker = PIECE_TYPE[p->board[FROM(m)]];
        return 1000000 + 10 * ORDER_VALUE[victim] - ORDER_VALUE[attacker];
    }
    if (PROMO(m)) return 900000 + ORDER_VALUE[PROMO(m)];
    if (m == t->killers[ply][0] || m == t->killers[ply][1]) return 800000;
    return t->history[FROM(m)][TO(m)];
}

/* Stable sort, highest key first (ties keep their original order). */
static void sort_moves(Move *moves, int *keys, int n) {
    for (int i = 1; i < n; i++) {
        Move m = moves[i];
        int k = keys[i], j = i - 1;
        while (j >= 0 && keys[j] < k) {
            moves[j + 1] = moves[j];
            keys[j + 1] = keys[j];
            j--;
        }
        moves[j + 1] = m;
        keys[j + 1] = k;
    }
}

static int quiesce(Thread *t, int alpha, int beta, int ply) {
    Pos *p = &t->pos;
    if (tick(t)) return 0;
    int stand_pat = evaluate_relative(p);
    if (stand_pat >= beta) return stand_pat;
    if (stand_pat > alpha) alpha = stand_pat;
    if (ply >= MAX_PLY) return stand_pat;

    MoveList ml;
    gen_legal(p, &ml, 1);
    int keys[MAX_MOVES], n = 0;
    for (int i = 0; i < ml.n; i++) {
        Move m = ml.m[i];
        if (PROMO(m) && PROMO(m) != QUEEN) continue;  /* only queen promotions */
        ml.m[n] = m;
        keys[n++] = order_key(t, m, 0, ply);
    }
    sort_moves(ml.m, keys, n);

    for (int i = 0; i < n; i++) {
        Move m = ml.m[i];
        int victim = p->board[TO(m)];
        int gain = victim != EMPTY ? PIECE_VAL[victim] : 100;
        if (!PROMO(m) && stand_pat + gain + 200 < alpha) continue;  /* delta pruning */
        Undo u;
        make_move(p, m, &u);
        int score = -quiesce(t, -beta, -alpha, ply + 1);
        unmake_move(p, m, &u);
        if (stopped(t->sh)) return 0;
        if (score >= beta) return score;
        if (score > alpha) alpha = score;
    }
    return alpha;
}

static int negamax(Thread *t, int depth, int alpha, int beta, int ply, int allow_null) {
    Pos *p = &t->pos;
    Shared *sh = t->sh;
    if (tick(t)) return 0;
    if (p->halfmove >= 100 || is_repetition(p)) return 0;
    if (ply >= MAX_PLY) return evaluate_relative(p);

    int check = in_check(p);
    if (check) depth++;  /* check extension */
    if (depth <= 0) return quiesce(t, alpha, beta, ply);

    int alpha_orig = alpha;
    U64 key = p->hash;
    int tt_key = 0;
    U64 data;
    if (tt_probe(sh->tt, key, &data)) {
        tt_key = (int)(data & 0x7FFF);
        int e_depth = (int)((data >> 16) & 0xFF);
        int e_flag = (int)((data >> 24) & 3);
        if (e_depth >= depth) {
            int score = score_from_tt((int)(int32_t)(data >> 32), ply);
            if (e_flag == TT_EXACT) return score;
            if (e_flag == TT_LOWER && score >= beta) return score;
            if (e_flag == TT_UPPER && score <= alpha) return score;
        }
    }

    /* Null-move pruning: if passing still beats beta, a real move will too. */
    if (allow_null && !check && depth >= 3 && beta < MATE_THRESHOLD && beta > -MATE_THRESHOLD
        && has_non_pawn_material(p, p->side) && evaluate_relative(p) >= beta) {
        int r = depth >= 6 ? 3 : 2;
        Undo u;
        make_null(p, &u);
        int score = -negamax(t, depth - 1 - r, -beta, -beta + 1, ply + 1, 0);
        unmake_null(p, &u);
        if (stopped(sh)) return 0;
        if (score >= beta) return score >= MATE_THRESHOLD ? beta : score;
    }

    MoveList ml;
    gen_legal(p, &ml, 0);
    if (ml.n == 0) return check ? -(MATE_SCORE - ply) : 0;
    int keys[MAX_MOVES];
    for (int i = 0; i < ml.n; i++) keys[i] = order_key(t, ml.m[i], tt_key, ply);
    sort_moves(ml.m, keys, ml.n);

    Move killer1 = t->killers[ply][0], killer2 = t->killers[ply][1];
    int best = -INF;
    Move best_move = 0;
    for (int i = 0; i < ml.n; i++) {
        Move m = ml.m[i];
        int quiet = !(FLAGS(m) & F_CAPTURE) && !PROMO(m);
        Undo u;
        make_move(p, m, &u);
        int score;
        if (i == 0) {
            score = -negamax(t, depth - 1, -beta, -alpha, ply + 1, 1);
        } else {
            /* Late move reductions: quiet moves late in the ordering are
             * searched shallower first, and again at full depth if they
             * turn out to be good. */
            int r = 0;
            if (depth >= 3 && i >= 3 && quiet && !check && m != killer1 && m != killer2 && !in_check(p))
                r = (i >= 6 && depth >= 5) ? 2 : 1;
            /* Principal variation search: prove the move is no better with
             * a null window, re-search with the full window if it is. */
            score = -negamax(t, depth - 1 - r, -alpha - 1, -alpha, ply + 1, 1);
            if (r && score > alpha && !stopped(sh))
                score = -negamax(t, depth - 1, -alpha - 1, -alpha, ply + 1, 1);
            if (score > alpha && score < beta && !stopped(sh))
                score = -negamax(t, depth - 1, -beta, -alpha, ply + 1, 1);
        }
        unmake_move(p, m, &u);
        if (stopped(sh)) return 0;

        if (score > best) {
            best = score;
            best_move = m;
            if (score > alpha) {
                alpha = score;
                if (alpha >= beta) {
                    if (quiet) {
                        if (t->killers[ply][0] != m) {
                            t->killers[ply][1] = t->killers[ply][0];
                            t->killers[ply][0] = m;
                        }
                        int *h = &t->history[FROM(m)][TO(m)];
                        *h += depth * depth;
                        if (*h > HISTORY_CAP) *h = HISTORY_CAP;
                    }
                    break;
                }
            }
        }
    }

    int flag = best <= alpha_orig ? TT_UPPER : best >= beta ? TT_LOWER : TT_EXACT;
    tt_store(sh->tt, key, depth, flag, score_to_tt(best, ply), best_move);
    return best;
}

/* One iteration at the root.  Returns 1 if it finished. */
static int search_root(Thread *t, int depth, int pv_idx, int *best_idx, int *best_score) {
    Shared *sh = t->sh;
    Pos *p = &t->pos;
    int n = sh->n_root;
    int order[MAX_MOVES] = {0}, keys[MAX_MOVES];
    for (int i = 0; i < n; i++) {
        order[i] = i;
        keys[i] = i == pv_idx ? 10000000 : order_key(t, sh->root_moves[i], 0, 0);
    }
    sort_moves(order, keys, n);

    int alpha = -INF, beta = INF;
    *best_idx = order[0];
    for (int k = 0; k < n; k++) {
        int i = order[k];
        Move m = sh->root_moves[i];
        Undo u;
        make_move(p, m, &u);
        int score;
        if (k == 0) {
            score = -negamax(t, depth - 1, -beta, -alpha, 1, 1);
        } else {
            score = -negamax(t, depth - 1, -alpha - 1, -alpha, 1, 1);
            if (score > alpha && score < beta && !stopped(sh))
                score = -negamax(t, depth - 1, -beta, -alpha, 1, 1);
        }
        unmake_move(p, m, &u);
        if (stopped(sh)) return 0;
        if (score > alpha) {
            alpha = score;
            *best_idx = i;
            t->has_root_best = 1;
            t->root_best_idx = i;
            t->root_best_score = score;
        }
    }
    *best_score = alpha;
    return 1;
}

static void alphabeta_main(Thread *t) {
    Shared *sh = t->sh;
    int best_idx = 0, best_score = 0, completed = 0;
    for (int depth = 1; depth <= sh->max_depth; depth++) {
        atomic_store(&sh->allow_timeout, depth > 1);
        t->has_root_best = 0;
        int idx, score;
        if (!search_root(t, depth, best_idx, &idx, &score)) {
            /* The previous best move is searched first, so a move that beat
             * it in the unfinished iteration is a safe improvement. */
            if (t->has_root_best) {
                best_idx = t->root_best_idx;
                best_score = t->root_best_score;
            }
            break;
        }
        best_idx = idx;
        best_score = score;
        completed = depth;
        if (best_score >= MATE_THRESHOLD || best_score <= -MATE_THRESHOLD) break;
    }
    sh->best_idx = best_idx;
    sh->best_score = best_score;
    sh->completed_depth = completed;
    atomic_store(&sh->stop, 1);  /* release the helper threads */
}

/* Lazy SMP helper: searches the same root to fill the shared transposition
 * table; its own results are discarded.  Each helper skips a different set
 * of depths, so the threads spread over several iterations instead of
 * repeating the main thread's work. */
static const int SKIP_SIZE[20] = {1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 4, 4, 4, 4, 4, 4, 4, 4};
static const int SKIP_PHASE[20] = {0, 1, 0, 1, 2, 3, 0, 1, 2, 3, 4, 5, 0, 1, 2, 3, 4, 5, 6, 7};

static void alphabeta_helper(Thread *t) {
    Shared *sh = t->sh;
    int k = (t->id - 1) % 20;
    int pv = 0;
    for (int depth = 1; depth <= sh->max_depth && !stopped(sh); depth++) {
        if (((depth + SKIP_PHASE[k]) / SKIP_SIZE[k]) % 2) continue;
        int idx, score;
        if (!search_root(t, depth, pv, &idx, &score)) break;
        pv = idx;
    }
}

static void run_thread(Thread *t) {
    if (t->sh->algorithm == ALGO_MINIMAX) minimax_worker(t);
    else if (t->id == 0) alphabeta_main(t);
    else alphabeta_helper(t);
}

#ifdef _WIN32
static DWORD WINAPI thread_entry(LPVOID arg) {
    run_thread((Thread *)arg);
    return 0;
}
#else
static void *thread_entry(void *arg) {
    run_thread((Thread *)arg);
    return NULL;
}
#endif

/* Run every search thread with a large stack and wait for all of them. */
static int run_threads(Thread *threads, int n) {
#ifdef _WIN32
    HANDLE handles[MAX_THREADS];
    int started = 0;
    for (int i = 0; i < n; i++) {
        handles[i] = CreateThread(NULL, THREAD_STACK, thread_entry, &threads[i],
                                  STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
        if (!handles[i]) break;
        started++;
    }
    if (started == 0) return -1;  /* thread 0 (the main search) always starts first */
    WaitForMultipleObjects((DWORD)started, handles, TRUE, INFINITE);
    for (int i = 0; i < started; i++) CloseHandle(handles[i]);
    return 0;
#else
    pthread_t ids[MAX_THREADS];
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, THREAD_STACK);
    int started = 0;
    for (int i = 0; i < n; i++) {
        if (pthread_create(&ids[i], &attr, thread_entry, &threads[i]) != 0) break;
        started++;
    }
    pthread_attr_destroy(&attr);
    if (started == 0) return -1;
    for (int i = 0; i < started; i++) pthread_join(ids[i], NULL);
    return 0;
#endif
}

/* ------------------------------------------------------------------------
 * Exported API (see native.py)
 * ---------------------------------------------------------------------- */

EXPORT int ce_version(void) { return ABI_VERSION; }

/* Hand over the evaluation tables from evaluation.py.  Pieces are in the
 * order PNBRQKpnbrqk; psq has 12*64 entries (kings are ignored), the king
 * tables 2*64 (White, Black). */
EXPORT int ce_init(const int *psq, const int *king_mg, const int *king_eg, const int *phase_weight,
                   const int *piece_value, int max_phase, int mate_score, int mate_threshold) {
    if (max_phase <= 0) return -1;
    init_tables();
    for (int pc = 0; pc < 12; pc++) {
        for (int sq = 0; sq < 64; sq++) PSQ[pc][sq] = PIECE_TYPE[pc] == KING ? 0 : psq[pc * 64 + sq];
        PHASE_W[pc] = PIECE_TYPE[pc] == KING ? 0 : phase_weight[pc];
        PIECE_VAL[pc] = piece_value[pc];
    }
    PHASE_W[EMPTY] = PIECE_VAL[EMPTY] = 0;
    for (int c = 0; c < 2; c++)
        for (int sq = 0; sq < 64; sq++) {
            KING_MG[c][sq] = king_mg[c * 64 + sq];
            KING_EG[c][sq] = king_eg[c * 64 + sq];
        }
    MAX_PHASE = max_phase;
    MATE_SCORE = mate_score;
    MATE_THRESHOLD = mate_threshold;
    initialized = 1;
    return 0;
}

EXPORT long long ce_perft(const char *fen, int depth) {
    if (!initialized) return -10;
    Pos *p = malloc(sizeof(Pos));
    if (!p) return -11;
    long long result = -1;
    if (parse_fen(p, fen) == 0 && depth <= MAX_PLY) result = (long long)perft(p, depth);
    free(p);
    return result;
}

EXPORT int ce_evaluate(const char *fen, int *out) {
    if (!initialized) return -10;
    Pos *p = malloc(sizeof(Pos));
    if (!p) return -11;
    int rc = parse_fen(p, fen);
    if (rc == 0) *out = evaluate(p);
    free(p);
    return rc;
}

EXPORT void *ce_tt_new(int megabytes) {
    if (megabytes < 1) megabytes = 1;
    if (megabytes > 4096) megabytes = 4096;
    U64 bytes = (U64)megabytes << 20, buckets = 1;
    while (buckets * 4 * sizeof(TTEntry) <= bytes) buckets *= 2;
    TT *tt = malloc(sizeof(TT));
    if (!tt) return NULL;
    tt->entries = calloc((size_t)(2 * buckets), sizeof(TTEntry));
    if (!tt->entries) {
        free(tt);
        return NULL;
    }
    tt->mask = buckets - 1;
    tt->generation = 0;
    return tt;
}

EXPORT void ce_tt_clear(void *handle) {
    TT *tt = handle;
    if (tt) memset(tt->entries, 0, (size_t)(2 * (tt->mask + 1)) * sizeof(TTEntry));
}

EXPORT void ce_tt_free(void *handle) {
    TT *tt = handle;
    if (tt) {
        free(tt->entries);
        free(tt);
    }
}

/* Find the legal move written in UCI (token of length len). */
static int parse_uci(const Pos *p, const char *tok, int len, Move *out) {
    if (len != 4 && len != 5) return 0;
    if (tok[0] < 'a' || tok[0] > 'h' || tok[1] < '1' || tok[1] > '8') return 0;
    if (tok[2] < 'a' || tok[2] > 'h' || tok[3] < '1' || tok[3] > '8') return 0;
    int from = (tok[1] - '1') * 8 + (tok[0] - 'a');
    int to = (tok[3] - '1') * 8 + (tok[2] - 'a');
    int promo = 0;
    if (len == 5) {
        switch (tok[4]) {
        case 'q': case 'Q': promo = QUEEN; break;
        case 'r': case 'R': promo = ROOK; break;
        case 'b': case 'B': promo = BISHOP; break;
        case 'n': case 'N': promo = KNIGHT; break;
        default: return 0;
        }
    }
    MoveList ml;
    gen_legal(p, &ml, 0);
    for (int i = 0; i < ml.n; i++) {
        Move m = ml.m[i];
        if (FROM(m) == from && TO(m) == to && PROMO(m) == promo) {
            *out = m;
            return 1;
        }
    }
    return 0;
}

static const char *next_token(const char *s, int *len) {
    while (*s == ' ') s++;
    const char *e = s;
    while (*e && *e != ' ') e++;
    *len = (int)(e - s);
    return s;
}

/*
 * Run a search.
 *   fen, moves   position = fen followed by the space-separated UCI moves
 *                (the moves give the history used to detect repetitions)
 *   root_moves   every legal move of that position, in UCI; ties are broken
 *                in this order
 *   algorithm    0 minimax, 1 alpha-beta
 *   time_limit   seconds, <= 0 for none (alpha-beta only)
 *   stop         optional flag: the search stops soon after it becomes non-zero
 *   tt           table from ce_tt_new (alpha-beta only)
 * Outputs: alpha-beta fills best (index into root_moves), score (side to
 * move's view), depth (plies completed); minimax fills root_scores (White's
 * view) and root_done for each root move.  nodes is always filled.
 * Returns 0, or a negative error code.
 */
EXPORT int ce_search(const char *fen, const char *moves, const char *root_moves, int algorithm,
                     int depth, double time_limit, int n_threads, volatile int *stop, void *tt,
                     int *out_best, int *out_score, int *out_depth, long long *out_nodes,
                     int *out_root_scores, int *out_root_done) {
    if (!initialized) return -10;
    if (algorithm != ALGO_MINIMAX && algorithm != ALGO_ALPHABETA) return -7;
    if (algorithm == ALGO_ALPHABETA && !tt) return -6;
    if (depth < 1) depth = 1;
    if (depth > MAX_PLY) depth = MAX_PLY;
    if (n_threads < 1) n_threads = 1;
    if (n_threads > MAX_THREADS) n_threads = MAX_THREADS;

    double start = now_seconds();
    int rc = 0;
    Shared *sh = calloc(1, sizeof(Shared));
    Thread *threads = NULL;
    Pos *root = malloc(sizeof(Pos));
    if (!sh || !root) {
        rc = -11;
        goto done;
    }
    if (parse_fen(root, fen) != 0) {
        rc = -1;
        goto done;
    }

    int len, replayed = 0;
    for (const char *s = next_token(moves, &len); len > 0; s = next_token(s + len, &len)) {
        Move m;
        Undo u;
        if (replayed >= MAX_REPLAY) {
            rc = -3;
            goto done;
        }
        if (!parse_uci(root, s, len, &m)) {
            rc = -2;
            goto done;
        }
        make_move(root, m, &u);
        replayed++;
    }

    MoveList legal;
    gen_legal(root, &legal, 0);
    sh->n_root = 0;
    for (const char *s = next_token(root_moves, &len); len > 0; s = next_token(s + len, &len)) {
        Move m;
        if (sh->n_root >= MAX_MOVES || !parse_uci(root, s, len, &m)) {
            rc = -4;
            goto done;
        }
        sh->root_moves[sh->n_root++] = m;
    }
    if (sh->n_root == 0 || sh->n_root != legal.n) {  /* the rules disagree with board.py */
        rc = -5;
        goto done;
    }

    sh->tt = tt;
    if (tt) sh->tt->generation = (sh->tt->generation + 1) & 63;
    sh->ext_stop = stop;
    sh->deadline = (algorithm == ALGO_ALPHABETA && time_limit > 0) ? start + time_limit : 0;
    sh->algorithm = algorithm;
    sh->max_depth = depth;
    if (algorithm == ALGO_MINIMAX && n_threads > sh->n_root) n_threads = sh->n_root;
    sh->n_threads = n_threads;
    atomic_store(&sh->stop, stop && *stop ? 1 : 0);
    atomic_store(&sh->allow_timeout, 0);
    atomic_store(&sh->next_root, 0);

    threads = calloc((size_t)n_threads, sizeof(Thread));
    if (!threads) {
        rc = -11;
        goto done;
    }
    for (int i = 0; i < n_threads; i++) {
        memcpy(&threads[i].pos, root, sizeof(Pos));
        threads[i].sh = sh;
        threads[i].id = i;
    }
    if (run_threads(threads, n_threads) != 0) {
        rc = -12;
        goto done;
    }

    long long nodes = 0;
    for (int i = 0; i < n_threads; i++) nodes += (long long)threads[i].nodes;
    *out_nodes = nodes;
    if (algorithm == ALGO_ALPHABETA) {
        *out_best = sh->best_idx;
        *out_score = sh->best_score;
        *out_depth = sh->completed_depth;
    } else {
        for (int i = 0; i < sh->n_root; i++) {
            out_root_scores[i] = sh->root_scores[i];
            out_root_done[i] = sh->root_done[i];
        }
        *out_depth = depth;
    }

done:
    free(threads);
    free(root);
    free(sh);
    return rc;
}
