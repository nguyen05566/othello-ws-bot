#include <stdint.h>
#include <unistd.h>
#include <limits.h>
/* movegen.h: function prototypes of movegen.c */

int makemovelist(SEARCHINFO *si, POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int bestindex, uint32_t killer);
void blackorderevaluation(SEARCHINFO *si, POSITION *p,MOVE ml[MAXMOVES],int values[MAXMOVES],int n);
void whiteorderevaluation(SEARCHINFO *si, POSITION *p,MOVE ml[MAXMOVES],int values[MAXMOVES],int n);
int getorderedmovelist(POSITION *p, MOVE movelist[MAXMOVES]);
int numberofmoves(MOVE m[MAXMOVES]);

// qs
#ifdef QSEARCH
int makeQSmovelist(POSITION *p, MOVE movelist[MAXMOVES]);
int makeSqueezemovelist(POSITION* p, MOVE* movelist); 
#endif

/* captgen.h: function prototypes for captgen.c */

int makecapturelist(POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], uint32_t bestindex);

static void blackmancapture1( POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void blackkingcapture1(POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void whitemancapture1( POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void whitekingcapture1(POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void blackmancapture2( POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void blackkingcapture2(POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void whitemancapture2( POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
static void whitekingcapture2(POSITION *p,MOVE movelist[MAXMOVES],int values[MAXMOVES], int *n, MOVE *partial, uint32_t square);
