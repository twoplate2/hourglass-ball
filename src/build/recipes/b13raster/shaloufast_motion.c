/* Native particle trajectory kernel for GentleFlow.motion. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

#include "shaloufast_motion_internal.h"

/* Array inputs, matching transit.motion(age, lane, jitter, outlet, scale,
 * birth=birth, bulk=bulk_mask). params[0..29]=flow layout, params[30]=tail_gravity. */
EXPORT void shalou_flow_motion(
    int n, const double *age, const double *lane, const double *jitter,
    const double *birth, const unsigned char *bulk_mask, const double *p_raw,
    double outlet, double scale,
    const double *depth_tab, const double *length_tab, int tab_n,
    double area_last, double inv_area_last,
    double *out_y, double *out_v)
{
    if (n <= 0) return;
    (void)inv_area_last;
    FlowParams par;
    motion_unpack(p_raw, &par);
    sf_lut_build(length_tab, tab_n);
    double tail_gravity = p_raw[30];
    double max_birth = birth[0];
    for (int i = 1; i < n; ++i)
        if (birth[i] > max_birth) max_birth = birth[i];
    int tail_mode = max_birth >= par.tip_start;
    /* Find core_motion's scalar-now fast path (checks only bulk particles). */
    int have_bulk = 0, const_now = 1, scalar_fast = 0;
    double now0 = 0., coord_now0 = 0., rate_now0 = 0.;
    for (int i = 0; i < n; ++i) {
        if (!is_bulk_of(&par, bulk_mask[i] != 0, birth[i], tail_mode,
                        depth_tab, length_tab, tab_n, area_last))
            continue;
        double nowi = age[i] + birth[i];
        if (!have_bulk) {
            now0 = nowi;
            have_bulk = 1;
        } else {
            double diff = nowi - now0;
            if (diff < 0) diff = -diff;
            if (!(diff < 1e-10)) const_now = 0;
        }
    }
    if (have_bulk && const_now && now0 < par.tip_start) {
        scalar_fast = 1;
        coord_now0 = coordinate(&par, now0, depth_tab, length_tab, tab_n, area_last);
        rate_now0 = rate_at(&par, now0, depth_tab, length_tab, tab_n, area_last);
    }
    for (int i = 0; i < n; ++i) {
        int is_bulk = is_bulk_of(&par, bulk_mask[i] != 0, birth[i], tail_mode,
                                 depth_tab, length_tab, tab_n, area_last);
        motion_core(&par, tail_gravity, is_bulk, age[i], lane[i], jitter[i], birth[i],
                    have_bulk && const_now, now0, scalar_fast, coord_now0, rate_now0,
                    depth_tab, length_tab, tab_n, area_last, outlet, scale,
                    &out_y[i], &out_v[i]);
    }
}

/* Direct raw particle arrays; removes the Python argument preparation too. */
EXPORT void shalou_flow_motion_particles(
    int n, const double * restrict pxo, const double * restrict pwp,
    const double * restrict pbt,
    const double * restrict pquiet, double flow_clock, double t_in,
    double outlet, double scale, const double * restrict p_raw,
    const double * restrict depth_tab, const double * restrict length_tab,
    int tab_n, double area_last, double inv_area_last,
    double * restrict out_y, double * restrict out_v)
{
    if (n <= 0) return;
    (void)inv_area_last;
    const double PI = 3.14159265358979323846;
    FlowParams par;
    motion_unpack(p_raw, &par);
    sf_lut_build(length_tab, tab_n);
    double tail_gravity = p_raw[30];
    double max_birth = pbt[0];
    for (int i = 1; i < n; ++i)
        if (pbt[i] > max_birth) max_birth = pbt[i];
    int tail_mode = max_birth >= par.tip_start;
    int have_bulk = 0, const_now = 1, scalar_fast = 0;
    double now0 = 0., coord_now0 = 0., rate_now0 = 0.;
    for (int i = 0; i < n; ++i) {
        double birth = pbt[i];
        if (!is_bulk_of(&par, pquiet[i] == 2.0, birth, tail_mode,
                        depth_tab, length_tab, tab_n, area_last))
            continue;
        double nowi = (flow_clock - birth) + birth;
        if (!have_bulk) {
            now0 = nowi;
            have_bulk = 1;
        } else {
            double diff = nowi - now0;
            if (diff < 0) diff = -diff;
            if (!(diff < 1e-10)) const_now = 0;
        }
    }
    if (have_bulk && const_now && now0 < par.tip_start) {
        scalar_fast = 1;
        coord_now0 = coordinate(&par, now0, depth_tab, length_tab, tab_n, area_last);
        rate_now0 = rate_at(&par, now0, depth_tab, length_tab, tab_n, area_last);
    }
    for (int i = 0; i < n; ++i) {
        double birth = pbt[i];
        double age = flow_clock - birth;
        double lane = pxo[i] / t_in;
        double jitter = pwp[i] / PI - 1.0;
        int is_bulk = is_bulk_of(&par, pquiet[i] == 2.0, birth, tail_mode,
                                 depth_tab, length_tab, tab_n, area_last);
        motion_core(&par, tail_gravity, is_bulk, age, lane, jitter, birth,
                    have_bulk && const_now, now0, scalar_fast, coord_now0, rate_now0,
                    depth_tab, length_tab, tab_n, area_last, outlet, scale,
                    &out_y[i], &out_v[i]);
    }
}

/* Scalar spawn-time motion; bulk defaults to True as in main.py. */
EXPORT void shalou_flow_motion_one(
    double age, double lane, double jitter, double birth, int orig_bulk,
    const double *p_raw, double outlet, double scale,
    const double *depth_tab, const double *length_tab, int tab_n,
    double area_last, double inv_area_last, double *out2)
{
    (void)inv_area_last;
    FlowParams par;
    motion_unpack(p_raw, &par);
    sf_lut_build(length_tab, tab_n);
    double tail_gravity = p_raw[30];
    int is_bulk = orig_bulk != 0;
    if (birth >= par.tip_start) is_bulk = 1;
    if (par.tip_scale > 1. && birth >= par.tip_start &&
        tail_distance(&par, birth, depth_tab, length_tab, tab_n, area_last) < 2. * par.tip)
        is_bulk = 1;
    double now = age + birth;
    int scalar_fast = is_bulk && (now < par.tip_start);
    double coord_now = 0., rate_now = 0.;
    if (scalar_fast) {
        coord_now = coordinate(&par, now, depth_tab, length_tab, tab_n, area_last);
        rate_now = rate_at(&par, now, depth_tab, length_tab, tab_n, area_last);
    }
    motion_core(&par, tail_gravity, is_bulk, age, lane, jitter, birth,
                1, now, scalar_fast, coord_now, rate_now,
                depth_tab, length_tab, tab_n, area_last, outlet, scale,
                &out2[0], &out2[1]);
}

/* Batch material distances for _tail_packet_grains: mirrors
 * GentleFlow.tail_distance(birth_array) with the same scalar branch per point. */
EXPORT int shalou_tail_distance_array(
    int n, const double *p_raw, const double *t,
    const double *depth_tab, const double *length_tab, int tab_n,
    double area_last, double *out)
{
    if (n < 0 || (n > 0 && (!p_raw || !t || !depth_tab || !length_tab || !out)))
        return -1;
    FlowParams par;
    motion_unpack(p_raw, &par);
    int after = 0;
    for (int i = 0; i < n; ++i) {
        if (!(t[i] < par.flow_end)) {
            out[i] = 0.0;
            after = 1;
            continue;
        }
        out[i] = tail_distance(&par, t[i], depth_tab, length_tab,
                               tab_n, area_last);
    }
    return after;
}


/* Two-argument packed entry: d[0..7] scalars, p[0..8] pointers. */
EXPORT void shalou_flow_motion_particles_packed(const double *d,
                                                const unsigned long long *p)
{
    shalou_flow_motion_particles(
        (int)d[0],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        d[1], d[2], d[3], d[4],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        (const double *)(unsigned long long)p[6],
        (int)d[5], d[6], d[7],
        (double *)(unsigned long long)p[7],
        (double *)(unsigned long long)p[8]);
}

/* Two-argument packed entry: d[0..9] scalars, p[0..3] pointers. */
EXPORT void shalou_flow_motion_one_packed(const double *d,
                                          const unsigned long long *p)
{
    shalou_flow_motion_one(
        d[0], d[1], d[2], d[3], (int)d[4],
        (const double *)(unsigned long long)p[0],
        d[5], d[6],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (int)d[7], d[8], d[9],
        (double *)(unsigned long long)p[3]);
}
