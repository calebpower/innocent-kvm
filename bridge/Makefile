# The bridge is one C file with no dependencies beyond the C library.
# Cross-compile for the switch by setting CC to a PowerPC 405 compiler.
CC ?= cc
CFLAGS ?= -O2
STRICT = -std=c99 -D_POSIX_C_SOURCE=200112L -D_DEFAULT_SOURCE -Wall -Wextra -Wpedantic

bridge: bridge.c
	$(CC) $(STRICT) $(CFLAGS) -o $@ bridge.c

clean:
	rm -f bridge

.PHONY: clean
