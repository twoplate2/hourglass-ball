/* Native replacement for draw_grains' mound_surface_at + np.maximum(bowl, ...). */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

static double surf_interp(double x, const float *px, const float *py, int n)
{
    if (n <= 0) return 0.0;
    if (x < (double)px[0]) return (double)py[0];
    if (x > (double)px[n - 1]) return (double)py[n - 1];
    int lo = 0, hi = n;
    while (lo + 1 < hi) {
        int mid = (lo + hi) >> 1;
        if ((double)px[mid] <= x) lo = mid;
        else hi = mid;
    }
    if (lo == n - 1 || x == (double)px[lo]) return (double)py[lo];
    double slope = ((double)py[lo + 1] - (double)py[lo])
                 / ((double)px[lo + 1] - (double)px[lo]);
    return (double)py[lo] + slope * (x - (double)px[lo]);
}

/* Writes max(bowl[i], float32(interp(xs[i], polyline))) to out[i]. */
static int surface_from_carve_impl(
    int vertex_floats, const float *vertices,
    int n, const double *xs, const double *bowl, double floor,
    double *out, double *min_out)
{
    if (vertex_floats < 0 || vertex_floats % 16 != 0) return 0;
    int nq = vertex_floats / 16;
    if (nq > 512) return 0;
    float px[1024], py[1024];
    int npts = 0;
    for (int q = 0; q < nq; ++q) {
        int o = q * 16;
        if (vertices[o + 4] > vertices[o + 0]) {
            px[npts] = vertices[o + 0];
            py[npts] = vertices[o + 1];
            ++npts;
            px[npts] = vertices[o + 4];
            py[npts] = vertices[o + 5];
            ++npts;
        }
    }
    double mn = 0.0;
    for (int i = 0; i < n; ++i) {
        double v;
        if (npts == 0) v = floor;
        else v = surf_interp(xs[i], px, py, npts);
        /* np.interp(...).astype(float32) then np.maximum(float64 bowl, float32) */
        float vf = (float)v;
        double vd = (double)vf;
        double r = bowl[i] > vd ? bowl[i] : vd;
        out[i] = r;
        if (min_out && (i == 0 || r < mn)) mn = r;
    }
    if (min_out) *min_out = n > 0 ? mn : 0.0;
    return 1;
}

EXPORT int shalou_surface_from_carve(
    int vertex_floats, const float *vertices,
    int n, const double *xs, const double *bowl, double floor,
    double *out)
{
    return surface_from_carve_impl(vertex_floats, vertices, n, xs, bowl,
                                   floor, out, 0);
}

EXPORT int shalou_surface_from_carve_min(
    int vertex_floats, const float *vertices,
    int n, const double *xs, const double *bowl, double floor,
    double *out, double *min_out)
{
    return surface_from_carve_impl(vertex_floats, vertices, n, xs, bowl,
                                   floor, out, min_out);
}


/* Two-argument packed entry: d[0..2] scalars, p[0..4] pointers. */
EXPORT int shalou_surface_from_carve_min_packed(const double *d,
                                                const unsigned long long *p)
{
    return shalou_surface_from_carve_min(
        (int)d[0], (const float *)(unsigned long long)p[0], (int)d[1],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2], d[2],
        (double *)(unsigned long long)p[3],
        (double *)(unsigned long long)p[4]);
}
