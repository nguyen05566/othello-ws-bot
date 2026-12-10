// egdb_stub.c — Linux stub for Kingsrow EGDB (no database files bundled).
// Returns "not found" so Cake falls back to its built-in dblookup / search.
#include "egdb.h"

EGDB_DRIVER *egdb_open(EGDB_BITBOARD_TYPE bitboard_type, int pieces,
                       int cache_mb, const char *directory,
                       void (*msg_fn)(char *)) {
    (void)bitboard_type; (void)pieces; (void)cache_mb;
    (void)directory; (void)msg_fn;
    return 0;
}

int egdb_identify(const char *directory, EGDB_TYPE *egdb_type, int *max_pieces) {
    (void)directory; (void)egdb_type; (void)max_pieces;
    return -1;  // non-zero: no database found
}
