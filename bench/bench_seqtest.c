#define _POSIX_C_SOURCE 199309L

#include "seqtest.h"

#include <stdio.h>
#include <time.h>

static double now_sec(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + 1e-9 * (double)ts.tv_nsec;
}

static double bench_null(long n)
{
    /* realistic zero-mean null stream: mostly the fast-reject path */
    st_tester t;
    st_init(&t, 0.0, 1.0, 2.0, 0.01);

    enum { BUF = 1 << 16 }; /* even; filled with +/- pairs summing to 0 */
    static double buf[BUF];
    unsigned long long x = 0x123456789abcdefULL;
    for (int i = 0; i < BUF; i += 2) {
        x ^= x >> 12; x ^= x << 25; x ^= x >> 27;
        x *= 0x2545F4914F6CDD1DULL;
        buf[i] = (double)(x >> 40) * (2.0 / 16777216.0) - 1.0; /* [-1,1) */
        buf[i + 1] = -buf[i];
    }

    double t0 = now_sec();
    for (long i = 0; i < n; i++)
        st_update(&t, buf[i & (BUF - 1)]);
    double dt = now_sec() - t0;
    printf("null stream : %ld updates in %.3f s -> %.1f M updates/s "
           "(decision=%d)\n", n, dt, (double)n / dt / 1e6, t.decision);
    return (double)n / dt / 1e6;
}

static double bench_worst_case(long n)
{
    /* force the full boundary computation on EVERY update: keep s^2
     * pinned between the fast-reject threshold (42.4 n) and the real
     * boundary (>= 51 n for n >= 20) so no decision ever latches. */
    st_tester t;
    st_init(&t, 0.0, 1.0, 2.0, 0.01);

    double t0 = now_sec();
    for (long i = 0; i < n; i++) {
        double x = (t.s * t.s < 47.0 * (double)(t.n + 1)) ? 0.5 : -0.5;
        st_update(&t, x);
    }
    double dt = now_sec() - t0;
    printf("worst case  : %ld updates in %.3f s -> %.1f M updates/s "
           "(decision=%d)\n", n, dt, (double)n / dt / 1e6, t.decision);
    return (t.decision == ST_NONE) ? (double)n / dt / 1e6 : -1.0;
}

int main(void)
{
    enum { N = 50000000 };
    double a = bench_null(N);
    double b = bench_worst_case(N);
    int ok = (a >= 2.0) && (b >= 2.0);
    printf("target >= 2 M updates/s: %s\n", ok ? "OK" : "FAILED");
    return ok ? 0 : 1;
}
