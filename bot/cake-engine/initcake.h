#include <stdint.h>
#include <unistd.h>
#include <limits.h>
OLD_HASHENTRY *loadbook(unsigned int *bookentries, unsigned int *bookmovenum, FILE *fp);
HASHENTRY *inithashtable(int hashsize, FILE *logfile);
int initxors(int *ptr);
//int initbitoperations(unsigned char bitsinword[65536], unsigned char LSBarray[256]);
//int recbitcount(uint32_t n);

