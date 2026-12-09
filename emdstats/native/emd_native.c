/*
 * emd_native.c - optional C kernel for emdstats.
 *
 * All routines operate on sorted, strictly-increasing coordinate arrays with
 * positive masses.  The Python package provides an identical pure-Python
 * implementation and falls back to it whenever this shared library is not
 * available.  No third-party dependencies; compiled with:
 *   gcc -O3 -shared -fPIC -o libemdnative.so emd_native.c -lm
 */

#include <math.h>
#include <stddef.h>

#if defined(_WIN32)
#define EMD_API __declspec(dllexport)
#else
#define EMD_API __attribute__((visibility("default")))
#endif

/*
 * Merge two sorted unique supports.  Equal coordinates get summed masses.
 * out_x / out_w must point to buffers of at least na + nb doubles.
 * *out_n receives the number of unique output coordinates.
 * Returns 0 on success.
 */
EMD_API int emd_merge(const double *xa, const double *wa, long na,
                      const double *xb, const double *wb, long nb,
                      double *ox, double *ow, long *out_n) {
    long i = 0, j = 0, k = 0;
    while (i < na && j < nb) {
        double a = xa[i];
        double b = xb[j];
        if (a < b) {
            ox[k] = a;
            ow[k] = wa[i];
            ++i;
        } else if (a > b) {
            ox[k] = b;
            ow[k] = wb[j];
            ++j;
        } else {
            ox[k] = a;
            ow[k] = wa[i] + wb[j];
            ++i;
            ++j;
        }
        ++k;
    }
    while (i < na) {
        ox[k] = xa[i];
        ow[k] = wa[i];
        ++i;
        ++k;
    }
    while (j < nb) {
        ox[k] = xb[j];
        ow[k] = wb[j];
        ++j;
        ++k;
    }
    if (out_n != NULL) {
        *out_n = k;
    }
    return 0;
}

/*
 * Exact 1-D Earth Mover's Distance (Wasserstein-1, L1 ground cost) via the
 * cumulative-mass sweep:
 *
 *     W1 = sum over adjacent union coordinates z_k, z_{k+1} of
 *          |CDF_a(z_k) - CDF_b(z_k)| * (z_{k+1} - z_k)
 *
 * When normalize != 0 each measure is scaled by its total mass (probability
 * semantics).  An empty side contributes a zero CDF; both-empty yields 0 and
 * *status = 1.  Returns the distance (non-negative).
 */
EMD_API double emd_w1(const double *xa, const double *wa, long na,
                      const double *xb, const double *wb, long nb,
                      int normalize, int *status) {
    double sa = 0.0, sb = 0.0;
    long t;
    for (t = 0; t < na; ++t) sa += wa[t];
    for (t = 0; t < nb; ++t) sb += wb[t];

    if (na == 0 && nb == 0) {
        if (status != NULL) *status = 1;
        return 0.0;
    }
    if (status != NULL) *status = 0;

    double scale_a = (normalize && sa > 0.0) ? 1.0 / sa : 1.0;
    double scale_b = (normalize && sb > 0.0) ? 1.0 / sb : 1.0;

    long i = 0, j = 0;
    double cdf_a = 0.0, cdf_b = 0.0;
    double total = 0.0;

    while (i < na || j < nb) {
        double x;
        if (j >= nb || (i < na && xa[i] < xb[j])) {
            x = xa[i];
            cdf_a += wa[i] * scale_a;
            ++i;
        } else if (i >= na || xb[j] < xa[i]) {
            x = xb[j];
            cdf_b += wb[j] * scale_b;
            ++j;
        } else {
            x = xa[i];
            cdf_a += wa[i] * scale_a;
            cdf_b += wb[j] * scale_b;
            ++i;
            ++j;
        }

        double nx;
        int has_next = 1;
        if (i < na && j < nb) {
            nx = (xa[i] < xb[j]) ? xa[i] : xb[j];
        } else if (i < na) {
            nx = xa[i];
        } else if (j < nb) {
            nx = xb[j];
        } else {
            has_next = 0;
            nx = x;
        }
        if (has_next) {
            double gap = nx - x;
            double diff = cdf_a - cdf_b;
            total += fabs(diff) * gap;
        }
    }
    return total;
}

/* Sum of masses (sequential; Python side uses math.fsum for diagnostics). */
EMD_API double emd_mass_total(const double *w, long n) {
    double s = 0.0;
    long i;
    for (i = 0; i < n; ++i) s += w[i];
    return s;
}
