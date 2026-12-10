// app_instance.c — Linux stub (original uses Windows named semaphore).
// On Linux we always run as instance 0; suffix handling is a no-op.
#include "app_instance.h"

int get_app_instance(char *name, int *app_instance) {
    (void)name;
    if (app_instance) *app_instance = 0;
    return 0;
}

void close_app_instance(void) {
}
