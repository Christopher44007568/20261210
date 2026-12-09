CC ?= cc
CFLAGS ?= -std=c11 -O3 -march=native -Wall -Wextra -Wpedantic -Iinclude

ICU_LIB := $(shell ldconfig -p 2>/dev/null | awk '/libicuuc\.so\.74/ {print $$NF; exit}')
LIBS := $(ICU_LIB) -lm

BUILD := build
TARGET := $(BUILD)/iutf8
TEST_CORE := $(BUILD)/test_iutf8
TEST_ASAN := $(BUILD)/test_iutf8_asan
CLI_ASAN := $(BUILD)/iutf8_asan

CLI_SOURCES := src/iutf8.c src/iutf8_nfc_icu.c src/iutf8_cli.c
CORE_SOURCES := src/iutf8.c
ASAN_RUNTIME_DIR := $(dir $(shell $(CC) -print-file-name=libasan.so.8 2>/dev/null))
SANITIZE_LD_PATH := $(ASAN_RUNTIME_DIR):/lib/x86_64-linux-gnu

.PHONY: all test bench sanitize clean

all: $(TARGET) $(TEST_CORE)

$(BUILD):
	mkdir -p $(BUILD)

$(TARGET): $(CLI_SOURCES) include/iutf8.h include/iutf8_nfc.h | $(BUILD)
	$(CC) $(CFLAGS) $(CLI_SOURCES) $(LIBS) -o $@

$(TEST_CORE): tests/test_iutf8.c $(CORE_SOURCES) include/iutf8.h | $(BUILD)
	$(CC) -std=c11 -O2 -g -Wall -Wextra -Wpedantic -Iinclude \
		tests/test_iutf8.c $(CORE_SOURCES) -o $@

test: $(TEST_CORE)
	./$(TEST_CORE)

bench: $(TARGET)
	./$(TARGET) bench --bytes 67108864 --runs 7 --mode decode --chunk 65536
	./$(TARGET) bench --bytes 67108864 --runs 5 --mode nfc --chunk 65536

sanitize: $(TEST_ASAN) $(CLI_ASAN)
	LD_LIBRARY_PATH="$(SANITIZE_LD_PATH)" $(TEST_ASAN)

$(TEST_ASAN): tests/test_iutf8.c $(CORE_SOURCES) | $(BUILD)
	$(CC) -std=c11 -g -O1 -fsanitize=address,undefined \
		-fno-omit-frame-pointer -Wall -Wextra -Iinclude \
		tests/test_iutf8.c $(CORE_SOURCES) -o $@

$(CLI_ASAN): $(CLI_SOURCES) | $(BUILD)
	$(CC) -std=c11 -g -O1 -fsanitize=address,undefined \
		-fno-omit-frame-pointer -Wall -Wextra -Iinclude \
		$(CLI_SOURCES) $(LIBS) -o $@

clean:
	rm -rf $(BUILD)
