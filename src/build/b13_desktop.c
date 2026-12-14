/* Optional desktop-only parallel extension. The Android recipe compiles
 * recipes/b13raster/raster.c directly, never this translation unit. */
#ifdef __ANDROID__
#error "Use the serial rasterizer on Android"
#endif
#include "recipes/b13raster/raster.c"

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
