/* Shared fast positive-base power for hot kernels (log2/exp2, ~1e-14 rel). */
#ifndef SHALOUFAST_MATH_H
#define SHALOUFAST_MATH_H
#if defined(__GNUC__) || defined(__clang__)
#define SFM_INLINE static inline __attribute__((always_inline))
#else
#define SFM_INLINE static inline
#endif
SFM_INLINE double sf_pow_pos(double x, double p)
{
    if (!(x > 0.0)) return 0.0;
    union { double d; unsigned long long u; } v;
    v.d = x;
    int e = (int)((v.u >> 52) & 0x7ff) - 1023;
    v.u = (v.u & 0x000fffffffffffffULL) | 0x3ff0000000000000ULL;
    double m = v.d;
    if (m > 1.4142135623730950488) { m *= 0.5; e += 1; }
    double s = (m - 1.0) / (m + 1.0);
    double s2 = s * s;
    double q = 1.0 / 15.0;
    q = 1.0 / 13.0 + s2 * q;
    q = 1.0 / 11.0 + s2 * q;
    q = 1.0 / 9.0 + s2 * q;
    q = 1.0 / 7.0 + s2 * q;
    q = 1.0 / 5.0 + s2 * q;
    q = 1.0 / 3.0 + s2 * q;
    double t = s * (1.0 + s2 * q);
    double log2 = (double)e + t * 2.8853900817779268147;
    double y = p * log2;
    double k = y >= 0.0 ? (double)(long long)(y + 0.5)
                        : (double)(long long)(y - 0.5);
    int ki = (int)k;
    if (ki > 1023) {
        union { double d; unsigned long long u; } big;
        big.u = 0x7fefffffffffffffULL;
        return big.d;
    }
    if (ki < -1022) return 0.0;
    double f = y - k;
    double r = f * 0.693147180559945309417232121458176568;
    double a = 1.0 / 39916800.0;
    a = 1.0 / 3628800.0 + r * a;
    a = 1.0 / 362880.0 + r * a;
    a = 1.0 / 40320.0 + r * a;
    a = 1.0 / 5040.0 + r * a;
    a = 1.0 / 720.0 + r * a;
    a = 1.0 / 120.0 + r * a;
    a = 1.0 / 24.0 + r * a;
    a = 1.0 / 6.0 + r * a;
    a = 0.5 + r * a;
    a = 1.0 + r * a;
    a = 1.0 + r * a;
    union { double d; unsigned long long u; } sc;
    sc.u = (unsigned long long)(ki + 1023) << 52;
    return a * sc.d;
}
#endif
