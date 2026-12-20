/* Native neck quad-band fill; mirrors main.py _redraw_scene's default _emit loop
 * (packed float32 [x,y,u,v] vertices, unused quads degenerate in xy only). */
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

EXPORT int shalou_neck_quads(
    int nquads, float *v, int nside, const double *side,
    double cx, int uv_mode, double su, double anchor, double upper_sand_bot)
{
    if (nquads < 0 || v == 0 || nside < 0) return 0;
    if (nside > 0 && side == 0) return 0;
    for (int i = 0; i < nquads; ++i) {
        float *o = v + 16 * i;
        if (i < nside - 1) {
            double x0 = side[2 * i], y0 = side[2 * i + 1];
            double x1 = side[2 * i + 2], y1 = side[2 * i + 3];
            o[0] = (float)(cx - x0);
            o[1] = (float)y0;
            o[4] = (float)(cx + x0);
            o[5] = (float)y0;
            o[8] = (float)(cx + x1);
            o[9] = (float)y1;
            o[12] = (float)(cx - x1);
            o[13] = (float)y1;
            if (uv_mode) {
                double vb = anchor + (upper_sand_bot - y0) * su;
                double vt = anchor + (upper_sand_bot - y1) * su;
                o[2] = (float)(0.5 - x0 * su);
                o[3] = (float)vb;
                o[6] = (float)(0.5 + x0 * su);
                o[7] = (float)vb;
                o[10] = (float)(0.5 + x1 * su);
                o[11] = (float)vt;
                o[14] = (float)(0.5 - x1 * su);
                o[15] = (float)vt;
            }
        } else {
            o[0] = o[1] = o[4] = o[5] = 0.0f;
            o[8] = o[9] = o[12] = o[13] = 0.0f;
        }
    }
    return 1;
}


/* Two-argument packed entry: d[0..6] scalars, p[0..1] pointers. */
EXPORT int shalou_neck_quads_packed(const double *d, const unsigned long long *p)
{
    return shalou_neck_quads(
        (int)d[0], (float *)(unsigned long long)p[0], (int)d[1],
        (const double *)(unsigned long long)p[1],
        d[2], (int)d[3], d[4], d[5], d[6]);
}
