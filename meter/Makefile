CFLAGS ?= -O2 -Wall -Wextra -Wno-unused-parameter
# stop or limit the damage if there ever is a memory bug
HARDEN := -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=3 -fstack-protector-strong \
          -fstack-clash-protection -fPIE -pie -Wl,-z,relro,-z,now,-z,noexecstack
PKG := $(shell pkg-config --cflags --libs libpipewire-0.3)

sluice-meter: sluice-meter.c
	$(CC) $(CFLAGS) $(HARDEN) -o $@ $< $(PKG) -lm

clean:
	rm -f sluice-meter

.PHONY: clean
