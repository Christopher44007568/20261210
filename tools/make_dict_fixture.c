#include "gzflow_fixture.h"

#include <stdio.h>

static int write_bytes(const char *path, const uint8_t *data, size_t length) {
    FILE *file = fopen(path, "wb");
    if (file == NULL)
        return 0;
    size_t written = fwrite(data, 1, length, file);
    if (fclose(file) != 0 || written != length)
        return 0;
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 4) {
        fprintf(stderr, "usage: %s DICTIONARY OUTPUT_RAW OUTPUT_ZLIB_DICT\n",
                argv[0]);
        return 2;
    }

    static const uint8_t dictionary[] =
        "gzflow preset dictionary dependency fixture: repeating window "
        "vocabulary 0123456789 ABCDEFGHIJKLMNOPQRSTUVWXYZ. ";
    const size_t dictionary_length = sizeof(dictionary) - 1;

    enum { PAYLOAD_LENGTH = 8192 };
    static uint8_t payload[PAYLOAD_LENGTH];
    for (size_t i = 0; i < PAYLOAD_LENGTH; ++i)
        payload[i] = dictionary[i % dictionary_length];

    GzBuffer encoded;
    gz_buffer_init(&encoded);
    if (!gz_fixture_make_zlib_dictionary(payload, sizeof(payload),
                                          dictionary, dictionary_length,
                                          &encoded)) {
        fprintf(stderr, "failed to encode dictionary zlib fixture\n");
        return 1;
    }

    int ok = write_bytes(argv[1], dictionary, dictionary_length) &&
             write_bytes(argv[2], payload, sizeof(payload)) &&
             write_bytes(argv[3], encoded.data, encoded.length);
    gz_buffer_free(&encoded);
    return ok ? 0 : 1;
}
