/*
 * jpegscan: deterministic, bounded-memory JPEG structural scanner.
 *
 * The scanner is a single incremental state machine.  Feeding one byte,
 * arbitrary network chunks, or the complete buffer produces the same
 * offsets, lengths, dimensions and machine-readable rejection reason.
 *
 * The library does not decode Huffman data or pixel samples.  It locates
 * SOI/EOI, marker segments, DQT tables, SOF frame headers, SOS compressed
 * regions, RST restart markers and FF00 byte-stuffing escapes.
 */

#ifndef JPEGSCAN_H
#define JPEGSCAN_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define JPEGSCAN_VERSION_MAJOR 1
#define JPEGSCAN_VERSION_MINOR 0
#define JPEGSCAN_VERSION_PATCH 0

#define JPEGSCAN_MAX_COMPONENTS 4
#define JPEGSCAN_QUANT_VALUES 64

typedef enum jpegscan_status {
    JPEGSCAN_OK = 0,
    JPEGSCAN_E_INVALID_ARGUMENT = 1,
    JPEGSCAN_E_TRUNCATED_STREAM = 10,
    JPEGSCAN_E_INVALID_SOI = 11,
    JPEGSCAN_E_EXPECTED_MARKER_PREFIX = 12,
    JPEGSCAN_E_INVALID_MARKER_CODE = 13,
    JPEGSCAN_E_INVALID_SEGMENT_LENGTH = 14,
    JPEGSCAN_E_INVALID_DQT = 15,
    JPEGSCAN_E_INVALID_FRAME_HEADER = 16,
    JPEGSCAN_E_INVALID_SCAN_HEADER = 17,
    JPEGSCAN_E_INVALID_DRI = 18,
    JPEGSCAN_E_DUPLICATE_STRUCTURE = 19,
    JPEGSCAN_E_RESTART_OUTSIDE_SCAN = 20,
    JPEGSCAN_E_TRAILING_DATA = 21,
    JPEGSCAN_E_MISSING_FRAME = 22,
    JPEGSCAN_E_MISSING_SCAN = 23,
    JPEGSCAN_E_MISSING_QUANT_TABLE = 24,
    JPEGSCAN_E_DIMENSIONS_PENDING = 25,
    JPEGSCAN_E_UNSUPPORTED_FEATURE = 26,
    JPEGSCAN_E_ALLOCATION = 27
} jpegscan_status;

typedef struct jpegscan_options {
    size_t size;
    /* Reject semantic inconsistencies such as duplicate table ids,
     * unresolved zero-height DNL frames and missing referenced DQT ids. */
    int strict_semantics;
    /* Require a terminal EOI marker at finish. */
    int require_eoi;
    /* Store every RST offset in scan.restarts.  When zero, restart_total is
     * still counted and parser/report heap stays bounded. */
    int collect_restart_offsets;
    /* Store every FF00 offset in scan.escapes.  stuffing_count is always
     * maintained. */
    int collect_escape_offsets;
} jpegscan_options;

typedef struct jpegscan_segment {
    uint8_t code;               /* Marker code without 0xFF, e.g. 0xDB. */
    uint16_t marker;           /* 0xFF00 | code. */
    uint64_t run_start_offset; /* First 0xFF in a possible fill run. */
    uint64_t offset;           /* Effective marker prefix (last fill FF). */
    uint64_t length_offset;    /* Offset of the high length byte. */
    uint32_t declared_length;  /* JPEG length value, including length bytes. */
    uint32_t payload_length;   /* declared_length - 2. */
    uint64_t payload_offset;   /* First byte after the length field. */
    uint64_t end_offset;       /* Exclusive end of the complete segment. */
    int standalone;            /* SOI, EOI, TEM or an RST marker. */
} jpegscan_segment;

typedef struct jpegscan_quant_table {
    uint8_t table_id;          /* Low nibble of Pq/Tq, 0..3. */
    uint8_t precision;         /* High nibble: 0 for 8-bit, 1 for 16-bit. */
    uint8_t value_bytes;       /* 1 or 2. */
    uint64_t header_offset;   /* Offset of the Pq/Tq byte. */
    uint16_t values[JPEGSCAN_QUANT_VALUES];
} jpegscan_quant_table;

typedef struct jpegscan_frame_component {
    uint8_t component_id;      /* Ci. */
    uint8_t horizontal_sampling; /* Hi nibble. */
    uint8_t vertical_sampling;   /* Vj nibble. */
    uint8_t quant_table_id;     /* Tqi. */
    uint64_t offset;            /* Offset of Ci. */
} jpegscan_frame_component;

typedef struct jpegscan_frame {
    uint8_t marker_code;       /* C0..CF excluding C4/C8/CC. */
    uint8_t precision;
    uint16_t header_width;
    uint16_t header_height;
    uint16_t width;            /* Effective width after optional DNL. */
    uint16_t height;           /* Effective height after optional DNL. */
    uint8_t component_count;
    int dimensions_resolved;
    uint64_t offset;           /* Effective SOF marker prefix. */
    uint64_t run_start_offset;
    uint64_t declared_length;
    uint64_t header_end;      /* Exclusive end of the SOF segment. */
    uint64_t dnl_offset;       /* 0 if no DNL updated this frame. */
    jpegscan_frame_component components[JPEGSCAN_MAX_COMPONENTS];
} jpegscan_frame;

typedef struct jpegscan_scan_component {
    uint8_t component_id;
    uint8_t dc_table_id;       /* Td high nibble. */
    uint8_t ac_table_id;       /* Ta low nibble. */
} jpegscan_scan_component;

typedef struct jpegscan_restart {
    uint8_t sequence;          /* code - 0xD0, expected RSTn sequence. */
    uint8_t code;              /* 0xD0..0xD7. */
    uint64_t run_start_offset;
    uint64_t offset;           /* Effective 0xFF prefix. */
} jpegscan_restart;

typedef struct jpegscan_escape {
    uint64_t offset;           /* Offset of the 0xFF prefix in FF00. */
} jpegscan_escape;

typedef struct jpegscan_scan {
    uint8_t ordinal;           /* 1-based SOS occurrence. */
    uint8_t marker_code;       /* Always 0xDA. */
    uint8_t component_count;
    uint8_t spectral_start;    /* Ss. */
    uint8_t spectral_end;      /* Se. */
    uint8_t approximation;      /* Ah/Al byte. */
    uint64_t sos_offset;       /* Effective SOS marker prefix. */
    uint64_t run_start_offset;
    uint64_t declared_length;
    uint64_t header_end;       /* First compressed-data byte. */
    uint64_t data_offset;      /* Same as header_end. */
    uint64_t terminator_offset;/* Effective prefix of ending marker. */
    uint64_t terminator_run_start;
    uint8_t terminator_code;   /* Marker code that ends entropy data. */
    uint64_t data_end;         /* Same as terminator_offset. */
    uint64_t raw_data_length;  /* data_end - data_offset. */
    uint64_t stuffing_count;   /* Number of FF00 escapes. */
    uint64_t fill_ff_count;    /* Extra FF fill bytes in marker runs. */
    uint64_t restart_total;    /* All RST markers, including uncollected. */
    jpegscan_scan_component components[JPEGSCAN_MAX_COMPONENTS];
    jpegscan_restart *restarts;
    size_t restart_count;
    size_t restart_capacity;
    jpegscan_escape *escapes;
    size_t escape_count;
    size_t escape_capacity;
} jpegscan_scan;

typedef struct jpegscan_report {
    int ok;
    jpegscan_status status;
    char reason[64];
    uint64_t error_offset;       /* Stable anchor for the rejection. */
    uint64_t error_end_offset;   /* 0 or the required/end boundary. */
    uint64_t bytes_processed;
    uint64_t soi_offset;
    uint64_t eoi_offset;
    uint64_t stream_end;
    int has_dri;
    uint16_t restart_interval;
    uint64_t dri_offset;
    int has_dnl;
    uint16_t dnl_height;
    uint64_t dnl_offset;

    jpegscan_segment *segments;
    size_t segment_count;
    size_t segment_capacity;

    jpegscan_quant_table *quant_tables;
    size_t quant_table_count;
    size_t quant_table_capacity;

    jpegscan_frame *frames;
    size_t frame_count;
    size_t frame_capacity;

    jpegscan_scan *scans;
    size_t scan_count;
    size_t scan_capacity;
} jpegscan_report;

typedef struct jpegscan_scanner jpegscan_scanner;

const jpegscan_options *jpegscan_options_default(void);
const char *jpegscan_status_name(jpegscan_status status);
const char *jpegscan_status_reason(jpegscan_status status);
const char *jpegscan_version(void);

/* Create a scanner.  NULL options selects strict defaults. */
jpegscan_scanner *jpegscan_scanner_create(const jpegscan_options *options);

/* Feed one network chunk.  The buffer may be reused immediately. */
jpegscan_status jpegscan_scanner_feed(jpegscan_scanner *scanner,
                                      const void *data,
                                      size_t length);

/* End of input.  Safe to call repeatedly; the first terminal result is
 * retained. */
jpegscan_status jpegscan_scanner_finish(jpegscan_scanner *scanner);

/* Owned by the scanner and valid until jpegscan_scanner_destroy. */
const jpegscan_report *jpegscan_scanner_report(const jpegscan_scanner *scanner);

/* Release arrays owned by a report returned through jpegscan_scan_buffer. */
void jpegscan_report_free(jpegscan_report *report);

/* Approximate heap bytes currently owned by the parser/report vectors.
 * The fixed scanner state is reported separately by sizeof implementation. */
size_t jpegscan_scanner_heap_bytes(const jpegscan_scanner *scanner);
void jpegscan_scanner_destroy(jpegscan_scanner *scanner);

/* Convenience whole-buffer path used by tests and small CLI inputs. */
jpegscan_status jpegscan_scan_buffer(const uint8_t *data,
                                     size_t length,
                                     jpegscan_report *report);

#ifdef __cplusplus
}
#endif

#endif /* JPEGSCAN_H */
