/* Native birth-window generator for b13_stream._BirthWindow.
 * Fills the nine immutable birth-material fields for serials [start, stop).
 * Arithmetic order mirrors the NumPy reference exactly (built with
 * -ffp-contract=off) so the GPU stream and CPU tail stay bit-identical. */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

typedef signed long long int64_t;

static inline double unit_clip(double x)
{
    return x < 0.0 ? 0.0 : (x > 1.0 ? 1.0 : x);
}

EXPORT int shalou_birth_generate(
    int64_t start, int64_t stop,
    double rate, int64_t seed_shift, double first_exit, double scale,
    double pinch, double arch_span, double end,
    double packing_start, double packing_span, double packed_speed,
    const double *offsets, const double *lanes, const double *jitter,
    const double *arch_u, const double *wave_width, const double *wave_sway,
    int64_t *out_serial, int64_t *out_ids,
    double *out_birth, double *out_lane, double *out_factor,
    double *out_drift, unsigned char *out_allowed,
    double *out_narrow, double *out_waves)
{
    if (stop < start || stop - start > (1 << 20))
        return -1;
    const double pinch_floor = pinch > 1.e-6 ? pinch : 1.e-6;
    const int64_t knot_shift = seed_shift & 63;
    const double narrow_min = 0.59;
    const int64_t n = stop - start;
    for (int64_t k = 0; k < n; ++k) {
        const int64_t serial = start + k;
        const int64_t block = serial / 16384;
        const int64_t slot = serial - block * 16384;
        const int64_t ids = (slot + block * 5381 + seed_shift) & 16383;
        const double off = offsets[ids];
        const double lane = lanes[ids];
        const double au = arch_u[ids];
        const double radial = lane < 0.0 ? -lane : lane;
        const double delay = arch_span * ((0.72 * radial) * radial
                                          + (0.28 * au) * radial);
        const double birth = first_exit + (((double)serial + off) / rate + delay);
        const double jit = jitter[ids];
        const double factor = (1.0 - (0.14 * lane) * lane) * (1.0 + 0.035 * jit);
        const double u = unit_clip((birth - packing_start) / packing_span);
        const double packed = unit_clip((jit + 0.95) / 0.32);
        const double loose = unit_clip((1.0 + jit) * 0.5);
        const double share = 0.65 * packed + 0.35 * loose;
        const double drift = (((packed_speed * u) * u) * (3.0 - 2.0 * u)) * share;
        const double cutoff = end - pinch * ((0.72 * radial) * radial + 1.45 * au);
        const double remaining = unit_clip((end - birth) / pinch_floor);
        const double narrow = narrow_min
            + ((((1.0 - narrow_min) * remaining) * remaining)
               * (3.0 - 2.0 * remaining));
        const double phase = (birth * scale) * 7.5 + (double)knot_shift;
        double fl = (double)(int64_t)phase;
        if (fl > phase)
            fl -= 1.0;
        const double frac0 = phase - fl;
        const double frac = (frac0 * frac0) * (3.0 - 2.0 * frac0);
        const int64_t idx = (int64_t)fl;
        const int64_t i0 = idx & 511;
        const int64_t i1 = (idx + 1) & 511;
        const double w = wave_width[i0]
            + (wave_width[i1] - wave_width[i0]) * frac;
        const double s = wave_sway[i0]
            + (wave_sway[i1] - wave_sway[i0]) * frac;
        const double sway = 0.58 * s;
        const double sgn = lane > 0.0 ? 1.0 : (lane < 0.0 ? -1.0 : 0.0);
        out_serial[k] = serial;
        out_ids[k] = ids;
        out_birth[k] = birth;
        out_lane[k] = lane;
        out_factor[k] = factor;
        out_drift[k] = drift;
        out_allowed[k] = birth <= cutoff ? 1 : 0;
        out_narrow[k] = narrow;
        out_waves[k] = w + sgn * sway;
    }
    return (int)n;
}

/* Write the packed float32 GPU birth table rows (10 live columns of 16)
 * from the generated fields, matching the NumPy reference casts exactly. */
EXPORT int shalou_birth_table_fill(
    int n, double rate,
    const int64_t *serial, const int64_t *ids,
    const double *birth, const double *lane, const double *factor,
    const double *narrow, const double *waves, const unsigned char *allowed,
    const double *lip_shift, const double *fringe, const double *wobble,
    const double *radii, const double *tones,
    float *table)
{
    if (n < 0) return -1;
    if (n == 0) return 0;
    if (!serial || !ids || !birth || !lane || !factor || !narrow || !waves
            || !allowed || !lip_shift || !fringe || !wobble || !radii
            || !tones || !table)
        return -1;
    for (int i = 0; i < n; ++i) {
        float *row = table + (long long)i * 16;
        const int64_t id = ids[i];
        row[0] = allowed[i] ? (float)(birth[i] - (double)serial[i] / rate)
                            : (float)1e6;
        row[1] = (float)lane[i];
        row[2] = (float)factor[i];
        row[3] = (float)narrow[i];
        row[4] = (float)waves[i];
        row[5] = (float)lip_shift[id];
        row[6] = (float)fringe[id];
        row[7] = (float)wobble[id];
        row[8] = (float)radii[id];
        row[9] = (float)tones[id];
    }
    return n;
}
