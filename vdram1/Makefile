CC = gcc
CFLAGS = -std=c11 -Wall -Wextra -Werror -O2
HARDEN = -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wl,-z,relro,-z,now
BINARY = build/mt6360-vdram1-hold1115-60s-r1-aarch64
PREBUILT = bin/mt6360-vdram1-hold1115-60s-r1-aarch64
TEST = build/test_observe1115

.PHONY: all check
all: $(BINARY) $(TEST)

build:
	mkdir -p build

$(BINARY): src/observe1115.c src/fixed_transport.h | build
	$(CC) $(CFLAGS) -static $(HARDEN) -o $@ src/observe1115.c

$(TEST): tests/test_observe1115.c src/observe1115.c src/fixed_transport.h | build
	$(CC) $(CFLAGS) -Isrc -Wl,--wrap=ioctl -o $@ tests/test_observe1115.c

check: all
	$(BINARY) --self-test
	$(TEST)
	sh -n scripts/mt6360-vdram1-hold1115-60s-r1.sh
	cmp $(BINARY) $(PREBUILT)
