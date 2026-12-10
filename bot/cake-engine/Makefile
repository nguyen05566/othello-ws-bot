CC = gcc
CFLAGS = -O2 -std=c99 -Wno-unused-variable -Wno-unused-but-set-variable -w -Wno-incompatible-pointer-types -Wno-int-conversion -Wno-implicit-function-declaration
LDFLAGS = -lm

SRCS = boolean.c cake_book.c cake_eval_parametrized.c cake_misc.c cakepp.c dblookup.c initcake.c move_gen.c pattern.c bookht.c cake_driver.c app_instance.c egdb_stub.c
OBJS = $(SRCS:.c=.o)

cake: $(OBJS)
	$(CC) $(CFLAGS) -o $@ $(OBJS) $(LDFLAGS)

%.o: %.c
	$(CC) $(CFLAGS) -c $< -o $@

clean:
	rm -f $(OBJS) cake

.PHONY: clean
