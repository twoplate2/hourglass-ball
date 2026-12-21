/* Native hot-path kernels for the local performance experiment.
 * Built without libc for Android (libm symbols resolve from the system libm.so).
 * Host builds use the same source for equivalence checks. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef unsigned char uint8_t;
typedef signed int int32_t;

extern double hypot(double, double);
extern double exp(double);
extern double pow(double, double);
extern double sin(double);
extern double cos(double);
extern double floor(double);
extern double sqrt(double);

static inline double clamp_value(double x, double lo, double hi)
{
    return x < lo ? lo : x > hi ? hi : x;
}

static inline double fmax_d(double a, double b) { return a > b ? a : b; }
static inline double fmin_d(double a, double b) { return a < b ? a : b; }
static inline double fabs_d(double x) { return x < 0. ? -x : x; }

static inline double huge_value(void)
{
    union { unsigned long long u; double d; } v;
    v.u = 0x7ff0000000000000ULL;
    return v.d;
}

static inline int finite_d(double x)
{
    return x == x && x <= 1.7976931348623157e308 && x >= -1.7976931348623157e308;
}

/* ---- splash_advance + rolling update + in-place compaction ---- */

typedef struct {
    const double *height;
    const double *delta;
    int count;
    double radius, inv, bottom;
} ContactTable;

static double contact_height(const ContactTable *t, double dx)
{
    double z = (dx + t->radius) * t->inv;
    if (!finite_d(z) || z <= -1.) return t->bottom + t->height[0];
    if (z >= t->count - 1) return t->bottom + t->height[t->count - 1];
    int k = (int)z;
    return t->bottom + t->height[k] + t->delta[k] * (z - k);
}

static int outside_glass(double dx, double dy, double radius_squared)
{
    double edge = fabs_d(dx) + 1.;
    return edge * edge + dy * dy > radius_squared;
}

typedef struct {
    const double *left, *right;
    int rows;
    double low, high, inv;
} Jet;

static int jet_row(const Jet *jet, double y)
{
    if (y < jet->low || y > jet->high) return -1;
    double row = (y - jet->low) * jet->inv;
    if (!finite_d(row)) return -1;
    int i = (int)clamp_value(row, 0., jet->rows - 1.);
    return jet->left[i] <= jet->right[i] ? i : -1;
}

static int touches(const Jet *jet, int row, double x, double half)
{
    return row >= 0 && x >= jet->left[row] - half && x <= jet->right[row] + half;
}

enum { GLASS, SETTLED, REENTERED, EXPIRED };

/* Same per-particle state machine as splash_advance in splash.c, plus the
 * rolling slope/damping update and compaction of all 15 splash fields.
 * Returns the number of kept splashes. */
EXPORT int shalou_splash_update(
    int n,
    double * restrict sx, double * restrict sy, double * restrict svx,
    double * restrict svy, double * restrict sgd,
    double * restrict shw, double * restrict shh, double * restrict srest,
    double * restrict sstill, double * restrict shas,
    double * restrict sdt, double * restrict stag, double * restrict saway,
    double * restrict srw, double * restrict srh,
    int size, const double * restrict heights,
    double cx, double radius, double radius_squared, double inv, double bottom,
    double center, double gravity,
    double min_vx, double damp, double rest_life, double still_life,
    double slope_gain,
    int rows, const double *left, const double *right,
    double low, double high, double row_inv, double margin,
    int32_t *stats)
{
    double hdelta[size > 1 ? size : 1];
    int ndelta = size - 1;
    for (int i = 0; i < ndelta; ++i)
        hdelta[i] = heights[i + 1] - heights[i];
    ContactTable tab = {heights, hdelta, size, radius, inv, bottom};
    Jet jet = {left, right, rows, low, high, row_inv};
    stats[GLASS] = stats[SETTLED] = stats[REENTERED] = stats[EXPIRED] = 0;
    int j = 0;
    for (int i = 0; i < n; ++i) {
        const double age = sdt[i];
        uint8_t keep = 1;
        if (shas[i] != 0.) {
            sstill[i] += age;
            if (sstill[i] > still_life) {
                keep = 0;
                ++stats[SETTLED];
            }
        } else if (srest[i] > 0.) {
            if (age <= 0.) {
                /* Kept unchanged (original C `continue`). */
            } else {
                const double old_x = sx[i], old_y = sy[i];
                int supported = 0, expired = 0, out = 0, reentry = 0;
                int rolling_flag = 0;
                double bed = contact_height(&tab, old_x - cx);
                double half = fmax_d(.1, shh[i]);
                if (bed >= old_y - half) {
                    supported = 1;
                    if (bed > old_y + half) {
                        shas[i] = 1.;
                    } else {
                        sx[i] = old_x + svx[i] * age;
                        sy[i] = contact_height(&tab, sx[i] - cx);
                        srest[i] += age;
                        if (fabs_d(svx[i]) < min_vx) shas[i] = 1.;
                        else rolling_flag = 1;
                    }
                    svy[i] = 0.;
                    if (shas[i] != 0.) {
                        svx[i] = 0.;
                        sstill[i] += age;
                    } else {
                        expired = srest[i] > rest_life;
                    }
                    out = outside_glass(sx[i] - cx, sy[i] - center, radius_squared);
                }
                if (!supported) {
                    double g = -gravity * sgd[i];
                    sx[i] = old_x + svx[i] * age;
                    sy[i] = old_y + svy[i] * age + .5 * g * age * age;
                    svy[i] += g * age;
                    double dx = sx[i] - cx;
                    out = outside_glass(dx, sy[i] - center, radius_squared);
                    if (!out && svy[i] < 0.) {
                        double bed2 = contact_height(&tab, dx);
                        if (sy[i] <= bed2) {
                            sy[i] = bed2;
                            svy[i] = 0.;
                            srest[i] += age;
                            if (fabs_d(svx[i]) < min_vx) {
                                svx[i] = 0.;
                                shas[i] = 1.;
                                sstill[i] += age;
                                if (sstill[i] > still_life) keep = 0;
                            } else {
                                rolling_flag = 2;
                                expired = srest[i] > rest_life;
                            }
                        }
                    }
                    out |= sy[i] < center - radius;
                    if (rows && sy[i] > bottom && svy[i] != 0.) {
                        int row = jet_row(&jet, sy[i]);
                        if (saway[i]) {
                            reentry = touches(&jet, row, sx[i], shw[i]);
                            if (!reentry) {
                                int mid = jet_row(&jet, .5 * (old_y + sy[i]));
                                reentry = touches(&jet, mid, .5 * (old_x + sx[i]), shw[i]);
                            }
                        }
                        if (row >= 0 && !touches(&jet, row, sx[i], shw[i] + margin))
                            saway[i] = 1.;
                    }
                }
                if (rolling_flag) {
                    double slope = (contact_height(&tab, sx[i] + 2. - cx)
                                  - contact_height(&tab, sx[i] - 2. - cx)) * .25;
                    if (keep && slope_gain > 0.) {
                        double m = slope;
                        double dir = sx[i] >= cx ? 1. : -1.;
                        svx[i] += dir * gravity * fabs_d(m) / sqrt(1. + m * m) * slope_gain * age;
                    }
                    if (keep) {
                        double dampf = 1. - damp * age;
                        if (dampf < 0.) dampf = 0.;
                        svx[i] *= dampf;
                    }
                }
                if (keep) {
                    int reason = out ? GLASS :
                        supported && shas[i] != 0. && sstill[i] > still_life ? SETTLED :
                        reentry ? REENTERED : expired ? EXPIRED : -1;
                    if (reason >= 0) {
                        keep = 0;
                        ++stats[reason];
                    }
                }
            }
        } else {
            /* Ballistic, never touched surface yet (original !supported path). */
            const double old_x = sx[i], old_y = sy[i];
            int expired = 0, out = 0, reentry = 0, rolling_flag = 0;
            double g = -gravity * sgd[i];
            sx[i] = old_x + svx[i] * age;
            sy[i] = old_y + svy[i] * age + .5 * g * age * age;
            svy[i] += g * age;
            double dx = sx[i] - cx;
            out = outside_glass(dx, sy[i] - center, radius_squared);
            if (!out && svy[i] < 0.) {
                double bed2 = contact_height(&tab, dx);
                if (sy[i] <= bed2) {
                    sy[i] = bed2;
                    svy[i] = 0.;
                    srest[i] += age;
                    if (fabs_d(svx[i]) < min_vx) {
                        svx[i] = 0.;
                        shas[i] = 1.;
                        sstill[i] += age;
                        if (sstill[i] > still_life) keep = 0;
                    } else {
                        rolling_flag = 2;
                        expired = srest[i] > rest_life;
                    }
                }
            }
            out |= sy[i] < center - radius;
            if (rows && sy[i] > bottom && svy[i] != 0.) {
                int row = jet_row(&jet, sy[i]);
                if (saway[i]) {
                    reentry = touches(&jet, row, sx[i], shw[i]);
                    if (!reentry) {
                        int mid = jet_row(&jet, .5 * (old_y + sy[i]));
                        reentry = touches(&jet, mid, .5 * (old_x + sx[i]), shw[i]);
                    }
                }
                if (row >= 0 && !touches(&jet, row, sx[i], shw[i] + margin))
                    saway[i] = 1.;
            }
            if (rolling_flag) {
                double slope = (contact_height(&tab, sx[i] + 2. - cx)
                              - contact_height(&tab, sx[i] - 2. - cx)) * .25;
                if (keep && slope_gain > 0.) {
                    double m = slope;
                    double dir = sx[i] >= cx ? 1. : -1.;
                    svx[i] += dir * gravity * fabs_d(m) / sqrt(1. + m * m) * slope_gain * age;
                }
                if (keep) {
                    double dampf = 1. - damp * age;
                    if (dampf < 0.) dampf = 0.;
                    svx[i] *= dampf;
                }
            }
            if (keep) {
                int reason = out ? GLASS :
                    reentry ? REENTERED : expired ? EXPIRED : -1;
                if (reason >= 0) {
                    keep = 0;
                    ++stats[reason];
                }
            }
        }
        if (keep) {
            const double hw_i = shw[i], hh_i = shh[i];
            if (j != i) {
                sx[j] = sx[i]; sy[j] = sy[i]; svx[j] = svx[i]; svy[j] = svy[i];
                sgd[j] = sgd[i]; shw[j] = hw_i; shh[j] = hh_i;
                srest[j] = srest[i]; sstill[j] = sstill[i]; shas[j] = shas[i];
                sdt[j] = sdt[i]; stag[j] = stag[i]; saway[j] = saway[i];
                srw[j] = hw_i;
                srh[j] = hh_i;
            }
            ++j;
        }
    }
    return j;
}

/* 32-bin min/max x extents per y row; low/inv returned through out[0..1]. */
EXPORT void shalou_jet_rows(int pn, const double * restrict px,
    const double * restrict py, const double * restrict psz,
    double high, double * restrict left, double * restrict right, double * restrict out)
{
    if (pn <= 0) {
        out[0] = out[1] = 0.;
        return;
    }
    double low = py[0];
    for (int i = 1; i < pn; ++i)
        if (py[i] < low) low = py[i];
    double span = high - low;
    if (span < 1e-6) span = 1e-6;
    double inv = 32.0 / span;
    double inf = huge_value();
    for (int k = 0; k < 32; ++k) {
        left[k] = inf;
        right[k] = -inf;
    }
    for (int i = 0; i < pn; ++i) {
        double v = (py[i] - low) * inv;
        int r = (int)v;
        if (r < 0) r = 0;
        else if (r > 31) r = 31;
        double half = psz[i] * .5;
        double xm = px[i] - half;
        double xp = px[i] + half;
        if (xm < left[r]) left[r] = xm;
        if (xp > right[r]) right[r] = xp;
    }
    out[0] = low;
    out[1] = inv;
}

/* Same as shalou_splash_update, but builds the 32 jet extents internally from
 * the live particle arrays instead of taking a precomputed Jet table. */
EXPORT int shalou_splash_update_particles(
    int n,
    double * restrict sx, double * restrict sy, double * restrict svx,
    double * restrict svy, double * restrict sgd,
    double * restrict shw, double * restrict shh, double * restrict srest,
    double * restrict sstill, double * restrict shas,
    double * restrict sdt, double * restrict stag, double * restrict saway,
    double * restrict srw, double * restrict srh,
    int size, const double * restrict heights,
    double cx, double radius, double radius_squared, double inv, double bottom,
    double center, double gravity,
    double min_vx, double damp, double rest_life, double still_life,
    double slope_gain,
    int pn, const double * restrict px, const double * restrict py,
    const double * restrict psz,
    double high, double margin, int32_t * restrict stats)
{
    double left[32], right[32], out[2];
    int rows = 0;
    if (pn > 0 && px && py && psz) {
        shalou_jet_rows(pn, px, py, psz, high, left, right, out);
        rows = 32;
    } else {
        left[0] = right[0] = 0.;
        out[0] = out[1] = 0.;
    }
    return shalou_splash_update(
        n, sx, sy, svx, svy, sgd, shw, shh, srest, sstill, shas,
        sdt, stag, saway, srw, srh, size, heights,
        cx, radius, radius_squared, inv, bottom, center, gravity,
        min_vx, damp, rest_life, still_life, slope_gain,
        rows, left, right, rows ? out[0] : 0., rows ? high : 0.,
        rows ? out[1] : 0., margin, stats);
}


/* Two-argument packed entry: d[0..16] scalars, p[0..19] pointers. */
EXPORT int shalou_splash_update_particles_packed(const double *d,
                                                 const unsigned long long *p)
{
    return shalou_splash_update_particles(
        (int)d[0],
        (double *)(unsigned long long)p[0], (double *)(unsigned long long)p[1],
        (double *)(unsigned long long)p[2], (double *)(unsigned long long)p[3],
        (double *)(unsigned long long)p[4], (double *)(unsigned long long)p[5],
        (double *)(unsigned long long)p[6], (double *)(unsigned long long)p[7],
        (double *)(unsigned long long)p[8], (double *)(unsigned long long)p[9],
        (double *)(unsigned long long)p[10], (double *)(unsigned long long)p[11],
        (double *)(unsigned long long)p[12], (double *)(unsigned long long)p[13],
        (double *)(unsigned long long)p[14],
        (int)d[1], (const double *)(unsigned long long)p[15],
        d[2], d[3], d[4], d[5], d[6], d[7], d[8],
        d[9], d[10], d[11], d[12], d[13],
        (int)d[14], (const double *)(unsigned long long)p[16],
        (const double *)(unsigned long long)p[17],
        (const double *)(unsigned long long)p[18],
        d[15], d[16], (int32_t *)(unsigned long long)p[19]);
}

/* Extended layout d[0..18]: also fills sdt[0:n_old] = d[17] when d[18]>=0. */
EXPORT int shalou_splash_update_particles_fill_packed(const double *d,
                                                      const unsigned long long *p)
{
    if (d[18] >= 0.0) {
        double *sdt_w = (double *)(unsigned long long)p[10];
        int n = (int)d[0];
        int n_old = (int)d[18];
        if (n_old > n) n_old = n;
        for (int i = 0; i < n_old; ++i) sdt_w[i] = d[17];
    }
    return shalou_splash_update_particles_packed(d, p);
}
