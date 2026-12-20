/* Native ribbon vertex data packer for FixedGpuStream._FixedBatch. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

static inline double rp_min(double a, double b) { return a < b ? a : b; }
static inline double rp_max(double a, double b) { return a > b ? a : b; }

/* surface_x is uniform integer-spaced; keep np.interp's clamping and slope. */
static double interp_surface(double x, const double *sx, const double *sy, int n)
{
    if (n < 2) return sy[0];
    if (x < sx[0]) return sy[0];
    if (x > sx[n - 1]) return sy[n - 1];
    if (x == sx[n - 1]) return sy[n - 1];
    double step = sx[1] - sx[0];
    double z = (x - sx[0]) / step;
    int j = (int)z;
    if (j < 0) j = 0;
    if (j > n - 2) j = n - 2;
    if (j < n - 1 && sx[j + 1] <= x) ++j;
    if (j > n - 2) j = n - 2;
    double slope = (sy[j + 1] - sy[j]) / (sx[j + 1] - sx[j]);
    return sy[j] + (x - sx[j]) * slope;
}

/* data points to float32 rows [2*rows, 8]. Writes cols 0..6; leaves col7 intact. */
EXPORT int shalou_ribbon_pack(
    int n,
    const double *z, const double *centers, const double *radii,
    const double *fade, const double *tex_v, const double *lip,
    double cx, double outlet, double scale,
    int surface_n, const double *surface_x, const double *surface_y,
    float *data, int data_rows)
{
    if (n <= 0 || 2 * n > data_rows || surface_n < 2) return 0;
    for (int i = 0; i < n; ++i) {
        double y = outlet - scale * z[i];
        double base_center = centers[i];
        double rad = radii[i];
        for (int side_idx = 0; side_idx < 2; ++side_idx) {
            double side = side_idx == 0 ? -1.0 : 1.0;
            double xd = cx + scale * (base_center + side * rad);
            float xf = (float)xd;
            double surface = interp_surface((double)xf, surface_x, surface_y, surface_n);
            int row = i * 2 + side_idx;
            float *p = data + row * 8;
            p[0] = xf;
            p[1] = (float)y;
            p[2] = (float)side;
            p[3] = (float)tex_v[i];
            p[4] = (float)fade[i];
            p[5] = (float)lip[i];
            p[6] = (float)surface;
        }
    }
    return 1;
}


/* Two-argument packed entry: d[0..5] scalars, p[0..8] pointers. */
EXPORT int shalou_ribbon_pack_packed(const double *d, const unsigned long long *p)
{
    return shalou_ribbon_pack(
        (int)d[0],
        (const double *)(unsigned long long)p[0],
        (const double *)(unsigned long long)p[1],
        (const double *)(unsigned long long)p[2],
        (const double *)(unsigned long long)p[3],
        (const double *)(unsigned long long)p[4],
        (const double *)(unsigned long long)p[5],
        d[1], d[2], d[3],
        (int)d[4],
        (const double *)(unsigned long long)p[6],
        (const double *)(unsigned long long)p[7],
        (float *)(unsigned long long)p[8], (int)d[5]);
}
