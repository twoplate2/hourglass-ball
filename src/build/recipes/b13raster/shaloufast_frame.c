/* Frame-level native helpers for 4.2:
 *  - batched splash launch (deterministic part after Python RNG draws)
 *  - exact prefix fsum matching math.fsum (for landed-mass accounting)
 *  - fused motion+step entry (single native call per physics frame)
 * All formulas mirror the Python fallbacks operation-for-operation. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef signed long long int64_t;

extern double sqrt(double);
extern double sin(double);
extern double cos(double);
extern double pow(double, double);

extern int shalou_mound_column(
    double dx, double apex, double radius, const double *shape, int nshape,
    int has_lift, double lift_scale, double sh_width,
    const double *sh_xs, const double *sh_vals, int nsh, double *out);

extern void splash_carry(int count, double *xs, double *ys,
    const double *vx, const double *rest, const double *stopped,
    const double *seeds, const double *hw, const double *hh,
    int size, const double *heights, double cx, double cy, double radius,
    double bottom, double inv, double half, double rise, double shift);

extern void shalou_flow_motion_particles(
    int n, const double * restrict pxo, const double * restrict pwp,
    const double * restrict pbt,
    const double * restrict pquiet, double flow_clock, double t_in,
    double outlet, double scale, const double * restrict p_raw,
    const double * restrict depth_tab, const double * restrict length_tab,
    int tab_n, double area_last, double inv_area_last,
    double * restrict out_y, double * restrict out_v);

extern int shalou_particle_step(
    int n,
    double * restrict px, double * restrict py, double * restrict pvy,
    const double * restrict pxo, const double * restrict pwp,
    const double * restrict pwa,
    const double * restrict psz, const double * restrict pdt,
    int has_motion, const double * restrict motion_y,
    const double * restrict motion_v,
    double g, double g_abs, double mound_top, double contact_ceiling,
    double kill_inset, double shrink_ramp, double gen_y, double lower_cut,
    double lower_top, double lower_center, double tube_lim, double Ri2,
    double lower_bot, double source_speed, double shrink_min, double shrink_sat,
    double source_speed_squared, double cx, double peak_offset_in,
    double sprite_pitch,
    int has_curve, int curve_n, const double * restrict curve_x,
    const double * restrict curve_y,
    double curve_x0, double curve_scale, double curve_n1,
    int has_quiet, const double * restrict quiet,
    int64_t * restrict hit_idx, double * restrict hit_dt,
    double * restrict out);

extern int shalou_particle_motion_step(
    int n,
    double * restrict px, double * restrict py, double * restrict pvy,
    const double * restrict pxo, const double * restrict pwp,
    const double * restrict pwa,
    const double * restrict psz, const double * restrict pdt,
    const double * restrict pbt, const double * restrict pquiet,
    double flow_clock, double t_in, double outlet, double scale,
    const double * restrict p_raw,
    const double * restrict depth_tab, const double * restrict length_tab,
    int tab_n, double area_last,
    double g, double g_abs, double mound_top, double contact_ceiling,
    double kill_inset, double shrink_ramp, double gen_y, double lower_cut,
    double lower_top, double lower_center, double tube_lim, double Ri2,
    double lower_bot, double source_speed, double shrink_min, double shrink_sat,
    double source_speed_squared, double cx, double peak_offset_in,
    double sprite_pitch,
    int has_curve, int curve_n, const double * restrict curve_x,
    const double * restrict curve_y,
    double curve_x0, double curve_scale, double curve_n1,
    int has_quiet, const double * restrict quiet,
    const double * restrict pmass, double * restrict hit_rows,
    int64_t * restrict hit_idx, double * restrict hit_dt,
    double * restrict out);

static inline double f_abs(double x) { return x < 0.0 ? -x : x; }
static inline double f_min(double a, double b) { return a < b ? a : b; }
static inline double f_max(double a, double b) { return a > b ? a : b; }
static inline double f_nan(void)
{
    union { unsigned long long u; double d; } v;
    v.u = 0x7ff8000000000000ULL;
    return v.d;
}

/* Air-splash batch. desc stride = 16 doubles:
 *  x, apex, v_impact, gain, side, angle, hw, hh, gd, diameter,
 *  reference, speed_scale, g_fac, origin_blend, sdt, pad
 * Writes accepted splashes starting at index start; returns accepted count. */
EXPORT int shalou_splash_emit_batch(
    int count, const double *desc, int start,
    double *sx, double *sy, double *svx, double *svy,
    double *shw, double *shh, double *sgd,
    double *srest, double *sstill, double *shas, double *saway,
    double *srw, double *srh, double *stag, double *sdt,
    double radius, const double *shape, int nshape,
    int has_lift, double lift_scale, double sh_width,
    const double *sh_xs, const double *sh_vals, int nsh,
    double cx, double lower_bot, double lift_px,
    double cap, int *out_counts)
{
    if (out_counts) { out_counts[0] = 0; out_counts[1] = 0; }
    if (count <= 0 || !desc) return 0;
    int idx = start;
    int full = 0;
    for (int k = 0; k < count; ++k) {
        const double *d = desc + k * 16;
        double x = d[0], apex = d[1], v_impact = d[2];
        if (cap > 0.0 && (double)idx >= cap) { ++full; continue; }
        if (v_impact <= 0.0) continue;
        double dx = x - cx;
        double out5[5];
        if (!shalou_mound_column(dx, apex, radius, shape, nshape,
                                 has_lift, lift_scale, sh_width,
                                 sh_xs, sh_vals, nsh, out5))
            continue;
        double height = out5[0], free_v = out5[1], thick = out5[2];
        double roof_h = out5[4];
        if (!(free_v != 0.0) && thick > 0.0) continue;
        double y_surface = lower_bot + height;
        double side = d[4];
        double diameter = d[9];
        if (f_abs(dx) >= 0.1 * diameter)
            side = x > cx ? 1.0 : -1.0;
        double reference = d[10];
        double strength = reference * (0.90 + 0.10 * f_min(1.0, v_impact / reference));
        double speed = strength * d[3] * d[11];
        double angle = d[5];
        double vx = side * sin(angle) * speed;
        double vy = f_abs(cos(angle)) * speed;
        double gravity = d[12] * d[8];
        double roof = lower_bot + roof_h;
        double hw = d[6], hh = d[7];
        double wanted_lift = hh + (lift_px - hh) * d[13];
        double lift = f_min(f_max(0.0, wanted_lift),
                            f_max(0.0, roof - y_surface - hh));
        double clearance = f_max(0.0, roof - y_surface - lift - hh);
        vy = f_min(vy, sqrt(2.0 * gravity * clearance));
        int i = idx++;
        sx[i] = x;
        sy[i] = y_surface + lift;
        svx[i] = vx;
        svy[i] = vy;
        shw[i] = hw;
        shh[i] = hh;
        sgd[i] = d[8];
        srest[i] = 0.0;
        sstill[i] = 0.0;
        shas[i] = 0.0;
        saway[i] = 0.0;
        srw[i] = hw;
        srh[i] = hh;
        stag[i] = 0.0;
        sdt[i] = d[14];
    }
    if (out_counts) {
        out_counts[0] = idx - start;
        out_counts[1] = full;
    }
    return idx - start;
}

/* Fill per-particle and per-splash frame step arrays. */
EXPORT void shalou_fill_frame_dt(double *pdt, int pn, double dt,
                                 double *sdt, int sn, double edt)
{
    for (int i = 0; i < pn; ++i) pdt[i] = dt;
    for (int i = 0; i < sn; ++i) sdt[i] = edt;
}

/* Packed two-argument entry.
 * d[0]=count d[1]=start d[2]=radius d[3]=has_lift d[4]=lift_scale
 * d[5]=sh_width d[6]=nshape d[7]=nsh d[8]=cx d[9]=lower_bot d[10]=lift_px
 * d[11]=cap
 * p[0]=desc p[1..15]=sx,sy,svx,svy,shw,shh,sgd,srest,sstill,shas,saway,srw,
 *        srh,stag,sdt p[16]=shape p[17]=sh_xs p[18]=sh_vals p[19]=counts */
EXPORT int shalou_splash_emit_batch_packed(const double *d,
                                           const unsigned long long *p)
{
    return shalou_splash_emit_batch(
        (int)d[0], (const double *)(unsigned long long)p[0], (int)d[1],
        (double *)(unsigned long long)p[1], (double *)(unsigned long long)p[2],
        (double *)(unsigned long long)p[3], (double *)(unsigned long long)p[4],
        (double *)(unsigned long long)p[5], (double *)(unsigned long long)p[6],
        (double *)(unsigned long long)p[7], (double *)(unsigned long long)p[8],
        (double *)(unsigned long long)p[9], (double *)(unsigned long long)p[10],
        (double *)(unsigned long long)p[11], (double *)(unsigned long long)p[12],
        (double *)(unsigned long long)p[13], (double *)(unsigned long long)p[14],
        (double *)(unsigned long long)p[15],
        d[2], (const double *)(unsigned long long)p[16], (int)d[6],
        (int)d[3], d[4], d[5],
        (const double *)(unsigned long long)p[17],
        (const double *)(unsigned long long)p[18], (int)d[7],
        d[8], d[9], d[10], d[11],
        (int *)(unsigned long long)p[19]);
}

/* Packed carry pass (see splash.c splash_carry).
 * d[0]=count d[1]=size d[2]=cx d[3]=cy d[4]=radius d[5]=bottom d[6]=inv
 * d[7]=half d[8]=rise d[9]=shift
 * p[0..8]=xs,ys,vx,rest,stopped,seeds,hw,hh,heights */
EXPORT void shalou_splash_carry_packed(const double *d,
                                       const unsigned long long *p)
{
    splash_carry(
        (int)d[0],
        (double *)(unsigned long long)p[0],
        (double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        (const double *)(unsigned long long)p[6],
        (const double *)(unsigned long long)p[7],
        (int)d[1],
        (const double *)(unsigned long long)p[8],
        d[2], d[3], d[4], d[5], d[6], d[7], d[8], d[9]);
}

/* Exact summation of a[0..n-1], matching CPython math.fsum (Shewchuk
 * partials). Returns NaN when the input is non-finite or exceeds the
 * partial stack, so the Python caller can fall back to math.fsum. */
EXPORT double shalou_fsum_prefix(const double *a, int n)
{
    const double dbl_max = 1.7976931348623157e308;
    double partials[512];
    int m = 0;
    if (n < 0 || (n > 0 && !a))
        return f_nan();
    for (int i = 0; i < n; ++i) {
        double x = a[i];
        if (!(x == x) || x > dbl_max || x < -dbl_max)
            return f_nan();
        int j = 0;
        for (int k = 0; k < m; ++k) {
            double y = partials[k];
            if (f_abs(x) < f_abs(y)) {
                double t = x; x = y; y = t;
            }
            double hi = x + y;
            double yr = hi - x;
            double lo = y - yr;
            if (lo != 0.0) {
                if (j >= 512) return f_nan();
                partials[j++] = lo;
            }
            x = hi;
        }
        m = j;
        if (x != 0.0) {
            if (m >= 512) return f_nan();
            partials[m++] = x;
        }
    }
    double hi = 0.0;
    if (m > 0) {
        hi = partials[--m];
        double lo = 0.0;
        while (m > 0) {
            double x = hi;
            double y = partials[--m];
            hi = x + y;
            double yr = hi - x;
            lo = y - yr;
            if (lo != 0.0) break;
        }
        if (m > 0 && ((lo < 0.0 && partials[m - 1] < 0.0) ||
                      (lo > 0.0 && partials[m - 1] > 0.0))) {
            double y = lo * 2.0;
            double x = hi + y;
            double yr = x - hi;
            if (y == yr) hi = x;
        }
    }
    return hi;
}

/* Single native entry combining the B13 flow-motion pass and particle step.
 * Calls the exact same exported kernels in the same order as the two-call
 * Python path. d[0..35] scalars, p[0..20] pointers (see perf_native). */
EXPORT int shalou_physics_step_packed(const double *d,
                                      const unsigned long long *p)
{
    int n = (int)d[0];
    double *px = (double *)(unsigned long long)p[0];
    double *py = (double *)(unsigned long long)p[1];
    double *pvy = (double *)(unsigned long long)p[2];
    const double *pxo = (const double *)(unsigned long long)p[3];
    const double *pwp = (const double *)(unsigned long long)p[4];
    const double *pwa = (const double *)(unsigned long long)p[5];
    const double *psz = (const double *)(unsigned long long)p[6];
    const double *pdt = (const double *)(unsigned long long)p[7];
    const double *curve_x = (const double *)(unsigned long long)p[10];
    const double *curve_y = (const double *)(unsigned long long)p[11];
    const double *quiet = (const double *)(unsigned long long)p[12];
    const double *pbt = (const double *)(unsigned long long)p[13];
    const double *pquiet = (const double *)(unsigned long long)p[14];
    const double *p_raw = (const double *)(unsigned long long)p[15];
    const double *depth_tab = (const double *)(unsigned long long)p[16];
    const double *length_tab = (const double *)(unsigned long long)p[17];
    int64_t *hit_idx = (int64_t *)(unsigned long long)p[18];
    double *hit_dt = (double *)(unsigned long long)p[19];
    double *out = (double *)(unsigned long long)p[20];
    const double *pmass = (const double *)(unsigned long long)p[9];
    double *hit_rows = (double *)(unsigned long long)p[8];
    if (d[34] >= 0.0) {
        double *pdt_w = (double *)(unsigned long long)p[7];
        int n_old = (int)d[34];
        if (n_old > n) n_old = n;
        for (int i = 0; i < n_old; ++i) pdt_w[i] = d[31];
    }
    return shalou_particle_motion_step(
        n, px, py, pvy, pxo, pwp, pwa, psz, pdt, pbt, pquiet,
        d[27], d[28], d[29], d[30],
        p_raw, depth_tab, length_tab, (int)d[32], d[33],
        d[1], d[2], d[3], d[4], d[5], d[6], d[7], d[8],
        d[9], d[10], d[11], d[12], d[13], d[14], d[15], d[16],
        d[17], d[18], d[19], d[20],
        (int)d[21], (int)d[22], curve_x, curve_y,
        d[23], d[24], d[25],
        (int)d[26], quiet,
        pmass, hit_rows,
        hit_idx, hit_dt, out);
}


/* GentleFlow.cohorts fast path (steady/cruise regions; reserve_length==0). */
static double ramp_integral_c(double x)
{
    return pow(x, 3.0) * (1.0 - 0.5 * x);
}

static double gentle_coordinate_c(const double *p, double t)
{
    /* p[0]=end p[1]=start p[2]=rise p[3]=flat_start p[4]=flat_end
     * p[5]=recovery p[6]=ease_end p[7]=tip_start p[8]=fall
     * p[9]=at_start p[10]=v_start p[11]=peak p[12]=acc p[13]=at_flat
     * p[14]=cruise p[15]=v_end p[16]=total p[17]=taper p[18]=charge
     * p[19]=at_cruise p[20]=edge_share */
    if (t < p[3]) {
        double u = (t - p[1]) / p[2];
        double ri = ramp_integral_c(u);
        return p[9] + p[2] * (p[10] * u + (p[11] - p[10]) * ri
                              + p[12] * p[2] * u * u
                                * (0.5 - 2.0 * u / 3.0 + 0.25 * u * u));
    }
    if (t <= p[4])
        return p[13] + p[11] * (t - p[3]);
    if (t < p[4] + p[5]) {
        double u = (t - p[4]) / p[5];
        return 0.5 * p[18] + p[5] * (p[11] * u + (p[14] - p[11]) * ramp_integral_c(u));
    }
    if (t < p[7])
        return p[19] + (t - p[4] - p[5]) * p[14];
    double u = (p[6] - t) / p[8];
    if (u < 0.0) u = 0.0;
    return p[16] - (p[0] - t) * p[15]
           - p[8] * (p[14] - p[15]) * ramp_integral_c(u);
}

static double gentle_mass_c(const double *p, double t)
{
    double s = gentle_coordinate_c(p, t);
    double x = (p[16] - s) / p[17];
    if (x < 1.0)
        return 1.0 - p[17] * ramp_integral_c(x) / p[18];
    return s / p[18];
}

EXPORT int shalou_cohorts(
    double start_arg, double end_arg, double rate,
    const double *par, int cap,
    double *out_birth, double *out_mass, double *out_edge,
    double *out_stats)
{
    double start = start_arg > 0.0 ? start_arg : 0.0;
    double end = end_arg < par[0] ? end_arg : par[0];
    if (end <= start) return 0;
    double span = end - start;
    double q = rate * span;
    int count = (int)q;
    if ((double)count < q) count += 1;
    if (count < 1) count = 1;
    if (count > cap) return -1;
    double previous = gentle_mass_c(par, start);
    double edge_share = par[20];
    double edge = edge_share * previous;
    int n = 0;
    for (int i = 0; i < count; ++i) {
        double b = start + span * (double)(i + 1) / (double)count;
        double current = gentle_mass_c(par, b);
        if (current > previous) {
            double next_edge = edge_share * current;
            out_birth[n] = start + span * ((double)i + 0.5) / (double)count;
            out_mass[n] = current - previous;
            out_edge[n] = next_edge - edge;
            ++n;
            edge = next_edge;
        }
        previous = current;
    }
    out_stats[0] = gentle_mass_c(par, end);
    return n;
}

EXPORT int shalou_cohorts_packed(const double *d, const unsigned long long *p)
{
    return shalou_cohorts(
        d[0], d[1], d[2],
        (const double *)(unsigned long long)p[0], (int)d[3],
        (double *)(unsigned long long)p[1],
        (double *)(unsigned long long)p[2],
        (double *)(unsigned long long)p[3],
        (double *)(unsigned long long)p[4]);
}
