/* Native ribbon profile kernel (port of b13_stream._ribbon_profile). */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

extern double exp(double);
extern double pow(double, double);
extern double floor(double);
extern double sqrt(double);
extern double log1p(double);
extern double expm1(double);

#include "shaloufast_math.h"

static double ribbon_ramp_integral(double x)
{
    double x2 = x * x;
    return x2 * x * (1.0 - 0.5 * x);
}

static double head_charge(double z)
{
    const double k = 760.0 / (88.0 * 88.0);
    double u = log1p(k * z);
    double kz = 0.64 * 0.64 * z;
    double t1 = 0.4608 * expm1(0.71 * u) / (0.71 * k);
    double t2 = 0.1296 * expm1(0.42 * u) / (0.42 * k);
    return kz + t1 + t2;
}

static double volume_scalar(double depth, const double *depth_tab,
                            const double *length_tab, int n, double area_last)
{
    double max_depth = depth_tab[n - 1];
    if (depth > max_depth)
        return length_tab[n - 1] + (depth - max_depth) * area_last;
    double x = depth > 0.0 ? depth : 0.0;
    if (x >= max_depth) return length_tab[n - 1];
    int lo;
    if (n >= 3) {
        double step = (depth_tab[n - 1] - depth_tab[0]) / (double)(n - 1);
        double q = (x - depth_tab[0]) / step;
        lo = (int)q;
        if (lo < 0) lo = 0;
        else if (lo > n - 2) lo = n - 2;
        while (lo + 1 < n - 1 && depth_tab[lo + 1] <= x) ++lo;
        while (lo > 0 && depth_tab[lo] > x) --lo;
    } else {
        lo = 0;
    }
    if (lo >= n - 1) return length_tab[n - 1];
    double a = depth_tab[lo], b = depth_tab[lo + 1];
    return length_tab[lo] + (length_tab[lo + 1] - length_tab[lo])
           * ((x - a) / (b - a));
}

/* np.interp(depth, _DEPTH, _LENGTH) + max(0, depth - _DEPTH[-1])*_AREA[-1] */
static double volume_vec(double depth, const double *depth_tab,
                         const double *length_tab, int n, double area_last)
{
    double max_depth = depth_tab[n - 1];
    double v = volume_scalar(depth, depth_tab, length_tab, n, area_last);
    if (depth > max_depth)
        v = length_tab[n - 1] + (depth - max_depth) * area_last;
    return v;
}

typedef struct {
    double flow_end, fd_a, fd_b;
    double total, taper, tip, tip_scale, stretch;
    double start, flat_start, flat_end, recovery, ease_end, tip_start;
    double fall, rise, v_start, peak, acc, at_start, charge;
    double at_cruise, cruise, reserve_length, drain_span, at_flat, v_end;
    double tv0, tg, lane_factor;
} RibbonParams;

static double gentle_free_depth(const RibbonParams *p, double age)
{
    return age * (p->fd_a + .5 * p->fd_b * age);
}

static double gentle_coordinate(const RibbonParams *p, double t)
{
    if (t < p->start) {
        double age = t > 0.0 ? t : 0.0;
        double depth = age * (p->tv0 + 0.5 * p->tg * age);
        return head_charge(depth) / p->stretch;
    }
    if (t < p->flat_start) {
        double u = (t - p->start) / p->rise;
        return p->at_start + p->rise * (
            p->v_start * u + (p->peak - p->v_start) * ribbon_ramp_integral(u)
            + p->acc * p->rise * u * u * (.5 - 2. * u / 3. + .25 * u * u));
    }
    if (t <= p->flat_end)
        return p->at_flat + p->peak * (t - p->flat_start);
    if (t < p->flat_end + p->recovery) {
        double u = (t - p->flat_end) / p->recovery;
        return .5 * p->charge + p->recovery * (
            p->peak * u + (p->cruise - p->peak) * ribbon_ramp_integral(u));
    }
    if (t < p->tip_start) {
        double length = p->at_cruise + (t - p->flat_end - p->recovery) * p->cruise;
        if (p->reserve_length) {
            double phase = 1. - (p->tip_start - t) / p->drain_span;
            double u = phase < 0. ? 0. : (phase > 1. ? 1. : phase);
            double u2 = u * u;
            length += p->reserve_length * u2 * u * (10. + u * (6. * u - 15.));
        }
        return length;
    }
    if (t < p->flow_end) {
        double u0 = (p->ease_end - t) / p->fall;
        double u = u0 > 0. ? u0 : 0.;
        return p->total - (p->flow_end - t) * p->v_end
               - p->fall * (p->cruise - p->v_end) * ribbon_ramp_integral(u);
    }
    return 0.0;   /* caller must use the table-aware variant for t>=end */
}

static double gentle_coordinate_tab(const RibbonParams *p, double t,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    if (t < p->flow_end) return gentle_coordinate(p, t);
    return p->total + volume_scalar(gentle_free_depth(p, t - p->flow_end),
                                    depth_tab, length_tab, n, area_last) / p->stretch;
}

static double gentle_tail_distance(const RibbonParams *p, double t,
    const double *depth_tab, const double *length_tab, int n, double area_last)
{
    if (t >= p->flow_end)
        return -volume_scalar(gentle_free_depth(p, t - p->flow_end),
                              depth_tab, length_tab, n, area_last) / p->stretch;
    double left = p->total - gentle_coordinate(p, t);
    if (left < p->taper) return left * p->tip_scale;
    double q = left - .5 * p->taper;
    return q < .5 * p->tip ? sqrt(2. * p->tip * q) : q + .5 * p->tip;
}

static inline double ribbon_core_width(double depth)
{
    double z = depth > 0. ? depth : 0.;
    double vr = 88.0 / sqrt(88.0 * 88.0 + 2.0 * 380.0 * z);
    return 0.64 + 0.36 * sf_pow_pos(vr, 0.58);
}

static inline double ribbon_clamp(double x, double lo, double hi)
{
    return x < lo ? lo : x > hi ? hi : x;
}

/* Flow parameter packing (32 doubles):
 * 0 flow_end, 1 fd_a, 2 fd_b, 3 total, 4 taper, 5 tip, 6 tip_scale, 7 stretch,
 * 8 start, 9 flat_start, 10 flat_end, 11 recovery, 12 ease_end, 13 tip_start,
 * 14 fall, 15 rise, 16 v_start, 17 peak, 18 acc, 19 at_start, 20 charge,
 * 21 at_cruise, 22 cruise, 23 reserve_length, 24 drain_span, 25 at_flat,
 * 26 v_end, 27 tv0, 28 tg, 29 lane_factor. */
static void ribbon_unpack(const double *in, RibbonParams *p)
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

/* Returns 1 when a ribbon is produced, 0 when Python returns None. */
EXPORT int shalou_ribbon_profile(
    double time, double half, double grain_scale, double deepest,
    double first_exit, double t_scale, double arch_span, double seed_shift,
    const double *p_raw,
    const double *wave_width, const double *wave_sway,
    const double *depth_tab, const double *length_tab, int tab_n, double area_last,
    double *out_zs, double *out_centers, double *out_radii, double *out_fade,
    double *out_tex_v, double *out_lip_u)
{
    if (time <= first_exit || half <= 2.2 * grain_scale) return 0;
    RibbonParams par;
    ribbon_unpack(p_raw, &par);
    double dt_open = time - first_exit;
    if (dt_open < 0.0) dt_open = 0.0;
    double ribbon_nose = dt_open * (par.tv0 + 0.5 * par.tg * dt_open);
    if (ribbon_nose <= 1.0 * grain_scale) return 0;
    double age_tail = time - par.flow_end;
    if (age_tail < 0.0) age_tail = 0.0;
    double tail_depth = gentle_free_depth(&par, age_tail);
    double z_top = (time <= par.flow_end) ? (-1.8 * grain_scale)
                                          : (tail_depth > 0.0 ? tail_depth : 0.0);
    double z_bot = deepest + 1.5 * grain_scale;
    if (ribbon_nose < z_bot) z_bot = ribbon_nose;
    if (z_bot - z_top <= 1.0 * grain_scale) return 0;

    const int rows = 52;
    double step = (z_bot - z_top) / (double)(rows - 1);
    double base_small = 0.65 * grain_scale;
    double base_edge = half - 0.32 * grain_scale;
    if (base_edge < base_small) base_edge = base_small;
    double lip_den = 2.0 * half; if (lip_den < 10.0) lip_den = 10.0;
    double lip_u_den = 2.4 * half; if (lip_u_den < 14.0) lip_u_den = 14.0;
    double rel_den = 1.4 * half; if (rel_den < 8.0) rel_den = 8.0;
    double thin = half / (grain_scale > 0.5 ? grain_scale : 0.5);
    thin = (thin - 2.0) / 3.0;
    if (thin < 0.0) thin = 0.0;
    if (thin > 1.0) thin = 1.0;
    double cell_pitch = 3.2 * (grain_scale > 0.65 ? grain_scale : 0.65);
    double t_eff = time > 0.0 ? time * t_scale : 0.0;
    const double ramp = 0.40, steady_v = 108.0, release_speed = 15.0;
    double tail_base = gentle_tail_distance(&par, time, depth_tab, length_tab, tab_n, area_last);
    double common_max = deepest + 2.2 * half + 64.0;
    double ta = (steady_v - release_speed) * ramp;
    double scroll_z = steady_v * t_eff - ta * (1.0 - exp(-t_eff / ramp));
    double max_tail = 4.0 * grain_scale > .36 * half ? 4.0 * grain_scale : .36 * half;
    double tip = par.tip;
    double lip_half = 2.5 * half;

    for (int i = 0; i < rows; ++i) {
        double z = (i == rows - 1) ? z_bot : (double)i * step + z_top;
        double pos_z = z > 0.0 ? z : 0.0;
        double w_core = ribbon_core_width(pos_z);
        double fa = 2.0 * pos_z / (par.tv0 + sqrt(par.tv0 * par.tv0 + 2.0 * par.tg * pos_z));
        double rel_env = 1.0 - exp(-pos_z / rel_den);
        double edge_birth = time - fa / par.lane_factor;
        double phase = edge_birth * t_scale * 7.5 + (double)(((long long)seed_shift) & 63);
        double fl = floor(phase);
        long long idx = (long long)fl;
        double frac = phase - fl;
        frac = frac * frac * (3.0 - 2.0 * frac);
        int i0 = (int)(idx & 511);
        int i1 = (int)((idx + 1) & 511);
        double w_fluct = wave_width[i0] + (wave_width[i1] - wave_width[i0]) * frac;
        double sway = wave_sway[i0] + (wave_sway[i1] - wave_sway[i0]) * frac;
        double sway_fluct = 0.58 * sway;
        double lag_budget = 0.72 * arch_span + 0.1628 * fa;
        if (lag_budget < 1e-6) lag_budget = 1e-6;
        double r_env = ribbon_clamp((dt_open - fa) / lag_budget, 0.0, 1.0);
        r_env = sqrt(r_env);
        double remaining = tail_base + volume_vec(pos_z, depth_tab, length_tab, tab_n, area_last);
        double tail_rem = ribbon_clamp(remaining / tip, 0., 1.);
        double r_tail = sqrt(tail_rem);
        double lip_t = ribbon_clamp(pos_z / lip_den, 0.0, 1.0);
        double base_half = half * (1.0 - lip_t) + base_edge * lip_t;
        double packet_half = base_half * w_core * r_tail;
        double variation = 0.52 * rel_env * r_env * r_tail;
        double radii = packet_half * (1.0 + variation * w_fluct);
        double centers = packet_half * variation * sway_fluct;
        double fade = 1.0;
        if (ribbon_nose < common_max) {
            radii = radii * (0.12 + 0.88 * r_env);
            double u_tip = ribbon_clamp((r_env - 0.12) / 0.50, 0.0, 1.0);
            fade *= u_tip * u_tip * (3.0 - 2.0 * u_tip);
        }
        double dense = ribbon_clamp((remaining / tip - .15) / .92, 0., 1.);
        fade *= dense * dense * (3.0 - 2.0 * dense);
        if (time > par.flow_end) {
            double travel = tail_depth / max_tail;
            if (travel > 1.0) travel = 1.0;
            double ahead = ribbon_clamp((pos_z - tail_depth) / lip_half, 0., 1.);
            radii *= 1.0 - travel * travel * (3.0 - 2.0 * travel) * (1.0 - ahead * ahead);
        }
        fade *= thin;
        double material_depth = .40 * pos_z + .60 * steady_v * t_scale * fa;
        double tex_v = (material_depth - scroll_z) / cell_pitch;
        double lip_u = ribbon_clamp(pos_z / lip_u_den, 0.0, 1.0);
        out_zs[i] = z;
        out_centers[i] = centers;
        out_radii[i] = radii;
        out_fade[i] = fade;
        out_tex_v[i] = tex_v;
        out_lip_u[i] = lip_u;
    }
    return 1;
}


/* Two-argument packed entry: d[0..9] scalars, p[0..10] pointers. */
EXPORT int shalou_ribbon_profile_packed(const double *d, const unsigned long long *p)
{
    return shalou_ribbon_profile(
        d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (int)d[8], d[9],
        (double *)(unsigned long long)p[5],
        (double *)(unsigned long long)p[6],
        (double *)(unsigned long long)p[7],
        (double *)(unsigned long long)p[8],
        (double *)(unsigned long long)p[9],
        (double *)(unsigned long long)p[10]);
}
