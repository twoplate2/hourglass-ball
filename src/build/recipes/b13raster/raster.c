/* Native CPU accumulation for the ordinary RGBA texture on Adreno 840. */
#include <math.h>
#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

/* Screen and cell coordinates are bounded well within int range. */
static inline int floor_index(float value)
{
    int i = (int)value;
    return i - (i > value);
}

EXPORT void b13_accumulate(int count, const float *x, const float *y,
                           const float *support, const float *tone, float scale,
                           int width, int low, int high, float *total, float *dye)
{
    for (int i = 0; i < count; ++i) {
        float radius = support[i], reach = radius * scale;
        if (y[i] + reach <= low || y[i] - reach >= high) continue;
        int left = floor_index(x[i] - reach), right = -floor_index(-x[i] - reach);
        int bottom = floor_index(y[i] - reach), top = -floor_index(-y[i] - reach);
        if (left < 0) left = 0;
        if (right > width) right = width;
        if (bottom < low) bottom = low;
        if (top > high) top = high;
        /* Each row of a disc has the same horizontal distances. */
        float sx[32];
        if (right - left <= 32) {
            for (int col = left; col < right; ++col) {
                float xdist = ((float)col + .5f - x[i]) / scale;
                sx[col-left] = xdist * xdist;
            }
        }
        for (int row = bottom; row < top; ++row) {
            float dy = ((float)row + .5f - y[i]) / scale;
            float dy2 = dy * dy;
            size_t offset = (size_t)(row - low) * width;
            for (int col = left; col < right; ++col) {
                float dx = ((float)col + .5f - x[i]) / scale;
                float squared = (right - left <= 32 ? sx[col-left] : dx * dx) + dy2;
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

static uint8_t channel(float value)
{
    if (value <= 0.f) return 0;
    if (value >= 255.f) return 255;
    return (uint8_t)((8388608.f + value) - 8388608.f);
}

static float smooth_unit(float t)
{
    if (t <= 0.f) return 0.f;
    if (t >= 1.f) return 1.f;
    return t * t * (3.f - 2.f * t);
}

/* The blend of two byte-range colours is already in [0,255]. Round ties to
 * even, as in NumPy rint, without a general-purpose libm rounding call. */
static inline uint8_t blend_byte(float value)
{
    /* At 2^23 the float spacing is one, including for the largest channel. */
    float rounded = 8388608.f + value;
    return (uint8_t)(rounded - 8388608.f);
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
        float iy = floor_index(v), inner = .88f - .42f * lip, outer = .99f - .09f * lip;
        const float *line = hashes + 2 * (size_t)((int)iy - y0) * cells;
        for (int col = left; col < right; ++col) {
            uint8_t *pixel = rgba + 4 * ((size_t)row * width + col);
            if (pixel[3] == 255 || y[row] < surface[col - left]) continue;
            float u = (x[col] - center) / radius;
            if (fabsf(u) >= 1.f) continue;
            float cell_x = u * half_cells + seed, ix = floor_index(cell_x);
            const float *hash = line + 2 * ((int)ix - x0);
            /* The rim cannot start inside .46 - .09 for any lip value. */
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
    uint8_t base[3] = {channel(red), channel(green), channel(blue)};
    for (int row = 0; row < height; ++row) {
        for (int col = 0; col < width; ++col) {
            size_t index = (size_t)row * width + col;
            uint8_t *pixel = rgba + 4 * index;
            float ink = total[index];
            if (ink <= 0.f) {
                pixel[0] = base[0];
                pixel[1] = base[1];
                pixel[2] = base[2];
                pixel[3] = 0;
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

/* One producer (the canvas thread) owns each pool. Workers read immutable
 * inputs and write disjoint absolute texture rows. No GL or Python calls. */
#include <stdlib.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#endif

enum { MAX_BANDS = 3 };

typedef struct {
    int low, high, left, right, x0, y0, cells;
    const float *x, *y, *params, *hashes;
    const double *surface;
    float half_cells, seed;
    uint8_t *rgba;
} Ribbon;

typedef struct {
    int width, count, low, high, above;
    const float *x, *y, *support, *tone;
    float scale, *total, *dye;
    const float *world_y, *extinction, *body, *center;
    const uint8_t *inside;
    const double *surface;
    float red, green, blue;
    uint8_t *rgba;
    Ribbon ribbon;
} Frame;

typedef struct {
    const Frame *frame;
    int first, last;
#ifdef _WIN32
    PTP_WORK task;
#else
    pthread_t thread;
    pthread_mutex_t mutex;
    pthread_cond_t changed;
    int ready, stop;
#endif
} Band;

typedef struct {
    Frame frame;
    int created, active;
    Band bands[MAX_BANDS];
} RasterPool;

static int larger(int a, int b) { return a > b ? a : b; }
static int smaller(int a, int b) { return a < b ? a : b; }

static void render_band(const Band *band)
{
    const Frame *f = band->frame;
    int lo = larger(f->low, band->first), hi = smaller(f->high, band->last);
    if (hi > lo) {
        /* Disc buffers start at low, the ribbon destination starts at zero. */
        int row = lo - f->low;
        size_t off = (size_t)row * f->width;
        b13_accumulate(f->count, f->x, f->y, f->support, f->tone, f->scale,
                       f->width, lo, hi, f->total + off, f->dye + off);
        b13_composite(f->width, hi-lo, f->total + off, f->dye + off,
                      f->world_y + row, f->extinction + row, f->body + row,
                      f->center, f->inside, f->above - row, f->surface,
                      f->red, f->green, f->blue, f->rgba + 4*off);
    }
    const Ribbon *r = &f->ribbon;
    lo = larger(r->low, band->first);
    hi = smaller(r->high, band->last);
    if (hi > lo)
        b13_core(f->width, lo, hi, r->left, r->right, r->x0, r->y0, r->cells,
                 r->x, r->y, r->params + (lo-r->low)*5, r->hashes, r->surface,
                 r->half_cells, r->seed, f->red, f->green, f->blue, r->rgba);
}

#ifdef _WIN32
static VOID CALLBACK render_task(PTP_CALLBACK_INSTANCE instance, void *data, PTP_WORK task)
{
    render_band((Band *)data);
}

static int init_band(Band *b)
{
    b->task = CreateThreadpoolWork(render_task, b, NULL);
    return b->task != NULL;
}

static void start_band(Band *b) { SubmitThreadpoolWork(b->task); }
static void wait_band(Band *b) { WaitForThreadpoolWorkCallbacks(b->task, FALSE); }
static void close_band(Band *b) { CloseThreadpoolWork(b->task); }
#else
static void *render_task(void *data)
{
    Band *b = (Band *)data;
    pthread_mutex_lock(&b->mutex);
    for (;;) {
        while (!b->ready && !b->stop)
            pthread_cond_wait(&b->changed, &b->mutex);
        if (b->stop) break;
        pthread_mutex_unlock(&b->mutex);
        render_band(b);
        pthread_mutex_lock(&b->mutex);
        b->ready = 0;
        pthread_cond_signal(&b->changed);
    }
    pthread_mutex_unlock(&b->mutex);
    return NULL;
}

static int init_band(Band *b)
{
    if (pthread_mutex_init(&b->mutex, NULL)) return 0;
    if (pthread_cond_init(&b->changed, NULL)) {
        pthread_mutex_destroy(&b->mutex);
        return 0;
    }
    if (!pthread_create(&b->thread, NULL, render_task, b)) return 1;
    pthread_cond_destroy(&b->changed);
    pthread_mutex_destroy(&b->mutex);
    return 0;
}

static void start_band(Band *b)
{
    pthread_mutex_lock(&b->mutex);
    b->ready = 1;
    pthread_cond_signal(&b->changed);
    pthread_mutex_unlock(&b->mutex);
}

static void wait_band(Band *b)
{
    pthread_mutex_lock(&b->mutex);
    while (b->ready)
        pthread_cond_wait(&b->changed, &b->mutex);
    pthread_mutex_unlock(&b->mutex);
}

static void close_band(Band *b)
{
    pthread_mutex_lock(&b->mutex);
    b->stop = 1;
    pthread_cond_signal(&b->changed);
    pthread_mutex_unlock(&b->mutex);
    pthread_join(b->thread, NULL);
    pthread_cond_destroy(&b->changed);
    pthread_mutex_destroy(&b->mutex);
}
#endif

EXPORT void b13_wait(RasterPool *pool)
{
    if (!pool) return;
    for (int i = 0; i < pool->active; ++i) wait_band(pool->bands + i);
    pool->active = 0;
    pool->frame.ribbon.high = 0;
}

EXPORT void b13_destroy(RasterPool *pool)
{
    if (!pool) return;
    b13_wait(pool);
    for (int i = 0; i < pool->created; ++i) close_band(pool->bands + i);
    free(pool);
}

EXPORT RasterPool *b13_create(void)
{
    RasterPool *pool = calloc(1, sizeof(*pool));
    if (!pool) return NULL;
    for (int i = 0; i < MAX_BANDS; ++i) {
        Band *b = pool->bands + i;
        b->frame = &pool->frame;
        if (!init_band(b)) {
            b13_destroy(pool);
            return NULL;
        }
        ++pool->created;
    }
    return pool;
}

/* Both calls borrow the arrays up to b13_wait. The optional ribbon is
 * recorded first, before any worker can see this frame. */
EXPORT void b13_ribbon(RasterPool *pool, int low, int high, int left, int right,
                       int x0, int y0, int cells, const float *x, const float *y,
                       const float *params, const float *hashes, const double *surface,
                       float half_cells, float seed, uint8_t *rgba)
{
    Ribbon *r = &pool->frame.ribbon;
    r->low = low; r->high = high; r->left = left; r->right = right;
    r->x0 = x0; r->y0 = y0; r->cells = cells;
    r->x = x; r->y = y; r->params = params; r->hashes = hashes;
    r->surface = surface; r->half_cells = half_cells; r->seed = seed; r->rgba = rgba;
}

EXPORT int b13_submit(RasterPool *pool, int count, const float *x, const float *y,
                      const float *support, const float *tone, float scale,
                      int width, int low, int high, float *total, float *dye,
                      const float *world_y, const float *extinction, const float *body,
                      const float *center, const uint8_t *inside, int above,
                      const double *surface, float red, float green, float blue, uint8_t *rgba)
{
    Frame *f = &pool->frame;
    f->count = count; f->x = x; f->y = y; f->support = support; f->tone = tone;
    f->scale = scale; f->width = width; f->low = low; f->high = high;
    f->total = total; f->dye = dye; f->world_y = world_y; f->extinction = extinction;
    f->body = body; f->center = center; f->inside = inside; f->above = above;
    f->surface = surface; f->red = red; f->green = green; f->blue = blue; f->rgba = rgba;
    if (f->ribbon.high > f->ribbon.low) {
        low = smaller(low, f->ribbon.low);
        high = larger(high, f->ribbon.high);
    }
    int rows = high - low;
    pool->active = rows < 315 ? 1 : rows < 595 ? 2 : MAX_BANDS;
    for (int i = 0; i < pool->active; ++i) {
        Band *band = pool->bands + i;
        band->first = low + rows*i/pool->active;
        band->last = low + rows*(i+1)/pool->active;
        start_band(band);
    }
    return pool->active;
}
