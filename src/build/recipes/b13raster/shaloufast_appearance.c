/* Native splash appearance kernel; accepts the raw float32 carve vertex buffer
 * and builds the drawn-height polyline internally (same contract as
 * splash_native.appearance + splash.c splash_appearance). */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef unsigned char uint8_t;

#if defined(__GNUC__) || defined(__clang__)
#define AF_INLINE static inline __attribute__((always_inline))
#else
#define AF_INLINE static inline
#endif

extern double fabs(double);
extern double floor(double);
extern double nearbyint(double);

#define HD_BINS 512

typedef struct {
    const float *points;
    int npts;
    int use;
    double x0;
    double scale;
    int buckets[HD_BINS];
    double slopes[1024];
    double vmin;
    double vmax;
} HeightSurface;

static inline double a_clamp(double x, double lo, double hi)
{
    return x < lo ? lo : x > hi ? hi : x;
}
static inline double a_fmax(double a, double b) { return a > b ? a : b; }
static inline double a_fmin(double a, double b) { return a < b ? a : b; }

static void height_surface_build(HeightSurface *hs, const float *points, int npts)
{
    hs->points = points;
    hs->npts = npts;
    hs->use = 0;
    double vmin = points[1], vmax = points[1];
    for (int i = 1; i < npts; ++i) {
        double py = (double)points[2 * i + 1];
        if (py < vmin) vmin = py;
        if (py > vmax) vmax = py;
    }
    hs->vmin = vmin;
    hs->vmax = vmax;
    if (npts < 2) return;
    double x0 = points[0], x1 = points[2 * (npts - 1)];
    if (!(x1 > x0)) return;
    double scale = (double)HD_BINS / (x1 - x0);
    int idx = 0;
    for (int b = 0; b < HD_BINS; ++b) {
        double left = x0 + (double)b / scale;
        while (idx + 1 < npts && (double)points[2 * (idx + 1)] < left) ++idx;
        hs->buckets[b] = idx;
    }
    for (int i = 0; i + 1 < npts; ++i) {
        const float *p0 = points + 2 * i;
        hs->slopes[i] = ((double)p0[3] - (double)p0[1])
                      / ((double)p0[2] - (double)p0[0]);
    }
    hs->x0 = x0;
    hs->scale = scale;
    hs->use = 1;
}

AF_INLINE float drawn_height(const HeightSurface *hs, double x)
{
    const float *points = hs->points;
    int size = hs->npts;
    if (x < points[0]) return points[1];
    int lo = 0;
    if (hs->use) {
        double bx = (x - hs->x0) * hs->scale;
        int b;
        if (!(bx > 0.0)) b = 0;
        else if (bx >= (double)(HD_BINS - 1)) b = HD_BINS - 1;
        else b = (int)bx;
        lo = hs->buckets[b];
        while (lo + 1 < size && (double)points[2 * (lo + 1)] <= x) ++lo;
    } else {
        int hi = size;
        while (lo + 1 < hi) {
            int mid = (lo + hi) / 2;
            if (points[2 * mid] <= x) lo = mid;
            else hi = mid;
        }
    }
    const float *p = points + 2 * lo;
    if (lo == size - 1 || x == p[0]) return p[1];
    double slope = hs->slopes[lo];
    return (float)(p[1] + slope * (x - p[0]));
}

AF_INLINE void appearance_one(
    int i, double x, double y, double w, double h,
    const double * restrict vx, const double * restrict vy,
    const double * restrict rest, const double * restrict still,
    const double * restrict seeds,
    const double * restrict half_height,
    const HeightSurface * restrict surface_hs,
    const double * restrict palette,
    double strength, double center, double half, double contact,
    int skip_hidden_color, const uint8_t * restrict zero_rgb,
    double * restrict out_hw, double * restrict out_hh,
    uint8_t * restrict out_rgba)
{
    const double *light = palette + 3;
    double top = y + h;
    double surface = 0.0;
    int visible;
    if (top >= surface_hs->vmax) {
        visible = 1;
    } else if (top < surface_hs->vmin) {
        visible = 0;
        if (skip_hidden_color) {
            *out_hw = 0.;
            *out_hh = 0.;
            out_rgba[0] = 0;
            out_rgba[1] = 0;
            out_rgba[2] = 0;
            out_rgba[3] = 0;
            return;
        }
        surface = drawn_height(surface_hs, x);
    } else {
        surface = drawn_height(surface_hs, x);
        visible = top >= surface || top >= drawn_height(surface_hs, x - w)
                                    || top >= drawn_height(surface_hs, x + w);
    }
    *out_hw = visible ? w : 0.;
    *out_hh = visible ? h : 0.;
    if (!visible && skip_hidden_color) {
        out_rgba[0] = 0;
        out_rgba[1] = 0;
        out_rgba[2] = 0;
        out_rgba[3] = 0;
        return;
    }
    double ri = rest[i], si = still[i];
    if (ri > 0. || si > 0.) {
        double seed = seeds[i] * 997.;
        seed -= floor(seed);
        double detail = (seed - .5) * .048 * strength;
        if (ri > 0. && si <= 0.) {
            double speed = fabs(vx[i]);
            if (speed > 5.) {
                double glint = seed - .40;
                double energy = a_fmin(1., (speed - 5.) / 34.);
                for (int k = 0; k < 3; ++k) {
                    double rgb = a_clamp(palette[k] + detail, 0., 1.);
                    if (glint >= 0.) {
                        double lift = energy * (.38 + .68 * glint);
                        rgb = rgb + (light[k] - rgb) * lift + .072 * energy * glint;
                    } else {
                        rgb -= energy * (-glint) * .40;
                    }
                    rgb = a_clamp(rgb, 0., 1.);
                    double value = light[k] + (rgb - light[k]) * 1.0;
                    out_rgba[k] = (uint8_t)nearbyint(a_clamp(value, 0., 1.) * 255.);
                }
                out_rgba[3] = 255;
                return;
            }
        }
        for (int k = 0; k < 3; ++k) {
            double rgb = a_clamp(palette[k] + detail, 0., 1.);
            double value = light[k] + (rgb - light[k]) * 1.0;
            out_rgba[k] = (uint8_t)nearbyint(a_clamp(value, 0., 1.) * 255.);
        }
        out_rgba[3] = 255;
        return;
    }
    if (top >= surface_hs->vmax)
        surface = drawn_height(surface_hs, x);
    double gap = a_fmax(0., y - surface), radius = a_fmax(1., half_height[i]);
    double t = a_clamp(gap / (2. * radius), 0., 1.);
    double blend = vy[i] <= 0. ? 1. - t * t * (3. - 2. * t) : 0.;
    if (contact > 0.) {
        double radial = a_clamp((half - fabs(x - center)) / a_fmax(1., .25 * half), 0., 1.);
        double vertical = a_fmax(0., 1. - gap / (3. * radius));
        blend = a_fmax(blend, contact * radial * vertical);
    }
    if (blend == 0.0) {
        out_rgba[0] = zero_rgb[0];
        out_rgba[1] = zero_rgb[1];
        out_rgba[2] = zero_rgb[2];
        out_rgba[3] = 255;
        return;
    }
    double seed = seeds[i] * 997.;
    seed -= floor(seed);
    double detail = (seed - .5) * .048 * strength;
    double glint = seed - .40, speed = fabs(vx[i]);
    int rolling = rest[i] > 0. && still[i] <= 0. && speed > 5.;
    if (!rolling) {
        for (int k = 0; k < 3; ++k) {
            double rgb = a_clamp(palette[k] + detail, 0., 1.);
            double value = light[k] + (rgb - light[k]) * blend;
            out_rgba[k] = (uint8_t)nearbyint(a_clamp(value, 0., 1.) * 255.);
        }
        out_rgba[3] = 255;
        return;
    }
    double energy = a_fmin(1., (speed - 5.) / 34.);
    for (int k = 0; k < 3; ++k) {
        double rgb = a_clamp(palette[k] + detail, 0., 1.);
        if (glint >= 0.) {
            double lift = energy * (.38 + .68 * glint);
            rgb = rgb + (light[k] - rgb) * lift + .072 * energy * glint;
        } else {
            rgb -= energy * (-glint) * .40;
        }
        rgb = a_clamp(rgb, 0., 1.);
        double value = light[k] + (rgb - light[k]) * blend;
        out_rgba[k] = (uint8_t)nearbyint(a_clamp(value, 0., 1.) * 255.);
    }
    out_rgba[3] = 255;
}

static int appearance_points(
    int vertex_floats, const float *vertices, float *points)
{
    if (vertex_floats < 0 || vertex_floats % 16 != 0) return -1;
    int nq = vertex_floats / 16;
    if (nq > 512) return -1;
    int npts = 0;
    for (int q = 0; q < nq; ++q) {
        int o = q * 16;
        if (vertices[o + 4] > vertices[o + 0]) {
            points[2 * npts] = vertices[o + 0];
            points[2 * npts + 1] = vertices[o + 1];
            ++npts;
            points[2 * npts] = vertices[o + 4];
            points[2 * npts + 1] = vertices[o + 5];
            ++npts;
        }
    }
    return npts;
}

/* Returns 0 on an unsupported buffer layout (caller falls back to Python). */
EXPORT int shalou_splash_appearance(
    int count,
    const double *xs, const double *ys, const double *vx, const double *vy,
    const double *rest, const double *still, const double *seeds,
    const double *half_height, const double *width, const double *height,
    int vertex_floats, const float *vertices,
    const double *palette, double scale, double strength,
    double center, double half, double contact,
    double *hw, double *hh, uint8_t *rgba)
{
    if (count < 0) return 0;
    float points[1024];
    int npts = appearance_points(vertex_floats, vertices, points);
    if (npts <= 0) return 0;
    HeightSurface hs;
    height_surface_build(&hs, points, npts);
    uint8_t zero_rgb[3];
    for (int k = 0; k < 3; ++k)
        zero_rgb[k] = (uint8_t)nearbyint(a_clamp((palette + 3)[k], 0., 1.) * 255.);
    for (int i = 0; i < count; ++i) {
        double w = width[i] * scale, h = height[i] * scale;
        appearance_one(i, xs[i], ys[i], w, h, vx, vy, rest, still, seeds,
                       half_height, &hs, palette,
                       strength, center, half, contact, 0, zero_rgb,
                       &hw[i], &hh[i], rgba + 4 * i);
    }
    return 1;
}

/* Fused splash appearance + float32 bounds + RGBA8 tint write into the
 * persistent batch chunk buffers. Exact same arithmetic as the split path
 * for visible splashes; hidden slots (zero-area quads) skip colour math.
 * Returns 0 before writing when the caller must fall back. */
EXPORT int shalou_splash_render_direct(
    int count,
    const double *xs, const double *ys, const double *vx, const double *vy,
    const double *rest, const double *still, const double *seeds,
    const double *half_height, const double *width, const double *height,
    int vertex_floats, const float *vertices,
    const double *palette, double scale, double strength,
    double center, double half, double contact,
    int chunk, const unsigned long long *bounds_ptrs,
    const unsigned long long *tint_ptrs, int nptrs)
{
    if (count < 0) return 0;
    if (count == 0) return 1;
    if (chunk <= 0 || nptrs <= 0 || count > chunk * nptrs) return 0;
    if (bounds_ptrs == 0 || tint_ptrs == 0) return 0;
    int chunks = (count + chunk - 1) / chunk;
    for (int c = 0; c < chunks; ++c)
        if (bounds_ptrs[c] == 0 || tint_ptrs[c] == 0) return 0;
    float points[1024];
    int npts = appearance_points(vertex_floats, vertices, points);
    if (npts <= 0) return 0;
    HeightSurface hs;
    height_surface_build(&hs, points, npts);
    uint8_t zero_rgb[3];
    for (int k = 0; k < 3; ++k)
        zero_rgb[k] = (uint8_t)nearbyint(a_clamp((palette + 3)[k], 0., 1.) * 255.);
    int c = 0, slot = 0;
    float *bp = (float *)(unsigned long long)bounds_ptrs[0];
    uint8_t *tp = (uint8_t *)(unsigned long long)tint_ptrs[0];
    for (int i = 0; i < count; ++i) {
        double hw = 0., hh = 0.;
        uint8_t rgba[4];
        double x = xs[i], y = ys[i];
        double w = width[i] * scale, h = height[i] * scale;
        appearance_one(i, x, y, w, h, vx, vy, rest, still, seeds,
                       half_height, &hs, palette,
                       strength, center, half, contact, 1, zero_rgb,
                       &hw, &hh, rgba);
        bp[0] = (float)(x - hw);
        bp[1] = (float)(y - hh);
        bp[2] = (float)(x + hw);
        bp[3] = (float)(y + hh);
        tp[0] = rgba[0];
        tp[1] = rgba[1];
        tp[2] = rgba[2];
        tp[3] = rgba[3];
        if (++slot == chunk && i + 1 < count) {
            slot = 0;
            ++c;
            bp = (float *)(unsigned long long)bounds_ptrs[c];
            tp = (uint8_t *)(unsigned long long)tint_ptrs[c];
        } else {
            bp += 4;
            tp += 4;
        }
    }
    return 1;
}

/* Combined 5-texel-per-slot layout: 4 float32 bounds bytes + 1 RGBA8 tint.
 * Writes exactly 20 bytes per live slot at base + slot*20. */
EXPORT int shalou_splash_render_packed(
    int count,
    const double * restrict xs, const double * restrict ys,
    const double * restrict vx, const double * restrict vy,
    const double * restrict rest, const double * restrict still,
    const double * restrict seeds,
    const double * restrict half_height, const double * restrict width,
    const double * restrict height,
    int vertex_floats, const float * restrict vertices,
    const double * restrict palette, double scale, double strength,
    double center, double half, double contact,
    int chunk, const unsigned long long * restrict data_ptrs, int nptrs)
{
    if (count < 0) return 0;
    if (count == 0) return 1;
    if (chunk <= 0 || nptrs <= 0 || count > chunk * nptrs) return 0;
    if (data_ptrs == 0) return 0;
    int chunks = (count + chunk - 1) / chunk;
    for (int c = 0; c < chunks; ++c)
        if (data_ptrs[c] == 0) return 0;
    float points[1024];
    int npts = appearance_points(vertex_floats, vertices, points);
    if (npts <= 0) return 0;
    HeightSurface hs;
    height_surface_build(&hs, points, npts);
    uint8_t zero_rgb[3];
    for (int k = 0; k < 3; ++k)
        zero_rgb[k] = (uint8_t)nearbyint(a_clamp((palette + 3)[k], 0., 1.) * 255.);
    int c = 0, slot = 0;
    uint8_t *sp = (uint8_t *)(unsigned long long)data_ptrs[0];
    for (int i = 0; i < count; ++i) {
        double hw = 0., hh = 0.;
        uint8_t rgba[4];
        double x = xs[i], y = ys[i];
        double w = width[i] * scale, h = height[i] * scale;
        appearance_one(i, x, y, w, h, vx, vy, rest, still, seeds,
                       half_height, &hs, palette,
                       strength, center, half, contact, 1, zero_rgb,
                       &hw, &hh, rgba);
        float *bp = (float *)sp;
        bp[0] = (float)(x - hw);
        bp[1] = (float)(y - hh);
        bp[2] = (float)(x + hw);
        bp[3] = (float)(y + hh);
        sp[16] = rgba[0];
        sp[17] = rgba[1];
        sp[18] = rgba[2];
        sp[19] = rgba[3];
        if (++slot == chunk && i + 1 < count) {
            slot = 0;
            ++c;
            sp = (uint8_t *)(unsigned long long)data_ptrs[c];
        } else {
            sp += 20;
        }
    }
    return 1;
}


/* Two-argument packed entry: d[0..8] scalars, p[0..12] pointers. */
EXPORT int shalou_splash_render_packed_packed(const double *d,
                                              const unsigned long long *p)
{
    return shalou_splash_render_packed(
        (int)d[0],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        (const double *)(unsigned long long)p[6],
        (const double *)(unsigned long long)p[7],
        (const double *)(unsigned long long)p[8],
        (const double *)(unsigned long long)p[9],
        (int)d[1], (const float *)(unsigned long long)p[10],
        (const double *)(unsigned long long)p[11],
        d[2], d[3], d[4], d[5], d[6],
        (int)d[7], (const unsigned long long *)(unsigned long long)p[12],
        (int)d[8]);
}
