/* Native surface-marker geometry; mirrors main.py _draw_surface_markers with
 * the same operation order and clamps so the line endpoints/colors match. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

extern double fabs(double);
extern double floor(double);
extern double nearbyint(double);
extern double sqrt(double);
extern double pow(double, double);
extern double hypot(double, double);
extern double fmod(double, double);

#include "shaloufast_math.h"

static inline double m_min(double a, double b) { return a < b ? a : b; }
static inline double m_max(double a, double b) { return a > b ? a : b; }
static inline double m_clamp(double x, double lo, double hi) {
    return x < lo ? lo : x > hi ? hi : x;
}
static inline double m_smoothstep(double lo, double hi, double v) {
    double span = hi - lo;
    if (span < 1e-9) span = 1e-9;
    double t = (v - lo) / span;
    t = t < 0.0 ? 0.0 : (t > 1.0 ? 1.0 : t);
    return t * t * (3.0 - 2.0 * t);
}
static inline double m_mod1(double x) {
    double v = fmod(x, 1.0);
    return v < 0.0 ? v + 1.0 : v;
}

static double shoulder_at(double x, double width, const double *xs,
                          const double *vals, int n)
{
    if (x < 0.0) x = -x;
    if (x >= width) return 0.0;
    int lo = 0, hi = n;
    while (lo < hi) {
        int mid = (lo + hi) >> 1;
        if (xs[mid] <= x) lo = mid + 1;
        else hi = mid;
    }
    int i = lo - 1;
    if (i < 0) i = 0;
    if (i > n - 2) i = n - 2;
    double fraction = (x - xs[i]) / (xs[i + 1] - xs[i]);
    double a = vals[i], b = vals[i + 1];
    return a + (b - a) * fraction;
}

static double column_geom(double dx, double r, double r2, double sn,
                          const double *shape, double apex,
                          int has_lift, double lift_scale, double sh_width,
                          const double *sh_xs, const double *sh_vals, int nsh,
                          double *out_y, int *out_free, double *out_thick)
{
    double x = dx > -r ? dx : -r;
    if (x > r) x = r;
    double d2 = r2 - x * x;
    double hf = d2 > 0.0 ? sqrt(d2) : 0.0;
    double z = ((dx + r) / (2.0 * r)) * sn;
    double off;
    if (z <= 0.0) off = shape[0];
    else if (z >= sn) off = shape[(int)sn];
    else {
        int i = (int)z;
        off = shape[i] + (shape[i + 1] - shape[i]) * (z - i);
    }
    double fl = r - hf;
    double rf = r + hf;
    if (has_lift)
        rf += lift_scale * shoulder_at(x, sh_width, sh_xs, sh_vals, nsh);
    double p = apex + off;
    double y_col = p < fl ? fl : (p > rf ? rf : p);
    *out_free = (fl < p && p < rf);
    *out_thick = y_col - fl;
    if (out_y) *out_y = y_col;
    return y_col;
}

static void write_slot(double *out, float *vout, int *out_n, int pool_len,
                       double x0, double y0, double x1, double y1,
                       const double *color, double alpha)
{
    int slot = *out_n;
    if (slot >= pool_len) return;
    double *o = out + 8 * slot;
    o[0] = x0; o[1] = y0; o[2] = x1; o[3] = y1;
    o[4] = color[0]; o[5] = color[1]; o[6] = color[2]; o[7] = alpha;
    if (vout) {
        float *v = vout + 12 * slot;
        float r = (float)color[0], g = (float)color[1];
        float b = (float)color[2], a = (float)alpha;
        v[0] = (float)x0; v[1] = (float)y0;
        v[2] = r; v[3] = g; v[4] = b; v[5] = a;
        v[6] = (float)x1; v[7] = (float)y1;
        v[8] = r; v[9] = g; v[10] = b; v[11] = a;
    }
    *out_n = slot + 1;
}

EXPORT int shalou_markers_packed(
    const double *p, const unsigned long long *ptrs)
{
    int up_count = (int)p[0], low_count = (int)p[1];
    int pool_len = (int)p[2], shape_nodes = (int)p[3];
    double Ri = p[4], cx = p[5];
    int shape_len = (int)p[6], has_lift = (int)p[7];
    double lift_scale = p[8], sh_width = p[9];
    int nsh = (int)p[10], nr = (int)p[11], nw = (int)p[12];
    double upper_height = p[13], upper_p = p[14], upper_d = p[15];
    double upper_b = p[16], upper_lvl = p[17], upper_level = p[18];
    double upper_sand_bot = p[19], h_mound = p[20], base = p[21];
    double apex = p[22], prof_radius_value = p[23];
    double phase_base = p[24], up_start = p[25], inset = p[26];
    double size = p[27], size_big = p[28], alpha = p[29];
    const double *shape = (const double *)(unsigned long long)ptrs[0];
    const double *sh_xs = (const double *)(unsigned long long)ptrs[1];
    const double *sh_vals = (const double *)(unsigned long long)ptrs[2];
    const double *jits = (const double *)(unsigned long long)ptrs[3];
    const double *rough = (const double *)(unsigned long long)ptrs[4];
    const double *walls = (const double *)(unsigned long long)ptrs[5];
    const double *color_base = (const double *)(unsigned long long)ptrs[6];
    const double *color_light = (const double *)(unsigned long long)ptrs[7];
    double *out = (double *)(unsigned long long)ptrs[8];
    int *out_count = (int *)(unsigned long long)ptrs[9];
    float *vout = (float *)(unsigned long long)ptrs[10];
    (void)upper_p; (void)upper_level; (void)nw;
    if (shape == 0 || shape_len < 2 || prof_radius_value <= 0.0) return 0;
    int n_used = 0;
    double prof_r = prof_radius_value;
    double sn = (double)(shape_len - 1);
    double per_side_den_up = up_count / 2 > 1 ? (double)(up_count / 2) : 1.0;
    double per_side_den_low = low_count / 2 > 1 ? (double)(low_count / 2) : 1.0;

    if (up_count > 0 && upper_height > 0.0) {
        double level = upper_sand_bot + upper_lvl;
        double d = upper_d, b = upper_b;
        double q = m_clamp(upper_height / (2.0 * Ri), 0.0, 1.0);
        double env = Ri > 0.0
            ? m_smoothstep(0.0, 0.015, q) * (1.0 - m_smoothstep(0.97, 1.0, q))
            : 0.0;
        double lvl = m_min(2.0 * Ri, upper_lvl);
        double half_chord = sqrt(m_max(0.0, Ri * Ri - (Ri - lvl) * (Ri - lvl)));
        int per_side = up_count / 2;
        int drop_on = (d > 0.0 && b > 1e-6);
        int limit = half_chord >= 4.0 ? up_count : 0;
        for (int k = 0; k < limit; ++k) {
            double side = k < per_side ? -1.0 : 1.0;
            double jit = jits[k];
            double frac = m_mod1(phase_base
                + (double)(k % per_side) / per_side_den_up + jit);
            double x0 = side * half_chord * (up_start + jit * 0.6);
            double x1 = side * half_chord * 0.06;
            double dx = x0 + (x1 - x0) * frac;
            if (fabs(dx) >= half_chord) continue;
            double ri = nearbyint((dx + Ri) / ((2.0 * Ri) / (double)(shape_nodes - 1)));
            int ridx = (int)ri;
            double h = 1.5;
            double drop0 = 0.0, dm = 0.0, dp = 0.0;
            if (drop_on) {
                double u = 1.0 - (dx / b) * (dx / b);
                drop0 = u > 0.0 ? d * u : 0.0;
                double qm = (dx - h) / b;
                double um = 1.0 - qm * qm;
                dm = um > 0.0 ? d * um : 0.0;
                double qp = (dx + h) / b;
                double up = 1.0 - qp * qp;
                dp = up > 0.0 ? d * up : 0.0;
            }
            double r_rough = (nr > 0 && ridx < nr && env > 0.0 && ridx >= 0)
                ? rough[ridx] * env * walls[ridx] : 0.0;
            double y = level - drop0 + r_rough;
            double sl = (dm - dp) / (2.0 * h);
            double fade = m_min(1.0, 4.0 * frac) * m_min(1.0, 4.0 * (1.0 - frac));
            const double *col = ((k % 2) == 0) ? color_light : color_base;
            double a = alpha * fade;
            double half = (((k % 4) < 2) ? size_big : size) * 0.5;
            double norm = sqrt(1.0 + sl * sl);
            if (norm == 0.0) norm = 1.0;
            double ux = 1.0 / norm;
            double uy = sl / norm;
            double nx = uy;
            double ny = -ux;
            double px = cx + dx;
            double cx0 = px + nx * inset;
            double cy0 = y + ny * inset;
            write_slot(out, vout, &n_used, pool_len,
                       cx0 - ux * half, cy0 - uy * half,
                       cx0 + ux * half, cy0 + uy * half, col, a);
        }
    }

    if (low_count > 0 && h_mound > 0.0) {
        double r = prof_r;
        double r2 = r * r;
        double two_r = 2.0 * r;
        double foot_of[2];
        for (int si = 0; si < 2; ++si) {
            double side = si == 0 ? -1.0 : 1.0;
            double lo = 1.0, hi = Ri;
            for (int it = 0; it < 14; ++it) {
                double mid = 0.5 * (lo + hi);
                double dx = side * mid;
                double x = dx > -r ? dx : -r;
                if (x > r) x = r;
                double d2 = r2 - x * x;
                double hf = d2 > 0.0 ? sqrt(d2) : 0.0;
                double z = ((dx + r) / two_r) * sn;
                double off;
                if (z <= 0.0) off = shape[0];
                else if (z >= sn) off = shape[(int)sn];
                else {
                    int i = (int)z;
                    off = shape[i] + (shape[i + 1] - shape[i]) * (z - i);
                }
                if (apex + off - (r - hf) > 0.0) lo = mid;
                else hi = mid;
            }
            foot_of[si] = 0.5 * (lo + hi);
        }
        int per_side = low_count / 2;
        for (int k = 0; k < low_count; ++k) {
            double side = k < per_side ? -1.0 : 1.0;
            double jit = jits[k];
            double frac = m_mod1(phase_base
                + (double)(k % per_side) / per_side_den_low + jit);
            double foot = foot_of[side < 0.0 ? 0 : 1];
            double start = m_min(foot, m_max(6.0, 0.12 * Ri));
            double t = pow(frac, 1.8);
            double dx = side * (start + (foot - start) * t);
            double y_col, thick;
            int is_free;
            column_geom(dx, r, r2, sn, shape, apex,
                        has_lift, lift_scale, sh_width, sh_xs, sh_vals, nsh,
                        &y_col, &is_free, &thick);
            if (!is_free || thick <= inset + 1.0) continue;
            double y = base + y_col;
            double h = 1.5;
            double cp_y, cm_y, tmp_thick;
            int tmp_free;
            column_geom(dx + h, r, r2, sn, shape, apex,
                        has_lift, lift_scale, sh_width, sh_xs, sh_vals, nsh,
                        &cp_y, &tmp_free, &tmp_thick);
            column_geom(dx - h, r, r2, sn, shape, apex,
                        has_lift, lift_scale, sh_width, sh_xs, sh_vals, nsh,
                        &cm_y, &tmp_free, &tmp_thick);
            double sl = (cp_y - cm_y) / (2.0 * h);
            double w = 1.0 - 0.75 * frac;
            double fade = m_min(1.0, 4.0 * frac) * m_min(1.0, 4.0 * (1.0 - frac));
            const double *col = ((k % 2) == 1) ? color_light : color_base;
            double a = alpha * fade * w;
            double half = (((k % 4) >= 2) ? size_big : size) * 0.5;
            double norm = sqrt(1.0 + sl * sl);
            if (norm == 0.0) norm = 1.0;
            double ux = 1.0 / norm;
            double uy = sl / norm;
            double nx = uy;
            double ny = -ux;
            double px = cx + dx;
            double cx0 = px + nx * inset;
            double cy0 = y + ny * inset;
            write_slot(out, vout, &n_used, pool_len,
                       cx0 - ux * half, cy0 - uy * half,
                       cx0 + ux * half, cy0 + uy * half, col, a);
        }
    }
    if (vout) {
        for (int s = n_used; s < pool_len; ++s) {
            float *v = vout + 12 * s;
            v[0] = -1e5f; v[1] = -1e5f;
            v[2] = 0.0f; v[3] = 0.0f; v[4] = 0.0f; v[5] = 0.0f;
            v[6] = -1e5f; v[7] = -1e5f;
            v[8] = 0.0f; v[9] = 0.0f; v[10] = 0.0f; v[11] = 0.0f;
        }
    }
    *out_count = n_used;
    return 1;
}
