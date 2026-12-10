#include <stdint.h>
#include <unistd.h>
#include <limits.h>
#ifndef min
#define min(a,b) ((a)<(b)?(a):(b))
#endif
#ifndef max
#define max(a,b) ((a)>(b)?(a):(b))
#endif
/* structs.h: data structures for cake++ */

/*definitions for platform-independence*/
// aaargh, int is not in32 any more!




struct coor					/* coordinate structure for board coordinates */
	{
	int x;
	int y;
	};

struct CBmove				/* all the information you need about a move */
	{
	int ismove; 			/* kind of superfluous: is 0 if the move is not a valid move */
	int newpiece;			/* what type of piece appears on to */
	int oldpiece;			/* what disappears on from */
	struct coor from,to;	/* coordinates of the piece - in 8x8 notation!*/
	struct coor path[12];	/* intermediate path coordinates of the moving piece */
	struct coor del[12];	/* squares whose pieces are deleted after the move */
	int delpiece[12];		/* what is on these squares */
	};

typedef struct
	{
	int bm;
	int bk;
	int wm;
	int wk;
	} MATERIALCOUNT;

typedef struct
	{
	uint32_t key;
	uint32_t lock;
	} HASH;

typedef struct
	{
	uint32_t hash;
	int irreversible;
	} REPETITION;

typedef struct
	{
	uint64_t negamax;				// most of these should be changed to unsigned long long
	uint64_t iidnegamax;
	uint64_t qsearch;
	uint64_t qsearchfail;
	uint64_t qsearchsuccess;
	uint64_t csearch;
	uint64_t leaf;					// in particular this one
	uint64_t leafdepth;			// and this one
	uint64_t cutoffs;
	uint64_t cutoffsatfirst;
	uint64_t dblookup;
	uint64_t dblookupsuccess;
	uint64_t dblookupfail;
	uint64_t hashlookup;
	uint64_t hashlookupsuccess;
	uint64_t hashstores;
	uint64_t spalookups;
	uint64_t spasuccess;
	int aborted; 
	int maxdepth;
	int realdepth;
	int depth; 
	int bm;
	int bk;
	int wm;
	int wk;
	int Gbestindex;
	int searchmode;
	int allscores;
	int age; 
	int value; 
	int *play;				// is set to 1 by the interface if the search should be stopped
	char *out;				// is the address to write output to
	HASH hash;
	MATERIALCOUNT matcount;
	REPETITION *repcheck;
	double start;
	double maxtime;
	double aborttime;		
	unsigned int history[32][32];
	int gamehistflag; 
	} SEARCHINFO;


typedef struct
	{
	uint32_t hashkey;
	int value:14;
	unsigned int color:2;
	} BOOKHT_ENTRY;

typedef struct
	{
	uint32_t lock;
	int value : 14;
	unsigned int color : 2; 
	uint16_t depth; 
	} SPA_ENTRY;


typedef struct 
	{
	uint32_t bm;
	uint32_t bk;
	uint32_t wm;
	uint32_t wk;
	int color;
	} POSITION;

typedef struct
{
	uint32_t bm;
	uint32_t bk;
	uint32_t wm;
	uint32_t wk;
	int color;
	int value;
	int staticeval;
	int gameresult;
} EVALUATEDPOSITION;

typedef struct 
	{
	uint32_t bm;
	uint32_t bk;
	uint32_t wm;
	uint32_t wk;
	} OLDPOSITION;


typedef struct 
	{
	uint32_t bm;
	uint32_t wm;
	} MANPOSITION;

typedef struct
	{
	uint32_t black;
	uint32_t white;
	uint32_t kings;
	unsigned int best:6;
	unsigned int color:2;
	unsigned int depth:10;
	int value:14;
	} LEARNENTRY;

typedef struct 
	{
	uint32_t bm;
	uint32_t bk;
	uint32_t wm;
	uint32_t wk;
	} MOVE;

typedef struct
	{
	int freebk;				// number of untrapped black kings
	int freewk;				// number of untrapped white kings
	uint32_t untrappedbk;		// bitmap of untrapped black kings
	uint32_t untrappedwk;		// bitmap of untrapped white kings
	} KINGINFO;


typedef struct
// struct hashentry needs 8 bytes 
	{
	uint32_t  lock;
	unsigned int best : 5;		// could be 5 bits
	int value:12;				// value is 12 bits because +-MATE is 4000 
	unsigned int color:1;		// could encode color in lock
	unsigned int ispvnode:1;
	unsigned int depth : 9;		// could be 9 bits
	unsigned int valuetype:2;		// could be 1 bit as MTD only does upper/lower
	unsigned int age : 2;
	} HASHENTRY;

// I could use a 2-bit age field easily, and a 3 bit age field a bit more complexly with color in lock



typedef struct
// struct hashentry needs 8 bytes 
{
	uint32_t  lock;
	unsigned int best : 6;		// could be 5 bits
	int value : 12;				// value is 12 bits because +-MATE is 4000 
	unsigned int color : 1;		// could encode color in lock
	unsigned int ispvnode : 1;
	unsigned int depth : 10;		// could be 9 bits
	unsigned int valuetype : 2;		// could be 1 bit as MTD only does upper/lower
} OLD_HASHENTRY;



struct bookhashentry
	// bookhashentry is the struct used for the book hashtable
	// we can store 3 moves per position.
	{
	uint32_t  lock;
	unsigned int color:2;
	unsigned int best:6;
	int value:14;
	unsigned int depth:10;
	};

struct dbhashentry
	{
	unsigned int lock: 28;
	unsigned int color: 2;
	unsigned int result: 2;
	};

typedef struct 
	{
	struct hashentry *pointer;
	uint32_t size;
	int bucketsize;
	} HASHTABLE;


typedef struct
	{
	int material;
	int selftrap;
	int men;
	int backrank;
	int cramp;
	int hold;
	int runaway;
	int king;
	int king_man;
	int compensation;
	} EVALUATION;