#include <stdint.h>
#include <unistd.h>
#include <limits.h>
int booklookup(POSITION *p, int *value, int depth, uint32_t *remainingdepth, int *best, char str[256], HASHENTRY *book, int bookentries, int usethebook, FILE *fp);