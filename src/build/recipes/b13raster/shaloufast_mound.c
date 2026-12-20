/* Native mound carve/band + surface-flow vertex writer.
 * Mirrors main.py _draw_mound_shape / mound_blend.write_mound_quads /
 * sand_flow_material.MoundSurfaceFlowContext.update_surface. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

extern double sqrt(double);

#if defined(__GNUC__) || defined(__clang__)
#define MF_INLINE static inline __attribute__((always_inline))
#else
#define MF_INLINE static inline
#endif
static inline double m_abs(double x) { return x < 0. ? -x : x; }
static inline double m_min(double a, double b) { return a < b ? a : b; }
static inline double m_max(double a, double b) { return a > b ? a : b; }

typedef struct {
    double width;
    const double *xs;
    const double *vals;
    int n;
} Shoulder;

MF_INLINE double shoulder_at(const Shoulder *sh, double x)
{
    x = m_abs(x);
    if (x >= sh->width) return 0.;
    /* bisect_right(xs, x) - 1 */
    int lo = 0, hi = sh->n;
    while (lo < hi) {
        int mid = (lo + hi) >> 1;
        if (sh->xs[mid] <= x) lo = mid + 1;
        else hi = mid;
    }
    int i = lo - 1;
    if (i < 0) i = 0;
    if (i > sh->n - 2) i = sh->n - 2;
    double a = sh->xs[i], b = sh->xs[i + 1];
    double a0 = sh->vals[i], b0 = sh->vals[i + 1];
    double fraction = (x - a) / (b - a);
    return a0 + (b0 - a0) * fraction;
}

MF_INLINE double shape_at(const double *shape, int nshape, double r, double dx)
{
    int sn = nshape - 1;
    double z = (dx + r) / (2.0 * r) * (double)sn;
    if (!(z > 0.0)) return shape[0];
    if (z >= (double)sn) return shape[sn];
    int i = (int)z;
    return shape[i] + (shape[i + 1] - shape[i]) * (z - i);
}

MF_INLINE void geom_at(const double *shape, int nshape, double r,
    int has_lift, double lift_scale, const Shoulder *sh,
    double dx, double *floor_v, double *roof_v, double *off_v)
{
    double x = dx;
    if (x < -r) x = -r;
    if (x > r) x = r;
    double d2 = r * r - x * x;
    double half = d2 > 0.0 ? sqrt(d2) : 0.0;
    *floor_v = r - half;
    *roof_v = r + half + (has_lift ? lift_scale * shoulder_at(sh, x) : 0.0);
    *off_v = shape_at(shape, nshape, r, dx);
}

/* Scalar contact/column queries mirroring _MoundProfile.contact/column. */
EXPORT double shalou_mound_contact(
    double dx, double apex, double radius, const double *shape, int nshape,
    int has_lift, double lift_scale, double sh_width,
    const double *sh_xs, const double *sh_vals, int nsh)
{
    if (!shape || nshape < 2 || radius <= 0.0) return 0.0;
    Shoulder sh;
    sh.width = sh_width; sh.xs = sh_xs; sh.vals = sh_vals; sh.n = has_lift ? nsh : 0;
    double fl, rf, off;
    geom_at(shape, nshape, radius, has_lift, lift_scale, &sh, dx, &fl, &rf, &off);
    double p = apex + off;
    return p < fl ? fl : (p > rf ? rf : p);
}

EXPORT int shalou_mound_contact_many(
    int n, const double *dxs, double apex,
    double radius, const double *shape, int nshape,
    int has_lift, double lift_scale, double sh_width,
    const double *sh_xs, const double *sh_vals, int nsh,
    double *out)
{
    if (n <= 0) return 1;
    if (!dxs || !out || !shape || nshape < 2 || radius <= 0.0) return 0;
    Shoulder sh;
    sh.width = sh_width; sh.xs = sh_xs; sh.vals = sh_vals;
    sh.n = has_lift ? nsh : 0;
    for (int i = 0; i < n; ++i) {
        double fl, rf, off;
        geom_at(shape, nshape, radius, has_lift, lift_scale, &sh, dxs[i],
                &fl, &rf, &off);
        double p = apex + off;
        out[i] = p < fl ? fl : (p > rf ? rf : p);
    }
    return 1;
}

EXPORT int shalou_mound_contact_many_packed(const double *d, const unsigned long long *p)
{
    int n = (int)d[0];
    double apex = d[1], radius = d[2];
    int has_lift = (int)d[3];
    double lift_scale = d[4], sh_width = d[5], offset = d[6];
    int nshape = (int)d[7], nsh = (int)d[8];
    const double *dxs = (const double *)(unsigned long long)p[0];
    const double *shape = (const double *)(unsigned long long)p[1];
    const double *sh_xs = (const double *)(unsigned long long)p[2];
    const double *sh_vals = (const double *)(unsigned long long)p[3];
    double *out = (double *)(unsigned long long)p[4];
    if (n <= 0) return 1;
    if (!dxs || !out || !shape || nshape < 2 || radius <= 0.0) return 0;
    Shoulder sh;
    sh.width = sh_width; sh.xs = sh_xs; sh.vals = sh_vals;
    sh.n = has_lift ? nsh : 0;
    for (int i = 0; i < n; ++i) {
        double fl, rf, off;
        geom_at(shape, nshape, radius, has_lift, lift_scale, &sh, dxs[i],
                &fl, &rf, &off);
        double pv = apex + off;
        double yc = pv < fl ? fl : (pv > rf ? rf : pv);
        out[i] = offset + yc;
    }
    return 1;
}

EXPORT int shalou_mound_column(
    double dx, double apex, double radius, const double *shape, int nshape,
    int has_lift, double lift_scale, double sh_width,
    const double *sh_xs, const double *sh_vals, int nsh, double *out)
{
    if (!shape || nshape < 2 || radius <= 0.0 || !out) return 0;
    Shoulder sh;
    sh.width = sh_width; sh.xs = sh_xs; sh.vals = sh_vals; sh.n = has_lift ? nsh : 0;
    double fl, rf, off;
    geom_at(shape, nshape, radius, has_lift, lift_scale, &sh, dx, &fl, &rf, &off);
    double p = apex + off;
    double yc = p < fl ? fl : (p > rf ? rf : p);
    out[0] = yc;
    out[1] = (fl < p && p < rf) ? 1.0 : 0.0;
    out[2] = yc - fl;
    out[3] = fl;
    out[4] = rf;
    return 1;
}

/* Mirrors _mound_wall_cross(apex). Returns up to 2 crossings. */
MF_INLINE int wall_cross(const double *shape, int nshape, double r, double apex,
    int has_lift, double lift_scale, const Shoulder *sh, double *out)
{
    if (apex <= 0.0) return 0;
    int nout = 0;
    const double lo0 = 1e-6;
    for (int side = 0; side < 2; ++side) {
        double sign = side == 0 ? 1.0 : -1.0;
        double lo, hi;
        if (sign > 0.0) { lo = lo0; hi = r; }
        else { lo = -r; hi = -lo0; }
        double fl, fr, off;
        geom_at(shape, nshape, r, has_lift, lift_scale, sh, lo, &fl, &fr, &off);
        double gap_lo = apex + off - fl;
        geom_at(shape, nshape, r, has_lift, lift_scale, sh, hi, &fl, &fr, &off);
        double gap_hi = apex + off - fl;
        if (gap_lo <= 0.0) continue;
        if (gap_hi > 0.0) continue;
        for (int it = 0; it < 18; ++it) {
            double mid = 0.5 * (lo + hi);
            geom_at(shape, nshape, r, has_lift, lift_scale, sh, mid, &fl, &fr, &off);
            if (apex + off - fl > 0.0) lo = mid;
            else hi = mid;
        }
        out[nout++] = 0.5 * (lo + hi);
    }
    return nout;
}

MF_INLINE int lower_bound(const double *a, int n, double x)
{
    int lo = 0, hi = n;
    while (lo < hi) {
        int mid = (lo + hi) >> 1;
        if (a[mid] < x) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

EXPORT int shalou_mound_draw(
    double cx, double radius, double bottom, double top,
    double apex, double strength, double diameter, double max_width, double band_w,
    const double *shape, int nshape,
    const double *fixed, int nfixed,
    int has_lift, double lift_scale, double shoulder_width,
    const double *shoulder_xs, const double *shoulder_vals, int nshoulder,
    float *carve_v, int n_carve, float *band_v, int n_band,
    double flow_cx, double flow_radius, double flow_base,
    float *flow_v, int flow_max_nodes,
    int *out_counts)
{
    if (nfixed <= 0 || nshape < 2 || n_carve != n_band) return 0;
    if (nfixed + 3 > 300 || n_carve <= 0) return 0;
    Shoulder sh;
    sh.width = shoulder_width;
    sh.xs = shoulder_xs;
    sh.vals = shoulder_vals;
    sh.n = nshoulder;
    if (has_lift && (nshoulder < 2 || shoulder_width <= 0.0)) has_lift = 0;

    double col_x[300], col_y[300], col_thick[300];
    unsigned char col_free[300];
    int ncols = nfixed;
    for (int i = 0; i < nfixed; ++i) {
        double dx = fixed[i];
        double fl, fr, off;
        geom_at(shape, nshape, radius, has_lift, lift_scale, &sh, dx, &fl, &fr, &off);
        double raw = apex + off;
        double y = raw < fl ? fl : (raw > fr ? fr : raw);
        col_x[i] = cx + dx;
        col_y[i] = bottom + y;
        col_free[i] = (raw > fl && raw < fr) ? 1 : 0;
        col_thick[i] = y - fl;
    }
    /* Insert wall-crossing columns, right to left, using fixed-list bisect. */
    double cross[2];
    int nc = wall_cross(shape, nshape, radius, apex, has_lift, lift_scale, &sh, cross);
    /* dedupe + sort descending (max 2 values) */
    if (nc == 2 && cross[0] == cross[1]) nc = 1;
    if (nc == 2 && cross[0] < cross[1]) {
        double t = cross[0]; cross[0] = cross[1]; cross[1] = t;
    }
    for (int k = 0; k < nc; ++k) {
        double dx = cross[k];
        if (!(dx > -radius && dx < radius)) continue;
        int idx = lower_bound(fixed, nfixed, dx);
        if (idx < nfixed && fixed[idx] == dx) continue;
        if (ncols + 1 > 299) return 0;
        for (int j = ncols; j > idx; --j) {
            col_x[j] = col_x[j - 1];
            col_y[j] = col_y[j - 1];
            col_thick[j] = col_thick[j - 1];
            col_free[j] = col_free[j - 1];
        }
        double fl, fr, off;
        geom_at(shape, nshape, radius, has_lift, lift_scale, &sh, dx, &fl, &fr, &off);
        double p = apex + off;
        double y = p < fl ? fl : (p > fr ? fr : p);
        col_x[idx] = cx + dx;
        col_y[idx] = bottom + y;
        col_free[idx] = (fl < p && p < fr) ? 1 : 0;
        col_thick[idx] = y - fl;
        ++ncols;
    }
    if (ncols - 1 > n_carve) return 0;

    /* write_mound_quads */
    const int nq = ncols - 1;
    for (int i = 0; i < n_carve; ++i) {
        int o = i * 16;
        if (i < nq) {
            double x0 = col_x[i], y0 = col_y[i];
            double x1 = col_x[i + 1], y1 = col_y[i + 1];
            double width = m_min(max_width, m_min(col_thick[i], col_thick[i + 1]));
            double midpoint = m_abs(0.5 * (x0 + x1) - cx);
            double den = 2.5 * diameter;
            if (den < 1e-9) den = 1e-9;
            double t = midpoint / den;
            if (t > 1.0) t = 1.0;
            width *= 1.0 - strength * (1.0 - t * t * (3.0 - 2.0 * t));
            carve_v[o + 0] = (float)x0; carve_v[o + 1] = (float)y0;
            carve_v[o + 4] = (float)x1; carve_v[o + 5] = (float)y1;
            carve_v[o + 8] = (float)x1; carve_v[o + 9] = (float)top;
            carve_v[o + 12] = (float)x0; carve_v[o + 13] = (float)top;
            if (col_free[i] && col_free[i + 1]) {
                band_v[o + 0] = (float)x0; band_v[o + 1] = (float)y0;
                band_v[o + 4] = (float)x1; band_v[o + 5] = (float)y1;
                band_v[o + 8] = (float)x1; band_v[o + 9] = (float)(y1 - width);
                band_v[o + 12] = (float)x0; band_v[o + 13] = (float)(y0 - width);
            } else {
                band_v[o + 0] = band_v[o + 1] = 0.f;
                band_v[o + 4] = band_v[o + 5] = 0.f;
                band_v[o + 8] = band_v[o + 9] = 0.f;
                band_v[o + 12] = band_v[o + 13] = 0.f;
            }
        } else {
            carve_v[o + 0] = carve_v[o + 1] = 0.f;
            carve_v[o + 4] = carve_v[o + 5] = 0.f;
            carve_v[o + 8] = carve_v[o + 9] = 0.f;
            carve_v[o + 12] = carve_v[o + 13] = 0.f;
            band_v[o + 0] = band_v[o + 1] = 0.f;
            band_v[o + 4] = band_v[o + 5] = 0.f;
            band_v[o + 8] = band_v[o + 9] = 0.f;
            band_v[o + 12] = band_v[o + 13] = 0.f;
        }
    }

    /* MoundSurfaceFlowContext.update_surface vertex generation */
    int count = 0, visible = 0;
    if (strength > 0.0 && ncols > 0 && flow_max_nodes > 0) {
        double reach = 2.0 * diameter;
        int first = 0, last = ncols - 1;
        while (first < last && flow_cx - col_x[first] > reach) ++first;
        while (last > first && col_x[last] - flow_cx > reach) --last;
        if (m_abs(col_x[first] - flow_cx) <= reach) {
            if (first > 0) --first;
            if (last < ncols - 1) ++last;
        } else {
            last = first - 1;
        }
        int needed = last - first + 1;
        if (needed > flow_max_nodes) return 0;
        double d = m_max(2.0, diameter);
        double clear_den = m_max(1e-6, 0.35 * diameter);
        for (int i = first; i <= last; ++i) {
            double x = col_x[i], y = col_y[i], thick = col_thick[i];
            int ib = i > 0 ? i - 1 : 0;
            int ia = i + 1 < ncols ? i + 1 : ncols - 1;
            double den_slope = col_x[ia] - col_x[ib];
            if (den_slope < 1e-6) den_slope = 1e-6;
            double slope = (col_y[ia] - col_y[ib]) / den_slope;
            double sphere_roof = flow_radius + sqrt(m_max(0.0, flow_radius * flow_radius
                                                             - (x - flow_cx) * (x - flow_cx)));
            double roof = flow_base + sphere_roof;
            double off = x - flow_cx;
            double u = m_abs(off) / (2.0 * d);
            double depth = 0., dx = 0., dy = 0.;
            if (!(thick <= 0.0 || u >= 1.0)) {
                double weight = 1.0 - u * u * (3.0 - 2.0 * u);
                depth = m_min(thick, 0.16 * d * weight);
                double direction = off / (0.3 * d);
                if (direction > 1.0) direction = 1.0;
                else if (direction < -1.0) direction = -1.0;
                direction = direction * (1.5 - 0.5 * direction * direction);
                double distance = 0.28 * d * weight;
                dx = direction * distance / sqrt(1.0 + slope * slope);
                dy = slope * dx;
                double cl = roof - y;
                if (cl < 0.0) cl = 0.0;
                double t = cl / clear_den;
                if (t > 1.0) t = 1.0;
                t = t * t * (3.0 - 2.0 * t);
                double f = 0.5 + 0.5 * t;
                depth *= f;
                dx *= f;
                dy *= f;
            }
            double coverage = depth > 0.0 ? 1.0 : 0.0;
            if (coverage > 0.0) visible = 1;
            int k = count * 14;
            flow_v[k + 0] = (float)x;
            flow_v[k + 1] = (float)y;
            flow_v[k + 2] = (float)(off / diameter);
            flow_v[k + 3] = 0.f;
            flow_v[k + 4] = (float)dx;
            flow_v[k + 5] = (float)dy;
            flow_v[k + 6] = (float)coverage;
            flow_v[k + 7] = (float)x;
            flow_v[k + 8] = (float)(y - depth);
            flow_v[k + 9] = (float)(off / diameter);
            flow_v[k + 10] = 1.f;
            flow_v[k + 11] = (float)dx;
            flow_v[k + 12] = (float)dy;
            flow_v[k + 13] = (float)coverage;
            ++count;
        }
    }
    out_counts[0] = count;
    out_counts[1] = visible;
    return 1;
}

/* Batch column/bounds query mirroring _MoundProfile.column and bounds. */
EXPORT int shalou_launch_columns(
    int n, const double *dx, const double *shape, int nshape, double radius,
    double apex, int has_lift, double lift_scale, double sh_width,
    const double *sh_xs, const double *sh_vals, int nsh,
    double *out_y, double *out_roof, unsigned char *out_keep)
{
    if (n < 0 || nshape < 2 || radius <= 0.0) return 0;
    if (n > 0 && (!dx || !shape || !out_y || !out_roof || !out_keep)) return 0;
    Shoulder sh;
    sh.width = sh_width; sh.xs = sh_xs; sh.vals = sh_vals; sh.n = nsh;
    double r = radius;
    for (int i = 0; i < n; ++i) {
        double d = dx[i];
        double x = d > -r ? d : -r;
        if (x > r) x = r;
        double d2 = r * r - x * x;
        double half = d2 > 0.0 ? sqrt(d2) : 0.0;
        double floor_v = r - half;
        double roof = r + half;
        if (has_lift) roof += lift_scale * shoulder_at(&sh, x);
        double off = shape_at(shape, nshape, r, d);
        double p = apex + off;
        double y = p < floor_v ? floor_v : (p > roof ? roof : p);
        int free = floor_v < p && p < roof;
        double thick = y - floor_v;
        out_y[i] = y;
        out_keep[i] = (unsigned char)(free || !(thick > 0.0));
        double xb = d < -r ? -r : d;
        if (xb > r) xb = r;
        double d2b = r * r - xb * xb;
        if (d2b < 0.0) d2b = 0.0;
        double halfb = sqrt(d2b);
        double rooff = r + halfb;
        if (has_lift) rooff += lift_scale * shoulder_at(&sh, xb);
        out_roof[i] = rooff;
    }
    return 1;
}


/* Two-argument packed entry: d[0..20] scalars, p[0..7] pointers. */
EXPORT int shalou_mound_draw_packed(const double *d, const unsigned long long *p)
{
    return shalou_mound_draw(
        d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7], d[8],
        (const double *)(unsigned long long)p[0], (int)d[9],
        (const double *)(unsigned long long)p[1], (int)d[10],
        (int)d[11], d[12], d[13],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3], (int)d[14],
        (float *)(unsigned long long)p[4], (int)d[15],
        (float *)(unsigned long long)p[5], (int)d[16],
        d[17], d[18], d[19],
        (float *)(unsigned long long)p[6], (int)d[20],
        (int *)(unsigned long long)p[7]);
}
