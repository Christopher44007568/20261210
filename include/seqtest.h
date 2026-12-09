#ifndef SEQTEST_H
#define SEQTEST_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * seqtest: sequential evidence tester for streaming A/B-style monitoring.
 *
 * Design: clipped z-score random walk vs. a time-uniform
 * (confidence-sequence) boundary.
 *
 *   score_i = clamp((x_i - mu0) / sigma, -clip, +clip)
 *   S_n     = sum of scores
 *   alarm   = |S_n| >= clip * sqrt(2 n (ln ln n + ln(2/alpha)))
 *
 * Properties:
 *  - Deterministic: pure arithmetic, no RNG, no wall clock.
 *  - Chunk-invariant: batch feeding is a plain per-sample loop.
 *  - Bounded influence: one observation moves S by at most `clip`,
 *    so extreme outliers cannot flip the alarm direction.
 *  - Time-uniform boundary: under the null the crossing probability
 *    over ALL n is bounded by alpha, so a no-difference stream does
 *    not become "significant" just by running long.
 *  - Reset zeroes ALL accumulated state (config is kept).
 *  - Missing observations (NaN or st_miss) never touch the evidence.
 */

typedef enum {
    ST_NONE = 0,
    ST_IMPROVEMENT = 1,
    ST_DEGRADATION = -1
} st_decision;

typedef struct {
    /* configuration (fixed at init, preserved across reset) */
    double mu0;             /* baseline mean                       */
    double sigma;           /* baseline scale (> 0)                */
    double clip;            /* per-sample influence bound (> 0)    */
    double alpha;           /* time-uniform false-alarm level      */
    double log2_over_alpha; /* precomputed ln(2/alpha)             */
    double fast_reject;     /* precomputed clip^2 * 2 * ln(2/alpha)*/

    /* accumulated state (zeroed by st_reset) */
    double s;               /* evidence sum                        */
    uint64_t n;             /* valid observations seen             */
    uint64_t missing;       /* missing observations skipped        */
    int decision;           /* st_decision, latched                */
    uint64_t decision_n;    /* n at first boundary crossing        */
} st_tester;

/* Returns 0 on success, -1 on invalid config. */
int st_init(st_tester *t, double mu0, double sigma, double clip, double alpha);

/* Feed one observation. NaN counts as missing and does not move evidence. */
void st_update(st_tester *t, double x);

/* Feed a batch; exactly equivalent to calling st_update per element. */
void st_update_batch(st_tester *t, const double *xs, size_t k);

/* Record one missing observation (same as st_update(t, NAN)). */
void st_miss(st_tester *t);

/* Zero ALL accumulated state; config is kept. Post-reset behaviour is
 * bit-identical to a freshly initialised tester with the same config. */
void st_reset(st_tester *t);

st_decision st_decision_of(const st_tester *t);

#ifdef __cplusplus
}
#endif

#endif /* SEQTEST_H */
