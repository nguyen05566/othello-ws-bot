// cake_main.c — Linux driver for Cake engine (port from testcake.c)
// Reads position from stdin, outputs best move
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include "structs.h"
#include "cakepp.h"
#include "consts.h"
#include "cake_misc.h"
#include "boolean.h"

#define BLACK 2
#define WHITE 1

extern int usethebook;

int main(int argc, char *argv[]) {
    char str[1024] = "";
    SEARCHINFO si;
    POSITION p;
    int playnow = 0;
    int depth = 15;
    double maxtime = 2.0;
    
    // Parse args: cake_main <depth> <time_ms> <fen>
    // FEN format: "B:W19,21,22,...:B1,2,3,..." (PDN format)
    if (argc > 1) depth = atoi(argv[1]);
    if (argc > 2) maxtime = atof(argv[2]) / 1000.0;
    
    // Init engine
    si.repcheck = malloc((MAXDEPTH + HISTORYOFFSET) * sizeof(REPETITION));
    resetsearchinfo(&si);
    usethebook = 0;  // disable book (no book file)
    initcake(str);
    
    // Default: initial position
    // Black men: 1-12, White men: 21-32 (PDN numbering 1-32)
    // In bitboard: bm = bits 0-11, wm = bits 20-31
    p.bm = 0xFFF;          // black men on squares 1-12
    p.wm = 0xFFF00000;     // white men on squares 21-32
    p.bk = 0;
    p.wk = 0;
    p.color = BLACK;
    
    // If FEN provided, parse it
    if (argc > 3) {
        // Simple FEN parse: "B:W21,22:B1,2" format
        char *fen = argv[3];
        // TODO: implement FEN parser
        printf("FEN parse not implemented, using initial position\n");
    }
    
    printboard(&p);
    printf("\nSearching depth %d, time %.1fs...\n", depth, maxtime);
    fflush(stdout);
    
    uint32_t maxnodes = 100000000;
    char outstr[1024] = "";
    cake_getmove(&si, &p, 0, maxtime, depth, maxnodes, outstr, &playnow, 0, 1);
    
    printf("\nEngine output: %s\n", outstr);
    printf("playnow (move index): %d\n", playnow);
    
    free(si.repcheck);
    return 0;
}
