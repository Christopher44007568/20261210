#include "segmented_scan/c_api.h"

#include "segmented_scan/segmented_scan.hpp"

#include <exception>
#include <string>

namespace {

thread_local std::string last_error;

template <class Type>
ss_status_t dispatch_scan(const void* input,
                          void* output,
                          size_t element_count,
                          const size_t* offsets,
                          size_t offset_count,
                          unsigned thread_count) {
    segmented_scan::ScanOptions options;
    options.thread_count = thread_count;
    options.parallel = true;
    segmented_scan::scan_segments<Type, Type>(
        static_cast<const Type*>(input),
        static_cast<Type*>(output),
        element_count,
        offsets,
        offset_count,
        options);
    return SS_OK;
}

}  // namespace

extern "C" ss_status_t ss_scan_segments(ss_dtype_t dtype,
                                        const void* input,
                                        void* output,
                                        size_t element_count,
                                        const size_t* offsets,
                                        size_t offset_count,
                                        unsigned thread_count) {
    last_error.clear();
    try {
        switch (dtype) {
            case SS_INT8:
                return dispatch_scan<int8_t>(input, output, element_count, offsets,
                                             offset_count, thread_count);
            case SS_UINT8:
                return dispatch_scan<uint8_t>(input, output, element_count, offsets,
                                               offset_count, thread_count);
            case SS_INT16:
                return dispatch_scan<int16_t>(input, output, element_count, offsets,
                                              offset_count, thread_count);
            case SS_UINT16:
                return dispatch_scan<uint16_t>(input, output, element_count, offsets,
                                               offset_count, thread_count);
            case SS_INT32:
                return dispatch_scan<int32_t>(input, output, element_count, offsets,
                                              offset_count, thread_count);
            case SS_UINT32:
                return dispatch_scan<uint32_t>(input, output, element_count, offsets,
                                                 offset_count, thread_count);
            case SS_INT64:
                return dispatch_scan<int64_t>(input, output, element_count, offsets,
                                              offset_count, thread_count);
            case SS_UINT64:
                return dispatch_scan<uint64_t>(input, output, element_count, offsets,
                                                 offset_count, thread_count);
            case SS_FLOAT32:
                return dispatch_scan<float>(input, output, element_count, offsets,
                                            offset_count, thread_count);
            case SS_FLOAT64:
                return dispatch_scan<double>(input, output, element_count, offsets,
                                             offset_count, thread_count);
            default:
                last_error = "unsupported scan dtype";
                return SS_UNSUPPORTED_TYPE;
        }
    } catch (const segmented_scan::ScanError& error) {
        last_error = error.what();
        return SS_INVALID_ARGUMENT;
    } catch (const std::exception& error) {
        last_error = error.what();
        return SS_INTERNAL_ERROR;
    } catch (...) {
        last_error = "unknown segmented scan failure";
        return SS_INTERNAL_ERROR;
    }
}

extern "C" const char* ss_last_error(void) {
    return last_error.c_str();
}
