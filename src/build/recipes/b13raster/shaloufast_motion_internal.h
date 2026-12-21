/* Shared flow-motion helpers (included by shaloufast_motion.c and
 * shaloufast_particle.c for the fused motion+step entry). */
#ifndef SHALOUFAST_MOTION_INTERNAL_H
#define SHALOUFAST_MOTION_INTERNAL_H
extern double exp(double);
extern double pow(double, double);
extern double sqrt(double);
extern double log1p(double);
extern double expm1(double);

#include "shaloufast_math.h"

#if defined(__GNUC__) || defined(__clang__)
#define SF_INLINE static inline __attribute__((always_inline))
#else
#define SF_INLINE static inline
#endif

typedef struct {
    double flow_end, fd_a, fd_b;
    double total, taper, tip, tip_scale, stretch;
    double start, flat_start, flat_end, recovery, ease_end, tip_start;
    double fall, rise, v_start, peak, acc, at_start, charge;
    double at_cruise, cruise, reserve_length, drain_span, at_flat, v_end;
    double tv0, tg, lane_factor;
} FlowParams;

static void motion_unpack(const double *in, FlowParams *p)
{
    p->flow_end = in[0]; p->fd_a = in[1]; p->fd_b = in[2];
    p->total = in[3]; p->taper = in[4]; p->tip = in[5]; p->tip_scale = in[6];
    p->stretch = in[7]; p->start = in[8]; p->flat_start = in[9];
    p->flat_end = in[10]; p->recovery = in[11]; p->ease_end = in[12];
    p->tip_start = in[13]; p->fall = in[14]; p->rise = in[15];
    p->v_start = in[16]; p->peak = in[17]; p->acc = in[18]; p->at_start = in[19];
    p->charge = in[20]; p->at_cruise = in[21]; p->cruise = in[22];
    p->reserve_length = in[23]; p->drain_span = in[24]; p->at_flat = in[25];
    p->v_end = in[26]; p->tv0 = in[27]; p->tg = in[28]; p->lane_factor = in[29];
}

SF_INLINE double ramp(double x) { return x * x * (3.0 - 2.0 * x); }

SF_INLINE double ramp_integral(double x)
{
    return (x * x * x) * (1.0 - 0.5 * x);
}

static double head_charge(double z)
{
    const double k = 760.0 / (88.0 * 88.0);
    double u = log1p(k * z);
    double kz = (0.64 * 0.64) * z;
    double t1 = 0.4608 * expm1(0.71 * u) / (0.71 * k);
    double t2 = 0.1296 * expm1(0.42 * u) / (0.42 * k);
    return kz + t1 + t2;
}

SF_INLINE double core_width(double depth)
{
    double z = depth > 0. ? depth : 0.;
    double vr = 88.0 / sqrt(88.0 * 88.0 + 2.0 * 380.0 * z);
    return 0.64 + 0.36 * sf_pow_pos(vr, 0.58);
}

SF_INLINE double interp_tab(double x, const double *src, const double *dst, int n)
{
    if (x <= src[0]) return dst[0];
    if (x >= src[n - 1]) return dst[n - 1];
    int lo = 0, hi = n - 1;
    while (lo + 1 < hi) {
        int mid = (lo + hi) >> 1;
        if (src[mid] <= x) lo = mid;
        else hi = mid;
    }
    double a = src[lo], b = src[lo + 1];
    return dst[lo] + (dst[lo + 1] - dst[lo]) * ((x - a) / (b - a));
}

SF_INLINE double volume_vec(double depth, const double *depth_tab,
                         const double *length_tab, int n, double area_last)
{
    double x = depth > 0. ? depth : 0.;
    double v = interp_tab(x, depth_tab, length_tab, n);
    if (depth > depth_tab[n - 1])
        v = length_tab[n - 1] + (depth - depth_tab[n - 1]) * area_last;
    return v;
}

#define SF_LUT_BINS 4096
static const double *sf_lut_src = 0;
static int sf_lut_n = 0;
static double sf_lut_lo = 0.0, sf_lut_hi = 0.0, sf_lut_scale = 0.0;
static int sf_lut[SF_LUT_BINS + 1];

static void sf_lut_build(const double *src, int n)
{
    if (sf_lut_src == src && sf_lut_n == n
            && sf_lut_lo == src[0] && sf_lut_hi == src[n - 1])
        return;
    double lo = src[0], hi = src[n - 1];
    double step = (hi - lo) / (double)SF_LUT_BINS;
    int i = 0;
    for (int k = 0; k <= SF_LUT_BINS; ++k) {
        double target = lo + step * (double)k;
        while (i + 1 < n && src[i + 1] <= target) ++i;
        sf_lut[k] = i;
    }
    sf_lut_src = src;
    sf_lut_n = n;
    sf_lut_lo = lo;
    sf_lut_hi = hi;
    sf_lut_scale = hi > lo ? (double)SF_LUT_BINS / (hi - lo) : 0.0;
}

SF_INLINE double interp_tab_lut(double x, const double *src, const double *dst, int n)
{
    if (x <= src[0]) return dst[0];
    if (x >= src[n - 1]) return dst[n - 1];
    if (sf_lut_src != src || sf_lut_n != n
            || sf_lut_hi != src[n - 1] || sf_lut_lo != src[0])
        sf_lut_build(src, n);
    double bx = (x - sf_lut_lo) * sf_lut_scale;
    int b = (int)bx;
    if (b < 0) b = 0;
    else if (b >= SF_LUT_BINS) b = SF_LUT_BINS - 1;
    int lo = sf_lut[b];
    while (lo + 1 < n && src[lo + 1] <= x) ++lo;
    double a = src[lo], c = src[lo + 1];
    return dst[lo] + (dst[lo + 1] - dst[lo]) * ((x - a) / (c - a));
}

SF_INLINE double position_vec(double length, const double *volume_tab,
                           const double *depth_tab, int n, double area_last)
{
    double v = interp_tab_lut(length > 0. ? length : 0., volume_tab, depth_tab, n);
    if (length > volume_tab[n - 1])
        v = depth_tab[n - 1] + (length - volume_tab[n - 1]) / area_last;
    return v;
}

SF_INLINE double free_depth(const FlowParams *p, double age)
{
    return age * (p->fd_a + .5 * p->fd_b * age);
}

SF_INLINE double coordinate(const FlowParams *p, double t,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    if (t < p->start) {
        double age = t > 0.0 ? t : 0.0;
        double depth = age * (p->tv0 + 0.5 * p->tg * age);
        return head_charge(depth) / p->stretch;
    }
    if (t < p->flat_start) {
        double u = (t - p->start) / p->rise;
        return p->at_start + p->rise * (
            p->v_start * u + (p->peak - p->v_start) * ramp_integral(u)
            + p->acc * p->rise * u * u * (.5 - 2. * u / 3. + .25 * u * u));
    }
    if (t <= p->flat_end)
        return p->at_flat + p->peak * (t - p->flat_start);
    if (t < p->flat_end + p->recovery) {
        double u = (t - p->flat_end) / p->recovery;
        return .5 * p->charge + p->recovery * (
            p->peak * u + (p->cruise - p->peak) * ramp_integral(u));
    }
    if (t < p->tip_start) {
        double length = p->at_cruise + (t - p->flat_end - p->recovery) * p->cruise;
        if (p->reserve_length) {
            double phase = 1. - (p->tip_start - t) / p->drain_span;
            double u = phase < 0. ? 0. : (phase > 1. ? 1. : phase);
            length += p->reserve_length * (u * u * u) * (10. + u * (6. * u - 15.));
        }
        return length;
    }
    if (t < p->flow_end) {
        double u0 = (p->ease_end - t) / p->fall;
        double u = u0 > 0. ? u0 : 0.;
        return p->total - (p->flow_end - t) * p->v_end
               - p->fall * (p->cruise - p->v_end) * ramp_integral(u);
    }
    return p->total + volume_vec(free_depth(p, t - p->flow_end),
                                 depth_tab, length_tab, n, area_last) / p->stretch;
}

static inline double tail_distance(const FlowParams *p, double t,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    if (t >= p->flow_end)
        return -volume_vec(free_depth(p, t - p->flow_end),
                           depth_tab, length_tab, n, area_last) / p->stretch;
    double left = p->total - coordinate(p, t, depth_tab, length_tab, n, area_last);
    if (left < p->taper) return left * p->tip_scale;
    double q = left - .5 * p->taper;
    return q < .5 * p->tip ? sqrt(2. * p->tip * q) : q + .5 * p->tip;
}

static double rate_at(const FlowParams *p, double t,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    if (t < p->start) {
        double age = t > 0. ? t : 0.;
        double depth = age * (p->tv0 + 0.5 * p->tg * age);
        double speed = p->tv0 + p->tg * age;
        double w = core_width(depth);
        return speed * (w * w) / p->stretch;
    }
    if (t <= p->flat_end) {
        double u = (t - p->start) / p->rise;
        if (u > 1.) u = 1.;
        double q = 1. - u;
        return p->v_start + (p->peak - p->v_start) * ramp(u)
               + p->acc * p->rise * u * (q * q);
    }
    if (t >= p->flow_end) return p->v_end;
    double speed;
    if (t < p->tip_start) {
        double u = (t - p->flat_end) / p->recovery;
        if (u > 1.) u = 1.;
        speed = p->peak + (p->cruise - p->peak) * ramp(u);
    } else {
        double u = (p->ease_end - t) / p->fall;
        if (u < 0.) u = 0.;
        speed = p->v_end + (p->cruise - p->v_end) * ramp(u);
    }
    if (p->reserve_length && p->tip_start - p->drain_span < t && t < p->tip_start) {
        double phase = 1. - (p->tip_start - t) / p->drain_span;
        double u = phase < 0. ? 0. : (phase > 1. ? 1. : phase);
        double q = u * (1. - u);
        speed += 30. * p->reserve_length / p->drain_span * (q * q);
    }
    return speed;
}

static double full_tip_rate(const FlowParams *p, double t, double tail_gravity,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    if (t >= p->flow_end) {
        double age = t - p->flow_end;
        double speed = p->v_end * p->tip_scale * p->stretch + tail_gravity * age;
        double w = core_width(free_depth(p, age));
        return speed * (w * w) / p->stretch;
    }
    double dist = tail_distance(p, t, depth_tab, length_tab, n, area_last);
    double min_dist = p->tip / p->tip_scale;
    double factor = p->tip / (min_dist > dist ? min_dist : dist);
    double r = rate_at(p, t, depth_tab, length_tab, n, area_last);
    return r * (factor > 1. ? factor : 1.);
}

SF_INLINE void travel(double length, double lane, double jitter, const FlowParams *p,
    const double *volume_tab, const double *depth_tab, int n, double area_last,
    double *depth, double *factor)
{
    double f = p->stretch * (1.0 - 0.14 * lane * lane) * (1.0 + 0.035 * jitter);
    *depth = position_vec(length * f, volume_tab, depth_tab, n, area_last);
    *factor = f;
}

SF_INLINE int is_bulk_of(const FlowParams *p, int orig_bulk, double birth, int tail_mode,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    int bulk = orig_bulk != 0;
    if (tail_mode) {
        if (birth >= p->tip_start) bulk = 1;
        if (tail_distance(p, birth, depth_tab, length_tab, n, area_last) < 2. * p->tip)
            bulk = 1;
    }
    return bulk;
}

SF_INLINE void motion_core(const FlowParams *par, double tail_gravity, int is_bulk,
    double age, double lane, double jitter, double birth,
    int const_now, double now0, int scalar_fast,
    double coord_now0, double rate_now0,
    const double *depth_tab, const double *length_tab, int tab_n,
    double area_last, double outlet, double scale,
    double *oy, double *ov)
{
    double bfactor = (1.0 - 0.14 * lane * lane) * (1.0 + 0.035 * jitter);
    double eff = age * bfactor;
    double t = eff > 0. ? eff : 0.;
    double bdepth = t * (par->tv0 + 0.5 * par->tg * t);
    double bspeed = bfactor * (par->tv0 + par->tg * t);
    if (!is_bulk) {
        *oy = outlet - scale * bdepth;
        *ov = -scale * bspeed;
        return;
    }
    double depth, factor, speed_now;
    if (scalar_fast) {
        double cb = coordinate(par, birth, depth_tab, length_tab, tab_n, area_last);
        double distance = coord_now0 - cb;
        speed_now = rate_now0;
        travel(distance, lane, jitter, par, length_tab, depth_tab, tab_n,
               area_last, &depth, &factor);
    } else {
        double nowv = const_now ? now0 : (age + birth);
        double remaining = tail_distance(par, birth, depth_tab, length_tab, tab_n, area_last);
        double distance = remaining - tail_distance(par, nowv, depth_tab, length_tab, tab_n, area_last);
        speed_now = full_tip_rate(par, nowv, tail_gravity, depth_tab, length_tab, tab_n, area_last);
        double loose = 1. - remaining / par->tip;
        if (loose < 0.) loose = 0.;
        if (loose > 1.) loose = 1.;
        double spread = 1. + .14 * loose * (jitter * jitter);
        travel(distance * spread, lane, jitter, par, length_tab, depth_tab, tab_n,
               area_last, &depth, &factor);
        factor = factor * spread;
    }
    double w = core_width(depth);
    double speed = speed_now * factor / (w * w);
    *oy = outlet - scale * depth;
    *ov = -scale * speed;
}

#endif
