// Included first in every FFmpeg file that prints or exits: inside an app
// stdout and stderr are shared, and exit() would close the app.
#ifndef ORBIDA_IO_H
#define ORBIDA_IO_H
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

extern FILE *orbida_out, *orbida_err;
void orbida_exit(int code) __attribute__((noreturn));
int orbida_main(int argc, char **argv);

#undef stdout
#undef stderr
#undef printf
#undef vprintf
#define stdout orbida_out
#define stderr orbida_err
#define printf(...) fprintf(orbida_out, __VA_ARGS__)
#define vprintf(format, list) vfprintf(orbida_out, format, list)
#endif
