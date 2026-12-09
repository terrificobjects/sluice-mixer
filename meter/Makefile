CFLAGS ?= -O2 -Wall -Wextra -Wno-unused-parameter
PKG := $(shell pkg-config --cflags --libs libpipewire-0.3)

sluice-meter: sluice-meter.c
	$(CC) $(CFLAGS) -o $@ $< $(PKG) -lm

clean:
	rm -f sluice-meter

.PHONY: clean
