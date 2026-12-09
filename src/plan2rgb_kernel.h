#ifndef PLAN2RGB_KERNEL_H
#define PLAN2RGB_KERNEL_H

#include <cstddef>
#include <cstdint>
#include <stdexcept>

namespace plan2rgb {

enum class ChannelOrder : int {
    RGB = 0,
    BGR = 1,
    RGBA = 2,
    BGRA = 3,
};

// Description of one raw plane (or one output channel).
struct PlaneView {
    std::uint8_t* data;
    // Element strides: number of *elements* between rows / columns.
    std::ptrdiff_t row_stride;
    std::ptrdiff_t col_stride;
};

struct KernelParams {
    std::size_t width;
    std::size_t height;
    int in_bits;          // bit depth of the stored samples, 1..16
    int out_bits;         // bit depth of the produced samples, 1..16
    ChannelOrder order;
    bool has_alpha;       // true for RGBA / BGRA
    const PlaneView* in;  // has_alpha ? 4 planes : 3 planes
    PlaneView out;        // interleaved output, row/col element strides
};

namespace detail {

inline std::uint32_t channel_max(int bits) {
    return (std::uint32_t{1} << bits) - 1u;
}

// Exact round-half-up rescale: out = round(v * out_max / in_max).
// Integer arithmetic only; no floating point, no approximate quantization.
inline std::uint32_t rescale(std::uint32_t value, int in_bits, int out_bits) {
    const std::uint64_t in_max = channel_max(in_bits);
    const std::uint64_t out_max = channel_max(out_bits);
    if (in_bits == out_bits) {
        return value;
    }
    // (value * out_max + in_max/2) / in_max.  For 1..16-bit depths every
    // intermediate is far below the uint64 range, up- and down-scale alike.
    return static_cast<std::uint32_t>(
        (static_cast<std::uint64_t>(value) * out_max + in_max / 2) /
        in_max);
}

template <typename InT, typename OutT>
inline void run_typed(const KernelParams& p) {
    const int channels = p.has_alpha ? 4 : 3;

    // Output channel -> input plane index mapping.
    // RGB/RGBA keep plane order R,G,B[,A]; BGR/BGRA swap R and B.
    int plane_of[4];
    switch (p.order) {
        case ChannelOrder::RGB:
            plane_of[0] = 0; plane_of[1] = 1; plane_of[2] = 2;
            break;
        case ChannelOrder::BGR:
            plane_of[0] = 2; plane_of[1] = 1; plane_of[2] = 0;
            break;
        case ChannelOrder::RGBA:
            plane_of[0] = 0; plane_of[1] = 1; plane_of[2] = 2;
            plane_of[3] = 3;
            break;
        case ChannelOrder::BGRA:
            plane_of[0] = 2; plane_of[1] = 1; plane_of[2] = 0;
            plane_of[3] = 3;
            break;
    }

    const std::uint32_t in_max = channel_max(p.in_bits);
    const bool same_depth = p.in_bits == p.out_bits;

    // Streaming loop: one output row at a time, no scratch heap storage.
    // Reads and writes use the provided element strides, so non-contiguous
    // inputs stay correct while contiguous inputs stay sequential.
    for (std::size_t y = 0; y < p.height; ++y) {
        for (std::size_t x = 0; x < p.width; ++x) {
            for (int c = 0; c < channels; ++c) {
                const PlaneView& src = p.in[plane_of[c]];
                const InT raw = *reinterpret_cast<const InT*>(
                    src.data +
                    (static_cast<std::ptrdiff_t>(y) * src.row_stride +
                     static_cast<std::ptrdiff_t>(x) * src.col_stride) *
                        sizeof(InT));
                const std::uint32_t value = static_cast<std::uint32_t>(raw);

                // In-range checks are never skipped: an out-of-range sample
                // aborts the whole conversion instead of being silently
                // clamped, which would change semantics.
                if (value > in_max) {
                    throw std::out_of_range(
                        "plan2rgb: input sample exceeds declared bit depth");
                }

                const std::uint32_t scaled =
                    same_depth ? value : rescale(value, p.in_bits, p.out_bits);

                OutT* dst = reinterpret_cast<OutT*>(
                    p.out.data +
                    (static_cast<std::ptrdiff_t>(y) * p.out.row_stride +
                     (static_cast<std::ptrdiff_t>(x) * channels + c) *
                         p.out.col_stride) *
                        sizeof(OutT));
                *dst = static_cast<OutT>(scaled);
            }
        }
    }
}

}  // namespace detail

// Validates parameters and runs the conversion.
// Empty images (width == 0 or height == 0) are legal and do nothing.
inline void run_planar_to_interleaved(const KernelParams& p) {
    if (p.in_bits < 1 || p.in_bits > 16 || p.out_bits < 1 ||
        p.out_bits > 16) {
        throw std::invalid_argument(
            "plan2rgb: bit depths must be within [1, 16]");
    }
    const int planes = p.has_alpha ? 4 : 3;
    if (p.in == nullptr || p.out.data == nullptr) {
        if (!(p.width == 0 || p.height == 0)) {
            throw std::invalid_argument("plan2rgb: null buffer");
        }
    }
    if (p.width == 0 || p.height == 0) {
        return;
    }

    // Reject non-positive element strides so pointer arithmetic can never
    // wrap or revisit memory (zero strides are reachable only for empty axes,
    // which are handled by the early return above).
    if (p.out.row_stride <= 0 || p.out.col_stride <= 0) {
        throw std::invalid_argument("plan2rgb: output strides must be positive");
    }
    if (static_cast<std::int64_t>(p.out.row_stride) <
        static_cast<std::int64_t>(p.width) *
            (p.has_alpha ? 4 : 3) * p.out.col_stride) {
        throw std::invalid_argument("plan2rgb: output rows overlap");
    }
    for (int i = 0; i < planes; ++i) {
        if (p.in[i].row_stride <= 0 || p.in[i].col_stride <= 0) {
            throw std::invalid_argument(
                "plan2rgb: input strides must be positive");
        }
    }

    const bool in_byte = p.in_bits <= 8;
    const bool out_byte = p.out_bits <= 8;
    if (in_byte && out_byte) {
        detail::run_typed<std::uint8_t, std::uint8_t>(p);
    } else if (in_byte && !out_byte) {
        detail::run_typed<std::uint8_t, std::uint16_t>(p);
    } else if (!in_byte && out_byte) {
        detail::run_typed<std::uint16_t, std::uint8_t>(p);
    } else {
        detail::run_typed<std::uint16_t, std::uint16_t>(p);
    }
}

}  // namespace plan2rgb

#endif  // PLAN2RGB_KERNEL_H
