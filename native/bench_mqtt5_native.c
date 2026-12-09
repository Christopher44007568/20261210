#define _POSIX_C_SOURCE 199309L

#include "mqtt5_publish.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static size_t encode_vbi(uint8_t *out, uint64_t value) {
    size_t n = 0;
    do {
        uint8_t digit = (uint8_t)(value & 0x7F);
        value >>= 7;
        if (value) digit |= 0x80;
        out[n++] = digit;
    } while (value);
    return n;
}

static size_t put_u16(uint8_t *out, uint16_t value) {
    out[0] = (uint8_t)(value >> 8);
    out[1] = (uint8_t)value;
    return 2;
}

static size_t build_packet(uint8_t *out, int index, size_t payload_size) {
    uint8_t *body = malloc(256 + payload_size + 64);
    if (body == NULL) {
        fprintf(stderr, "bench allocation failed\n");
        exit(2);
    }
    size_t body_len = 0;
    const char *topic = "iot/devices/device-001/telemetry";
    size_t topic_len = strlen(topic);
    body_len += put_u16(body + body_len, (uint16_t)topic_len);
    memcpy(body + body_len, topic, topic_len);
    body_len += topic_len;
    body_len += put_u16(body + body_len, (uint16_t)(index % 65535 + 1));

    uint8_t props[256];
    size_t props_len = 0;
    props[props_len++] = 0x01; props[props_len++] = 0x01;
    props[props_len++] = 0x02;
    uint32_t expiry = (uint32_t)(index % 100000);
    props[props_len++] = (uint8_t)(expiry >> 24);
    props[props_len++] = (uint8_t)(expiry >> 16);
    props[props_len++] = (uint8_t)(expiry >> 8);
    props[props_len++] = (uint8_t)expiry;
    const char *content = "application/json";
    size_t content_len = strlen(content);
    props[props_len++] = 0x03;
    props_len += put_u16(props + props_len, (uint16_t)content_len);
    memcpy(props + props_len, content, content_len);
    props_len += content_len;
    const char *key = "device";
    const char *value = "dev-001";
    props[props_len++] = 0x26;
    size_t key_len = strlen(key), value_len = strlen(value);
    props_len += put_u16(props + props_len, (uint16_t)key_len);
    memcpy(props + props_len, key, key_len); props_len += key_len;
    props_len += put_u16(props + props_len, (uint16_t)value_len);
    memcpy(props + props_len, value, value_len); props_len += value_len;
    props[props_len++] = 0x23;
    props_len += put_u16(props + props_len, (uint16_t)(index % 16 + 1));

    body[body_len++] = (uint8_t)props_len;
    memcpy(body + body_len, props, props_len);
    body_len += props_len;

    const char *prefix = "{\"i\":";
    size_t prefix_len = strlen(prefix);
    memcpy(body + body_len, prefix, prefix_len); body_len += prefix_len;
    char number[16];
    int number_len = snprintf(number, sizeof(number), "%d", index);
    memcpy(body + body_len, number, (size_t)number_len); body_len += (size_t)number_len;
    memset(body + body_len, 'A', payload_size);
    body_len += payload_size;
    memcpy(body + body_len, "}", 1); body_len += 1;
    if (body_len > 256 + payload_size + 64) {
        fprintf(stderr, "bench packet body too small\n");
        free(body);
        exit(2);
    }

    size_t header_len = 1 + encode_vbi(out + 1, body_len);
    out[0] = 0x32; /* PUBLISH QoS 1 */
    encode_vbi(out + 1, body_len);
    memcpy(out + header_len, body, body_len);
    free(body);
    return header_len + body_len;
}

typedef struct {
    uint64_t count;
    uint64_t payload_bytes;
} bench_state;

static int on_message(const mqtt5_message *message, void *user_data) {
    bench_state *state = user_data;
    state->count++;
    state->payload_bytes += message->payload_len;
    if (message->topic_len == 0 || message->payload_len == 0) return 1;
    return 0;
}

int main(int argc, char **argv) {
    size_t packet_count = argc > 1 ? (size_t)strtoull(argv[1], NULL, 10) : 200000;
    size_t payload_size = argc > 2 ? (size_t)strtoull(argv[2], NULL, 10) : 64;
    size_t chunk_size = argc > 3 ? (size_t)strtoull(argv[3], NULL, 10) : (1u << 16);

    size_t per_packet = 512 + payload_size;
    uint8_t *stream = malloc(packet_count * per_packet);
    if (!stream) return 2;
    size_t total = 0;
    for (size_t i = 0; i < packet_count; ++i) {
        total += build_packet(stream + total, (int)i, payload_size);
    }

    mqtt5_error error;
    bench_state state = {0, 0};
    uint64_t start = now_ns();
    int status = MQTT5_OK;
    if (chunk_size == 0) {
        status = mqtt5_parse_buffer(stream, total, 16, on_message, &state, &error);
    } else {
        mqtt5_parser *parser = mqtt5_parser_new(16);
        if (!parser) return 2;
        for (size_t offset = 0; offset < total; offset += chunk_size) {
            size_t length = total - offset < chunk_size ? total - offset : chunk_size;
            status = mqtt5_parser_feed(parser, stream + offset, length,
                                        on_message, &state, &error);
            if (status != MQTT5_OK) break;
        }
        if (status == MQTT5_OK) status = mqtt5_parser_eof(parser, &error);
        fprintf(stderr, "native parser memory=%zu bytes aliases=%zu\n",
                mqtt5_parser_memory_used(parser), mqtt5_parser_alias_count(parser));
        mqtt5_parser_free(parser);
    }
    uint64_t elapsed = now_ns() - start;
    double seconds = elapsed / 1e9;
    double mbps = total / 1000000.0 / seconds;
    printf("status=%d packets=%llu expected=%zu bytes=%zu elapsed=%.6fs throughput=%.1f MB/s payloads=%llu\n",
           status, (unsigned long long)state.count, packet_count, total,
           seconds, mbps, (unsigned long long)state.payload_bytes);
    if (status != MQTT5_OK) {
        fprintf(stderr, "error code=0x%x offset=%zu field=%s message=%s\n",
                error.code, error.offset, error.field, error.message);
        return 1;
    }
    free(stream);
    return 0;
}
