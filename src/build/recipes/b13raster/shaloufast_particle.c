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
    double peak_offset = peak_offset_in;
    int nhit = 0;
    const int use_sprite = sprite_pitch >= 0.0;
    double sprite_base = 0.0;
    if (use_sprite) {
        double pitch = sprite_pitch > 0.8 ? sprite_pitch : 0.8;
        sprite_base = 1.6 * pitch;
    }
    const double sprite_thresh = 0.0;
    (void)sprite_thresh;
    const double ceil_k = contact_ceiling - kill_inset;
    const int no_curve = !(has_curve && curve_n > 1);
    double flat_gate = (mound_top < contact_ceiling ? mound_top : contact_ceiling) - kill_inset;
    const int peak_on = mound_top > lower_bot + 1.0;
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
        int hit = 0;
        double hy = mound_top;
        if (no_curve) {
            hit = y <= flat_gate;
        } else {
            if (y <= ceil_k) {
                double z = (px[i] - curve_x0) * curve_scale;
                if (z < 0.0) z = 0.0;
                else if (z > curve_n1) z = curve_n1;
                int ii = (int)z;
                if (ii > (int)curve_n1 - 1) ii = (int)curve_n1 - 1;
                hy = curve_y[ii] + (curve_y[ii + 1] - curve_y[ii]) * (z - ii);
                hit = y <= (hy - kill_inset);
            }
        }
        double hit_dt_i = 0.0;
        if (hit) {
            double d = old_y - hy;
            double distance = d > 0.0 ? d : 0.0;
            if (has_motion) {
                double denom = old_y - y;
                if (denom < 1e-6) denom = 1e-6;
                double fraction = distance / denom;
                if (fraction > 1.0) fraction = 1.0;
                hit_dt_i = dt * fraction;
                vy = old_vy + (vy - old_vy) * fraction;
            } else {
                double speed = -old_vy;
                if (speed < 0.0) speed = 0.0;
                double den = speed + sqrt(speed * speed + 2.0 * g_abs * distance);
                double floor_den = den > 1e-6 ? den : 1e-6;
                double hdt = 2.0 * distance / floor_den;
                if (hdt > dt) hdt = dt;
                hit_dt_i = hdt;
                vy = old_vy + g * hdt;
            }
            y = hy;
        }
        double fd = gen_y - y;
        double fallen = fd > 0.0 ? fd : 0.0;
        double below = lower_cut - y;
        double target;
        if (below >= shrink_sat) {
            target = shrink_min;
        } else {
            double base = source_speed_squared + 2.0 * g_abs * below;
            if (base < 1.0) base = 1.0;
            double v_at = sqrt(base);
            target = sqrt(source_speed / v_at);
            if (target <= shrink_min) target = shrink_min;
        }
        double body;
        if (below < shrink_ramp) {
            body = 1.0 + (target - 1.0) * (below / shrink_ramp);
        } else {
            body = target;
        }
        double shrink = y > lower_cut ? 1.0 : body;
        double x = cx + pxo[i] * shrink;
        double wave = fast_sin(fallen * 0.07 + pwp[i]) * pwa[i] * (1.0 - shrink * 0.4);
        x = x + wave;
        double dy = y - lower_center;
        double r = Ri2 - dy * dy;
        double raw_ball = r > 0.0 ? sqrt(r) : 0.0;
        double t = (lower_top - y) / 30.0;
        if (t > 1.0) t = 1.0;
        double lim_ball = tube_lim + (raw_ball - tube_lim) * t;
        double lim = y >= lower_top ? tube_lim : lim_ball;
        double half_stroke;
        if (use_sprite) {
            half_stroke = sprite_base * (1.0 + 0.15 * (psz[i] > 1.0 ? 1.0 : 0.0));
        } else {
            half_stroke = psz[i] > 1.0 ? psz[i] : 0.5;
        }
        lim = lim - half_stroke;
        if (lim < 0.0) lim = 0.0;
        double xc = x - cx;
        if (xc > lim) xc = lim;
        else if (xc < -lim) xc = -lim;
        x = cx + xc;
        px[i] = x;
        py[i] = y;
        pvy[i] = vy;
        if (hit) {
            hit_idx[nhit] = (int64_t)i;
            hit_dt[nhit] = hit_dt_i;
            ++nhit;
            if (peak_on && (!has_quiet || quiet[i] == 0.0))
                peak_offset = peak_offset * 0.97 + (x - cx) * 0.03;
        }
    }
    out[0] = peak_offset;
    return nhit;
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
