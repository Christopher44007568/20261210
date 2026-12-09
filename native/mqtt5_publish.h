#ifndef MQTT5_PUBLISH_H
#define MQTT5_PUBLISH_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MQTT5_MAX_ALIAS 65535u
#define MQTT5_ERR_MESSAGE_SIZE 256

typedef enum {
    MQTT5_OK = 0,
    MQTT5_NEED_MORE = 1,
    MQTT5_ERROR = -1,
    MQTT5_CALLBACK_STOP = 2
} mqtt5_status;

typedef struct mqtt5_property {
    uint8_t identifier;
    uint8_t kind;       /* 0 byte, 1 u16, 2 u32, 3 VBI, 4 binary, 5 UTF-8, 6 string pair */
    uint64_t integer;
    const uint8_t *data;
    size_t length;
    size_t offset;      /* absolute stream offset of the property identifier */
} mqtt5_property;

typedef struct mqtt5_message {
    size_t sequence;
    size_t offset;
    size_t packet_end;
    size_t remaining_length_offset;
    size_t fixed_header_length;
    uint64_t remaining_length;
    size_t properties_offset;
    uint8_t header;
    uint8_t packet_type;
    uint8_t qos;
    uint8_t dup;
    uint8_t retain;
    uint16_t packet_identifier;
    uint16_t topic_alias;
    const uint8_t *topic;       /* resolved topic; valid only during callback */
    size_t topic_len;
    const uint8_t *wire_topic;
    size_t wire_topic_len;
    const uint8_t *payload;
    size_t payload_len;
    const uint8_t *properties_raw;
    size_t properties_raw_len;
    const mqtt5_property *properties;
    size_t property_count;
} mqtt5_message;

typedef int (*mqtt5_message_callback)(const mqtt5_message *message, void *user_data);

typedef struct mqtt5_error {
    int code;               /* MQTT reason code where applicable, otherwise 0x81 */
    size_t offset;
    char field[64];
    char message[MQTT5_ERR_MESSAGE_SIZE];
} mqtt5_error;

typedef struct mqtt5_parser mqtt5_parser;

mqtt5_parser *mqtt5_parser_new(uint16_t topic_alias_maximum);
void mqtt5_parser_free(mqtt5_parser *parser);

int mqtt5_parser_feed(
    mqtt5_parser *parser,
    const uint8_t *data,
    size_t length,
    mqtt5_message_callback callback,
    void *user_data,
    mqtt5_error *error
);

int mqtt5_parser_eof(const mqtt5_parser *parser, mqtt5_error *error);

size_t mqtt5_parser_memory_used(const mqtt5_parser *parser);
size_t mqtt5_parser_alias_count(const mqtt5_parser *parser);

/* One-shot convenience helper for contiguous buffers. */
int mqtt5_parse_buffer(
    const uint8_t *data,
    size_t length,
    uint16_t topic_alias_maximum,
    mqtt5_message_callback callback,
    void *user_data,
    mqtt5_error *error
);

const char *mqtt5_version(void);

#ifdef __cplusplus
}
#endif

#endif
