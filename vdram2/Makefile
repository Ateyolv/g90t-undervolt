CC = gcc
CFLAGS = -std=c11 -Wall -Wextra -Werror -O2
HARDEN = -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wl,-z,relro,-z,now
BINARY = build/mt6360-vdram2-hold590-60s-r2-aarch64
TEST = build/test_observe590

.PHONY: all check
all: $(BINARY) $(TEST)

build:
	mkdir -p build

$(BINARY): src/observe590.c src/fixed_transport.h | build
	$(CC) $(CFLAGS) -static $(HARDEN) -o $@ src/observe590.c

$(TEST): tests/test_observe590.c src/observe590.c src/fixed_transport.h | build
	$(CC) $(CFLAGS) -Isrc -Wl,--wrap=ioctl -o $@ tests/test_observe590.c

check: all
	$(BINARY) --self-test
	$(TEST) --self-test
	sh -n scripts/mt6360-vdram2-hold590-60s-r2.sh
