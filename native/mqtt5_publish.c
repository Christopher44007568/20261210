#include "mqtt5_publish.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MQTT5_PROP_BYTE 0
#define MQTT5_PROP_U16 1
#define MQTT5_PROP_U32 2
#define MQTT5_PROP_VBI 3
#define MQTT5_PROP_BINARY 4
#define MQTT5_PROP_UTF8 5
#define MQTT5_PROP_STRING_PAIR 6

typedef struct alias_entry {
    uint16_t alias;
    uint16_t length;
    char *topic;
} alias_entry;

typedef struct alias_table {
    alias_entry *entries;
    size_t capacity;
    size_t count;
} alias_table;

struct mqtt5_parser {
    uint8_t *buffer;
    size_t length;
    size_t capacity;
    size_t base_offset;
    size_t total_fed;
    size_t sequence;
    uint16_t alias_maximum;
    alias_table aliases;
    mqtt5_property *properties;
    size_t property_capacity;
    size_t property_count_for_message;
    int failed;
};

static void set_error(mqtt5_error *error, int code, size_t offset,
                      const char *field, const char *message) {
    if (error == NULL) return;
    memset(error, 0, sizeof(*error));
    error->code = code;
    error->offset = offset;
    if (field != NULL) {
        snprintf(error->field, sizeof(error->field), "%s", field);
    }
    snprintf(error->message, sizeof(error->message), "%s", message);
}

static int buffer_reserve(mqtt5_parser *parser, size_t additional) {
    if (parser->length + additional <= parser->capacity) return 0;
    size_t new_capacity = parser->capacity == 0 ? 4096 : parser->capacity;
    while (new_capacity < parser->length + additional) {
        size_t required = parser->length + additional;
        new_capacity = required + 4096;
        if (new_capacity < required) return -1;
        break;
    }
    uint8_t *new_buffer = realloc(parser->buffer, new_capacity);
    if (new_buffer == NULL) return -1;
    parser->buffer = new_buffer;
    parser->capacity = new_capacity;
    return 0;
}

static int alias_table_init(alias_table *table) {
    table->capacity = 256;
    table->count = 0;
    table->entries = calloc(table->capacity, sizeof(alias_entry));
    return table->entries ? 0 : -1;
}

static void alias_table_free(alias_table *table) {
    for (size_t i = 0; i < table->capacity; ++i) free(table->entries[i].topic);
    free(table->entries);
    memset(table, 0, sizeof(*table));
}

static uint64_t alias_hash(uint16_t alias) {
    uint64_t x = alias;
    x ^= x >> 30; x *= 0xbf58476d1ce4e5b9ULL; x ^= x >> 27;
    x *= 0x94d049bb133111ebULL; x ^= x >> 31;
    return x;
}

static alias_entry *alias_find(const alias_table *table, uint16_t alias) {
    if (table->entries == NULL || table->capacity == 0) return NULL;
    size_t mask = table->capacity - 1;
    size_t index = alias_hash(alias) & mask;
    for (size_t probes = 0; probes < table->capacity; ++probes) {
        alias_entry *entry = &table->entries[index];
        if (entry->topic == NULL) return NULL;
        if (entry->alias == alias) return entry;
        index = (index + 1) & mask;
    }
    return NULL;
}

static int alias_table_resize(alias_table *table, size_t new_capacity) {
    alias_entry *old = table->entries;
    alias_entry *fresh = calloc(new_capacity, sizeof(alias_entry));
    if (fresh == NULL) return -1;
    alias_table replacement = {fresh, new_capacity, table->count};
    for (size_t i = 0; i < table->capacity; ++i) {
        if (old[i].topic == NULL) continue;
        size_t mask = new_capacity - 1;
        size_t index = alias_hash(old[i].alias) & mask;
        while (fresh[index].topic != NULL) index = (index + 1) & mask;
        fresh[index] = old[i];
    }
    free(old);
    *table = replacement;
    return 0;
}

static int alias_bind(alias_table *table, uint16_t alias,
                      const uint8_t *topic, size_t topic_len) {
    alias_entry *existing = alias_find(table, alias);
    if (existing != NULL) {
        char *copy = realloc(existing->topic, topic_len + 1);
        if (copy == NULL) return -1;
        memcpy(copy, topic, topic_len);
        copy[topic_len] = '\0';
        existing->topic = copy;
        existing->length = (uint16_t)topic_len;
        return 0;
    }
    if (table->count * 10 >= table->capacity * 7) {
        if (alias_table_resize(table, table->capacity * 2) != 0) return -1;
    }
    char *copy = malloc(topic_len + 1);
    if (copy == NULL) return -1;
    memcpy(copy, topic, topic_len);
    copy[topic_len] = '\0';
    size_t mask = table->capacity - 1;
    size_t index = alias_hash(alias) & mask;
    while (table->entries[index].topic != NULL) index = (index + 1) & mask;
    table->entries[index] = (alias_entry){alias, (uint16_t)topic_len, copy};
    ++table->count;
    return 0;
}

static int decode_vbi(const uint8_t *buffer, size_t length, size_t position,
                      uint64_t *value, size_t *size_out, int *need_more) {
    uint64_t result = 0;
    size_t start = position;
    *need_more = 0;
    for (size_t size = 1; size <= 4; ++size) {
        if (position >= length) {
            *need_more = 1;
            return MQTT5_NEED_MORE;
        }
        uint8_t byte = buffer[position++];
        result |= (uint64_t)(byte & 0x7Fu) << (7u * (size - 1));
        if ((byte & 0x80u) == 0) {
            uint64_t minimum[] = {0, 128, 16384, 2097152};
            if (result < minimum[size - 1]) return MQTT5_ERROR;
            if (value) *value = result;
            if (size_out) *size_out = position - start;
            return MQTT5_OK;
        }
    }
    return MQTT5_ERROR;
}

static int valid_utf8_and_no_nul(const uint8_t *data, size_t length, size_t *nul_offset) {
    size_t i = 0;
    if (nul_offset) *nul_offset = (size_t)-1;
    while (i < length) {
        uint8_t byte = data[i];
        if (byte == 0x00) {
            if (nul_offset) *nul_offset = i;
            return 0;
        }
        if (byte < 0x80) { ++i; continue; }
        size_t extra;
        uint32_t codepoint;
        if ((byte & 0xE0) == 0xC0) {
            extra = 1; codepoint = byte & 0x1F;
        } else if ((byte & 0xF0) == 0xE0) {
            extra = 2; codepoint = byte & 0x0F;
        } else if ((byte & 0xF8) == 0xF0) {
            extra = 3; codepoint = byte & 0x07;
        } else {
            return 0;
        }
        if (i + extra >= length) return 0;
        for (size_t j = 1; j <= extra; ++j) {
            uint8_t continuation = data[i + j];
            if ((continuation & 0xC0) != 0x80) return 0;
            codepoint = (codepoint << 6) | (continuation & 0x3F);
        }
        if ((codepoint >= 0xD800 && codepoint <= 0xDFFF) ||
            (extra == 1 && codepoint < 0x80) ||
            (extra == 2 && codepoint < 0x800) ||
            (extra == 3 && codepoint < 0x10000) ||
            codepoint > 0x10FFFF) {
            return 0;
        }
        i += extra + 1;
    }
    return 1;
}

static int property_kind(uint8_t identifier) {
    switch (identifier) {
        case 1: case 23: case 25: case 36: case 37: case 40: case 41: case 42:
            return MQTT5_PROP_BYTE;
        case 19: case 33: case 34: case 35:
            return MQTT5_PROP_U16;
        case 2: case 17: case 24: case 39:
            return MQTT5_PROP_U32;
        case 11:
            return MQTT5_PROP_VBI;
        case 9: case 22:
            return MQTT5_PROP_BINARY;
        case 3: case 8: case 18: case 21: case 26: case 28: case 31:
            return MQTT5_PROP_UTF8;
        case 38:
            return MQTT5_PROP_STRING_PAIR;
        default:
            return -1;
    }
}

static const char *field_name_for_identifier(uint8_t identifier);

static int properties_reserve(mqtt5_parser *parser, size_t count) {
    if (count <= parser->property_capacity) return 0;
    size_t capacity = parser->property_capacity == 0 ? 16 : parser->property_capacity;
    while (capacity < count) capacity *= 2;
    mqtt5_property *fresh = realloc(parser->properties, capacity * sizeof(*fresh));
    if (fresh == NULL) return -1;
    parser->properties = fresh;
    parser->property_capacity = capacity;
    return 0;
}

/* Walk and validate the property block, recording compact entries and alias. */
static int parse_properties_block(
    mqtt5_parser *parser,
    const uint8_t *buffer,
    size_t properties_start,
    size_t properties_end,
    size_t base_offset,
    uint16_t *topic_alias_out,
    mqtt5_error *error
) {
    size_t cursor = properties_start;
    size_t count = 0;
    int seen_alias = 0;
    uint8_t current_identifier = 0;
    *topic_alias_out = 0;

    while (cursor < properties_end) {
        size_t id_offset = cursor;
        uint64_t identifier_value = 0;
        size_t id_size = 0;
        int need_more = 0;
        int status = decode_vbi(buffer, properties_end, cursor, &identifier_value,
                               &id_size, &need_more);
        if (status == MQTT5_NEED_MORE) {
            set_error(error, 0x81, base_offset + cursor, "property.identifier",
                      "truncated property identifier");
            return MQTT5_ERROR;
        }
        if (status == MQTT5_ERROR || identifier_value > 255) {
            set_error(error, 0x81, base_offset + id_offset, "property.identifier",
                      "invalid property identifier encoding");
            return MQTT5_ERROR;
        }
        uint8_t identifier = (uint8_t)identifier_value;
        current_identifier = identifier;
        cursor += id_size;
        int kind = property_kind(identifier);
        if (kind < 0) {
            parser->property_count_for_message = count;
            /* Unknown extension: retain the exact raw block in the message and
             * leave semantic framing to the Python compatibility layer. */
            return MQTT5_OK;
        }
        if (identifier == 35) {
            if (seen_alias) {
                set_error(error, 0x81, base_offset + id_offset, "topic_alias",
                          "Topic Alias appears more than once");
                return MQTT5_ERROR;
            }
            seen_alias = 1;
        }
        if (properties_reserve(parser, count + 1) != 0) {
            set_error(error, 0x81, base_offset + cursor, "properties", "out of memory");
            return MQTT5_ERROR;
        }
        mqtt5_property *property = &parser->properties[count++];
        memset(property, 0, sizeof(*property));
        property->identifier = identifier;
        property->kind = (uint8_t)kind;
        property->offset = base_offset + id_offset;
        property->data = buffer + cursor;
        property->length = 0;

        switch (kind) {
            case MQTT5_PROP_BYTE:
                if (cursor + 1 > properties_end) goto truncated_property;
                property->integer = buffer[cursor];
                cursor += 1;
                property->length = 1;
                break;
            case MQTT5_PROP_U16:
                if (cursor + 2 > properties_end) goto truncated_property;
                property->integer = ((uint16_t)buffer[cursor] << 8) | buffer[cursor + 1];
                cursor += 2;
                property->length = 2;
                if (identifier == 35) *topic_alias_out = (uint16_t)property->integer;
                break;
            case MQTT5_PROP_U32:
                if (cursor + 4 > properties_end) goto truncated_property;
                property->integer = ((uint64_t)buffer[cursor] << 24) |
                                    ((uint64_t)buffer[cursor + 1] << 16) |
                                    ((uint64_t)buffer[cursor + 2] << 8) |
                                    (uint64_t)buffer[cursor + 3];
                cursor += 4;
                property->length = 4;
                break;
            case MQTT5_PROP_VBI: {
                uint64_t value = 0;
                size_t size = 0;
                int more = 0;
                int decoded = decode_vbi(buffer, properties_end, cursor, &value, &size, &more);
                if (decoded != MQTT5_OK) goto truncated_property;
                property->integer = value;
                cursor += size;
                property->length = size;
                if (identifier == 11 && value == 0) {
                    set_error(error, 0x82, base_offset + cursor - size,
                              "subscription_identifier", "Subscription Identifier must be non-zero");
                    return MQTT5_ERROR;
                }
                break;
            }
            case MQTT5_PROP_STRING_PAIR: {
                size_t pair_start = cursor;
                if (cursor + 2 > properties_end) goto truncated_property;
                size_t key_len = ((size_t)buffer[cursor] << 8) | buffer[cursor + 1];
                size_t key_start = cursor + 2;
                size_t key_end = key_start + key_len;
                if (key_end + 2 > properties_end) goto truncated_property;
                size_t value_len = ((size_t)buffer[key_end] << 8) | buffer[key_end + 1];
                size_t value_start = key_end + 2;
                size_t value_end = value_start + value_len;
                if (value_end > properties_end) goto truncated_property;
                size_t nul = 0;
                if (!valid_utf8_and_no_nul(buffer + key_start, key_len, &nul) ||
                    !valid_utf8_and_no_nul(buffer + value_start, value_len, &nul)) {
                    set_error(error, 0x81, base_offset + key_start,
                              "user_property", "invalid UTF-8 in User Property");
                    return MQTT5_ERROR;
                }
                property->data = buffer + pair_start;
                property->length = value_end - pair_start;
                cursor = value_end;
                break;
            }
            case MQTT5_PROP_BINARY:
            case MQTT5_PROP_UTF8: {
                if (cursor + 2 > properties_end) goto truncated_property;
                size_t length = ((size_t)buffer[cursor] << 8) | buffer[cursor + 1];
                size_t value_start = cursor + 2;
                size_t value_end = value_start + length;
                if (value_end > properties_end) goto truncated_property;
                if (kind == MQTT5_PROP_UTF8) {
                    size_t nul = 0;
                    if (!valid_utf8_and_no_nul(buffer + value_start, length, &nul)) {
                        set_error(error, 0x81, base_offset + value_start + (nul == (size_t)-1 ? 0 : nul),
                                  "property.value", "invalid UTF-8 or NUL in string property");
                        return MQTT5_ERROR;
                    }
                }
                property->data = buffer + value_start;
                property->length = length;
                cursor = value_end;
                break;
            }
        }
    }
    parser->property_count_for_message = count;
    return MQTT5_OK;

truncated_property:
    set_error(error, 0x81, base_offset + cursor, field_name_for_identifier(current_identifier),
              "truncated or out-of-bounds property value");
    return MQTT5_ERROR;
}

static const char *field_name_for_identifier(uint8_t identifier) {
    switch (identifier) {
        case 1: return "payload_format_indicator";
        case 2: return "message_expiry_interval";
        case 3: return "content_type";
        case 8: return "response_topic";
        case 9: return "correlation_data";
        case 11: return "subscription_identifier";
        case 35: return "topic_alias";
        case 38: return "user_property";
        default: return "property";
    }
}

static int parse_one_packet(
    mqtt5_parser *parser,
    size_t packet_start,
    size_t packet_end,
    size_t rl_size,
    uint64_t remaining_length,
    mqtt5_message_callback callback,
    void *user_data,
    mqtt5_error *error,
    int *callback_stop
) {
    const uint8_t *buffer = parser->buffer;
    size_t base = parser->base_offset;
    uint8_t header = buffer[packet_start];
    uint8_t packet_type = header >> 4;
    uint8_t flags = header & 0x0F;
    uint8_t qos = (flags >> 1) & 0x03;
    if (packet_type != 3) {
        set_error(error, 0x81, base + packet_start, "fixed_header.packet_type",
                  "expected a PUBLISH packet");
        return MQTT5_ERROR;
    }
    if (qos == 3) {
        set_error(error, 0x81, base + packet_start, "fixed_header.qos",
                  "PUBLISH QoS level 3 is reserved");
        return MQTT5_ERROR;
    }

    size_t fixed_header_length = 1 + rl_size;
    size_t cursor = packet_start + fixed_header_length;
    if (cursor + 2 > packet_end) {
        set_error(error, 0x81, base + cursor, "topic_name", "truncated topic length");
        return MQTT5_ERROR;
    }
    size_t wire_topic_len = ((size_t)buffer[cursor] << 8) | buffer[cursor + 1];
    size_t topic_length_offset = cursor;
    cursor += 2;
    size_t wire_topic_start = cursor;
    size_t wire_topic_end = wire_topic_start + wire_topic_len;
    if (wire_topic_end > packet_end) {
        set_error(error, 0x81, base + topic_length_offset, "topic_name",
                  "topic length exceeds remaining length");
        return MQTT5_ERROR;
    }
    size_t nul_offset = 0;
    if (!valid_utf8_and_no_nul(buffer + wire_topic_start, wire_topic_len, &nul_offset)) {
        size_t bad = nul_offset == (size_t)-1 ? 0 : nul_offset;
        set_error(error, 0x81, base + wire_topic_start + bad, "topic_name",
                  "invalid UTF-8 or NUL in topic name");
        return MQTT5_ERROR;
    }
    cursor = wire_topic_end;

    uint16_t packet_identifier = 0;
    if (qos > 0) {
        if (cursor + 2 > packet_end) {
            set_error(error, 0x81, base + cursor, "packet_identifier",
                     "truncated packet identifier");
            return MQTT5_ERROR;
        }
        packet_identifier = (uint16_t)(((uint16_t)buffer[cursor] << 8) | buffer[cursor + 1]);
        if (packet_identifier == 0) {
            set_error(error, 0x82, base + cursor, "packet_identifier",
                     "PUBLISH packet identifier must be non-zero");
            return MQTT5_ERROR;
        }
        cursor += 2;
    }

    uint64_t property_length_value = 0;
    size_t property_length_size = 0;
    int need_more = 0;
    int vbi_status = decode_vbi(buffer, packet_end, cursor, &property_length_value,
                                &property_length_size, &need_more);
    if (vbi_status != MQTT5_OK) {
        set_error(error, 0x81, base + cursor, "property_length",
                  "truncated or invalid property length");
        return MQTT5_ERROR;
    }
    size_t properties_start = cursor + property_length_size;
    size_t properties_end = properties_start + (size_t)property_length_value;
    if (properties_end > packet_end) {
        set_error(error, 0x81, base + cursor, "property_length",
                  "property length exceeds remaining length");
        return MQTT5_ERROR;
    }

    parser->property_count_for_message = 0;
    uint16_t topic_alias = 0;
    int props_status = parse_properties_block(
        parser, buffer, properties_start, properties_end, base, &topic_alias, error
    );
    if (props_status != MQTT5_OK) return MQTT5_ERROR;
    size_t property_count = parser->property_count_for_message;
    size_t alias_value_offset = base + properties_start;
    for (size_t i = 0; i < property_count; ++i) {
        if (parser->properties[i].identifier == 35) {
            alias_value_offset = parser->properties[i].offset + 1;
            break;
        }
    }

    size_t payload_start = properties_end;
    size_t payload_len = packet_end - payload_start;
    const uint8_t *resolved_topic = buffer + wire_topic_start;
    size_t resolved_topic_len = wire_topic_len;

    if (topic_alias != 0) {
        if (topic_alias > parser->alias_maximum) {
                set_error(error, 0x94, alias_value_offset, "topic_alias",
                       "Topic Alias exceeds negotiated maximum");
            return MQTT5_ERROR;
        }
        if (wire_topic_len != 0) {
            if (alias_bind(&parser->aliases, topic_alias,
                           buffer + wire_topic_start, wire_topic_len) != 0) {
                set_error(error, 0x81, base + properties_start, "topic_alias", "out of memory");
                return MQTT5_ERROR;
            }
            alias_entry *entry = alias_find(&parser->aliases, topic_alias);
            resolved_topic = (const uint8_t *)entry->topic;
            resolved_topic_len = entry->length;
        } else {
            alias_entry *entry = alias_find(&parser->aliases, topic_alias);
            if (entry == NULL) {
                set_error(error, 0x82, alias_value_offset, "topic_alias",
                          "Topic Alias has no binding and topic name is empty");
                return MQTT5_ERROR;
            }
            resolved_topic = (const uint8_t *)entry->topic;
            resolved_topic_len = entry->length;
        }
    } else if (wire_topic_len == 0) {
        set_error(error, 0x82, base + topic_length_offset, "topic_name",
                  "empty topic requires a Topic Alias");
        return MQTT5_ERROR;
    }

    mqtt5_message message;
    memset(&message, 0, sizeof(message));
    message.sequence = parser->sequence++;
    message.offset = base + packet_start;
    message.packet_end = base + packet_end;
    message.remaining_length_offset = base + packet_start + 1;
    message.fixed_header_length = fixed_header_length;
    message.remaining_length = remaining_length;
    message.properties_offset = base + properties_start;
    message.header = header;
    message.packet_type = packet_type;
    message.qos = qos;
    message.dup = (flags & 0x08) != 0;
    message.retain = (flags & 0x01) != 0;
    message.packet_identifier = packet_identifier;
    message.topic_alias = topic_alias;
    message.topic = resolved_topic;
    message.topic_len = resolved_topic_len;
    message.wire_topic = buffer + wire_topic_start;
    message.wire_topic_len = wire_topic_len;
    message.payload = buffer + payload_start;
    message.payload_len = payload_len;
    message.properties_raw = buffer + properties_start;
    message.properties_raw_len = properties_end - properties_start;
    message.properties = parser->properties;
    message.property_count = property_count;

    if (callback != NULL && callback(&message, user_data) != 0) {
        *callback_stop = 1;
        return MQTT5_CALLBACK_STOP;
    }
    (void)remaining_length;
    return MQTT5_OK;
}

mqtt5_parser *mqtt5_parser_new(uint16_t topic_alias_maximum) {
    mqtt5_parser *parser = calloc(1, sizeof(*parser));
    if (parser == NULL) return NULL;
    parser->alias_maximum = topic_alias_maximum;
    if (alias_table_init(&parser->aliases) != 0) {
        free(parser);
        return NULL;
    }
    return parser;
}

void mqtt5_parser_free(mqtt5_parser *parser) {
    if (parser == NULL) return;
    alias_table_free(&parser->aliases);
    free(parser->buffer);
    free(parser->properties);
    free(parser);
}

int mqtt5_parser_feed(mqtt5_parser *parser, const uint8_t *data, size_t length,
                      mqtt5_message_callback callback, void *user_data,
                      mqtt5_error *error) {
    if (parser == NULL || data == NULL) {
        set_error(error, 0x81, 0, "parser", "invalid parser feed arguments");
        return MQTT5_ERROR;
    }
    if (parser->failed) {
        set_error(error, 0x81, parser->base_offset + parser->length, "parser",
                  "parser is in a failed state");
        return MQTT5_ERROR;
    }
    if (length != 0 && buffer_reserve(parser, length) != 0) {
        set_error(error, 0x81, parser->total_fed, "buffer", "out of memory");
        parser->failed = 1;
        return MQTT5_ERROR;
    }
    if (length != 0) {
        memcpy(parser->buffer + parser->length, data, length);
        parser->length += length;
        parser->total_fed += length;
    }

    size_t cursor = 0;
    int callback_stop = 0;
    while (cursor < parser->length) {
        size_t packet_start = cursor;
        if (cursor + 1 > parser->length) break;
        if ((parser->buffer[cursor] & 0xF0) != 0x30) {
            set_error(error, 0x81, parser->base_offset + cursor,
                      "fixed_header.packet_type", "expected PUBLISH packet type 3");
            parser->failed = 1;
            return MQTT5_ERROR;
        }
        uint64_t remaining_length = 0;
        size_t rl_size = 0;
        int need_more = 0;
        int status = decode_vbi(parser->buffer, parser->length, cursor + 1,
                                 &remaining_length, &rl_size, &need_more);
        if (status == MQTT5_NEED_MORE) break;
        if (status == MQTT5_ERROR) {
            set_error(error, 0x81, parser->base_offset + cursor + 1,
                      "remaining_length", "invalid Variable Byte Integer");
            parser->failed = 1;
            return MQTT5_ERROR;
        }
        size_t fixed_header_length = 1 + rl_size;
        size_t packet_end = packet_start + fixed_header_length + (size_t)remaining_length;
        if (packet_end > parser->length) break;

        status = parse_one_packet(parser, packet_start, packet_end, rl_size,
                                   remaining_length, callback, user_data, error,
                                   &callback_stop);
        if (status == MQTT5_ERROR) {
            parser->failed = 1;
            return MQTT5_ERROR;
        }
        if (status == MQTT5_CALLBACK_STOP) return MQTT5_CALLBACK_STOP;
        cursor = packet_end;
    }

    if (cursor > 0) {
        if (cursor == parser->length) {
            parser->length = 0;
            parser->base_offset += cursor;
        } else {
            memmove(parser->buffer, parser->buffer + cursor, parser->length - cursor);
            parser->length -= cursor;
            parser->base_offset += cursor;
        }
    }
    return MQTT5_OK;
}

int mqtt5_parser_eof(const mqtt5_parser *parser, mqtt5_error *error) {
    if (parser == NULL) {
        set_error(error, 0x81, 0, "parser", "null parser");
        return MQTT5_ERROR;
    }
    if (parser->failed) {
        set_error(error, 0x81, parser->base_offset + parser->length, "parser",
                  "parser already failed");
        return MQTT5_ERROR;
    }
    if (parser->length != 0) {
        set_error(error, 0x81, parser->base_offset + parser->length, "packet",
                  "stream ended before the complete PUBLISH packet was received");
        return MQTT5_ERROR;
    }
    return MQTT5_OK;
}

size_t mqtt5_parser_memory_used(const mqtt5_parser *parser) {
    if (parser == NULL) return 0;
    size_t total = sizeof(*parser) + parser->capacity +
                   parser->property_capacity * sizeof(mqtt5_property) +
                   parser->aliases.capacity * sizeof(alias_entry);
    for (size_t i = 0; i < parser->aliases.capacity; ++i) {
        if (parser->aliases.entries[i].topic != NULL) {
            total += parser->aliases.entries[i].length + 1;
        }
    }
    return total;
}

size_t mqtt5_parser_alias_count(const mqtt5_parser *parser) {
    return parser ? parser->aliases.count : 0;
}

int mqtt5_parse_buffer(const uint8_t *data, size_t length,
                       uint16_t topic_alias_maximum,
                       mqtt5_message_callback callback, void *user_data,
                       mqtt5_error *error) {
    mqtt5_parser *parser = mqtt5_parser_new(topic_alias_maximum);
    if (parser == NULL) {
        set_error(error, 0x81, 0, "parser", "out of memory");
        return MQTT5_ERROR;
    }
    int status = mqtt5_parser_feed(parser, data, length, callback, user_data, error);
    if (status == MQTT5_OK) status = mqtt5_parser_eof(parser, error);
    mqtt5_parser_free(parser);
    return status;
}

const char *mqtt5_version(void) {
    return "mqtt5-fragment-publish/0.1.0-c";
}
