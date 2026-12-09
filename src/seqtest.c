#include "seqtest.h"

#include <math.h>
#include <string.h>

int st_init(st_tester *t, double mu0, double sigma, double clip, double alpha)
{
    if (t == NULL) return -1;
    if (!(sigma > 0.0) || !(clip > 0.0)) return -1;
    if (!(alpha > 0.0) || !(alpha < 1.0)) return -1;

    memset(t, 0, sizeof(*t));
    t->mu0 = mu0;
    t->sigma = sigma;
    t->clip = clip;
    t->alpha = alpha;
    t->log2_over_alpha = log(2.0 / alpha);
    t->fast_reject = clip * clip * 2.0 * t->log2_over_alpha;
    return 0;
}

static double st_boundary(const st_tester *t, uint64_t n)
{
    double nn = (double)n;
    /* ln ln n is defined for n >= 3; below that the ln(2/alpha) term
     * alone already exceeds any reachable |S_n| (n * clip). */
    double lil = (n >= 3) ? log(log(nn)) : 0.0;
    return t->clip * sqrt(2.0 * nn * (lil + t->log2_over_alpha));
}

void st_update(st_tester *t, double x)
{
    if (isnan(x)) {
        t->missing++;
        return;
    }

    double z = (x - t->mu0) / t->sigma;
    if (z > t->clip) z = t->clip;
    else if (z < -t->clip) z = -t->clip;

    t->s += z;
    t->n++;

    if (t->decision != ST_NONE)
        return; /* decision is latched; keep accumulating state only */

    /* Fast reject: boundary >= sqrt(fast_reject * n), so if s^2 is below
     * that, no crossing is possible and we skip the transcendentals. */
    if (t->s * t->s < t->fast_reject * (double)t->n)
        return;

    double b = st_boundary(t, t->n);
    if (t->s >= b) {
        t->decision = ST_IMPROVEMENT;
        t->decision_n = t->n;
    } else if (t->s <= -b) {
        t->decision = ST_DEGRADATION;
        t->decision_n = t->n;
    }
}

void st_update_batch(st_tester *t, const double *xs, size_t k)
{
    for (size_t i = 0; i < k; i++)
        st_update(t, xs[i]);
}

void st_miss(st_tester *t)
{
    t->missing++;
}

void st_reset(st_tester *t)
{
    t->s = 0.0;
    t->n = 0;
    t->missing = 0;
    t->decision = ST_NONE;
    t->decision_n = 0;
}

st_decision st_decision_of(const st_tester *t)
{
    return (st_decision)t->decision;
}
