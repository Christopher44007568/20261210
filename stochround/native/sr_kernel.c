/*
 * sr_kernel.c — fused momentum update + low-precision rounding hot kernel.
 *
 * Self-contained C (no libc calls): it only uses 64-bit integer ops and
 * IEEE-754 double arithmetic, so it can be linked with `-nostdlib` and
 * loaded directly by Python's ctypes.
 *
 * The stochastic rounding and the SplitMix64 key derivation are kept
 * bit-for-bit identical to stochround/format.py and stochround/prng.py so
 * the native and pure-Python backends produce identical trajectories.
 *
 * Build (see stochround/native.py):
 *   zig cc -O3 -ffp-contract=off -shared -fPIC -nostdlib sr_kernel.c \
 *       -o libsrkernel.so
 * or with a system compiler:
 *   cc -O3 -ffp-contract=off -shared -fPIC sr_kernel.c -o libsrkernel.so
 */

#include <stdint.h>

#define MASK64_C 0xFFFFFFFFFFFFFFFFULL
#define SIGN_BIT_C 0x8000000000000000ULL
#define MAG_MASK_C 0x7FFFFFFFFFFFFFFFULL
#define GOLDEN1_C 0x9E3779B97F4A7C15ULL
#define GOLDEN2_C 0xBF58476D1CE4E5B9ULL

static inline uint64_t splitmix64_c(uint64_t x) {
    x += GOLDEN1_C;
    x = (x ^ (x >> 30)) * GOLDEN2_C;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

static inline uint64_t double_to_bits_c(double value) {
    union {
        double d;
        uint64_t u;
    } converter;
    converter.d = value;
    return converter.u;
}

static inline double bits_to_double_c(uint64_t bits) {
    union {
        uint64_t u;
        double d;
    } converter;
    converter.u = bits;
    return converter.d;
}

/*
 * Fused momentum-SGD step with stochastic rounding of every parameter.
 *
 * p     : n parameter values, updated in place (always left on the low grid)
 * mom   : n momentum buffers, updated in place (kept in binary64)
 * g     : n normalized gradients for this optimizer step (read-only)
 * lr    : learning rate
 * beta  : momentum coefficient
 * m     : retained mantissa bits of the low-precision format (1..52)
 * seed  : fixed run seed
 * step  : global optimizer step (coordinate stream position)
 *
 * Returns 0 on success, -1 for an invalid mantissa width.
 */
int sr_update(double *p, double *mom, const double *g, int n,
              double lr, double beta, int m, uint64_t seed, uint64_t step) {
    if (m < 1 || m > 52 || n < 0) {
        return -1;
    }
    const int discard = 52 - m;
    const uint64_t low_mask = (1ULL << discard) - 1;
    const uint64_t clear_mask = MASK64_C ^ low_mask;
    const uint64_t grid_increment = 1ULL << discard;
    const uint64_t step_key = step * GOLDEN1_C;

    for (int i = 0; i < n; ++i) {
        double momentum = beta * mom[i] + g[i];
        mom[i] = momentum;
        double candidate = p[i] - lr * momentum;
        uint64_t bits = double_to_bits_c(candidate);

        if ((bits & MAG_MASK_C) == 0) {
            p[i] = candidate; /* +/- zero */
            continue;
        }

        uint64_t word = splitmix64_c(
            seed ^ step_key ^ ((uint64_t)i * GOLDEN2_C));

        uint64_t sign = bits & SIGN_BIT_C;
        uint64_t magnitude = bits & MAG_MASK_C;
        uint64_t remainder = magnitude & low_mask;
        uint64_t rounded_magnitude;
        if ((word & low_mask) < remainder) {
            rounded_magnitude = (magnitude & clear_mask) + grid_increment;
        } else {
            rounded_magnitude = magnitude & clear_mask;
        }
        p[i] = bits_to_double_c((rounded_magnitude | sign) & MASK64_C);
    }
    return 0;
}

/*
 * Like-for-like truncation kernel (no randomness), used only for an honest
 * native-vs-native comparison in the benchmark report.  The throughput gate
 * itself compares the optimized SR kernel against the conventional pure
 * Python truncation reference scheme.
 */
int trunc_update(double *p, double *mom, const double *g, int n,
                 double lr, double beta, int m) {
    if (m < 1 || m > 52 || n < 0) {
        return -1;
    }
    const int discard = 52 - m;
    const uint64_t low_mask = (1ULL << discard) - 1;
    const uint64_t clear_mask = MASK64_C ^ low_mask;

    for (int i = 0; i < n; ++i) {
        double momentum = beta * mom[i] + g[i];
        mom[i] = momentum;
        double candidate = p[i] - lr * momentum;
        uint64_t bits = double_to_bits_c(candidate);
        if ((bits & MAG_MASK_C) == 0) {
            p[i] = candidate;
            continue;
        }
        uint64_t sign = bits & SIGN_BIT_C;
        uint64_t magnitude = bits & MAG_MASK_C;
        p[i] = bits_to_double_c((magnitude & clear_mask) | sign);
    }
    return 0;
}
