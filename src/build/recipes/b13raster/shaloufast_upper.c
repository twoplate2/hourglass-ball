/* Native upper-bowl carve/band vertex writer. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

static inline double uabs(double x) { return x < 0. ? -x : x; }

static inline void upper_set(float *v, int i, double x0, double y0,
    double x1, double y1, double x2, double y2, double x3, double y3)
{
    int o = i * 16;
    v[o + 0] = (float)x0; v[o + 1] = (float)y0;
    v[o + 4] = (float)x1; v[o + 5] = (float)y1;
    v[o + 8] = (float)x2; v[o + 9] = (float)y2;
    v[o + 12] = (float)x3; v[o + 13] = (float)y3;
}

static inline void upper_zero(float *v, int i)
{
    int o = i * 16;
    v[o] = v[o + 1] = v[o + 4] = v[o + 5] = 0.f;
    v[o + 8] = v[o + 9] = v[o + 12] = v[o + 13] = 0.f;
}

/* Mirrors main.py _draw_upper_shape's column generation and _QuadBand.set/zero.
 * n = MOUND_SHAPE_NODES - 1 (segments); indices i run 0..n inclusive. */
EXPORT int shalou_upper_quads(
    double cx, double Ri, double level, double d, double b,
    double half_chord, double top, double band_w,
    const double *rough_arr, int nr, double env,
    const double *walls, int nwalls,
    int n,
    float *carve_v, int n_carve, float *band_v, int n_band)
{
    if (n < 1 || n > 250) return 0;
    double dxs[260];
    int idxs[260];
    int m = 0;
    double step = 2.0 * Ri / (double)n;
    for (int i = 0; i <= n; ++i) {
        double dx = -Ri + step * (double)i;
        if (uabs(dx) <= half_chord) {
            dxs[m] = dx;
            idxs[m] = i;
            ++m;
        }
    }
    if (m > 0) {
        if (dxs[0] > -half_chord + 1e-9) {
            for (int k = m; k > 0; --k) { dxs[k] = dxs[k - 1]; idxs[k] = idxs[k - 1]; }
            dxs[0] = -half_chord;
            idxs[0] = idxs[1];
            ++m;
        }
        if (dxs[m - 1] < half_chord - 1e-9) {
            dxs[m] = half_chord;
            idxs[m] = idxs[m - 1];
            ++m;
        }
    }
    double colx[260], coly[260];
    int nc = m;
    double limit = top - 1e-6;
    int drop_on = d > 0.0 && b > 1e-6;
    for (int k = 0; k < nc; ++k) {
        double dx = dxs[k];
        int i = idxs[k];
        double drop = 0.;
        if (drop_on) {
            double q = 1.0 - (dx / b) * (dx / b);
            if (q > 0.0) drop = d * q;
        }
        double rough = (i < nr && i < nwalls && env > 0.0)
                       ? rough_arr[i] * env * walls[i] : 0.0;
        colx[k] = cx + dx;
        coly[k] = level - drop + rough;
    }
    for (int i = 0; i < n_carve; ++i) {
        if (i + 1 < nc) {
            double x0 = colx[i], y0 = coly[i];
            double x1 = colx[i + 1], y1 = coly[i + 1];
            upper_set(carve_v, i, x0, y0, x1, y1, x1, limit, x0, limit);
            if (i < n_band)
                upper_set(band_v, i, x0, y0, x1, y1, x1, y1 - band_w, x0, y0 - band_w);
        } else {
            upper_zero(carve_v, i);
            if (i < n_band) upper_zero(band_v, i);
        }
    }
    return 1;
}


/* Two-argument packed entry: d[0..13] scalars, p[0..3] pointers. */
EXPORT int shalou_upper_quads_packed(const double *d, const unsigned long long *p)
{
    return shalou_upper_quads(
        d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7],
        (const double *)(unsigned long long)p[0], (int)d[8], d[9],
        (const double *)(unsigned long long)p[1], (int)d[10],
        (int)d[11],
        (float *)(unsigned long long)p[2], (int)d[12],
        (float *)(unsigned long long)p[3], (int)d[13]);
}
