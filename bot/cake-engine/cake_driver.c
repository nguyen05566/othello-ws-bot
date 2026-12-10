// cake_driver.c — stdin/stdout driver for Cake engine (Linux)
// Input (one line):  COLOR DEPTH TIME_MS BM BK WM WK
//   COLOR: B (black to move) or W (white to move)
//   BM/BK/WM/WK: bitboard masks (decimal, Cake bit order)
// Output: BEST <from>-<to>          (quiet move, PDN squares)
//         BEST <from>x<to>x<...x>   (capture path, PDN squares)
//         BEST NONE                 (no move)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "structs.h"
#include "cakepp.h"
#include "consts.h"
#include "cake_misc.h"
#include "boolean.h"

#define BLACK 2
#define WHITE 1

extern int usethebook;

// PDN square (1..32) -> Cake bit index (0..31), same as SquareToBit in cake_misc.c
static int pdn_to_bit(int square) {
    int s = square - 1;
    int x = s % 4;
    int y = s / 4;
    return 4 * y + (3 - x);
}

// Cake bit -> PDN square, same table as notation() in cake_misc.c
static int bit_to_pdn(int bit) {
    static const int square[32] = {4,3,2,1,8,7,6,5,
        12,11,10,9,16,15,14,13,
        20,19,18,17,24,23,22,21,
        28,27,26,25,32,31,30,29};
    return square[bit & 31];
}

static int lsb_index(uint32_t x) {
    int i = 0;
    while (i < 32 && !((x >> i) & 1u)) i++;
    return i;
}

int main(void) {
    char line[4096];
    if (!fgets(line, sizeof(line), stdin)) return 1;

    char color_c = 'B';
    int depth = 15;
    double timems = 2000.0;
    long long bm=0, bk=0, wm=0, wk=0;
    if (sscanf(line, " %c %d %lf %lld %lld %lld %lld",
               &color_c, &depth, &timems, &bm, &bk, &wm, &wk) < 7) {
        printf("ERR bad input\n");
        return 1;
    }

    SEARCHINFO si;
    si.repcheck = malloc((MAXDEPTH + HISTORYOFFSET) * sizeof(REPETITION));
    resetsearchinfo(&si);
    usethebook = 0;
    char str[1024] = "";
    initcake(str);

    POSITION p;
    p.bm = (uint32_t)bm; p.bk = (uint32_t)bk;
    p.wm = (uint32_t)wm; p.wk = (uint32_t)wk;
    p.color = (color_c == 'W' || color_c == 'w') ? WHITE : BLACK;

    int playnow = 0;
    char outstr[1024] = "";
    double maxtime = timems / 1000.0;
    uint32_t maxnodes = 100000000;
    cake_getmove(&si, &p, 0, maxtime, depth, maxnodes, outstr, &playnow, 0, 1);

    // Rebuild movelist to find the best move's resulting position
    MOVE movelist[MAXMOVES];
    int values[MAXMOVES];
    int n = makemovelist(&si, &p, movelist, values, -1, 0);
    if (playnow < 0 || playnow >= n) {
        printf("BEST NONE\n");
        free(si.repcheck);
        return 0;
    }
    MOVE *best = &movelist[playnow];

    // from/to squares (PDN)
    uint32_t my_before = (p.color == BLACK) ? (uint32_t)(p.bm | p.bk) : (uint32_t)(p.wm | p.wk);
    uint32_t my_after  = (p.color == BLACK) ? (uint32_t)(best->bm | best->bk) : (uint32_t)(best->wm | best->wk);
    uint32_t from_bits = my_before & ~my_after;
    uint32_t to_bits   = my_after & ~my_before;
    int from_bit = lsb_index(from_bits);
    int to_bit = lsb_index(to_bits);
    int from_pdn = bit_to_pdn(from_bit);
    int to_pdn = bit_to_pdn(to_bit);

    int is_capture = 0;
    if (p.color == BLACK) {
        if ((best->wm | best->wk) != (p.wm | p.wk)) is_capture = 1;
    } else {
        if ((best->bm | best->bk) != (p.bm | p.bk)) is_capture = 1;
    }

    // Full path: for multi-captures, notation() only gives from/to.
    // Reconstruct intermediate landings by replaying single captures:
    // we report from and to; the Python side validates with its own movegen.
    printf("BEST %d%c%d\n", from_pdn, is_capture ? 'x' : '-', to_pdn);
    fflush(stdout);
    free(si.repcheck);
    (void)pdn_to_bit;
    return 0;
}
