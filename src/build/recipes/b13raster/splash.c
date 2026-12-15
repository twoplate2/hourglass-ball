#include <stdint.h>
#include <math.h>
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

/* Splash kernels for the native single-texture path. The caller owns the
 * parallel attribute arrays. Never reorder grains or retain their pointers. */
static double clamp_value(double x, double lo, double hi)
{
    return x < lo ? lo : x > hi ? hi : x;
}

/* Each drawn quad supplies two (x, y) points. At an exact seam, np.interp
 * selects the last point with that x. Keep its final float32 rounding. */
static float drawn_height(const float *points, int size, double x)
{
    if (x < points[0]) return points[1];
    int lo = 0, hi = size;
    while (lo + 1 < hi) {
        int mid = (lo + hi) / 2;
        if (points[2*mid] <= x) lo = mid;
        else hi = mid;
    }
    const float *p = points + 2*lo;
    if (lo == size-1 || x == p[0]) return p[1];
    double slope = ((double)p[3] - p[1]) / ((double)p[2] - p[0]);
    return (float)(p[1] + slope * (x - p[0]));
}

EXPORT void splash_appearance(int count, const double *xs, const double *ys,
    const double *vx, const double *vy, const double *rest, const double *still,
    const double *seeds, const double *half_height, const double *width, const double *height,
    int size, const float *points, const double *palette, double scale, double strength,
    double center, double half, double contact, double *hw, double *hh, uint8_t *rgba)
{
    const double *light = palette + 3;
    for (int i = 0; i < count; ++i) {
        double x = xs[i], y = ys[i], w = width[i] * scale, h = height[i] * scale;
        double surface = drawn_height(points, size, x);
        int visible = y+h >= surface || y+h >= drawn_height(points, size, x-w)
                                     || y+h >= drawn_height(points, size, x+w);
        hw[i] = visible ? w : 0.;
        hh[i] = visible ? h : 0.;
        double gap = fmax(0., y - surface), radius = fmax(1., half_height[i]);
        double t = clamp_value(gap / (2. * radius), 0., 1.);
        double blend = (rest[i] > 0. || still[i] > 0.) ? 1. :
                       vy[i] <= 0. ? 1. - t*t*(3. - 2.*t) : 0.;
        if (contact > 0.) {
            double radial = clamp_value((half - fabs(x-center)) / fmax(1., .25*half), 0., 1.);
            double vertical = fmax(0., 1. - gap / (3.*radius));
            blend = fmax(blend, contact * radial * vertical);
        }
        double seed = seeds[i] * 997.;
        seed -= floor(seed);
        double detail = (seed - .5) * .048 * strength;
        double glint = seed - .40, speed = fabs(vx[i]);
        int rolling = rest[i] > 0. && still[i] <= 0. && speed > 5.;
        double energy = rolling ? fmin(1., (speed - 5.) / 34.) : 0.;
        for (int k = 0; k < 3; ++k) {
            double rgb = clamp_value(palette[k] + detail, 0., 1.);
            if (rolling) {
                if (glint >= 0.) {
                    double lift = energy * (.38 + .68 * glint);
                    rgb = rgb + (light[k] - rgb)*lift + .072*energy*glint;
                } else {
                    rgb -= energy * (-glint) * .40;
                }
                rgb = clamp_value(rgb, 0., 1.);
            }
            double value = light[k] + (rgb - light[k]) * blend;
            rgba[4*i+k] = (uint8_t)nearbyint(clamp_value(value, 0., 1.) * 255.);
        }
        rgba[4*i+3] = 255;
    }
}

/* Only the displacement from the rising surface. Integration, collision,
 * lifetime, removal and velocity changes stay in splash_motion.step. */
EXPORT void splash_carry(int count, double *xs, double *ys, const double *vx,
    const double *rest, const double *stopped, const double *seeds,
    const double *hw, const double *hh, int size, const double *heights,
    double cx, double cy, double radius, double bottom, double inv,
    double half, double rise, double shift)
{
    for (int i = 0; i < count; ++i) {
        if (stopped[i] != 0.) continue;
        double dx = xs[i] - cx;
        int rolling = rest[i] > 0.;
        if (!rolling && (vx[i]*dx <= 0. || fabs(dx) <= .42*half)) continue;
        double z = clamp_value((dx + radius)*inv, 0., size-1.);
        if (!isfinite(z)) continue;
        int k = (int)z;
        double h = heights[k];
        if (k+1 < size) h += (heights[k+1] - h) * (z-k);
        double bed = bottom + h;
        if (rolling) {
            if (bed > ys[i]) ys[i] = bed;
            continue;
        }
        double clearance = ys[i] - (bed-rise);
        if (clearance < -hh[i] || clearance >= .095*radius) continue;
        double move = shift * clamp_value(1.60 - .70*seeds[i], .42, 1.15);
        double dy = ys[i] - cy;
        double wall = sqrt(fmax(0., radius*radius - dy*dy));
        double step = fmin(.32*move, fmax(0., wall - fabs(dx) - hw[i]));
        dx += dx > 0. ? step : -step;
        xs[i] = cx + dx;
        double roof = cy + sqrt(fmax(0., radius*radius - dx*dx));
        ys[i] += fmin(move, fmax(0., roof - ys[i] - hh[i]));
    }
}

/* The contact table used by splash_motion._vector is not the drawn polyline.
 * Keep its truncation toward zero (-1 < z < 0 extrapolates), the order of
 * the additions, and the half-width test before evaluating the next point. */
typedef struct {
    const double *height;
    int count;
    double radius, inv, bottom;
} ContactTable;

static double contact_height(const ContactTable *t, double dx)
{
    double z = (dx + t->radius) * t->inv;
    if (!isfinite(z) || z <= -1.) return t->bottom + t->height[0];
    if (z >= t->count - 1) return t->bottom + t->height[t->count-1];
    int k = (int)z;
    return t->bottom + t->height[k] + (t->height[k+1] - t->height[k]) * (z-k);
}

static int outside_glass(double dx, double dy, double radius_squared)
{
    double edge = fabs(dx) + 1.;
    return edge*edge + dy*dy > radius_squared;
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
    if (!isfinite(row)) return -1;
    int i = (int)clamp_value(row, 0., jet->rows-1.);
    return jet->left[i] <= jet->right[i] ? i : -1;
}

static int touches(const Jet *jet, int row, double x, double half)
{
    return row >= 0 && x >= jet->left[row]-half && x <= jet->right[row]+half;
}

enum { GLASS, SETTLED, REENTERED, EXPIRED };

/* One pass, no sorting or allocation. The two rolling groups finish their
 * horizontal update in NumPy, including grains expiring this frame. */
EXPORT void splash_advance(int n, double *sx, double *sy, double *vx, double *vy,
    double *rest, double *still, double *stopped, double *away,
    const double *dt, const double *gd, const double *hw, const double *hh,
    int size, const double *heights, double cx, double radius, double radius_squared,
    double inv, double bottom, double center, double gravity,
    double min_vx, double rest_life, double still_life, int rows,
    const double *left, const double *right, double low, double high, double row_inv,
    double margin, uint8_t *keep, uint8_t *rolling, double *slope, int32_t *stats)
{
    ContactTable tab = {heights, size, radius, inv, bottom};
    Jet jet = {left, right, rows, low, high, row_inv};
    for (int i = 0; i < n; ++i) {
        const double age = dt[i];
        keep[i] = 1;
        rolling[i] = 0;
        if (stopped[i] != 0.) {
            still[i] += age;
            if (still[i] > still_life) {
                keep[i] = 0;
                ++stats[SETTLED];
            }
            continue;
        }

        const double old_x = sx[i], old_y = sy[i];
        int supported = 0, expired = 0, out = 0, reentry = 0;
        if (rest[i] > 0.) {
            if (age <= 0.) continue;
            double bed = contact_height(&tab, old_x-cx);
            double half = fmax(.1, hh[i]);
            if (bed >= old_y-half) {
                supported = 1;
                if (bed > old_y+half) {
                    /* Buried grains stay at their previous position. */
                    stopped[i] = 1.;
                } else {
                    sx[i] = old_x + vx[i]*age;
                    sy[i] = contact_height(&tab, sx[i]-cx);
                    rest[i] += age;
                    if (fabs(vx[i]) < min_vx) stopped[i] = 1.;
                    else rolling[i] = 1;
                }
                vy[i] = 0.;
                if (stopped[i]) {
                    vx[i] = 0.;
                    still[i] += age;
                } else {
                    expired = rest[i] > rest_life;
                }
                out = outside_glass(sx[i]-cx, sy[i]-center, radius_squared);
            }
        }
        if (!supported) {
            /* A receding surface can release a previously sliding grain. */
            double g = -gravity * gd[i];
            sx[i] = old_x + vx[i]*age;
            sy[i] = old_y + vy[i]*age + .5*g*age*age;
            vy[i] += g*age;
            double dx = sx[i]-cx;
            out = outside_glass(dx, sy[i]-center, radius_squared);
            if (!out && vy[i] < 0.) {
                double bed = contact_height(&tab, dx);
                if (sy[i] <= bed) {
                    sy[i] = bed;
                    vy[i] = 0.;
                    rest[i] += age;
                    if (fabs(vx[i]) < min_vx) {
                        vx[i] = 0.;
                        stopped[i] = 1.;
                        still[i] += age;
                        /* Match the direct-hit guard: no second death credit. */
                        if (still[i] > still_life) keep[i] = 0;
                    } else {
                        rolling[i] = 2;
                        expired = rest[i] > rest_life;
                    }
                }
            }
            out |= sy[i] < center-radius;
            if (rows && sy[i] > bottom && vy[i] != 0.) {
                int row = jet_row(&jet, sy[i]);
                if (away[i]) {
                    reentry = touches(&jet, row, sx[i], hw[i]);
                    if (!reentry) {
                        int mid = jet_row(&jet, .5*(old_y+sy[i]));
                        reentry = touches(&jet, mid, .5*(old_x+sx[i]), hw[i]);
                    }
                }
                if (row >= 0 && !touches(&jet, row, sx[i], hw[i]+margin))
                    away[i] = 1.;
            }
        }
        if (rolling[i]) {
            slope[i] = (contact_height(&tab, sx[i]+2.-cx)
                      - contact_height(&tab, sx[i]-2.-cx)) * .25;
        }
        if (!keep[i]) continue;
        int reason = out ? GLASS :
            supported && stopped[i] && still[i] > still_life ? SETTLED :
            reentry ? REENTERED : expired ? EXPIRED : -1;
        if (reason >= 0) {
            keep[i] = 0;
            ++stats[reason];
        }
    }
}
