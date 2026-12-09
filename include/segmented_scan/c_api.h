#ifndef SEGMENTED_SCAN_C_API_H
#define SEGMENTED_SCAN_C_API_H

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum ss_status {
    SS_OK = 0,
    SS_INVALID_ARGUMENT = 1,
    SS_UNSUPPORTED_TYPE = 2,
    SS_INTERNAL_ERROR = 3
} ss_status_t;

typedef enum ss_dtype {
    SS_INT8 = 0,
    SS_UINT8 = 1,
    SS_INT16 = 2,
    SS_UINT16 = 3,
    SS_INT32 = 4,
    SS_UINT32 = 5,
    SS_INT64 = 6,
    SS_UINT64 = 7,
    SS_FLOAT32 = 8,
    SS_FLOAT64 = 9
} ss_dtype_t;

ss_status_t ss_scan_segments(ss_dtype_t dtype,
                             const void* input,
                             void* output,
                             size_t element_count,
                             const size_t* offsets,
                             size_t offset_count,
                             unsigned thread_count);

const char* ss_last_error(void);

#ifdef __cplusplus
}
#endif

#endif
