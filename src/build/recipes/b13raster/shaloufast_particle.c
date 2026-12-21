/* Native replacement for flow_numpy.step (B13 motion arrays supplied). */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef signed long long int64_t;

extern double sqrt(double);
extern double pow(double, double);
extern double sin(double);

#include "shaloufast_motion_internal.h"

/* Range-reduced odd polynomial: matches libm sin to ~1e-14 on the grain
 * wobble arguments (|x| < 100) without a translated libm call per grain. */
static inline double fast_sin(double x)
{
    const double inv_2pi = 0.15915494309189533577;
    double k = x * inv_2pi;
    k = (double)(long long)(k + (k >= 0.0 ? 0.5 : -0.5));
    double r = x - k * 6.283185307179586476925286766559;
    double sgn = 1.0;
    if (r > 1.57079632679489661923) {
        r = 3.14159265358979323846 - r;
    } else if (r < -1.57079632679489661923) {
        r = 3.14159265358979323846 + r;
        sgn = -1.0;
    }
    double t = r * 0.63661977236758134308;
    double u = t * t;
    double g = 5.4626939528305865e-08;
    g = -3.595710157490657e-06 + u * g;
    g = 0.00016043905711290955 + u * g;
    g = -0.004681753392847032 + u * g;
    g = 0.07969262612277553 + u * g;
    g = -0.6459640974985611 + u * g;
    g = 1.5707963267948188 + u * g;
    return sgn * t * g;
}

static inline double p_sub_abs(double x) { return x < 0. ? -x : x; }

typedef struct {
    int n;
    double *px, *py, *pvy;
    const double *pxo, *pwp, *pwa, *psz, *pdt;
    int has_motion;
    const double *motion_y, *motion_v;
    double g, g_abs, mound_top, contact_ceiling, kill_inset, shrink_ramp;
    double gen_y, lower_cut, lower_top, lower_center, tube_lim, Ri2;
    double lower_bot, source_speed, shrink_min, shrink_sat;
    double source_speed_squared, cx, sprite_pitch;
    int has_curve, curve_n;
    const double *curve_x, *curve_y;
    double curve_x0, curve_scale, curve_n1;
    int has_quiet;
    const double *quiet;
    int use_sprite;
    double sprite_base;
    double ceil_k;
    int no_curve;
    double flat_gate;
    int peak_on;
} StepCtx;

static void step_init(
    StepCtx *c, int n,
    double *px, double *py, double *pvy,
    const double *pxo, const double *pwp, const double *pwa,
    const double *psz, const double *pdt,
    int has_motion, const double *motion_y, const double *motion_v,
    double g, double g_abs, double mound_top, double contact_ceiling,
    double kill_inset, double shrink_ramp, double gen_y, double lower_cut,
    double lower_top, double lower_center, double tube_lim, double Ri2,
    double lower_bot, double source_speed, double shrink_min, double shrink_sat,
    double source_speed_squared, double cx, double sprite_pitch,
    int has_curve, int curve_n, const double *curve_x, const double *curve_y,
    double curve_x0, double curve_scale, double curve_n1,
    int has_quiet, const double *quiet)
{
    c->n = n;
    c->px = px; c->py = py; c->pvy = pvy;
    c->pxo = pxo; c->pwp = pwp; c->pwa = pwa; c->psz = psz; c->pdt = pdt;
    c->has_motion = has_motion;
    c->motion_y = motion_y; c->motion_v = motion_v;
    c->g = g; c->g_abs = g_abs; c->mound_top = mound_top;
    c->contact_ceiling = contact_ceiling; c->kill_inset = kill_inset;
    c->shrink_ramp = shrink_ramp; c->gen_y = gen_y; c->lower_cut = lower_cut;
    c->lower_top = lower_top; c->lower_center = lower_center;
    c->tube_lim = tube_lim; c->Ri2 = Ri2; c->lower_bot = lower_bot;
    c->source_speed = source_speed; c->shrink_min = shrink_min;
    c->shrink_sat = shrink_sat;
    c->source_speed_squared = source_speed_squared;
    c->cx = cx; c->sprite_pitch = sprite_pitch;
    c->has_curve = has_curve; c->curve_n = curve_n;
    c->curve_x = curve_x; c->curve_y = curve_y;
    c->curve_x0 = curve_x0; c->curve_scale = curve_scale; c->curve_n1 = curve_n1;
    c->has_quiet = has_quiet; c->quiet = quiet;
    c->use_sprite = sprite_pitch >= 0.0;
    c->sprite_base = 0.0;
    if (c->use_sprite) {
        double pitch = sprite_pitch > 0.8 ? sprite_pitch : 0.8;
        c->sprite_base = 1.6 * pitch;
    }
    c->ceil_k = contact_ceiling - kill_inset;
    c->no_curve = !(has_curve && curve_n > 1);
    c->flat_gate = (mound_top < contact_ceiling ? mound_top : contact_ceiling) - kill_inset;
    c->peak_on = mound_top > lower_bot + 1.0;
}

typedef struct {
    int64_t *idx;
    double *dt;
    double *rows;
    const double *mass;
    const double *hquiet;
    int n;
    int nrows;
    int nquiet;
    double qsum;
    double asum;
} HitOut;

static inline int step_one(
    const StepCtx *c, int i, double y, double vy,
    HitOut *ho, double *peak_offset)
{
    int hit = 0;
    double hy = c->mound_top;
    if (c->no_curve) {
        hit = y <= c->flat_gate;
    } else if (y <= c->ceil_k) {
        double z = (c->px[i] - c->curve_x0) * c->curve_scale;
        if (z < 0.0) z = 0.0;
        else if (z > c->curve_n1) z = c->curve_n1;
        int ii = (int)z;
        if (ii > (int)c->curve_n1 - 1) ii = (int)c->curve_n1 - 1;
        hy = c->curve_y[ii] + (c->curve_y[ii + 1] - c->curve_y[ii]) * (z - ii);
        hit = y <= (hy - c->kill_inset);
    }
    double hit_dt_i = 0.0;
    double dt = 0.0;
    if (hit) {
        const double old_y = c->py[i];
        const double old_vy = c->pvy[i];
        dt = c->pdt[i];
        double d = old_y - hy;
        double distance = d > 0.0 ? d : 0.0;
        if (c->has_motion) {
            double denom = old_y - y;
            if (denom < 1e-6) denom = 1e-6;
            double fraction = distance / denom;
            if (fraction > 1.0) fraction = 1.0;
            hit_dt_i = dt * fraction;
            vy = old_vy + (vy - old_vy) * fraction;
        } else {
            double speed = -old_vy;
            if (speed < 0.0) speed = 0.0;
            double den = speed + sqrt(speed * speed + 2.0 * c->g_abs * distance);
            double floor_den = den > 1e-6 ? den : 1e-6;
            double hdt = 2.0 * distance / floor_den;
            if (hdt > dt) hdt = dt;
            hit_dt_i = hdt;
            vy = old_vy + c->g * hdt;
        }
        y = hy;
    }
    double fd = c->gen_y - y;
    double fallen = fd > 0.0 ? fd : 0.0;
    double shrink;
    if (y > c->lower_cut) {
        shrink = 1.0;
    } else {
        double below = c->lower_cut - y;
        double target;
        if (below >= c->shrink_sat) {
            target = c->shrink_min;
        } else {
            double base = c->source_speed_squared + 2.0 * c->g_abs * below;
            if (base < 1.0) base = 1.0;
            double v_at = sqrt(base);
            target = sqrt(c->source_speed / v_at);
            if (target <= c->shrink_min) target = c->shrink_min;
        }
        if (below < c->shrink_ramp) {
            shrink = 1.0 + (target - 1.0) * (below / c->shrink_ramp);
        } else {
            shrink = target;
        }
    }
    double x = c->cx + c->pxo[i] * shrink;
    double wave = fast_sin(fallen * 0.07 + c->pwp[i]) * c->pwa[i]
                  * (1.0 - shrink * 0.4);
    x = x + wave;
    double lim;
    if (y >= c->lower_top) {
        lim = c->tube_lim;
    } else {
        double dy = y - c->lower_center;
        double r = c->Ri2 - dy * dy;
        double raw_ball = r > 0.0 ? sqrt(r) : 0.0;
        double t = (c->lower_top - y) / 30.0;
        if (t > 1.0) t = 1.0;
        lim = c->tube_lim + (raw_ball - c->tube_lim) * t;
    }
    double half_stroke;
    if (c->use_sprite) {
        half_stroke = c->sprite_base * (1.0 + 0.15 * (c->psz[i] > 1.0 ? 1.0 : 0.0));
    } else {
        half_stroke = c->psz[i] > 1.0 ? c->psz[i] : 0.5;
    }
    lim = lim - half_stroke;
    if (lim < 0.0) lim = 0.0;
    double xc = x - c->cx;
    if (xc > lim) xc = lim;
    else if (xc < -lim) xc = -lim;
    x = c->cx + xc;
    c->px[i] = x;
    c->py[i] = y;
    c->pvy[i] = vy;
    if (hit) {
        if (ho->dt) ho->dt[ho->n] = hit_dt_i;
        if (ho->idx) ho->idx[ho->n] = (int64_t)i;
        if (ho->rows && ho->mass) {
            double mass_i = ho->mass[i];
            if (ho->hquiet && ho->hquiet[i] != 0.0) {
                ho->qsum += mass_i;
                ho->nquiet += 1;
            } else {
                ho->asum += mass_i;
                double *r = ho->rows + ho->nrows * 4;
                r[0] = x;
                r[1] = vy;
                r[2] = dt;
                r[3] = hit_dt_i;
                ho->nrows += 1;
            }
        }
        ho->n += 1;
        if (c->peak_on && (!c->has_quiet || c->quiet[i] == 0.0))
            *peak_offset = *peak_offset * 0.97 + (x - c->cx) * 0.03;
    }
    return ho->n;
}

/* Returns the number of hits; writes hit_idx int64, hit_dt double, out[0]=peak_offset.
 * motion_y/motion_v may be null to use integrated ballistic motion. */
EXPORT int shalou_particle_step(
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
    double * restrict out)
{
    StepCtx c;
    step_init(&c, n, px, py, pvy, pxo, pwp, pwa, psz, pdt,
              has_motion, motion_y, motion_v,
              g, g_abs, mound_top, contact_ceiling, kill_inset, shrink_ramp,
              gen_y, lower_cut, lower_top, lower_center, tube_lim, Ri2,
              lower_bot, source_speed, shrink_min, shrink_sat,
              source_speed_squared, cx, sprite_pitch,
              has_curve, curve_n, curve_x, curve_y,
              curve_x0, curve_scale, curve_n1,
              has_quiet, quiet);
    double peak_offset = peak_offset_in;
    HitOut ho;
    ho.idx = hit_idx; ho.dt = hit_dt; ho.rows = 0; ho.mass = 0; ho.hquiet = 0;
    ho.n = 0; ho.nrows = 0; ho.nquiet = 0; ho.qsum = 0.0; ho.asum = 0.0;
    for (int i = 0; i < n; ++i) {
        const double dt = pdt[i];
        const double old_y = py[i];
        const double old_vy = pvy[i];
        double y, vy;
        if (has_motion) {
            y = motion_y[i];
            vy = motion_v[i];
        } else {
            y = old_y + (old_vy * dt + 0.5 * g * dt * dt);
            vy = old_vy + g * dt;
        }
        step_one(&c, i, y, vy, &ho, &peak_offset);
    }
    out[0] = peak_offset;
    return ho.n;
}

/* Fused motion + step: identical operations and order as
 * shalou_flow_motion_particles followed by shalou_particle_step, in one pass. */
EXPORT int shalou_particle_motion_step(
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
    double * restrict out)
{
    StepCtx c;
    step_init(&c, n, px, py, pvy, pxo, pwp, pwa, psz, pdt,
              1, 0, 0,
              g, g_abs, mound_top, contact_ceiling, kill_inset, shrink_ramp,
              gen_y, lower_cut, lower_top, lower_center, tube_lim, Ri2,
              lower_bot, source_speed, shrink_min, shrink_sat,
              source_speed_squared, cx, sprite_pitch,
              has_curve, curve_n, curve_x, curve_y,
              curve_x0, curve_scale, curve_n1,
              has_quiet, quiet);
    (void)area_last;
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
    if (!tail_mode && flow_clock >= 0.0 && flow_clock < 1e5
            && max_birth < 1e5) {
        /* |((clock - b) + b) - clock| <= ~1 ulp(clock) < 1e-10 here. */
        for (int i = 0; i < n; ++i) {
            if (pquiet[i] == 2.0) {
                double birth = pbt[i];
                now0 = (flow_clock - birth) + birth;
                have_bulk = 1;
                break;
            }
        }
    } else {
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
    }
    if (have_bulk && const_now && now0 < par.tip_start) {
        scalar_fast = 1;
        coord_now0 = coordinate(&par, now0, depth_tab, length_tab, tab_n, area_last);
        rate_now0 = rate_at(&par, now0, depth_tab, length_tab, tab_n, area_last);
    }
    double peak_offset = peak_offset_in;
    HitOut ho;
    ho.idx = hit_idx; ho.dt = hit_dt; ho.rows = hit_rows; ho.mass = pmass;
    ho.hquiet = pquiet;
    ho.n = 0; ho.nrows = 0; ho.nquiet = 0; ho.qsum = 0.0; ho.asum = 0.0;
    for (int i = 0; i < n; ++i) {
        double birth = pbt[i];
        double age = flow_clock - birth;
        double lane = pxo[i] / t_in;
        double jitter = pwp[i] / PI - 1.0;
        int is_bulk = is_bulk_of(&par, pquiet[i] == 2.0, birth, tail_mode,
                                 depth_tab, length_tab, tab_n, area_last);
        double y, vy;
        motion_core(&par, tail_gravity, is_bulk, age, lane, jitter, birth,
                    have_bulk && const_now, now0, scalar_fast, coord_now0, rate_now0,
                    depth_tab, length_tab, tab_n, area_last, outlet, scale,
                    &y, &vy);
        step_one(&c, i, y, vy, &ho, &peak_offset);
    }
    out[0] = peak_offset;
    out[1] = (double)ho.nquiet;
    out[2] = ho.qsum;
    out[3] = ho.asum;
    out[4] = (double)ho.nrows;
    return ho.n;
}


/* Two-argument packed entry: d[0..27] scalars, p[0..15] pointers. */
EXPORT int shalou_particle_step_packed(const double *d, const unsigned long long *p)
{
    return shalou_particle_step(
        (int)d[0],
        (double *)(unsigned long long)p[0],
        (double *)(unsigned long long)p[1],
        (double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        (const double *)(unsigned long long)p[6],
        (const double *)(unsigned long long)p[7],
        (int)d[21],
        (const double *)(unsigned long long)p[8],
        (const double *)(unsigned long long)p[9],
        d[1], d[2], d[3], d[4], d[5], d[6], d[7], d[8],
        d[9], d[10], d[11], d[12], d[13], d[14], d[15], d[16],
        d[17], d[18], d[19], d[20],
        (int)d[22], (int)d[23],
        (const double *)(unsigned long long)p[10],
        (const double *)(unsigned long long)p[11],
        d[24], d[25], d[26],
        (int)d[27],
        (const double *)(unsigned long long)p[12],
        (int64_t *)(unsigned long long)p[13],
        (double *)(unsigned long long)p[14],
        (double *)(unsigned long long)p[15]);
}
