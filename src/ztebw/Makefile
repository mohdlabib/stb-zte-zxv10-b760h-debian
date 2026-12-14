# Cross-compile ztebw as a fully static ARM binary (runs both in the initramfs and in Debian).
CROSS_COMPILE ?= arm-linux-gnueabihf-
CC            := $(CROSS_COMPILE)gcc
STRIP         := $(CROSS_COMPILE)strip
CFLAGS        ?= -Os -Wall -Wextra -Werror -std=gnu11
LDFLAGS       ?= -static
OUT           ?= .

$(OUT)/ztebw: ztebw.c
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)
	$(STRIP) $@

clean:
	rm -f $(OUT)/ztebw

.PHONY: clean
