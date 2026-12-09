#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <math.h>

typedef struct {
    double v;
    int8_t g;
} cell_t;

typedef struct {
    cell_t *data;
    size_t len;
    size_t cap;
} run_t;

typedef struct {
    run_t *runs;
    size_t n_runs;
    size_t n_runs_cap;
    size_t n_total;
    size_t n_missing;
    int last_error;
} rank_acc_t;

static int cmp_cell(const void *a, const void *b) {
    double va = ((const cell_t *)a)->v;
    double vb = ((const cell_t *)b)->v;
    if (va < vb) return -1;
    if (va > vb) return 1;
    return 0;
}

rank_acc_t *rank_acc_new(void) {
    rank_acc_t *acc = (rank_acc_t *)calloc(1, sizeof(rank_acc_t));
    return acc;
}

void rank_acc_free(rank_acc_t *acc) {
    if (!acc) return;
    if (acc->runs) {
        for (size_t i = 0; i < acc->n_runs; i++) free(acc->runs[i].data);
        free(acc->runs);
    }
    free(acc);
}

size_t rank_acc_total(const rank_acc_t *acc) { return acc ? acc->n_total : 0; }
size_t rank_acc_missing(const rank_acc_t *acc) { return acc ? acc->n_missing : 0; }
int rank_acc_error(const rank_acc_t *acc) { return acc ? acc->last_error : -1; }

int rank_acc_add_block(rank_acc_t *acc, const double *xv, size_t nx,
                       const double *yv, size_t ny) {
    if (!acc) return -1;
    size_t valid = 0;
    for (size_t i = 0; i < nx; i++) if (!isnan(xv[i])) valid++;
    for (size_t i = 0; i < ny; i++) if (!isnan(yv[i])) valid++;
    if (valid == 0) {
        acc->n_missing += nx + ny;
        return 0;
    }
    if (acc->n_runs == acc->n_runs_cap) {
        size_t ncap = acc->n_runs_cap ? acc->n_runs_cap * 2 : 8;
        run_t *nr = (run_t *)realloc(acc->runs, ncap * sizeof(run_t));
        if (!nr) { acc->last_error = 1; return 1; }
        acc->runs = nr;
        acc->n_runs_cap = ncap;
    }
    cell_t *buf = (cell_t *)malloc(valid * sizeof(cell_t));
    if (!buf) { acc->last_error = 1; return 1; }
    size_t k = 0;
    for (size_t i = 0; i < nx; i++) if (!isnan(xv[i])) { buf[k].v = xv[i]; buf[k].g = 1; k++; }
    for (size_t i = 0; i < ny; i++) if (!isnan(yv[i])) { buf[k].v = yv[i]; buf[k].g = 0; k++; }
    acc->n_missing += (nx + ny) - valid;
    qsort(buf, valid, sizeof(cell_t), cmp_cell);
    acc->runs[acc->n_runs].data = buf;
    acc->runs[acc->n_runs].len = valid;
    acc->runs[acc->n_runs].cap = valid;
    acc->n_runs++;
    acc->n_total += valid;
    return 0;
}

static cell_t *merge2(const cell_t *a, size_t na, const cell_t *b, size_t nb) {
    cell_t *out = (cell_t *)malloc((na + nb) * sizeof(cell_t));
    if (!out) return NULL;
    size_t i = 0, j = 0, k = 0;
    while (i < na && j < nb) {
        if (a[i].v <= b[j].v) out[k++] = a[i++];
        else out[k++] = b[j++];
    }
    while (i < na) out[k++] = a[i++];
    while (j < nb) out[k++] = b[j++];
    return out;
}

int rank_acc_finalize(rank_acc_t *acc) {
    if (!acc) return -1;
    if (acc->n_runs == 0) { acc->last_error = 2; return 2; }
    while (acc->n_runs > 1) {
        size_t out = 0;
        for (size_t i = 0; i + 1 < acc->n_runs; i += 2) {
            cell_t *m = merge2(acc->runs[i].data, acc->runs[i].len,
                               acc->runs[i + 1].data, acc->runs[i + 1].len);
            if (!m) { acc->last_error = 1; return 1; }
            free(acc->runs[i].data);
            free(acc->runs[i + 1].data);
            acc->runs[out].data = m;
            acc->runs[out].len = acc->runs[i].len + acc->runs[i + 1].len;
            acc->runs[out].cap = acc->runs[out].len;
            out++;
        }
        if (acc->n_runs % 2 == 1) acc->runs[out++] = acc->runs[acc->n_runs - 1];
        acc->n_runs = out;
    }
    return 0;
}

/* Tied-rank scan over the finalized single sorted run.
 * Outputs group sizes, rank sums, tie term sum(t^3-t), min/max. */
int rank_acc_stats(rank_acc_t *acc, size_t *n1_out, size_t *n0_out,
                   double *r1_out, double *tie_out, double *vmin, double *vmax) {
    if (!acc || acc->n_runs != 1) return -1;
    const cell_t *d = acc->runs[0].data;
    size_t n = acc->runs[0].len;
    size_t n1 = 0, n0 = 0;
    double r1 = 0.0;
    double tie = 0.0;
    size_t i = 0;
    while (i < n) {
        size_t j = i + 1;
        while (j < n && d[j].v == d[i].v) j++;
        size_t t = j - i;
        double avg_rank = (double)(i + 1 + j) / 2.0;
        size_t g1 = 0;
        for (size_t k = i; k < j; k++) {
            if (d[k].g == 1) { g1++; r1 += avg_rank; }
        }
        n1 += g1;
        n0 += t - g1;
        if (t > 1) tie += (double)t * (double)t * (double)t - (double)t;
        i = j;
    }
    *n1_out = n1;
    *n0_out = n0;
    *r1_out = r1;
    *tie_out = tie;
    *vmin = n ? d[0].v : 0.0;
    *vmax = n ? d[n - 1].v : 0.0;
    return 0;
}

/* Count pairs (i in x, j in y) with x[i] - y[j] <= d. Both arrays sorted. */
long long rank_count_diff_le(const double *x, size_t nx,
                             const double *y, size_t ny, double d) {
    long long cnt = 0;
    for (size_t i = 0; i < nx; i++) {
        double lim = x[i] - d;
        size_t lo = 0, hi = ny;
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (y[mid] < lim) lo = mid + 1; else hi = mid;
        }
        cnt += (long long)(ny - lo);
    }
    return cnt;
}

/* Copy sorted values of a group out of the finalized run. */
int rank_acc_group_values(rank_acc_t *acc, int8_t group, double *out, size_t cap) {
    if (!acc || acc->n_runs != 1) return -1;
    const cell_t *d = acc->runs[0].data;
    size_t n = acc->runs[0].len, k = 0;
    for (size_t i = 0; i < n; i++) {
        if (d[i].g == group) {
            if (k >= cap) return -2;
            out[k++] = d[i].v;
        }
    }
    return (int)k;
}

static long long count_le_arrays(const double *x, size_t nx,
                                  const double *y, size_t ny, double d) {
    long long cnt = 0;
    /* Both arrays are sorted; as x[i] grows, the cutoff y >= x[i]-d
     * moves right, so a monotone pointer replaces the inner binary search.
     */
    size_t lo = 0;
    for (size_t i = 0; i < nx; i++) {
        double lim = x[i] - d;
        while (lo < ny && y[lo] < lim) lo++;
        cnt += (long long)(ny - lo);
    }
    return cnt;
}

/* Smallest real pairwise difference strictly above the bisection floor. */
static double _snap_to_diff(const double *x, size_t nx,
                            const double *y, size_t ny, double lo) {
    double best = x[nx - 1] - y[0];
    for (size_t i = 0; i < nx; i++) {
        double lim = x[i] - lo;
        size_t l = 0, h = ny;
        while (l < h) {
            size_t mid = l + (h - l) / 2;
            if (y[mid] <= lim) l = mid + 1; else h = mid;
        }
        if (l > 0) {
            double cand = x[i] - y[l - 1];
            if (cand < best) best = cand;
        }
    }
    return best;
}

/* Hodges-Lehmann estimator and two-sided confidence bounds.
 * k_lo is the exact/asymptotic lower order index (0-indexed); pass -1 to
 * skip the interval and return NaN bounds. */
int rank_hl_interval(const double *x, size_t nx, const double *y, size_t ny,
                     long long k_lo, double *estimate,
                     double *ci_low, double *ci_high) {
    if (nx == 0 || ny == 0) return -1;
    long long m = (long long)nx * (long long)ny;
    /* All required order statistics are located in a single shared
     * bisection sweep, then snapped to real pairwise differences. */
    long long idx_lo, idx_hi, idx_mid_a, idx_mid_b;
    int even = (m % 2 == 0);
    idx_mid_a = even ? m / 2 - 1 : m / 2;
    idx_mid_b = even ? m / 2 : m / 2;
    idx_lo = (k_lo >= 0) ? k_lo : 0;
    idx_hi = (k_lo >= 0) ? m - 1 - k_lo : m - 1;

    double lo_l = x[0] - y[ny - 1], hi_l = x[nx - 1] - y[0];
    double lo_ma = lo_l, hi_ma = hi_l;
    double lo_mb = lo_l, hi_mb = hi_l;
    double lo_h = lo_l, hi_h = hi_l;
    for (int it = 0; it < 42; it++) {
        double mid_l = (lo_l + hi_l) / 2.0;
        double mid_ma = (lo_ma + hi_ma) / 2.0;
        double mid_mb = (lo_mb + hi_mb) / 2.0;
        double mid_h = (lo_h + hi_h) / 2.0;
        int stall = (mid_l == lo_l && mid_ma == lo_ma &&
                     mid_mb == lo_mb && mid_h == lo_h);
        if (stall) break;
        if (count_le_arrays(x, nx, y, ny, mid_l) >= idx_lo + 1) hi_l = mid_l;
        else lo_l = mid_l;
        if (count_le_arrays(x, nx, y, ny, mid_ma) >= idx_mid_a + 1) hi_ma = mid_ma;
        else lo_ma = mid_ma;
        if (count_le_arrays(x, nx, y, ny, mid_mb) >= idx_mid_b + 1) hi_mb = mid_mb;
        else lo_mb = mid_mb;
        if (count_le_arrays(x, nx, y, ny, mid_h) >= idx_hi + 1) hi_h = mid_h;
        else lo_h = mid_h;
    }
    double val_l = _snap_to_diff(x, nx, y, ny, lo_l);
    double val_m_a = _snap_to_diff(x, nx, y, ny, lo_ma);
    double val_m_b = _snap_to_diff(x, nx, y, ny, lo_mb);
    double val_h = _snap_to_diff(x, nx, y, ny, lo_h);

    *estimate = even ? (val_m_a + val_m_b) / 2.0 : val_m_a;
    if (k_lo < 0) {
        *ci_low = NAN;
        *ci_high = NAN;
        return 0;
    }
    *ci_low = val_l;
    *ci_high = val_h;
    return 0;
}

/* Fair same-language baseline: one complete qsort of the whole pooled
 * sample, repeated per arrival in the benchmark driver. */
int rank_full_sort_once(double *xv, size_t nx, double *yv, size_t ny) {
    size_t total = nx + ny;
    cell_t *buf = (cell_t *)malloc(total * sizeof(cell_t));
    if (!buf) return 1;
    size_t k = 0;
    for (size_t i = 0; i < nx; i++) { buf[k].v = xv[i]; buf[k].g = 1; k++; }
    for (size_t i = 0; i < ny; i++) { buf[k].v = yv[i]; buf[k].g = 0; k++; }
    qsort(buf, total, sizeof(cell_t), cmp_cell);
    free(buf);
    return 0;
}
