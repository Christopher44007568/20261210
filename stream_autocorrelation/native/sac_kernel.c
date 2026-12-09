/*
 * Self-contained C kernel for ordered streaming-window autocorrelation.
 *
 * The kernel only computes Pearson lag correlations over paired, observed
 * samples.  It has no Python dependency and no global mutable state.
 */

#include <math.h>
#include <stddef.h>

#if defined(_WIN32)
#define SAC_EXPORT __declspec(dllexport)
#else
#define SAC_EXPORT __attribute__((visibility("default")))
#endif

SAC_EXPORT int sac_correlate_ordered(const double *values,
                                     const unsigned char *observed,
                                     int n,
                                     int max_lag,
                                     double *correlations,
                                     long long *pair_counts) {
    if (values == NULL || observed == NULL || correlations == NULL ||
        pair_counts == NULL || n <= 0 || max_lag <= 0) {
        return -1;
    }

    for (int lag = 1; lag <= max_lag; ++lag) {
        int index = lag - 1;
        long double sum_left = 0.0L;
        long double sum_right = 0.0L;
        long double sum_left_sq = 0.0L;
        long double sum_right_sq = 0.0L;
        long double sum_product = 0.0L;
        long long pairs = 0;
        int limit = n - lag;

        for (int i = 0; i < limit; ++i) {
            if (!observed[i] || !observed[i + lag]) {
                continue;
            }
            const long double left = (long double)values[i];
            const long double right = (long double)values[i + lag];
            ++pairs;
            sum_left += left;
            sum_right += right;
            sum_left_sq += left * left;
            sum_right_sq += right * right;
            sum_product += left * right;
        }

        pair_counts[index] = pairs;
        if (pairs < 2) {
            correlations[index] = NAN;
            continue;
        }

        const long double count = (long double)pairs;
        const long double centered_left_sq =
            sum_left_sq - (sum_left * sum_left) / count;
        const long double centered_right_sq =
            sum_right_sq - (sum_right * sum_right) / count;
        const long double centered_cov =
            sum_product - (sum_left * sum_right) / count;
        const long double denominator =
            sqrtl(centered_left_sq * centered_right_sq);

        if (!isfinite((double)centered_left_sq) ||
            !isfinite((double)centered_right_sq) ||
            !isfinite((double)centered_cov) || denominator <= 0.0L) {
            correlations[index] = NAN;
        } else {
            double result = (double)(centered_cov / denominator);
            if (result > 1.0) {
                result = 1.0;
            } else if (result < -1.0) {
                result = -1.0;
            }
            correlations[index] = result;
        }
    }
    return 0;
}
