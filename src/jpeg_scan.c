#include "jpegscan/jpeg_scan.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum jpegscan_state {
    JSTATE_SOI_FIRST = 0,
    JSTATE_SOI_SECOND,
    JSTATE_MARKER_LEAD,
    JSTATE_MARKER_CODE,
    JSTATE_LENGTH_HIGH,
    JSTATE_LENGTH_LOW,
    JSTATE_PAYLOAD,
    JSTATE_ENTROPY_NORMAL,
    JSTATE_ENTROPY_FF,
    JSTATE_AFTER_EOI
};

enum jpegscan_payload_kind {
    JPAYLOAD_SKIP = 0,
    JPAYLOAD_DQT,
    JPAYLOAD_FRAME,
    JPAYLOAD_SOS,
    JPAYLOAD_DRI,
    JPAYLOAD_DNL
};

struct jpegscan_scanner {
    jpegscan_options options;
    jpegscan_report report;

    uint64_t total;
    int finished;
    enum jpegscan_state state;
    enum jpegscan_payload_kind payload_kind;

    uint8_t marker_code;
    uint64_t marker_run_start;
    uint64_t marker_start;
    uint32_t declared_length;
    uint32_t payload_total;
    uint32_t payload_remaining;

    uint8_t payload_buf[32];
    uint8_t payload_buf_len;
    uint8_t frame_component_count;

    uint8_t dqt_phase; /* 0 = Pq/Tq, 1 = quantized values. */
    uint8_t dqt_value_phase;
    uint8_t dqt_value_index;
    uint16_t dqt_value_temp;
    jpegscan_quant_table dqt_current;

    uint64_t entropy_run_start;
    uint64_t entropy_ff_last;
    jpegscan_scan *current_scan;
};

static const jpegscan_options default_options = {
    sizeof(jpegscan_options), 1, 1, 1, 1
};

const jpegscan_options *jpegscan_options_default(void) {
    return &default_options;
}

const char *jpegscan_version(void) {
    return "1.0.0";
}

const char *jpegscan_status_name(jpegscan_status status) {
    switch (status) {
    case JPEGSCAN_OK: return "JPEGSCAN_OK";
    case JPEGSCAN_E_INVALID_ARGUMENT: return "JPEGSCAN_E_INVALID_ARGUMENT";
    case JPEGSCAN_E_TRUNCATED_STREAM: return "JPEGSCAN_E_TRUNCATED_STREAM";
    case JPEGSCAN_E_INVALID_SOI: return "JPEGSCAN_E_INVALID_SOI";
    case JPEGSCAN_E_EXPECTED_MARKER_PREFIX:
        return "JPEGSCAN_E_EXPECTED_MARKER_PREFIX";
    case JPEGSCAN_E_INVALID_MARKER_CODE:
        return "JPEGSCAN_E_INVALID_MARKER_CODE";
    case JPEGSCAN_E_INVALID_SEGMENT_LENGTH:
        return "JPEGSCAN_E_INVALID_SEGMENT_LENGTH";
    case JPEGSCAN_E_INVALID_DQT: return "JPEGSCAN_E_INVALID_DQT";
    case JPEGSCAN_E_INVALID_FRAME_HEADER:
        return "JPEGSCAN_E_INVALID_FRAME_HEADER";
    case JPEGSCAN_E_INVALID_SCAN_HEADER:
        return "JPEGSCAN_E_INVALID_SCAN_HEADER";
    case JPEGSCAN_E_INVALID_DRI: return "JPEGSCAN_E_INVALID_DRI";
    case JPEGSCAN_E_DUPLICATE_STRUCTURE:
        return "JPEGSCAN_E_DUPLICATE_STRUCTURE";
    case JPEGSCAN_E_RESTART_OUTSIDE_SCAN:
        return "JPEGSCAN_E_RESTART_OUTSIDE_SCAN";
    case JPEGSCAN_E_TRAILING_DATA: return "JPEGSCAN_E_TRAILING_DATA";
    case JPEGSCAN_E_MISSING_FRAME: return "JPEGSCAN_E_MISSING_FRAME";
    case JPEGSCAN_E_MISSING_SCAN: return "JPEGSCAN_E_MISSING_SCAN";
    case JPEGSCAN_E_MISSING_QUANT_TABLE:
        return "JPEGSCAN_E_MISSING_QUANT_TABLE";
    case JPEGSCAN_E_DIMENSIONS_PENDING:
        return "JPEGSCAN_E_DIMENSIONS_PENDING";
    case JPEGSCAN_E_UNSUPPORTED_FEATURE:
        return "JPEGSCAN_E_UNSUPPORTED_FEATURE";
    case JPEGSCAN_E_ALLOCATION: return "JPEGSCAN_E_ALLOCATION";
    }
    return "JPEGSCAN_UNKNOWN";
}

const char *jpegscan_status_reason(jpegscan_status status) {
    switch (status) {
    case JPEGSCAN_OK: return "ok";
    case JPEGSCAN_E_INVALID_ARGUMENT: return "invalid_argument";
    case JPEGSCAN_E_TRUNCATED_STREAM: return "truncated_stream";
    case JPEGSCAN_E_INVALID_SOI: return "invalid_soi";
    case JPEGSCAN_E_EXPECTED_MARKER_PREFIX: return "expected_marker_prefix";
    case JPEGSCAN_E_INVALID_MARKER_CODE: return "invalid_marker_code";
    case JPEGSCAN_E_INVALID_SEGMENT_LENGTH: return "invalid_segment_length";
    case JPEGSCAN_E_INVALID_DQT: return "invalid_dqt";
    case JPEGSCAN_E_INVALID_FRAME_HEADER: return "invalid_frame_header";
    case JPEGSCAN_E_INVALID_SCAN_HEADER: return "invalid_scan_header";
    case JPEGSCAN_E_INVALID_DRI: return "invalid_dri";
    case JPEGSCAN_E_DUPLICATE_STRUCTURE: return "duplicate_structure";
    case JPEGSCAN_E_RESTART_OUTSIDE_SCAN: return "restart_outside_scan";
    case JPEGSCAN_E_TRAILING_DATA: return "trailing_data_after_eoi";
    case JPEGSCAN_E_MISSING_FRAME: return "missing_frame_header";
    case JPEGSCAN_E_MISSING_SCAN: return "missing_scan";
    case JPEGSCAN_E_MISSING_QUANT_TABLE: return "missing_quantization_table";
    case JPEGSCAN_E_DIMENSIONS_PENDING: return "dimensions_not_resolved";
    case JPEGSCAN_E_UNSUPPORTED_FEATURE: return "unsupported_feature";
    case JPEGSCAN_E_ALLOCATION: return "allocation_failed";
    }
    return "unknown_error";
}

void jpegscan_report_free(jpegscan_report *report) {
    size_t index;
    if (report == NULL) {
        return;
    }
    for (index = 0; index < report->scan_count; ++index) {
        free(report->scans[index].restarts);
        free(report->scans[index].escapes);
    }
    free(report->segments);
    free(report->quant_tables);
    free(report->frames);
    free(report->scans);
    memset(report, 0, sizeof(*report));
}

jpegscan_scanner *jpegscan_scanner_create(const jpegscan_options *options) {
    jpegscan_scanner *scanner = calloc(1, sizeof(*scanner));
    if (scanner == NULL) {
        return NULL;
    }
    scanner->options = default_options;
    if (options != NULL && options->size >= sizeof(jpegscan_options)) {
        scanner->options.strict_semantics = options->strict_semantics;
        scanner->options.require_eoi = options->require_eoi;
        scanner->options.collect_restart_offsets =
            options->collect_restart_offsets;
        scanner->options.collect_escape_offsets =
            options->collect_escape_offsets;
    }
    scanner->state = JSTATE_SOI_FIRST;
    scanner->report.status = JPEGSCAN_OK;
    snprintf(scanner->report.reason, sizeof(scanner->report.reason), "ok");
    return scanner;
}

const jpegscan_report *jpegscan_scanner_report(const jpegscan_scanner *scanner) {
    return scanner == NULL ? NULL : &scanner->report;
}

size_t jpegscan_scanner_heap_bytes(const jpegscan_scanner *scanner) {
    size_t bytes;
    size_t index;
    if (scanner == NULL) {
        return 0;
    }
    bytes = sizeof(*scanner);
    bytes += scanner->report.segment_capacity * sizeof(jpegscan_segment);
    bytes += scanner->report.quant_table_capacity * sizeof(jpegscan_quant_table);
    bytes += scanner->report.frame_capacity * sizeof(jpegscan_frame);
    bytes += scanner->report.scan_capacity * sizeof(jpegscan_scan);
    for (index = 0; index < scanner->report.scan_count; ++index) {
        bytes += scanner->report.scans[index].restart_capacity *
                 sizeof(jpegscan_restart);
        bytes += scanner->report.scans[index].escape_capacity *
                 sizeof(jpegscan_escape);
    }
    return bytes;
}

void jpegscan_scanner_destroy(jpegscan_scanner *scanner) {
    if (scanner == NULL) {
        return;
    }
    jpegscan_report_free(&scanner->report);
    free(scanner);
}

static int fail_scanner(jpegscan_scanner *scanner,
                       jpegscan_status status,
                       const char *reason,
                       uint64_t error_offset,
                       uint64_t error_end_offset) {
    scanner->report.ok = 0;
    scanner->report.status = status;
    scanner->report.error_offset = error_offset;
    scanner->report.error_end_offset = error_end_offset;
    scanner->report.bytes_processed = scanner->total;
    snprintf(scanner->report.reason, sizeof(scanner->report.reason), "%s",
             reason == NULL ? jpegscan_status_reason(status) : reason);
    return -1;
}

static int append_segment(jpegscan_report *report,
                          const jpegscan_segment *segment) {
    if (report->segment_count == report->segment_capacity) {
        size_t capacity = report->segment_capacity ? report->segment_capacity * 2 : 8;
        jpegscan_segment *next = realloc(report->segments,
                                         capacity * sizeof(*next));
        if (next == NULL) {
            return -1;
        }
        report->segments = next;
        report->segment_capacity = capacity;
    }
    report->segments[report->segment_count++] = *segment;
    return 0;
}

static int append_quant_table(jpegscan_report *report,
                              const jpegscan_quant_table *table) {
    if (report->quant_table_count == report->quant_table_capacity) {
        size_t capacity = report->quant_table_capacity ?
                          report->quant_table_capacity * 2 : 4;
        jpegscan_quant_table *next = realloc(report->quant_tables,
                                             capacity * sizeof(*next));
        if (next == NULL) {
            return -1;
        }
        report->quant_tables = next;
        report->quant_table_capacity = capacity;
    }
    report->quant_tables[report->quant_table_count++] = *table;
    return 0;
}

static int append_frame(jpegscan_report *report, const jpegscan_frame *frame) {
    if (report->frame_count == report->frame_capacity) {
        size_t capacity = report->frame_capacity ? report->frame_capacity * 2 : 2;
        jpegscan_frame *next = realloc(report->frames, capacity * sizeof(*next));
        if (next == NULL) {
            return -1;
        }
        report->frames = next;
        report->frame_capacity = capacity;
    }
    report->frames[report->frame_count++] = *frame;
    return 0;
}

static int append_scan(jpegscan_report *report, const jpegscan_scan *scan) {
    if (report->scan_count == report->scan_capacity) {
        size_t capacity = report->scan_capacity ? report->scan_capacity * 2 : 2;
        jpegscan_scan *next = realloc(report->scans, capacity * sizeof(*next));
        if (next == NULL) {
            return -1;
        }
        report->scans = next;
        report->scan_capacity = capacity;
    }
    report->scans[report->scan_count++] = *scan;
    return 0;
}

static int scan_add_restart(jpegscan_scan *scan,
                            const jpegscan_restart *restart) {
    if (scan->restart_count == scan->restart_capacity) {
        size_t capacity = scan->restart_capacity ? scan->restart_capacity * 2 : 8;
        jpegscan_restart *next = realloc(scan->restarts,
                                          capacity * sizeof(*next));
        if (next == NULL) {
            return -1;
        }
        scan->restarts = next;
        scan->restart_capacity = capacity;
    }
    scan->restarts[scan->restart_count++] = *restart;
    return 0;
}

static int scan_add_escape(jpegscan_scan *scan, uint64_t offset) {
    if (scan->escape_count == scan->escape_capacity) {
        size_t capacity = scan->escape_capacity ? scan->escape_capacity * 2 : 16;
        jpegscan_escape *next = realloc(scan->escapes,
                                        capacity * sizeof(*next));
        if (next == NULL) {
            return -1;
        }
        scan->escapes = next;
        scan->escape_capacity = capacity;
    }
    scan->escapes[scan->escape_count++].offset = offset;
    return 0;
}

static int record_restart(jpegscan_scanner *scanner, jpegscan_scan *scan,
                         const jpegscan_restart *restart) {
    scan->restart_total++;
    if (!scanner->options.collect_restart_offsets) {
        return 0;
    }
    return scan_add_restart(scan, restart);
}

static enum jpegscan_payload_kind payload_kind_for_code(uint8_t code) {
    switch (code) {
    case 0xDB: return JPAYLOAD_DQT;
    case 0xDA: return JPAYLOAD_SOS;
    case 0xDD: return JPAYLOAD_DRI;
    case 0xDC: return JPAYLOAD_DNL;
    case 0xC0:
    case 0xC1:
    case 0xC2:
    case 0xC3:
    case 0xC5:
    case 0xC6:
    case 0xC7:
    case 0xC9:
    case 0xCA:
    case 0xCB:
    case 0xCD:
    case 0xCE:
    case 0xCF:
        return JPAYLOAD_FRAME;
    default:
        return JPAYLOAD_SKIP;
    }
}

static int handle_eoi(jpegscan_scanner *scanner) {
    jpegscan_report *report = &scanner->report;
    jpegscan_segment segment;

    report->eoi_offset = scanner->marker_start;
    memset(&segment, 0, sizeof(segment));
    segment.code = 0xD9;
    segment.marker = 0xFFD9;
    segment.run_start_offset = scanner->marker_run_start;
    segment.offset = scanner->marker_start;
    segment.length_offset = UINT64_MAX;
    segment.end_offset = scanner->marker_start + 2;
    segment.standalone = 1;
    if (append_segment(report, &segment) != 0) {
        return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION, "allocation_failed",
                           scanner->marker_start, scanner->total);
    }
    if (scanner->current_scan != NULL) {
        scanner->current_scan->terminator_offset = scanner->marker_start;
        scanner->current_scan->terminator_run_start = scanner->marker_run_start;
        scanner->current_scan->terminator_code = 0xD9;
        scanner->current_scan->data_end = scanner->marker_start;
        scanner->current_scan->raw_data_length =
            scanner->marker_start - scanner->current_scan->data_offset;
        scanner->current_scan->fill_ff_count +=
            scanner->marker_start - scanner->marker_run_start;
        scanner->current_scan = NULL;
    }
    scanner->state = JSTATE_AFTER_EOI;
    return 0;
}

static int dispatch_marker_code(jpegscan_scanner *scanner,
                                uint8_t code,
                                uint64_t code_position) {
    jpegscan_report *report = &scanner->report;
    jpegscan_segment segment;

    (void)code_position;
    if (code == 0xD8) {
        return fail_scanner(scanner, JPEGSCAN_E_DUPLICATE_STRUCTURE,
                            "duplicate_soi", scanner->marker_start,
                            scanner->marker_start + 2);
    }
    if (code == 0xD9) {
        return handle_eoi(scanner);
    }
    if (code == 0x01) {
        memset(&segment, 0, sizeof(segment));
        segment.code = code;
        segment.marker = (uint16_t)(0xFF00u | code);
        segment.run_start_offset = scanner->marker_run_start;
        segment.offset = scanner->marker_start;
        segment.length_offset = UINT64_MAX;
        segment.end_offset = scanner->marker_start + 2;
        segment.standalone = 1;
        if (append_segment(report, &segment) != 0) {
            return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                                "allocation_failed", scanner->marker_start,
                                scanner->total);
        }
        scanner->state = JSTATE_MARKER_LEAD;
        return 0;
    }
    if (code >= 0xD0 && code <= 0xD7) {
        return fail_scanner(scanner, JPEGSCAN_E_RESTART_OUTSIDE_SCAN,
                            "restart_outside_scan", scanner->marker_start,
                            scanner->marker_start + 2);
    }

    scanner->marker_code = code;
    scanner->declared_length = 0;
    scanner->state = JSTATE_LENGTH_HIGH;
    return 0;
}

static int parse_dqt_finish(jpegscan_scanner *scanner, uint64_t end_offset) {
    if (scanner->dqt_phase == 1 || scanner->dqt_value_phase != 0) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_DQT,
                            "truncated_dqt_table", scanner->marker_start,
                            end_offset);
    }
    return 0;
}

static int handle_dqt_byte(jpegscan_scanner *scanner, uint8_t byte,
                           uint64_t position) {
    jpegscan_report *report = &scanner->report;

    if (scanner->dqt_phase == 0) {
        uint8_t table_id = (uint8_t)(byte & 0x0F);
        uint8_t precision = (uint8_t)(byte >> 4);
        if (table_id > 3 || precision > 1) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_DQT,
                                "invalid_dqt_precision_or_id", position,
                                position + 1);
        }
        memset(&scanner->dqt_current, 0, sizeof(scanner->dqt_current));
        scanner->dqt_current.table_id = table_id;
        scanner->dqt_current.precision = precision;
        scanner->dqt_current.value_bytes = precision == 0 ? 1 : 2;
        scanner->dqt_current.header_offset = position;
        scanner->dqt_value_index = 0;
        scanner->dqt_value_phase = 0;
        scanner->dqt_value_temp = 0;
        scanner->dqt_phase = 1;
        return 0;
    }

    if (scanner->dqt_current.value_bytes == 1) {
        scanner->dqt_current.values[scanner->dqt_value_index++] = byte;
    } else if (scanner->dqt_value_phase == 0) {
        scanner->dqt_value_temp = (uint16_t)((uint16_t)byte << 8);
        scanner->dqt_value_phase = 1;
    } else {
        scanner->dqt_current.values[scanner->dqt_value_index++] =
            (uint16_t)(scanner->dqt_value_temp | byte);
        scanner->dqt_value_phase = 0;
    }

    if (scanner->dqt_value_index == JPEGSCAN_QUANT_VALUES) {
        size_t index;
        for (index = 0; index < report->quant_table_count; ++index) {
            if (report->quant_tables[index].table_id ==
                scanner->dqt_current.table_id) {
                return fail_scanner(scanner,
                                    JPEGSCAN_E_DUPLICATE_STRUCTURE,
                                    "duplicate_quantization_table",
                                    scanner->dqt_current.header_offset,
                                    scanner->dqt_current.header_offset + 1);
            }
        }
        if (append_quant_table(report, &scanner->dqt_current) != 0) {
            return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                                "allocation_failed", position, position + 1);
        }
        scanner->dqt_phase = 0;
        scanner->dqt_value_index = 0;
        scanner->dqt_value_phase = 0;
    }
    return 0;
}

static int parse_frame_finish(jpegscan_scanner *scanner,
                              uint64_t end_offset) {
    jpegscan_report *report = &scanner->report;
    const uint8_t *bytes = scanner->payload_buf;
    jpegscan_frame frame;
    uint8_t component_count;
    uint8_t index;

    if (scanner->payload_buf_len < 6) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                            "truncated_frame_header", scanner->marker_start,
                            end_offset);
    }
    component_count = bytes[5];
    if (component_count < 1 || component_count > JPEGSCAN_MAX_COMPONENTS) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                            "invalid_frame_component_count",
                            scanner->marker_start, end_offset);
    }
    if (scanner->payload_buf_len != (uint8_t)(6 + 3 * component_count)) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                            "invalid_frame_length", scanner->marker_start,
                            scanner->marker_start + 2 + scanner->declared_length);
    }
    if (report->frame_count != 0) {
        return fail_scanner(scanner, JPEGSCAN_E_DUPLICATE_STRUCTURE,
                            "duplicate_frame_header", scanner->marker_start,
                            end_offset);
    }

    memset(&frame, 0, sizeof(frame));
    frame.marker_code = scanner->marker_code;
    frame.precision = bytes[0];
    frame.header_height = (uint16_t)(((uint16_t)bytes[1] << 8) | bytes[2]);
    frame.header_width = (uint16_t)(((uint16_t)bytes[3] << 8) | bytes[4]);
    frame.component_count = component_count;
    frame.offset = scanner->marker_start;
    frame.run_start_offset = scanner->marker_run_start;
    frame.declared_length = scanner->declared_length;
    frame.header_end = end_offset;
    frame.width = frame.header_width;
    frame.height = frame.header_height;
    frame.dimensions_resolved = frame.header_width != 0 &&
                                frame.header_height != 0;

    if (frame.precision < 2 || frame.precision > 16) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                            "invalid_frame_precision", scanner->marker_start + 4,
                            scanner->marker_start + 5);
    }
    if (frame.header_width == 0) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                            "invalid_frame_width", scanner->marker_start + 5,
                            scanner->marker_start + 9);
    }

    for (index = 0; index < component_count; ++index) {
        size_t base = 6 + 3 * index;
        uint8_t identifier = bytes[base];
        uint8_t sampling = bytes[base + 1];
        uint8_t quant_id = bytes[base + 2];
        uint8_t horizontal = (uint8_t)(sampling >> 4);
        uint8_t vertical = (uint8_t)(sampling & 0x0F);
        uint8_t other;

        if (horizontal == 0 || vertical == 0 || horizontal > 4 || vertical > 4 ||
            quant_id > 3) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                                "invalid_frame_component",
                                scanner->marker_start + 4 + base,
                                scanner->marker_start + 4 + base + 3);
        }
        for (other = 0; other < index; ++other) {
            if (frame.components[other].component_id == identifier) {
                return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                                    "duplicate_frame_component_id",
                                    scanner->marker_start + 4 + base,
                                    scanner->marker_start + 4 + base + 1);
            }
        }
        frame.components[index].component_id = identifier;
        frame.components[index].horizontal_sampling = horizontal;
        frame.components[index].vertical_sampling = vertical;
        frame.components[index].quant_table_id = quant_id;
        frame.components[index].offset = scanner->marker_start + 4 + base;
    }

    if (append_frame(report, &frame) != 0) {
        return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                            "allocation_failed", scanner->marker_start,
                            end_offset);
    }
    return 0;
}

static int parse_sos_finish(jpegscan_scanner *scanner, uint64_t end_offset) {
    jpegscan_report *report = &scanner->report;
    const uint8_t *bytes = scanner->payload_buf;
    jpegscan_scan scan;
    uint8_t component_count;
    uint8_t index;
    const jpegscan_frame *frame = NULL;

    if (scanner->payload_buf_len < 1) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                            "truncated_scan_header", scanner->marker_start,
                            end_offset);
    }
    component_count = bytes[0];
    if (component_count < 1 || component_count > JPEGSCAN_MAX_COMPONENTS) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                            "invalid_scan_component_count",
                            scanner->marker_start, end_offset);
    }
    if (scanner->payload_buf_len != (uint8_t)(4 + 2 * component_count)) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                            "invalid_scan_length", scanner->marker_start,
                            scanner->marker_start + 2 + scanner->declared_length);
    }
    if (report->frame_count == 0) {
        return fail_scanner(scanner, JPEGSCAN_E_MISSING_FRAME,
                            "scan_before_frame_header", scanner->marker_start,
                            end_offset);
    }
    frame = &report->frames[report->frame_count - 1];

    memset(&scan, 0, sizeof(scan));
    scan.ordinal = (uint8_t)(report->scan_count + 1);
    scan.marker_code = 0xDA;
    scan.component_count = component_count;
    scan.sos_offset = scanner->marker_start;
    scan.run_start_offset = scanner->marker_run_start;
    scan.declared_length = scanner->declared_length;
    scan.header_end = end_offset;
    scan.data_offset = end_offset;
    scan.terminator_offset = UINT64_MAX;
    scan.terminator_run_start = UINT64_MAX;
    scan.terminator_code = 0;
    scan.data_end = UINT64_MAX;

    for (index = 0; index < component_count; ++index) {
        size_t base = 1 + 2 * index;
        uint8_t component_id = bytes[base];
        uint8_t table_byte = bytes[base + 1];
        uint8_t dc_id = (uint8_t)(table_byte >> 4);
        uint8_t ac_id = (uint8_t)(table_byte & 0x0F);
        uint8_t frame_index;
        int found = 0;

        if (dc_id > 3 || ac_id > 3) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                               "invalid_scan_table_selector",
                               scanner->marker_start + 4 + base + 1,
                               scanner->marker_start + 4 + base + 2);
        }
        for (frame_index = 0; frame_index < frame->component_count;
             ++frame_index) {
            if (frame->components[frame_index].component_id == component_id) {
                found = 1;
                break;
            }
        }
        if (!found) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                                "scan_component_not_in_frame",
                                scanner->marker_start + 4 + base,
                                scanner->marker_start + 4 + base + 2);
        }
        scan.components[index].component_id = component_id;
        scan.components[index].dc_table_id = dc_id;
        scan.components[index].ac_table_id = ac_id;
    }

    scan.spectral_start = bytes[1 + 2 * component_count];
    scan.spectral_end = bytes[2 + 2 * component_count];
    scan.approximation = bytes[3 + 2 * component_count];
    if (scan.spectral_start > 63 || scan.spectral_end > 63 ||
        scan.spectral_start > scan.spectral_end) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                            "invalid_spectral_selection",
                            scanner->marker_start + 4 + 1 + 2 * component_count,
                            scanner->marker_start + 4 + 4 + 2 * component_count);
    }

    if (append_scan(report, &scan) != 0) {
        return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                            "allocation_failed", scanner->marker_start,
                            end_offset);
    }
    scanner->current_scan = &report->scans[report->scan_count - 1];
    scanner->state = JSTATE_ENTROPY_NORMAL;
    scanner->entropy_run_start = 0;
    scanner->entropy_ff_last = 0;
    return 0;
}

static int parse_dri_finish(jpegscan_scanner *scanner, uint64_t end_offset) {
    if (scanner->payload_buf_len != 2) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_DRI,
                            "invalid_dri_length", scanner->marker_start,
                            end_offset);
    }
    scanner->report.has_dri = 1;
    scanner->report.restart_interval =
        (uint16_t)((scanner->payload_buf[0] << 8) |
                   scanner->payload_buf[1]);
    scanner->report.dri_offset = scanner->marker_start;
    return 0;
}

static int parse_dnl_finish(jpegscan_scanner *scanner, uint64_t end_offset) {
    jpegscan_report *report = &scanner->report;
    uint16_t lines;
    if (scanner->payload_buf_len != 2) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_SEGMENT_LENGTH,
                            "invalid_dnl_length", scanner->marker_start,
                            end_offset);
    }
    lines = (uint16_t)((scanner->payload_buf[0] << 8) |
                       scanner->payload_buf[1]);
    report->has_dnl = 1;
    report->dnl_height = lines;
    report->dnl_offset = scanner->marker_start;
    if (report->frame_count != 0) {
        jpegscan_frame *frame = &report->frames[report->frame_count - 1];
        if (frame->header_height == 0 && frame->dnl_offset == 0) {
            frame->height = lines;
            frame->dimensions_resolved = lines != 0;
            frame->dnl_offset = scanner->marker_start;
        }
    }
    return 0;
}

static int finish_payload(jpegscan_scanner *scanner, uint64_t end_offset) {
    int result = 0;
    switch (scanner->payload_kind) {
    case JPAYLOAD_SKIP:
        scanner->state = JSTATE_MARKER_LEAD;
        break;
    case JPAYLOAD_DQT:
        result = parse_dqt_finish(scanner, end_offset);
        if (result == 0) {
            scanner->state = JSTATE_MARKER_LEAD;
        }
        break;
    case JPAYLOAD_FRAME:
        result = parse_frame_finish(scanner, end_offset);
        if (result == 0) {
            scanner->state = JSTATE_MARKER_LEAD;
        }
        break;
    case JPAYLOAD_SOS:
        result = parse_sos_finish(scanner, end_offset);
        /* parse_sos_finish changes state to entropy on success. */
        break;
    case JPAYLOAD_DRI:
        result = parse_dri_finish(scanner, end_offset);
        if (result == 0) {
            scanner->state = JSTATE_MARKER_LEAD;
        }
        break;
    case JPAYLOAD_DNL:
        result = parse_dnl_finish(scanner, end_offset);
        if (result == 0) {
            scanner->state = JSTATE_MARKER_LEAD;
        }
        break;
    }
    return result;
}

static int handle_payload_byte(jpegscan_scanner *scanner, uint8_t byte,
                              uint64_t position) {
    switch (scanner->payload_kind) {
    case JPAYLOAD_SKIP:
        return 0;
    case JPAYLOAD_DQT:
        return handle_dqt_byte(scanner, byte, position);
    case JPAYLOAD_DRI:
    case JPAYLOAD_DNL:
        if (scanner->payload_buf_len < sizeof(scanner->payload_buf)) {
            scanner->payload_buf[scanner->payload_buf_len++] = byte;
        }
        return 0;
    case JPAYLOAD_FRAME:
        if (scanner->payload_buf_len >= sizeof(scanner->payload_buf)) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_FRAME_HEADER,
                                "frame_header_too_large",
                                scanner->marker_start, position + 1);
        }
        scanner->payload_buf[scanner->payload_buf_len++] = byte;
        if (scanner->payload_buf_len == 6) {
            uint8_t count = scanner->payload_buf[5];
            uint32_t expected = 6u + 3u * count;
            if (count < 1 || count > JPEGSCAN_MAX_COMPONENTS ||
                scanner->payload_total != expected) {
                return fail_scanner(scanner,
                                    JPEGSCAN_E_INVALID_FRAME_HEADER,
                                    "invalid_frame_header_length",
                                    scanner->marker_start,
                                    scanner->marker_start + 2 +
                                        scanner->declared_length);
            }
            scanner->frame_component_count = count;
        }
        return 0;
    case JPAYLOAD_SOS:
        if (scanner->payload_buf_len >= sizeof(scanner->payload_buf)) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_SCAN_HEADER,
                                "scan_header_too_large",
                                scanner->marker_start, position + 1);
        }
        scanner->payload_buf[scanner->payload_buf_len++] = byte;
        if (scanner->payload_buf_len == 1) {
            uint8_t count = scanner->payload_buf[0];
            uint32_t expected = 4u + 2u * count;
            if (count < 1 || count > JPEGSCAN_MAX_COMPONENTS ||
                scanner->payload_total != expected) {
                return fail_scanner(scanner,
                                    JPEGSCAN_E_INVALID_SCAN_HEADER,
                                    "invalid_scan_header_length",
                                    scanner->marker_start,
                                    scanner->marker_start + 2 +
                                        scanner->declared_length);
            }
        }
        return 0;
    }
    return 0;
}

static int handle_entropy_code(jpegscan_scanner *scanner, uint8_t code,
                               uint64_t code_position) {
    jpegscan_scan *scan = scanner->current_scan;
    uint64_t prefix = scanner->entropy_ff_last;

    if (scan == NULL) {
        return fail_scanner(scanner, JPEGSCAN_E_INVALID_MARKER_CODE,
                            "entropy_without_scan", code_position - 1,
                            code_position + 1);
    }

    if (code == 0x00) {
        scan->stuffing_count++;
        if (scanner->options.collect_escape_offsets &&
            scan_add_escape(scan, prefix) != 0) {
            return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                                "allocation_failed", prefix, prefix + 2);
        }
        scan->fill_ff_count += prefix - scanner->entropy_run_start;
        scanner->state = JSTATE_ENTROPY_NORMAL;
        return 0;
    }
    if (code >= 0xD0 && code <= 0xD7) {
        jpegscan_restart restart;
        memset(&restart, 0, sizeof(restart));
        restart.sequence = (uint8_t)(code - 0xD0);
        restart.code = code;
        restart.run_start_offset = scanner->entropy_run_start;
        restart.offset = prefix;
        if (record_restart(scanner, scan, &restart) != 0) {
            return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                                "allocation_failed", prefix, prefix + 2);
        }
        scan->fill_ff_count += prefix - scanner->entropy_run_start;
        scanner->state = JSTATE_ENTROPY_NORMAL;
        return 0;
    }

    scan->terminator_offset = prefix;
    scan->terminator_run_start = scanner->entropy_run_start;
    scan->terminator_code = code;
    scan->data_end = prefix;
    scan->raw_data_length = prefix - scan->data_offset;
    scan->fill_ff_count += prefix - scanner->entropy_run_start;
    scanner->current_scan = NULL;

    scanner->marker_run_start = scanner->entropy_run_start;
    scanner->marker_start = prefix;
    return dispatch_marker_code(scanner, code, code_position);
}

static int process_byte(jpegscan_scanner *scanner, uint8_t byte,
                       uint64_t position) {
    switch (scanner->state) {
    case JSTATE_SOI_FIRST:
        if (byte != 0xFF) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_SOI,
                                "invalid_soi", 0, 1);
        }
        scanner->marker_run_start = 0;
        scanner->marker_start = 0;
        scanner->state = JSTATE_SOI_SECOND;
        return 0;

    case JSTATE_SOI_SECOND:
        if (byte != 0xD8) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_SOI,
                                "invalid_soi", 0, 2);
        }
        scanner->report.soi_offset = 0;
        {
            jpegscan_segment soi_segment;
            memset(&soi_segment, 0, sizeof(soi_segment));
            soi_segment.code = 0xD8;
            soi_segment.marker = 0xFFD8;
            soi_segment.run_start_offset = 0;
            soi_segment.offset = 0;
            soi_segment.length_offset = UINT64_MAX;
            soi_segment.end_offset = 2;
            soi_segment.standalone = 1;
            if (append_segment(&scanner->report, &soi_segment) != 0) {
                return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                                    "allocation_failed", 0, 2);
            }
        }
        scanner->state = JSTATE_MARKER_LEAD;
        return 0;

    case JSTATE_MARKER_LEAD:
        if (byte != 0xFF) {
            return fail_scanner(scanner,
                                JPEGSCAN_E_EXPECTED_MARKER_PREFIX,
                                "expected_marker_prefix", position,
                                position + 1);
        }
        scanner->marker_run_start = position;
        scanner->marker_start = position;
        scanner->state = JSTATE_MARKER_CODE;
        return 0;

    case JSTATE_MARKER_CODE:
        if (byte == 0xFF) {
            scanner->marker_start = position;
            return 0;
        }
        if (byte == 0x00) {
            return fail_scanner(scanner, JPEGSCAN_E_INVALID_MARKER_CODE,
                                "unexpected_stuffing_outside_scan",
                                scanner->marker_start, position + 1);
        }
        return dispatch_marker_code(scanner, byte, position);

    case JSTATE_LENGTH_HIGH:
        scanner->declared_length = (uint32_t)byte << 8;
        scanner->state = JSTATE_LENGTH_LOW;
        return 0;

    case JSTATE_LENGTH_LOW: {
        jpegscan_segment segment;
        uint32_t payload_length;
        uint64_t next_offset = position + 1;

        scanner->declared_length |= byte;
        if (scanner->declared_length < 2) {
            return fail_scanner(scanner,
                                JPEGSCAN_E_INVALID_SEGMENT_LENGTH,
                                "segment_length_below_two",
                                scanner->marker_start,
                                scanner->marker_start + 2 +
                                    scanner->declared_length);
        }
        payload_length = scanner->declared_length - 2;
        scanner->payload_total = payload_length;
        scanner->payload_remaining = payload_length;
        scanner->payload_kind = payload_kind_for_code(scanner->marker_code);
        scanner->payload_buf_len = 0;
        scanner->frame_component_count = 0;
        scanner->dqt_phase = 0;
        scanner->dqt_value_phase = 0;
        scanner->dqt_value_index = 0;
        memset(&scanner->dqt_current, 0, sizeof(scanner->dqt_current));

        memset(&segment, 0, sizeof(segment));
        segment.code = scanner->marker_code;
        segment.marker = (uint16_t)(0xFF00u | scanner->marker_code);
        segment.run_start_offset = scanner->marker_run_start;
        segment.offset = scanner->marker_start;
        segment.length_offset = scanner->marker_start + 2;
        segment.declared_length = scanner->declared_length;
        segment.payload_length = payload_length;
        segment.payload_offset = scanner->marker_start + 4;
        segment.end_offset = scanner->marker_start + 2 +
                              scanner->declared_length;
        segment.standalone = 0;
        if (append_segment(&scanner->report, &segment) != 0) {
            return fail_scanner(scanner, JPEGSCAN_E_ALLOCATION,
                                "allocation_failed", scanner->marker_start,
                                segment.end_offset);
        }

        scanner->state = JSTATE_PAYLOAD;
        if (payload_length == 0) {
            return finish_payload(scanner, next_offset);
        }
        return 0;
    }

    case JSTATE_PAYLOAD: {
        int result = handle_payload_byte(scanner, byte, position);
        if (result != 0) {
            return result;
        }
        if (scanner->payload_remaining == 0) {
            return fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                                "internal_payload_count", position,
                                position + 1);
        }
        scanner->payload_remaining--;
        if (scanner->payload_remaining == 0) {
            return finish_payload(scanner, position + 1);
        }
        return 0;
    }

    case JSTATE_ENTROPY_NORMAL:
        if (byte == 0xFF) {
            scanner->entropy_run_start = position;
            scanner->entropy_ff_last = position;
            scanner->state = JSTATE_ENTROPY_FF;
        }
        return 0;

    case JSTATE_ENTROPY_FF:
        if (byte == 0xFF) {
            scanner->entropy_ff_last = position;
            return 0;
        }
        return handle_entropy_code(scanner, byte, position);

    case JSTATE_AFTER_EOI:
        return fail_scanner(scanner, JPEGSCAN_E_TRAILING_DATA,
                            "trailing_data_after_eoi", position,
                            position + 1);
    }
    return fail_scanner(scanner, JPEGSCAN_E_INVALID_MARKER_CODE,
                        "internal_state", position, position + 1);
}

jpegscan_status jpegscan_scanner_feed(jpegscan_scanner *scanner,
                                      const void *data,
                                      size_t length) {
    const uint8_t *bytes = data;
    size_t index;

    if (scanner == NULL || (data == NULL && length != 0)) {
        return JPEGSCAN_E_INVALID_ARGUMENT;
    }
    if (scanner->report.status != JPEGSCAN_OK) {
        return scanner->report.status;
    }
    for (index = 0; index < length; ++index) {
        uint64_t position = scanner->total;
        if (process_byte(scanner, bytes[index], position) != 0) {
            scanner->report.bytes_processed = scanner->total;
            return scanner->report.status;
        }
        scanner->total++;
    }
    scanner->report.bytes_processed = scanner->total;
    return JPEGSCAN_OK;
}

static int validate_finished_report(jpegscan_scanner *scanner) {
    jpegscan_report *report = &scanner->report;
    size_t frame_index;
    size_t scan_index;

    if (scanner->options.require_eoi && report->eoi_offset == 0) {
        return fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "missing_eoi", scanner->total, scanner->total);
    }
    if (report->frame_count == 0) {
        return fail_scanner(scanner, JPEGSCAN_E_MISSING_FRAME,
                            "missing_frame_header", report->soi_offset,
                            scanner->total);
    }
    if (report->scan_count == 0) {
        return fail_scanner(scanner, JPEGSCAN_E_MISSING_SCAN,
                            "missing_scan", report->soi_offset, scanner->total);
    }
    if (!scanner->options.strict_semantics) {
        return 0;
    }
    for (frame_index = 0; frame_index < report->frame_count; ++frame_index) {
        const jpegscan_frame *frame = &report->frames[frame_index];
        size_t component_index;
        if (!frame->dimensions_resolved || frame->height == 0 ||
            frame->width == 0) {
            return fail_scanner(scanner, JPEGSCAN_E_DIMENSIONS_PENDING,
                                "dimensions_not_resolved", frame->offset,
                                frame->header_end);
        }
        for (component_index = 0;
             component_index < frame->component_count; ++component_index) {
            uint8_t wanted = frame->components[component_index].quant_table_id;
            size_t table_index;
            int found = 0;
            for (table_index = 0; table_index < report->quant_table_count;
                 ++table_index) {
                if (report->quant_tables[table_index].table_id == wanted) {
                    found = 1;
                    break;
                }
            }
            if (!found) {
                return fail_scanner(scanner,
                                    JPEGSCAN_E_MISSING_QUANT_TABLE,
                                    "missing_quantization_table",
                                    frame->components[component_index].offset,
                                    frame->components[component_index].offset + 3);
            }
        }
    }
    for (scan_index = 0; scan_index < report->scan_count; ++scan_index) {
        const jpegscan_scan *scan = &report->scans[scan_index];
        if (scan->terminator_code == 0 || scan->data_end == UINT64_MAX) {
            return fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                                "scan_not_terminated", scan->sos_offset,
                                scanner->total);
        }
    }
    return 0;
}

jpegscan_status jpegscan_scanner_finish(jpegscan_scanner *scanner) {
    if (scanner == NULL) {
        return JPEGSCAN_E_INVALID_ARGUMENT;
    }
    if (scanner->report.status != JPEGSCAN_OK) {
        return scanner->report.status;
    }
    if (scanner->finished) {
        return JPEGSCAN_OK;
    }
    scanner->finished = 1;
    scanner->report.stream_end = scanner->total;

    switch (scanner->state) {
    case JSTATE_SOI_FIRST:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "missing_soi", 0, scanner->total);
        return scanner->report.status;
    case JSTATE_SOI_SECOND:
        fail_scanner(scanner, JPEGSCAN_E_INVALID_SOI,
                            "truncated_soi", 0, scanner->total);
        return scanner->report.status;
    case JSTATE_MARKER_LEAD:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "truncated_marker_or_missing_eoi",
                            scanner->total, scanner->total);
        return scanner->report.status;
    case JSTATE_MARKER_CODE:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "truncated_marker_code", scanner->marker_start,
                            scanner->total);
        return scanner->report.status;
    case JSTATE_LENGTH_HIGH:
    case JSTATE_LENGTH_LOW:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "truncated_segment_length", scanner->marker_start,
                            scanner->total);
        return scanner->report.status;
    case JSTATE_PAYLOAD:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "truncated_segment_payload",
                            scanner->marker_start,
                            scanner->marker_start + 2 + scanner->declared_length);
        return scanner->report.status;
    case JSTATE_ENTROPY_NORMAL:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "truncated_entropy_data",
                            scanner->current_scan != NULL ?
                                scanner->current_scan->data_offset :
                                scanner->total,
                            scanner->total);
        return scanner->report.status;
    case JSTATE_ENTROPY_FF:
        fail_scanner(scanner, JPEGSCAN_E_TRUNCATED_STREAM,
                            "truncated_marker_prefix_in_scan",
                            scanner->entropy_ff_last, scanner->total);
        return scanner->report.status;
    case JSTATE_AFTER_EOI:
        break;
    }

    if (validate_finished_report(scanner) != 0) {
        return scanner->report.status;
    }
    scanner->report.ok = 1;
    scanner->report.status = JPEGSCAN_OK;
    snprintf(scanner->report.reason, sizeof(scanner->report.reason), "ok");
    return JPEGSCAN_OK;
}

jpegscan_status jpegscan_scan_buffer(const uint8_t *data,
                                     size_t length,
                                     jpegscan_report *report) {
    jpegscan_scanner *scanner;
    jpegscan_status status;

    if (report == NULL || (data == NULL && length != 0)) {
        return JPEGSCAN_E_INVALID_ARGUMENT;
    }
    scanner = jpegscan_scanner_create(NULL);
    if (scanner == NULL) {
        return JPEGSCAN_E_ALLOCATION;
    }
    status = jpegscan_scanner_feed(scanner, data, length);
    if (status == JPEGSCAN_OK) {
        status = jpegscan_scanner_finish(scanner);
    }
    *report = scanner->report;
    memset(&scanner->report, 0, sizeof(scanner->report));
    free(scanner);
    return status;
}
