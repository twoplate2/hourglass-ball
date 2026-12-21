/* Native helpers for the remaining scalar/array Python hot paths:
 * mound surface sampling, blended-area Newton inversion and the upper funnel
 * level solver.  Formulas mirror main.py / mound_blend.py operation order. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef long long int64_t;

extern double pow(double, double);
extern double sqrt(double);
extern double exp(double);

static inline double smoothstep(double lo, double hi, double v)
{
    double span = hi - lo;
    if (span < 1e-9) span = 1e-9;
    double t = (v - lo) / span;
    if (t < 0.0) t = 0.0;
    else if (t > 1.0) t = 1.0;
    return t * t * (3.0 - 2.0 * t);
}

/* Mirrors VolumeColumns._sample_surface: clamp(max(floor, apex + lo + (hi-lo)*t), roof).
 * NaN propagation follows numpy maximum/minimum (NaN in any operand -> NaN). */
static int sample_heights_impl(
    int nshape, const double *shape, double apex, int n,
    const int64_t *left, const int64_t *right, const double *t,
    const double *floor, const double *roof, double *out,
    double offset, int add_offset, int validate)
{
    if (nshape < 2 || n <= 0) return 0;
    if (validate) {
        for (int i = 0; i < n; ++i) {
            int64_t l = left[i], r = right[i];
            if (l < 0 || r < 0 || l >= nshape || r >= nshape) return 0;
        }
    }
    if (add_offset) {
        for (int i = 0; i < n; ++i) {
            const double *sh = shape;
            int64_t l = left[i], r = right[i];
            double lo = sh[l];
            double raw = apex + (lo + (sh[r] - lo) * t[i]);
            double fl = floor[i], rf = roof[i];
            double a;
            if (raw > fl) a = raw;
            else if (raw == raw && fl == fl) a = fl;
            else a = raw + fl;
            double v;
            if (a < rf) v = a;
            else if (a == a && rf == rf) v = rf;
            else v = a + rf;
            out[i] = offset + v;
        }
    } else {
        for (int i = 0; i < n; ++i) {
            const double *sh = shape;
            int64_t l = left[i], r = right[i];
            double lo = sh[l];
            double raw = apex + (lo + (sh[r] - lo) * t[i]);
            double fl = floor[i], rf = roof[i];
            double a;
            if (raw > fl) a = raw;
            else if (raw == raw && fl == fl) a = fl;
            else a = raw + fl;
            double v;
            if (a < rf) v = a;
            else if (a == a && rf == rf) v = rf;
            else v = a + rf;
            out[i] = v;
        }
    }
    return 1;
}

EXPORT int shalou_sample_heights(
    int nshape, const double *shape, double apex, int n,
    const int64_t *left, const int64_t *right, const double *t,
    const double *floor, const double *roof, double *out,
    double offset, int add_offset)
{
    return sample_heights_impl(nshape, shape, apex, n, left, right, t,
                               floor, roof, out, offset, add_offset, 1);
}

EXPORT int shalou_sample_heights_packed(const double *d, const unsigned long long *p)
{
    return sample_heights_impl(
        (int)d[0], (const double *)(unsigned long long)p[0], d[1], (int)d[2],
        (const int64_t *)(unsigned long long)p[1],
        (const int64_t *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        (double *)(unsigned long long)p[6], d[3], (int)d[4], 0);
}

/* Extended layout (d[0..6], p[0..7]): optional corridor max into p[7]. */
EXPORT int shalou_sample_heights_corridor_packed(const double *d, const unsigned long long *p)
{
    int n = (int)d[2];
    double *out = (double *)(unsigned long long)p[6];
    int ok = sample_heights_impl(
        (int)d[0], (const double *)(unsigned long long)p[0], d[1], n,
        (const int64_t *)(unsigned long long)p[1],
        (const int64_t *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        out, d[3], (int)d[4], 0);
    if (ok && d[5] >= 0.0 && p[7] && n > 0) {
        int lo = (int)d[5];
        int hi = (int)d[6];
        if (lo < 0) lo = 0;
        if (hi >= n) hi = n - 1;
        if (hi >= lo) {
            double m = out[lo];
            for (int i = lo + 1; i <= hi; ++i)
                if (out[i] > m) m = out[i];
            ((double *)(unsigned long long)p[7])[0] = m;
        }
    }
    return ok;
}

/* Builds blend_profile's shape and BlendedArea's starts/ends/capacity/limits
 * in a single pass. Mirrors the NumPy expressions bit for bit. */
EXPORT int shalou_blend_profile(
    int nshape, const double *low, const double *high,
    double weight, double inclination,
    int ncols, const double *bottom, const double *top,
    int has_lift, double lift_scale, double extra_capacity, const double *extra,
    double base_capacity,
    double closing, double room, double last,
    int has_lip, const double *bank, const double *lip, const double *inner,
    double *out_shape, double *out_starts, double *out_ends, double *out_stats)
{
    if (nshape < 2 || ncols != 2 * nshape - 1) return 0;
    if (!low || !high || !bottom || !top) return 0;
    if (has_lift && !extra) return 0;
    for (int i = 0; i < nshape; ++i) {
        double lo = low[i], hi = high[i];
        double v = lo + (hi - lo) * weight;
        if (inclination != 1.0) v = v * inclination;
        out_shape[i] = v;
    }
    if (closing != 0.0) {
        if (!bank || !inner || (has_lip && !lip)) return 0;
        double room_eff = room > last ? room : last;
        double slope = 0.90 * pow(room_eff, 1.0 / 6.0);
        if (slope > 0.60) slope = 0.60;
        double ratio = room / last;
        int fade = room < last;
        for (int i = 0; i < nshape; ++i) {
            double b = bank[i];
            double target = has_lip ? slope * b + lip[i] : slope * b;
            if (fade) target = inner[i] + (target - inner[i]) * ratio;
            double v = out_shape[i];
            out_shape[i] = closing == 1.0 ? target
                                           : v + closing * (target - v);
        }
    }
    double mn = 0.0, mx = 0.0;
    int first = 1;
    for (int j = 0; j < ncols; ++j) {
        int i = j >> 1;
        double off = (j & 1) ? (out_shape[i] + out_shape[i + 1]) * 0.5
                             : out_shape[i];
        double s = bottom[j] - off;
        double e = top[j] - off;
        if (has_lift) e += lift_scale * extra[j];
        out_starts[j] = s;
        out_ends[j] = e;
        if (first) { mn = s; mx = e; first = 0; }
        else { if (s < mn) mn = s; if (e > mx) mx = e; }
    }
    double cap = base_capacity;
    if (has_lift) cap += lift_scale * extra_capacity;
    out_stats[0] = cap;
    out_stats[1] = mn;
    out_stats[2] = mx;
    return 1;
}

EXPORT int shalou_blend_profile_packed(const double *d, const unsigned long long *p)
{
    return shalou_blend_profile(
        (int)d[0], (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1], d[1], d[2],
        (int)d[3], (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (int)d[4], d[5], d[6],
        (const double *)(unsigned long long)p[4],
        d[7], d[8], d[9], d[10], (int)d[11],
        (const double *)(unsigned long long)p[5],
        (const double *)(unsigned long long)p[6],
        (const double *)(unsigned long long)p[7],
        (double *)(unsigned long long)p[8],
        (double *)(unsigned long long)p[9],
        (double *)(unsigned long long)p[10],
        (double *)(unsigned long long)p[11]);
}

/* In-place stable compaction skipping sorted ascending hits. */
static inline void copy_fwd_doubles(double *dst, const double *src, int n)
{
    int i = 0;
    for (; i + 3 < n; i += 4) {
        dst[i] = src[i];
        dst[i + 1] = src[i + 1];
        dst[i + 2] = src[i + 2];
        dst[i + 3] = src[i + 3];
    }
    for (; i < n; ++i) dst[i] = src[i];
}

EXPORT int shalou_compact_fields(
    int n, int nhits, const int64_t *hits,
    int nfields, const unsigned long long *ptrs)
{
    if (n < 0 || nhits < 0 || nhits > n) return 0;
    for (int i = 1; i < nhits; ++i)
        if (hits[i] <= hits[i - 1]) return 0;
    if (nhits && (hits[0] < 0 || hits[nhits - 1] >= n)) return 0;
    if (nhits == 0) return 1;
    for (int f = 0; f < nfields; ++f) {
        double *a = (double *)ptrs[f];
        int dst = 0, src = 0;
        for (int h = 0; h < nhits; ++h) {
            int hit = (int)hits[h];
            int len = hit - src;
            if (len > 0) {
                if (dst != src)
                    copy_fwd_doubles(a + dst, a + src, len);
                dst += len;
            }
            src = hit + 1;
        }
        int len = n - src;
        if (len > 0 && dst != src)
            copy_fwd_doubles(a + dst, a + src, len);
    }
    return 1;
}

static double interp_sorted(double x, const double *px, const double *py, int n, double inv_step);

/* Credit covered cohorts: keep px/py survivors where py > surface - inset.
 * Compacts all particle fields in place when any are dropped; returns the
 * survivor count, or -1 on unsupported input. */
EXPORT int shalou_settle_cohorts(
    int n, int nx, const double *xs, const double *ys,
    double fallback, double inset,
    const double *px, const double *py,
    int nfields, const unsigned long long *ptrs, int *keep_idx)
{
    if (n <= 0) return n;
    int count = 0;
    double inv_step = 0.0;
    if (nx >= 3 && xs[nx - 1] > xs[0])
        inv_step = (double)(nx - 1) / (xs[nx - 1] - xs[0]);
    for (int i = 0; i < n; ++i) {
        double surface;
        if (nx >= 2) surface = interp_sorted(px[i], xs, ys, nx, inv_step);
        else if (nx == 1) surface = ys[0];
        else surface = fallback;
        if (py[i] > surface - inset) keep_idx[count++] = i;
    }
    if (count == n) return n;
    for (int f = 0; f < nfields; ++f) {
        unsigned long long addr = ptrs[f];
        double *a = (double *)addr;
        for (int k = 0; k < count; ++k) a[k] = a[keep_idx[k]];
    }
    return count;
}

/* Newton inversion for mound_blend.BlendedArea.height_at.
 * Starts from the Python-computed blended low/high inverse height.
 * Returns 1 when converged within 48 iterations, 0 otherwise. */
EXPORT int shalou_blend_height(
    int n, const double *starts, const double *ends, const double *weights,
    double area, double height, double lo, double hi, double tolerance,
    int *out_iter, double *out_height)
{
    if (n <= 0 || starts == 0 || ends == 0 || weights == 0) return 0;
    for (int iteration = 0; iteration < 48; ++iteration) {
        double value = 0.0, slope = 0.0;
        for (int i = 0; i < n; ++i) {
            double h = height < ends[i] ? height : ends[i];
            double d = h - starts[i];
            if (d < 0.0) d = 0.0;
            value += weights[i] * d;
            if (height > starts[i] && height < ends[i]) slope += weights[i];
        }
        if (out_iter) *out_iter = iteration + 1;
        double error = value - area;
        double ae = error < 0.0 ? -error : error;
        if (ae <= tolerance) {
            *out_height = height;
            return 1;
        }
        if (error > 0.0) hi = height;
        else lo = height;
        double candidate = slope > 0.0 ? height - error / slope : 0.5 * (lo + hi);
        height = (candidate > lo && candidate < hi) ? candidate : 0.5 * (lo + hi);
    }
    *out_height = height;
    return 0;
}

/* Mirrors main.py _upper_area inside _upper_solve_level / _upper_level_for. */
static void upper_area(
    double level, double radius, int has_drops, const double *drops,
    int n, const double *floor, const double *roof, const double *weight,
    int nr, const double *rough, int nwalls, const double *walls,
    double *out_area, double *out_deriv)
{
    double env = 0.0;
    if (radius > 0.0) {
        double q = level / (2.0 * radius);
        if (q < 0.0) q = 0.0;
        else if (q > 1.0) q = 1.0;
        env = smoothstep(0.0, 0.015, q) * (1.0 - smoothstep(0.97, 1.0, q));
    }
    double area = 0.0, deriv = 0.0;
    for (int i = 0; i < n; ++i) {
        double y = level - (has_drops ? drops[i] : 0.0);
        if (i < nr && i < nwalls) y += rough[i] * env * walls[i];
        if (y <= floor[i]) continue;
        if (y >= roof[i]) area += (roof[i] - floor[i]) * weight[i];
        else {
            area += (y - floor[i]) * weight[i];
            deriv += weight[i];
        }
    }
    *out_area = area;
    *out_deriv = deriv;
}

/* Solves the upper funnel level exactly like _upper_solve_level with the flat
 * target area computed inside.  Returns 1 on success, 0 on unsupported input. */
EXPORT int shalou_upper_level(
    double radius, double upper_height, double d, double b,
    int has_guess, double guess,
    int n, const double *dx, const double *floor, const double *roof,
    const double *weight,
    int nr, const double *rough, int nwalls, const double *walls,
    int *out_iter, double *out_val)
{
    if (n <= 0 || n > 260 || dx == 0 || floor == 0 || roof == 0 || weight == 0)
        return 0;
    if (nr > 0 && rough == 0) return 0;
    if (nwalls < n && nr > 0) return 0;
    if (d <= 0.0 || upper_height <= 0.0) {
        *out_val = upper_height;
        return 1;
    }
    double drops[260];
    int has_drops = (d > 0.0 && b > 1e-6);
    if (has_drops) {
        for (int i = 0; i < n; ++i) {
            double q = dx[i] / b;
            double u = 1.0 - q * q;
            drops[i] = u > 0.0 ? d * u : 0.0;
        }
    }
    double target = 0.0, deriv = 0.0;
    upper_area(upper_height, radius, 0, 0, n, floor, roof, weight,
               nr, rough, nwalls, walls, &target, &deriv);
    double lo = 0.0, hi = upper_height + d + 1.0;
    double a;
    if (has_guess && lo < guess && guess < hi) a = guess;
    else {
        a = 0.5 * (lo + hi);
        if (a < lo) a = lo;
        if (a > hi) a = hi;
    }
    double tol = target * 1e-6;
    if (tol < 1e-6) tol = 1e-6;
    int iter = 0;
    for (int k = 0; k < 4; ++k) {
        double area = 0.0;
        upper_area(a, radius, has_drops, drops, n, floor, roof, weight,
                   nr, rough, nwalls, walls, &area, &deriv);
        ++iter;
        double diff = area - target;
        if (diff < 0.0) diff = -diff;
        if (diff <= tol) {
            if (out_iter) *out_iter = iter;
            *out_val = a;
            return 1;
        }
        if (area < target) lo = a; else hi = a;
        int has_next = deriv > 0.0;
        double nxt = has_next ? a + (target - area) / deriv : 0.0;
        a = (has_next && lo < nxt && nxt < hi) ? nxt : 0.5 * (lo + hi);
    }
    for (int k = 0; k < 16; ++k) {
        a = 0.5 * (lo + hi);
        double area = 0.0;
        upper_area(a, radius, has_drops, drops, n, floor, roof, weight,
                   nr, rough, nwalls, walls, &area, &deriv);
        ++iter;
        double diff = area - target;
        if (diff < 0.0) diff = -diff;
        if (diff <= tol) {
            if (out_iter) *out_iter = iter;
            *out_val = a;
            return 1;
        }
        if (area < target) lo = a; else hi = a;
    }
    if (out_iter) *out_iter = iter;
    *out_val = 0.5 * (lo + hi);
    return 1;
}

/* Fill every CHUNK of splash bounds (float32 x0,y0,x1,y1) from float64 arrays,
 * using a table of uint64 data pointers. Mirrors SplashBatch.update_arrays. */
EXPORT int shalou_splash_bounds_all(
    int count, const double *xs, const double *ys, const double *hws,
    const double *hhs, int chunk, const unsigned long long *ptrs, int nptrs)
{
    if (count < 0 || chunk <= 0) return 0;
    int chunks = (count + chunk - 1) / chunk;
    if (chunks > nptrs) return 0;
    for (int c = 0; c < chunks; ++c) {
        int start = c * chunk;
        int n = count - start;
        if (n > chunk) n = chunk;
        unsigned long long addr = ptrs[c];
        float *data = (float *)addr;
        for (int i = 0; i < n; ++i) {
            int k = start + i;
            double x = xs[k], y = ys[k], hw = hws[k], hh = hhs[k];
            float *p = data + i * 4;
            p[0] = (float)(x - hw);
            p[1] = (float)(y - hh);
            p[2] = (float)(x + hw);
            p[3] = (float)(y + hh);
        }
    }
    return 1;
}

static double interp_sorted(double x, const double *px, const double *py, int n, double inv_step)
{
    if (x < px[0]) return py[0];
    if (x > px[n - 1]) return py[n - 1];
    int lo = 0;
    if (inv_step > 0.0) {
        int q = (int)((x - px[0]) * inv_step);
        if (q < 0) q = 0;
        else if (q > n - 2) q = n - 2;
        lo = q;
        while (lo + 1 < n && px[lo + 1] <= x) ++lo;
        while (lo > 0 && px[lo] > x) --lo;
    } else {
        int hi = n;
        while (lo + 1 < hi) {
            int mid = (lo + hi) >> 1;
            if (px[mid] <= x) lo = mid;
            else hi = mid;
        }
    }
    if (lo == n - 1 || x == px[lo]) return py[lo];
    double slope = (py[lo + 1] - py[lo]) / (px[lo + 1] - px[lo]);
    return py[lo] + (x - px[lo]) * slope;
}

/* Mirrors main.py _project_stream_contact numpy branch: copy py to out and
 * push touched particles onto the mound surface (np.interp against curve xs/ys).
 * Returns the number of touched particles. */
EXPORT int shalou_project_contact(
    int n, const double *px, const double *py,
    int nx, const double *xs, const double *ys,
    double ceiling, double band, double overlap, double *out)
{
    int touched = 0;
    if (n <= 0) return 0;
    if (nx < 2) {
        for (int i = 0; i < n; ++i) out[i] = py[i];
        return 0;
    }
    double inv_step = 0.0;
    if (nx >= 3 && xs[nx - 1] > xs[0])
        inv_step = (double)(nx - 1) / (xs[nx - 1] - xs[0]);
    for (int i = 0; i < n; ++i) {
        double y = py[i];
        out[i] = y;
        if (y <= ceiling) {
            double surface = interp_sorted(px[i], xs, ys, nx, inv_step);
            double gap = y - surface;
            if (gap > 0.0 && gap <= band) {
                out[i] = surface - overlap;
                ++touched;
            }
        }
    }
    return touched;
}

/* Packs non-range grains into the fixed-grid batch texture rows, matching
 * FixedGpuStream.update's numpy writes (float64 math, float32 storage). */
EXPORT int shalou_pack_grains(
    int n, const double *gx, const double *gd, const double *gr,
    const double *gt, const double *gs, int has_stretch,
    double cx, double outlet, double scale,
    int nsx, const double *sx, const double *sy,
    float *data, int rows)
{
    if (n < 0 || rows < n || nsx < 2) return 0;
    if (n > 0 && (!gx || !gd || !gr || !gt || (has_stretch && !gs)
                  || !sx || !sy || !data))
        return 0;
    double inv_step = 0.0;
    if (nsx >= 3 && sx[nsx - 1] > sx[0])
        inv_step = (double)(nsx - 1) / (sx[nsx - 1] - sx[0]);
    for (int i = 0; i < n; ++i) {
        double r = scale * (gr[i] + 0.45);
        if (r < 1.05) r = 1.05;
        float rx = (float)r;
        double st = has_stretch ? gs[i] : 1.0;
        float ry = (float)((double)rx * st);
        float px = (float)(cx + scale * gx[i]);
        float py = (float)(outlet - scale * gd[i]);
        float *p = data + i * 8;
        p[0] = (float)((double)px - (double)rx);
        p[1] = (float)((double)py - (double)ry);
        p[2] = (float)((double)px + (double)rx);
        p[3] = (float)((double)py + (double)ry);
        p[4] = (float)gt[i];
        double syv = interp_sorted((double)px, sx, sy, nsx, inv_step);
        p[5] = (float)syv;
        p[6] = (float)gd[i];
    }
    return 1;
}

static double shoulder_value(double x, double width,
                             const double *xs, const double *vals, int n)
{
    if (x < 0.0) x = -x;
    if (x >= width || n < 2) return 0.0;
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

static void contact_geom(double dx, double r, double r2, int nshape,
                         const double *shape, int has_lift, double lift_scale,
                         double sh_width, const double *sh_xs,
                         const double *sh_vals, int nsh,
                         double *floor_out, double *roof_out, double *off_out)
{
    double x = dx > -r ? dx : -r;
    if (x > r) x = r;
    double d2 = r2 - x * x;
    double half = d2 > 0.0 ? sqrt(d2) : 0.0;
    double sn = (double)(nshape - 1);
    double z = (dx + r) / (2.0 * r) * sn;
    double off;
    if (z <= 0.0) off = shape[0];
    else if (z >= sn) off = shape[nshape - 1];
    else {
        int i = (int)z;
        off = shape[i] + (shape[i + 1] - shape[i]) * (z - i);
    }
    double roof = r + half;
    if (has_lift)
        roof += lift_scale * shoulder_value(x, sh_width, sh_xs, sh_vals, nsh);
    *floor_out = r - half;
    *roof_out = roof;
    *off_out = off;
}

EXPORT int shalou_contact_quads(
    int has_lift, double lift_scale, double sh_width, int nsh,
    const double *sh_xs, const double *sh_vals,
    int nshape, const double *shape,
    double radius, double apex, double half, double height, double outlet,
    double cx, double bottom, double diameter, double uv_height,
    int material, float *data, int nquads)
{
    if (nshape < 2 || nquads < 8) return 0;
    if (!shape || !data) return 0;
    if (has_lift && (!sh_xs || !sh_vals || nsh < 2)) return 0;
    double xs[9], ys[9], caps[9];
    int free[9];
    double r2 = radius * radius;
    for (int i = 0; i < 9; ++i) {
        double dx = half * (i / 4.0 - 1.0);
        double floor = 0.0, roof = 0.0, off = 0.0;
        contact_geom(dx, radius, r2, nshape, shape, has_lift, lift_scale,
                     sh_width, sh_xs, sh_vals, nsh, &floor, &roof, &off);
        double p = apex + off;
        double y_col = p < floor ? floor : (p > roof ? roof : p);
        int is_free = floor < p && p < roof;
        double thick = y_col - floor;
        double y = bottom + y_col;
        double q = dx / half;
        double weight = 1.0 - q * q;
        double cap_inner = y + height * weight * weight;
        xs[i] = cx + dx;
        ys[i] = y - 0.15;
        caps[i] = outlet < cap_inner ? outlet : cap_inner;
        free[i] = is_free && thick > 0.5;
    }
    for (int i = 0; i < 8; ++i) {
        float *v = data + i * 16;
        double x0 = xs[i], y0 = ys[i], t0 = caps[i];
        double x1 = xs[i + 1], y1 = ys[i + 1], t1 = caps[i + 1];
        if (!(free[i] && free[i + 1] && t0 > y0 && t1 > y1)) {
            v[0] = v[1] = v[4] = v[5] = 0.f;
            v[8] = v[9] = v[12] = v[13] = 0.f;
            continue;
        }
        v[0] = (float)x0; v[1] = (float)y0;
        v[4] = (float)x1; v[5] = (float)y1;
        v[8] = (float)x1; v[9] = (float)t1;
        v[12] = (float)x0; v[13] = (float)t0;
        if (material) {
            double u0 = 0.5 + (x0 - cx) / diameter;
            double u1 = 0.5 + (x1 - cx) / diameter;
            v[2] = (float)u0; v[3] = (float)((y0 - bottom) / uv_height);
            v[6] = (float)u1; v[7] = (float)((y1 - bottom) / uv_height);
            v[10] = (float)u1; v[11] = (float)((t1 - bottom) / uv_height);
            v[14] = (float)u0; v[15] = (float)((t0 - bottom) / uv_height);
        }
    }
    return 1;
}

static inline double core_width_ratio(double z)
{
    if (z < 0.0) z = 0.0;
    double v = 88.0 / sqrt(88.0 * 88.0 + 2.0 * 380.0 * z);
    return 0.64 + 0.36 * pow(v, 0.58);
}

/* Cached-birth sampling core: mirrors b13_stream.sample_grains' cached branch
 * (window.read fields already filtered by birth/allowed/depth). Returns the
 * kept count or -1 on unsupported input. */
EXPORT int shalou_sample_grains_core(
    int nwin,
    const long long * restrict serial, const long long * restrict ids,
    const double * restrict birth,
    const double * restrict lane_in, const double * restrict factor,
    const double * restrict packed,
    const unsigned char * restrict allowed, const double * restrict narrow,
    const double * restrict waves,
    double time, double half, double grain_scale, double limit,
    double inlet_lift, double t_scale, double v0, double gravity,
    double packing_start, double release_speed,
    const double * restrict lip_shift, const double * restrict fringe_amp,
    const double * restrict fringe_wobble, const double * restrict tones,
    const double * restrict radii,
    long long * restrict out_serial, double * restrict out_x,
    double * restrict out_depth,
    double * restrict out_size, double * restrict out_tone,
    double * restrict out_stretch)
{
    if (nwin < 0) return -1;
    if (nwin > 0 && (!serial || !ids || !birth || !lane_in || !factor
                     || !packed || !allowed || !narrow || !waves
                     || !lip_shift || !fringe_amp || !fringe_wobble
                     || !tones || !radii || !out_serial || !out_x
                     || !out_depth || !out_size || !out_tone || !out_stretch))
        return -1;
    int k = 0;
    for (int i = 0; i < nwin; ++i) {
        if (!allowed[i]) continue;
        double b = birth[i];
        if (!(b <= time)) continue;
        double age = time - b;
        double eff = age * factor[i];
        double ta = eff > 0.0 ? eff : 0.0;
        double depth = ta * (v0 + 0.5 * gravity * ta) - inlet_lift;
        if (time > packing_start) depth += age * packed[i];
        if (!(depth > -1.8 * grain_scale && depth <= limit)) continue;
        double released = depth > 0.0 ? depth : 0.0;
        double w_core = core_width_ratio(released);
        double den_lip = 2.6 * half;
        if (den_lip < 12.0) den_lip = 12.0;
        double lip_blend = exp(-released / den_lip);
        long long id = ids[i];
        if (id < 0 || id >= 16384) return -1;
        double eff_lane = lane_in[i] + lip_shift[id] * lip_blend;
        double den_env = 1.4 * half;
        if (den_env < 8.0) den_env = 8.0;
        double rel_env = 1.0 - exp(-released / den_env);
        double tail_narrow = narrow[i];
        double side_wave = waves[i];
        double usable_half = half - 0.32 * grain_scale;
        if (usable_half < 0.65 * grain_scale) usable_half = 0.65 * grain_scale;
        double core_half = usable_half * w_core * tail_narrow;
        double ae = eff_lane < 0.0 ? -eff_lane : eff_lane;
        double shoulder = ae * (1.0 - 0.60 * (ae * ae));
        double eff2 = eff_lane + .92 * rel_env * eff_lane
                      * (1.0 - (eff_lane < 0.0 ? -eff_lane : eff_lane))
                      * side_wave;
        double x = eff2 * core_half
                   * (1.0 + 0.52 * rel_env * shoulder * side_wave);
        double den_spread = 2.0 * half + 26.0;
        double spread_grow = 1.0 - exp(-released / den_spread);
        double spread_span = (0.088 * half + 1.65 * grain_scale)
                             * spread_grow * tail_narrow
                             * (1.0 - 0.90 * side_wave);
        x += fringe_amp[id] * spread_span
             + fringe_wobble[id] * (0.42 * grain_scale * spread_grow * tail_narrow);
        double inst = (v0 + gravity * (eff > 0.0 ? eff : 0.0)) / t_scale;
        if (time > packing_start) inst += packed[i] / t_scale;
        double stretch = 1.0 + 0.00065 * (inst - release_speed);
        if (stretch < 1.0) stretch = 1.0;
        else if (stretch > 1.32) stretch = 1.32;
        out_serial[k] = serial[i];
        out_x[k] = x;
        out_depth[k] = depth;
        out_size[k] = radii[id] * grain_scale;
        out_tone[k] = tones[id];
        out_stretch[k] = stretch;
        ++k;
    }
    return k;
}

static long long rint_half_even(double x)
{
    if (x < 0.0) return -rint_half_even(-x);
    long long i = (long long)x;
    double d = x - (double)i;
    if (d > 0.5) ++i;
    else if (d == 0.5 && (i & 1)) ++i;
    return i;
}

static long long tail_count(double vol, double ar, double tip,
                            double half, double gs2)
{
    double a = 0.90 * (1.0 - ar);
    double pitch = ((1.0 + a) * half) * gs2;
    double q = vol / pitch;
    if (!(q > 0.0)) return 1;
    if (q > 1.e15) return -1;
    long long c = (long long)q;
    if ((double)c < q) ++c;
    return c < 1 ? 1 : c;
}

/* Tail packet expansion: mirrors _tail_packet_grains NumPy arithmetic for the
 * surviving dense packets and, when do_combine != 0, exchanges the base grain
 * array exactly like the Python combine() masks. Returns 0 on success, 1 when
 * capacity was too small (*out_needed set), -1 on unsupported input. */
EXPORT int shalou_tail_packet(
    int n,
    const double *birth, const double *material,
    const double *px, const double *py, const double *pmass,
    const double *pquiet,
    double outlet, double cx, double scale, double vol_scale, double tip,
    double half, double half_sq, double grain_scale, double gs2,
    long long seed,
    const double *mat_offsets, const double *mat_lanes,
    const double *mat_tones, const double *mat_radii,
    const double *mat_archu,
    double combine_mix, int do_combine,
    int base_len, const long long *base_serial, const double *base_x,
    const double *base_depth, const double *base_radius,
    const double *base_tone, const double *base_stretch,
    int capacity, int *out_needed,
    long long *out_serial, double *out_x, double *out_z,
    double *out_radius, double *out_tone, double *out_stretch)
{
    if (n < 0 || base_len < 0) return -1;
    if (n > 0 && (!birth || !material || !px || !py || !pmass || !pquiet
                  || !mat_offsets || !mat_lanes || !mat_tones
                  || !mat_radii || !mat_archu || !out_serial || !out_x
                  || !out_z || !out_radius || !out_tone || !out_stretch))
        return -1;
    if (do_combine && base_len > 0 && (!base_serial || !base_x || !base_depth
                                       || !base_radius || !base_tone
                                       || !base_stretch))
        return -1;
    const long long MASK = 16383;
    long long seed_mask = seed & MASK;
    /* First pass: required output length. */
    long long needed = 0;
    if (do_combine) {
        for (int j = 0; j < base_len; ++j) {
            long long sidx = base_serial[j] & MASK;
            if (mat_offsets[sidx] < combine_mix) ++needed;
        }
    }
    for (int i = 0; i < n; ++i) {
        double vol = pmass[i] * vol_scale;
        double ar = material[i] / tip;
        if (ar < 0.0) ar = 0.0;
        else if (ar > 1.0) ar = 1.0;
        long long cnt = tail_count(vol, ar, tip, half, gs2);
        if (cnt < 0) return -1;
        if (!do_combine) {
            needed += cnt;
            continue;
        }
        long long key = rint_half_even(birth[i] * 1.e6) * 2
                        + (pquiet[i] == 2.0 ? 1 : 0);
        long long key_m = key & MASK;
        for (long long rank = 0; rank < cnt; ++rank) {
            long long serial = key * 16384 + rank;
            long long id = ((serial & MASK) * 5381 + key_m * 1367
                            + seed_mask) & MASK;
            if (mat_archu[id] >= combine_mix) ++needed;
        }
    }
    if (needed > 2147483640LL) return -1;
    if (needed > (long long)capacity) {
        if (out_needed) *out_needed = (int)needed;
        return 1;
    }
    /* Second pass: fill output arrays. */
    int k = 0;
    if (do_combine) {
        for (int j = 0; j < base_len; ++j) {
            long long sidx = base_serial[j] & MASK;
            if (!(mat_offsets[sidx] < combine_mix)) continue;
            out_serial[k] = base_serial[j];
            out_x[k] = base_x[j];
            out_z[k] = base_depth[j];
            out_radius[k] = base_radius[j];
            out_tone[k] = base_tone[j];
            out_stretch[k] = base_stretch[j];
            ++k;
        }
    }
    for (int i = 0; i < n; ++i) {
        double vol = pmass[i] * vol_scale;
        double ar = material[i] / tip;
        if (ar < 0.0) ar = 0.0;
        else if (ar > 1.0) ar = 1.0;
        long long cnt = tail_count(vol, ar, tip, half, gs2);
        if (cnt < 0) return -1;
        long long key = rint_half_even(birth[i] * 1.e6) * 2
                        + (pquiet[i] == 2.0 ? 1 : 0);
        long long key_m = key & MASK;
        double dep = (outlet - py[i]) / scale;
        double lat = (px[i] - cx) / scale;
        double max_occ = ar > 0.08 ? ar : 0.08;
        double thickness = vol / (half_sq * max_occ);
        double inner = 0.75 * thickness + 0.6;
        if (inner > 8.0) inner = 8.0;
        double outer = 0.8 * material[i];
        double span = outer < inner ? outer : inner;
        for (long long rank = 0; rank < cnt; ++rank) {
            long long serial = key * 16384 + rank;
            long long id = ((serial & MASK) * 5381 + key_m * 1367
                            + seed_mask) & MASK;
            if (do_combine && !(mat_archu[id] >= combine_mix)) continue;
            int primary = rank == 0;
            double dy = (2.0 * mat_offsets[id] - 1.0) * span;
            double z = dep + (primary ? 0.0 : (-0.85 * dep > dy ? -0.85 * dep : dy));
            double width = half * core_width_ratio(z)
                           * sqrt(0.18 + 0.82 * ar);
            double x = primary ? lat : width * mat_lanes[id] + 0.10 * lat;
            out_serial[k] = serial;
            out_x[k] = x;
            out_z[k] = z;
            out_radius[k] = mat_radii[id] * grain_scale;
            out_tone[k] = mat_tones[id];
            out_stretch[k] = 1.0;
            ++k;
        }
    }
    if (out_needed) *out_needed = k;
    return 0;
}

/* Frame interpolation for _upper_rough_now (per-entry exact order). */
EXPORT int shalou_rough_blend(int nf, int n, double phase,
                              const double *frames, double *out)
{
    if (nf < 1 || n < 1 || frames == 0 || out == 0) return 0;
    int ki = (int)phase;
    int k = ki % nf;
    if (k < 0) k += nf;
    double f = phase - (double)ki;
    int k1 = (k + 1) % nf;
    const double *a = frames + (long long)k * n;
    const double *b = frames + (long long)k1 * n;
    for (int i = 0; i < n; ++i)
        out[i] = a[i] + (b[i] - a[i]) * f;
    return 1;
}

EXPORT int shalou_rough_blend_peak(int nf, int n, double phase,
                                   const double *frames, double *out, double *peak)
{
    if (nf < 1 || n < 1 || frames == 0 || out == 0 || peak == 0) return 0;
    int ki = (int)phase;
    int k = ki % nf;
    if (k < 0) k += nf;
    double f = phase - (double)ki;
    int k1 = (k + 1) % nf;
    const double *a = frames + (long long)k * n;
    const double *b = frames + (long long)k1 * n;
    double mx = 0.0;
    for (int i = 0; i < n; ++i) {
        double v = a[i] + (b[i] - a[i]) * f;
        out[i] = v;
        if (i == 0 || v > mx) mx = v;
    }
    *peak = mx;
    return 1;
}

/* Packed-argument entry for upper_level: d[0..8] scalars, p[0..7] pointers. */
EXPORT int shalou_upper_level_packed(const double *d, const unsigned long long *p)
{
    return shalou_upper_level(
        d[0], d[1], d[2], d[3], (int)d[4], d[5], (int)d[6],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (int)d[7],
        (const double *)(unsigned long long)p[4],
        (int)d[8],
        (const double *)(unsigned long long)p[5],
        (int *)(unsigned long long)p[6],
        (double *)(unsigned long long)p[7]);
}

/* Frame height_at(area): low/high exact table inverse + blended Newton. */
static double mound_area_inv(double area, const double *heights,
                             const double *areas, int n, double cap)
{
    if (area <= 0.0) return heights[0];
    if (area >= cap) return heights[n - 1];
    int lo = 0, hi = n;
    while (lo < hi) {
        int mid = (lo + hi) >> 1;
        if (area < areas[mid]) hi = mid;
        else lo = mid + 1;
    }
    int i = lo - 1;
    if (i < 0) i = 0;
    if (i > n - 2) i = n - 2;
    double f = (area - areas[i]) / (areas[i + 1] - areas[i]);
    return heights[i] + f * (heights[i + 1] - heights[i]);
}

EXPORT int shalou_blend_apex(
    double area, double weight, double capacity, double minimum, double maximum,
    double tolerance,
    int nlow, const double *lh, const double *la, double lcap,
    int nhigh, const double *hh, const double *ha, double hcap,
    int n, const double *starts, const double *ends, const double *weights,
    double *out_height, int *out_iter)
{
    if (area <= 0.0) { *out_height = minimum; *out_iter = 0; return 1; }
    if (area >= capacity) { *out_height = maximum; *out_iter = 0; return 1; }
    double a = mound_area_inv(area, lh, la, nlow, lcap);
    double b = mound_area_inv(area, hh, ha, nhigh, hcap);
    double height = a + (b - a) * weight;
    double lo = minimum, hi = maximum;
    for (int iteration = 0; iteration < 48; ++iteration) {
        double value = 0.0, slope = 0.0;
        for (int i = 0; i < n; ++i) {
            double h = height < ends[i] ? height : ends[i];
            double d = h - starts[i];
            if (d < 0.0) d = 0.0;
            value += weights[i] * d;
            if (height > starts[i] && height < ends[i]) slope += weights[i];
        }
        double error = value - area;
        double ae = error < 0.0 ? -error : error;
        if (ae <= tolerance) { *out_height = height; *out_iter = iteration + 1; return 1; }
        if (error > 0.0) hi = height; else lo = height;
        double candidate = slope > 0.0 ? height - error / slope : 0.5 * (lo + hi);
        height = (candidate > lo && candidate < hi) ? candidate : 0.5 * (lo + hi);
    }
    *out_height = height;
    *out_iter = 48;
    return 0;
}

EXPORT int shalou_blend_apex_packed(const double *d, const unsigned long long *p)
{
    return shalou_blend_apex(
        d[0], d[1], d[2], d[3], d[4], d[5],
        (int)d[6], (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1], d[8],
        (int)d[7], (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3], d[9],
        (int)d[10], (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        (const double *)(unsigned long long)p[6],
        (double *)(unsigned long long)p[7],
        (int *)(unsigned long long)p[8]);
}


/* Fused post-physics settle frame: solve blended apex for `landed`,
 * sample the contact curve into ys, then settle/compact particles. */
EXPORT int shalou_settle_frame(
    int n, int curve_n, double landed, int add_offset,
    double weight, double capacity, double minimum, double maximum,
    double tolerance, double lcap, double hcap,
    int nshape, int ncols, int nlow, const double *lh, const double *la,
    int nhigh, const double *hh, const double *ha,
    const double *shape,
    const int64_t *left, const int64_t *right, const double *t,
    const double *floor, const double *roof,
    const double *starts_a, const double *ends_a, const double *weights_a,
    const double *xs, double *ys,
    double offset, double inset, double fallback,
    int nfields, const unsigned long long *fptrs,
    const double *px, const double *py,
    int *keep_idx, double *stats)
{
    if (nshape < 2 || curve_n <= 0 || n <= 0) return -1;
    double apex;
    if (landed <= 0.0) {
        apex = 0.0;
    } else {
        double eff = landed > 1.0 ? 1.0 : landed;
        double area = eff * capacity;
        int it = 0;
        if (!shalou_blend_apex(area, weight, capacity, minimum, maximum,
                               tolerance, nlow, lh, la, lcap,
                               nhigh, hh, ha, hcap, ncols,
                               starts_a, ends_a, weights_a,
                               &apex, &it))
            return -1;
    }
    if (!sample_heights_impl(nshape, shape, apex, curve_n,
                             left, right, t, floor, roof,
                             ys, offset, add_offset, 0))
        return -1;
    stats[0] = apex;
    return shalou_settle_cohorts(n, curve_n, xs, ys, fallback, inset,
                                 px, py, nfields, fptrs, keep_idx);
}

/* Packed entry: d[0..18] scalars, p[0..19] pointers. */
EXPORT int shalou_settle_frame_packed(const double *d,
                                      const unsigned long long *p)
{
    return shalou_settle_frame(
        (int)d[0], (int)d[1], d[2], (int)d[3],
        d[4], d[5], d[6], d[7], d[8], d[9], d[10],
        (int)d[11], (int)d[12], (int)d[13],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (int)d[14],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const int64_t *)(unsigned long long)p[5],
        (const int64_t *)(unsigned long long)p[6],
        (const double *)(unsigned long long)p[7],
        (const double *)(unsigned long long)p[8],
        (const double *)(unsigned long long)p[9],
        (const double *)(unsigned long long)p[10],
        (const double *)(unsigned long long)p[11],
        (const double *)(unsigned long long)p[12],
        (const double *)(unsigned long long)p[13],
        (double *)(unsigned long long)p[14],
        d[15], d[16], d[17],
        (int)d[18], (const unsigned long long *)(unsigned long long)p[15],
        (const double *)(unsigned long long)p[16],
        (const double *)(unsigned long long)p[17],
        (int *)(unsigned long long)p[18],
        (double *)(unsigned long long)p[19]);
}


/* Two-argument packed entry: d[0..15] scalars, p[0..3] pointers. */
EXPORT int shalou_contact_quads_packed(const double *d,
                                       const unsigned long long *p)
{
    return shalou_contact_quads(
        (int)d[0], d[1], d[2], (int)d[3],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (int)d[4],
        (const double *)(unsigned long long)p[2],
        d[5], d[6], d[7], d[8], d[9], d[10], d[11], d[12], d[13],
        (int)d[14], (float *)(unsigned long long)p[3], (int)d[15]);
}

/* Two-argument packed entry: d[0..4] scalars, p[0..5] pointers. */
EXPORT int shalou_settle_cohorts_packed(const double *d,
                                        const unsigned long long *p)
{
    return shalou_settle_cohorts(
        (int)d[0], (int)d[1],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        d[2], d[3],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (int)d[4],
        (const unsigned long long *)(unsigned long long)p[4],
        (int *)(unsigned long long)p[5]);
}

/* Two-argument packed entry: d[0..2] scalars, p[0..2] pointers. */
EXPORT int shalou_rough_blend_peak_packed(const double *d,
                                          const unsigned long long *p)
{
    return shalou_rough_blend_peak(
        (int)d[0], (int)d[1], d[2],
        (const double *)(unsigned long long)p[0],
        (double *)(unsigned long long)p[1],
        (double *)(unsigned long long)p[2]);
}
