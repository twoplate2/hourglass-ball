/* Native CPU accumulation for the ordinary RGBA texture on Adreno 840. */
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

EXPORT void b13_accumulate(int count, const float *x, const float *y,
                           const float *support, const float *tone, float scale,
                           int width, int low, int high, float *total, float *dye)
{
    for (int i = 0; i < count; ++i) {
        float radius = support[i], reach = radius * scale;
        int left = (int)floorf(x[i] - reach), right = (int)ceilf(x[i] + reach);
        int bottom = (int)floorf(y[i] - reach), top = (int)ceilf(y[i] + reach);
        if (left < 0) left = 0;
        if (right > width) right = width;
        if (bottom < low) bottom = low;
        if (top > high) top = high;
        /* A disc uses the same horizontal distances on every scanline. */
        float x_squared[32];
        if (right - left <= 32) {
            for (int col = left; col < right; ++col) {
                float dx = ((float)col + .5f - x[i]) / scale;
                x_squared[col-left] = dx * dx;
            }
        }
        for (int row = bottom; row < top; ++row) {
            float dy = ((float)row + .5f - y[i]) / scale;
            float dy2 = dy * dy;
            size_t offset = (size_t)(row - low) * width;
            for (int col = left; col < right; ++col) {
                float dx = ((float)col + .5f - x[i]) / scale;
                float squared = (right - left <= 32 ? x_squared[col-left] : dx*dx) + dy2;
                if (squared < radius * radius) {
                    float coverage = radius - sqrtf(squared);
                    if (coverage > .86f) coverage = .86f;
                    total[offset + col] += coverage;
                    dye[offset + col] += coverage * tone[i];
                }
            }
        }
    }
}

/* The blend of two byte-range colours is already in [0,255]. Round ties to
 * even, as in NumPy rint, without a general-purpose libm rounding call. */
static inline uint8_t blend_byte(float value)
{
    /* At 2^23 the float spacing is one, including for the largest channel. */
    float rounded = 8388608.f + value;
    return (uint8_t)(rounded - 8388608.f);
}

static inline uint8_t channel(float value)
{
    if (value <= 0.f) return 0;
    if (value >= 255.f) return 255;
    return blend_byte(value);
}

static float smooth_unit(float t)
{
    if (t <= 0.f) return 0.f;
    if (t >= 1.f) return 1.f;
    return t * t * (3.f - 2.f * t);
}

/* Composite the core behind the existing straight-alpha grain pixels. The
 * texture cell hashes are shared, but edge coverage and relief are per pixel. */
EXPORT void b13_core(int width, int low, int high, int left, int right,
                     int x0, int y0, int cells, const float *x, const float *y,
                     const float *params, const float *hashes, const double *surface,
                     float half_cells, float seed, float red, float green, float blue,
                     uint8_t *rgba)
{
    const float pigment[] = {red, green, blue}, shade[] = {18.f, 20.f, 16.5f};
    for (int row = low; row < high; ++row, params += 5) {
        float center = params[0], radius = fmaxf(params[1], 1e-6f);
        float fade = params[2], v = params[3], lip = params[4];
        if (fade <= .002f) continue;
        float iy = floorf(v), inner = .88f - .42f * lip, outer = .99f - .09f * lip;
        const float *line = hashes + 2 * (size_t)((int)iy - y0) * cells;
        for (int col = left; col < right; ++col) {
            uint8_t *pixel = rgba + 4 * ((size_t)row * width + col);
            if (pixel[3] == 255 || y[row] < surface[col - left]) continue;
            float u = (x[col] - center) / radius;
            if (fabsf(u) >= 1.f) continue;
            /* The cell index is bounded by half_cells and the seed. */
            float cell_x = u * half_cells + seed;
            int index = (int)cell_x;
            float ix = (float)(index - (index > cell_x));
            const float *hash = line + 2 * ((int)ix - x0);
            /* The earliest possible start of the rim is .46 - .09.
             * Inside the fully covered core its smoothstep is exactly zero. */
            float opacity = 1.f;
            if (fabsf(u) >= .36f) {
                float edge = fabsf(u) + (hash[0] - .5f) * .18f * lip;
                opacity = 1.f - smooth_unit((edge - inner) / (outer - inner));
            }
            if (fade < .995f)
                opacity *= smooth_unit((fade * 1.24f - .36f * hash[0]) / .82f);
            if (opacity <= .004f) continue;
            float alpha = opacity, weight = 1.f;
            if (pixel[3]) {
                float fg = pixel[3] / 255.f, behind = opacity * (1.f - fg);
                alpha = fg + behind;
                weight = behind / alpha;
            }
            float relief = -.5f * (cell_x - ix - .5f) + .7f * (v - iy - .5f);
            float tone = .95f * (hash[0] + hash[1] - 1.f)
                       + .10f * (relief < -.6f ? -.6f : relief > .6f ? .6f : relief);
            for (int k = 0; k < 3; ++k) {
                float bg = pigment[k] + tone * shade[k];
                bg = bg < 0.f ? 0.f : bg > 255.f ? 255.f : bg;
                pixel[k] = blend_byte(pixel[k] + weight * (bg - pixel[k]));
            }
            pixel[3] = blend_byte(255.f * alpha);
        }
    }
}

EXPORT void b13_composite(int width, int height, const float *total, const float *dye,
                          const float *y, const float *extinction, const float *body,
                          const float *core, const uint8_t *inside_lip, int above_outlet,
                          const double *surface, float red, float green, float blue,
                          uint8_t *rgba)
{
    uint8_t base[4] = {channel(red), channel(green), channel(blue), 0};
    for (int row = 0; row < height; ++row) {
        for (int col = 0; col < width; ++col) {
            size_t index = (size_t)row * width + col;
            uint8_t *pixel = rgba + 4 * index;
            float ink = total[index];
            if (ink <= 0.f) {
                memcpy(pixel, base, sizeof(base));
                continue;
            }
            float tone = dye[index] / ink;
            pixel[0] = channel(red + 18.f * tone);
            pixel[1] = channel(green + 20.f * tone);
            pixel[2] = channel(blue + 17.f * tone);
            float alpha = 0.f;
            if (y[row] >= surface[col] && (row < above_outlet || inside_lip[col])) {
                alpha = 1.f - expf(-extinction[row] * ink);
                alpha += (1.f - alpha) * alpha * body[row] * core[col];
            }
            pixel[3] = channel(255.f * alpha);
        }
    }
}
