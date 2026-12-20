/* Native splash appearance kernel; accepts the raw float32 carve vertex buffer
 * and builds the drawn-height polyline internally (same contract as
 * splash_native.appearance + splash.c splash_appearance). */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef unsigned char uint8_t;

extern double fabs(double);
extern double floor(double);
extern double nearbyint(double);

static inline double a_clamp(double x, double lo, double hi)
{
    return x < lo ? lo : x > hi ? hi : x;
}
static inline double a_fmax(double a, double b) { return a > b ? a : b; }
static inline double a_fmin(double a, double b) { return a < b ? a : b; }

static float drawn_height(const float *points, int size, double x)
{
    if (x < points[0]) return points[1];
    int lo = 0, hi = size;
    while (lo + 1 < hi) {
        int mid = (lo + hi) / 2;
        if (points[2 * mid] <= x) lo = mid;
        else hi = mid;
    }
    const float *p = points + 2 * lo;
    if (lo == size - 1 || x == p[0]) return p[1];
    double slope = ((double)p[3] - p[1]) / ((double)p[2] - p[0]);
    return (float)(p[1] + slope * (x - p[0]));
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
    if (count < 0 || vertex_floats < 0 || vertex_floats % 16 != 0) return 0;
    int nq = vertex_floats / 16;
    if (nq > 512) return 0;
    float points[1024];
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
    if (npts == 0) return 0;
    const double *light = palette + 3;
    for (int i = 0; i < count; ++i) {
        double x = xs[i], y = ys[i], w = width[i] * scale, h = height[i] * scale;
        double surface = drawn_height(points, npts, x);
        int visible = y + h >= surface || y + h >= drawn_height(points, npts, x - w)
                                      || y + h >= drawn_height(points, npts, x + w);
        hw[i] = visible ? w : 0.;
        hh[i] = visible ? h : 0.;
        double gap = a_fmax(0., y - surface), radius = a_fmax(1., half_height[i]);
        double t = a_clamp(gap / (2. * radius), 0., 1.);
        double blend = (rest[i] > 0. || still[i] > 0.) ? 1. :
                       vy[i] <= 0. ? 1. - t * t * (3. - 2. * t) : 0.;
        if (contact > 0.) {
            double radial = a_clamp((half - fabs(x - center)) / a_fmax(1., .25 * half), 0., 1.);
            double vertical = a_fmax(0., 1. - gap / (3. * radius));
            blend = a_fmax(blend, contact * radial * vertical);
        }
        double seed = seeds[i] * 997.;
        seed -= floor(seed);
        double detail = (seed - .5) * .048 * strength;
        double glint = seed - .40, speed = fabs(vx[i]);
        int rolling = rest[i] > 0. && still[i] <= 0. && speed > 5.;
        double energy = rolling ? a_fmin(1., (speed - 5.) / 34.) : 0.;
        for (int k = 0; k < 3; ++k) {
            double rgb = a_clamp(palette[k] + detail, 0., 1.);
            if (rolling) {
                if (glint >= 0.) {
                    double lift = energy * (.38 + .68 * glint);
                    rgb = rgb + (light[k] - rgb) * lift + .072 * energy * glint;
                } else {
                    rgb -= energy * (-glint) * .40;
                }
                rgb = a_clamp(rgb, 0., 1.);
            }
            double value = light[k] + (rgb - light[k]) * blend;
            rgba[4 * i + k] = (uint8_t)nearbyint(a_clamp(value, 0., 1.) * 255.);
        }
        rgba[4 * i + 3] = 255;
    }
    return 1;
}
