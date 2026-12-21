"""Optional native hot-path kernels (local performance experiment).

The library is loaded from libb13raster.so when the APK is rebuilt with the
extra kernels, or from an experimental libshaloufast.so placed next to main.py.
Every entry point falls back to the existing Python/NumPy path when unavailable.

Pointer arguments use ``ctypes.c_void_p`` plus per-object cached addresses:
``np.ctypeslib.ndpointer`` re-validates and re-boxes every array on every call
(measured ~10us for 6 arrays on the host, several times that under MuMu's ARM
translation).  We validate once when the backing arrays change and pass raw
addresses afterwards.
"""
import ctypes
import os

import numpy as np

_LIB = None
_TRIED = False
_F = {}
_SAMPLE_STATS = np.zeros(1, dtype=np.float64)
_SAMPLE_STATS_PTR = _SAMPLE_STATS.ctypes.data
_CORRIDOR_READY = True
_FILL_PACKED_OK = False
_SETTLE_STATS = np.zeros(2, dtype=np.float64)
_SETTLE_STATS_PTR = _SETTLE_STATS.ctypes.data


def _configure(lib):
    c_int = ctypes.c_int
    c_double = ctypes.c_double
    P = ctypes.c_void_p

    def bind(key, restype, argtypes):
        fn = getattr(lib, key, None)
        if fn is None:
            return
        fn.argtypes = argtypes
        fn.restype = restype
        _F[key] = fn

    bind("shalou_splash_update", c_int,
         [c_int] + [P] * 15 + [c_int, P] + [c_double] * 7 + [c_double] * 5
         + [c_int, P, P] + [c_double] * 4 + [P])
    bind("shalou_splash_update_particles", c_int,
         [c_int] + [P] * 15 + [c_int, P] + [c_double] * 12
         + [c_int] + [P] * 3 + [c_double] * 2 + [P])
    bind("shalou_jet_rows", None,
         [c_int, P, P, P, c_double, P, P, P])
    bind("shalou_ribbon_profile", c_int,
         [c_double] * 8 + [P] * 5 + [c_int, c_double] + [P] * 6)
    bind("shalou_flow_motion", None,
         [c_int] + [P] * 6 + [c_double] * 2 + [P] * 2
         + [c_int, c_double, c_double] + [P] * 2)
    bind("shalou_flow_motion_particles", None,
         [c_int] + [P] * 4 + [c_double] * 4 + [P] * 3
         + [c_int, c_double, c_double] + [P] * 2)
    bind("shalou_flow_motion_one", None,
         [c_double] * 4 + [c_int, P, c_double, c_double,
                            P, P, c_int, c_double, c_double, P])
    bind("shalou_upper_quads", c_int,
         [c_double] * 8 + [P, c_int, c_double, P, c_int, c_int,
                            P, c_int, P, c_int])
    bind("shalou_mound_draw", c_int,
         [c_double] * 9 + [P, c_int, P, c_int, c_int,
                            c_double, c_double, P, P, c_int,
                            P, c_int, P, c_int,
                            c_double, c_double, c_double,
                            P, c_int, P])
    bind("shalou_particle_step", c_int,
         [c_int] + [P] * 8 + [c_int] + [P] * 2 + [c_double] * 20
         + [c_int, c_int] + [P] * 2 + [c_double] * 3
         + [c_int, P] + [P] * 3)
    bind("shalou_splash_appearance", c_int,
         [c_int] + [P] * 10 + [c_int, P, P] + [c_double] * 5 + [P] * 3)
    bind("shalou_splash_render_direct", c_int,
         [c_int] + [P] * 10 + [c_int, P, P] + [c_double] * 5
         + [c_int, P, P, c_int])
    bind("shalou_splash_render_packed", c_int,
         [c_int] + [P] * 10 + [c_int, P, P] + [c_double] * 5
         + [c_int, P, c_int])
    bind("shalou_markers_packed", c_int, [P, P])
    bind("shalou_neck_quads", c_int,
         [c_int, P, c_int, P, c_double, c_int, c_double, c_double, c_double])
    bind("shalou_launch_columns", c_int,
         [c_int, P, P, c_int, c_double, c_double, c_int, c_double, c_double,
          P, P, c_int, P, P, P])
    bind("shalou_mound_contact", c_double,
         [c_double] * 3 + [P, c_int, c_int] + [c_double] * 2 + [P, P, c_int])
    bind("shalou_mound_column", c_int,
         [c_double] * 3 + [P, c_int, c_int] + [c_double] * 2 + [P, P, c_int, P])
    bind("shalou_mound_contact_many", c_int,
         [c_int, P, c_double] + [c_double, P, c_int, c_int]
         + [c_double] * 2 + [P, P, c_int, P])
    bind("shalou_mound_contact_many_packed", c_int, [P, P])
    bind("shalou_ribbon_pack", c_int,
         [c_int] + [P] * 6 + [c_double] * 3 + [c_int, P, P, P, c_int])
    bind("shalou_surface_from_carve", c_int,
         [c_int, P, c_int, P, P, c_double, P])
    bind("shalou_surface_from_carve_min", c_int,
         [c_int, P, c_int, P, P, c_double, P, P])
    bind("shalou_particle_step_packed", c_int, [P, P])
    bind("shalou_splash_update_particles_packed", c_int, [P, P])
    bind("shalou_splash_update_particles_fill_packed", c_int, [P, P])
    bind("shalou_splash_render_packed_packed", c_int, [P, P])
    bind("shalou_mound_draw_packed", c_int, [P, P])
    bind("shalou_ribbon_profile_packed", c_int, [P, P])
    bind("shalou_flow_motion_particles_packed", None, [P, P])
    bind("shalou_flow_motion_one_packed", None, [P, P])
    bind("shalou_ribbon_pack_packed", c_int, [P, P])
    bind("shalou_contact_quads_packed", c_int, [P, P])
    bind("shalou_upper_quads_packed", c_int, [P, P])
    bind("shalou_neck_quads_packed", c_int, [P, P])
    bind("shalou_settle_cohorts_packed", c_int, [P, P])
    bind("shalou_surface_from_carve_min_packed", c_int, [P, P])
    bind("shalou_rough_blend_peak_packed", c_int, [P, P])
    bind("shalou_sample_heights", c_int,
         [c_int, P, c_double, c_int, P, P, P, P, P, P, c_double, c_int])
    bind("shalou_sample_heights_packed", c_int, [P, P])
    bind("shalou_sample_heights_corridor_packed", c_int, [P, P])
    bind("shalou_blend_profile", c_int,
         [c_int, P, P, c_double, c_double] + [c_int, P, P]
         + [c_int, c_double, c_double, P, c_double]
         + [c_double, c_double, c_double, c_int, P, P, P] + [P] * 4)
    bind("shalou_blend_profile_packed", c_int, [P, P])
    bind("shalou_blend_apex", c_int,
         [c_double] * 6 + [c_int, P, P, c_double] + [c_int, P, P, c_double]
         + [c_int, P, P, P, P, P])
    bind("shalou_blend_apex_packed", c_int, [P, P])
    bind("shalou_splash_emit_batch_packed", c_int, [P, P])
    bind("shalou_splash_carry_packed", None, [P, P])
    bind("shalou_physics_step_packed", c_int, [P, P])
    bind("shalou_settle_frame_packed", c_int, [P, P])
    bind("shalou_cohorts_packed", c_int, [P, P])
    bind("shalou_fsum_prefix", c_double, [P, c_int])
    bind("shalou_fill_frame_dt", None, [P, c_int, c_double, P, c_int, c_double])
    bind("shalou_blend_height", c_int,
         [c_int, P, P, P] + [c_double] * 5 + [P, P])
    bind("shalou_compact_fields", c_int,
         [c_int, c_int, P, c_int, P])
    bind("shalou_settle_cohorts", c_int,
         [c_int, c_int, P, P, c_double, c_double, P, P, c_int, P, P])
    bind("shalou_splash_bounds_all", c_int,
         [c_int] + [P] * 4 + [c_int, P, c_int])
    bind("shalou_project_contact", c_int,
         [c_int, P, P, c_int, P, P] + [c_double] * 3 + [P])
    bind("shalou_pack_grains", c_int,
         [c_int, P, P, P, P, P, c_int] + [c_double] * 3
         + [c_int, P, P, P, c_int])
    bind("shalou_contact_quads", c_int,
         [c_int, c_double, c_double, c_int, P, P, c_int, P]
         + [c_double] * 9 + [c_int, P, c_int])
    bind("shalou_upper_level_packed", c_int, [P, P])
    bind("shalou_rough_blend", c_int,
         [c_int, c_int, c_double, P, P])
    bind("shalou_rough_blend_peak", c_int,
         [c_int, c_int, c_double, P, P, P])
    bind("shalou_upper_level", c_int,
         [c_double] * 4 + [c_int, c_double] + [c_int] + [P] * 4
         + [c_int, P, c_int, P] + [P, P])
    bind("shalou_sample_grains_core", c_int,
         [c_int] + [P] * 9 + [c_double] * 10 + [P] * 11)
    bind("shalou_tail_packet", c_int,
         [c_int] + [P] * 6 + [c_double] * 9 + [ctypes.c_longlong]
         + [P] * 5 + [c_double, c_int, c_int] + [P] * 6
         + [c_int, P] + [P] * 6)
    bind("shalou_tail_distance_array", c_int,
         [c_int, P, P, P, P, c_int, c_double, P])
    bind("shalou_birth_generate", c_int,
         [ctypes.c_longlong, ctypes.c_longlong, c_double, ctypes.c_longlong]
         + [c_double] * 8 + [P] * 15)
    bind("shalou_birth_table_fill", c_int,
         [c_int, c_double] + [P] * 14)


def library():
    global _LIB, _TRIED
    if _TRIED:
        return _LIB
    _TRIED = True
    candidates = []
    env = os.environ.get("HG_SHALOUFAST_LIB")
    if env:
        candidates.append(env)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates.append(os.path.join(root, "libshaloufast.so"))
    for path in candidates:
        try:
            lib = ctypes.CDLL(path)
        except OSError:
            continue
        if hasattr(lib, "shalou_splash_update") and hasattr(lib, "shalou_jet_rows"):
            _configure(lib)
            _LIB = lib
            print("SHALOUFAST native loaded: %s" % path, flush=True)
            return lib
    try:
        from b13_raster import _load_accumulator
        loaded = _load_accumulator()
        lib = getattr(loaded[0], "splash_library", None) if loaded else None
        if (lib is not None and hasattr(lib, "shalou_splash_update")
                and hasattr(lib, "shalou_jet_rows")):
            _configure(lib)
            _LIB = lib
            print("SHALOUFAST native loaded: libb13raster.so", flush=True)
            return lib
    except Exception:
        pass
    return None


_ROUGH_CTX = None


def rough_blend(frames, phase, out):
    f = _get("shalou_rough_blend")
    if f is None:
        return False
    global _ROUGH_CTX
    try:
        ctx = _ROUGH_CTX
        if ctx is None or ctx[0] is not frames or ctx[1] is not out:
            nf, n = frames.shape
            if out.size < n:
                return False
            ctx = _ROUGH_CTX = (frames, out, nf, n,
                                _arr_ptr(frames), _arr_ptr(out))
        return bool(f(ctx[2], ctx[3], float(phase), ctx[4], ctx[5]))
    except Exception:
        return False


_ROUGH_PEAK_CTX = None
_ROUGH_PEAK_PACKED = None


def rough_blend_peak(frames, phase, out, peak_out):
    f = _get("shalou_rough_blend_peak")
    if f is None:
        return False
    fp = _get("shalou_rough_blend_peak_packed")
    global _ROUGH_PEAK_PACKED
    global _ROUGH_PEAK_CTX
    try:
        ctx = _ROUGH_PEAK_CTX
        if (ctx is None or ctx[0] is not frames or ctx[1] is not out
                or ctx[2] is not peak_out):
            nf, n = frames.shape
            if out.size < n or peak_out.size < 1:
                return False
            ctx = _ROUGH_PEAK_CTX = (
                frames, out, peak_out, nf, n, _arr_ptr(frames),
                _arr_ptr(out), _arr_ptr(peak_out))
        if fp is not None:
            pk = _ROUGH_PEAK_PACKED
            if pk is None or pk[0] is not ctx:
                dd = np.empty(3, dtype=np.float64)
                pp = np.empty(3, dtype=np.uint64)
                dd[0] = float(ctx[3]); dd[1] = float(ctx[4])
                pp[0] = ctx[5]; pp[1] = ctx[6]; pp[2] = ctx[7]
                pk = _ROUGH_PEAK_PACKED = (ctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            pk[1][2] = float(phase)
            return bool(fp(pk[3], pk[4]))
        return bool(f(ctx[3], ctx[4], float(phase), ctx[5], ctx[6], ctx[7]))
    except Exception:
        return False


def _get(key):
    fn = _F.get(key)
    if fn is None:
        if not _TRIED:
            library()
        fn = _F.get(key)
    return fn


_PTR_CACHE = {}


def _arr_ptr(arr):
    key = id(arr)
    ent = _PTR_CACHE.get(key)
    if ent is not None and ent[0] is arr:
        return ent[1]
    ptr = arr.ctypes.data
    if len(_PTR_CACHE) >= 64:
        _PTR_CACHE.clear()
    _PTR_CACHE[key] = (arr, ptr)
    return ptr


def available():
    return library() is not None


def low_particle_ready():
    """True only when the native flow/particle kernels are actually loaded."""
    return (_get("shalou_flow_motion_particles") is not None
            and _get("shalou_particle_step") is not None)


def _f64(a, n, write=False):
    return (isinstance(a, np.ndarray) and a.dtype == np.float64
            and a.ndim == 1 and a.size >= n and a.flags.c_contiguous
            and (not write or a.flags.writeable))


_S_FIELDS = ("sx", "sy", "svx", "svy", "sgd", "shw", "shh",
             "srest", "sstill", "shas", "sdt", "stag", "saway", "srw", "srh")
_SPLASH_KEYS = ("glass", "settled", "reentered", "expired")
_P_FIELDS = ("px", "py", "pvy", "pxo", "pwp", "pwa", "psz", "ptl", "pli", "pdt",
             "pmass", "pbt", "pbm", "pquiet")


def jet_rows(w, pn, px, py, psz, high):
    f = _get("shalou_jet_rows")
    if f is None or pn <= 0:
        return None
    ctx = getattr(w, "_jet_native_ctx", None)
    if (ctx is None or ctx[0] is not px or ctx[1] is not py or ctx[2] is not psz
            or ctx[3] < pn or ctx[0].size != ctx[3]):
        if not (_f64(px, pn) and _f64(py, pn) and _f64(psz, pn)):
            return None
        left = getattr(w, "_jet_left", None)
        right = getattr(w, "_jet_right", None)
        out = getattr(w, "_jet_out", None)
        if left is None or left.size < 32:
            left = w._jet_left = np.empty(32, dtype=np.float64)
            right = w._jet_right = np.empty(32, dtype=np.float64)
            out = w._jet_out = np.empty(2, dtype=np.float64)
        elif right is None or out is None:
            right = w._jet_right = np.empty(32, dtype=np.float64)
            out = w._jet_out = np.empty(2, dtype=np.float64)
        ctx = w._jet_native_ctx = (
            px, py, psz, px.size, left, right, out,
            px.ctypes.data, py.ctypes.data, psz.ctypes.data,
            left.ctypes.data, right.ctypes.data, out.ctypes.data)
    f(int(pn), ctx[7], ctx[8], ctx[9], float(high), ctx[10], ctx[11], ctx[12])
    out = ctx[6]
    return float(out[0]), float(high), float(out[1]), ctx[4], ctx[5]


def _splash_ctx(w, n, table):
    ctx = getattr(w, "_splash_native_ctx", None)
    if (ctx is not None and ctx[1] >= n and ctx[2] is table
            and ctx[3] == table.size):
        return ctx
    fields = tuple(getattr(w, k) for k in _S_FIELDS)
    if (not isinstance(table, np.ndarray) or table.dtype != np.float64
            or table.ndim != 1 or table.size < 2
            or not table.flags.c_contiguous):
        return None
    for a in fields:
        if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                or a.ndim != 1 or a.size < n or not a.flags.c_contiguous
                or not a.flags.writeable):
            return None
    stats = getattr(w, "_native_stats", None)
    if stats is None or stats.size < 4:
        stats = w._native_stats = np.zeros(4, dtype=np.int32)
    min_size = min(a.size for a in fields)
    ptrs = tuple(a.ctypes.data for a in fields)
    ctx = w._splash_native_ctx = (
        None, min_size, table, table.size, table.ctypes.data,
        stats, stats.ctypes.data, fields, ptrs)
    return ctx


def _splash_apply_stats(w, stats):
    target = w._splash_stats
    target["glass"] += int(stats[0])
    target["settled"] += int(stats[1])
    target["reentered"] += int(stats[2])
    target["expired"] += int(stats[3])


def splash_update(w, n, table, radius, inv, bottom, center, gravity, jet, scalar=False):
    f = _get("shalou_splash_update")
    if f is None or scalar or n <= 0:
        return None
    ctx = _splash_ctx(w, n, table)
    if ctx is None:
        return None
    stats = ctx[5]
    if jet is None:
        low = high = row_inv = 0.0
        rows = 0
        left = getattr(w, "_jet_zero", None)
        right = getattr(w, "_jet_zero2", None)
        if left is None or right is None:
            left = w._jet_zero = np.zeros(1, dtype=np.float64)
            right = w._jet_zero2 = np.zeros(1, dtype=np.float64)
    else:
        low, high, row_inv, left, right = jet
        rows = len(left)
        if rows != len(right):
            return None
    jctx = getattr(w, "_splash_jet_ctx", None)
    if jctx is None or jctx[0] is not left or jctx[1] is not right:
        if rows:
            if (not _f64(left, rows) or not _f64(right, rows)):
                return None
        jctx = w._splash_jet_ctx = (
            left, right, left.ctypes.data, right.ctypes.data)
    limits = w._splash_limits
    kept = f(
        int(n), *ctx[8], ctx[3], ctx[4],
        float(w._cx), float(radius), float(radius * radius), float(inv),
        float(bottom), float(center), float(gravity),
        float(limits[0]), float(limits[1]), float(limits[2]),
        float(limits[3]), float(limits[4]),
        rows, jctx[2], jctx[3], float(low), float(high), float(row_inv),
        0.1 * float(w._contact_flow_diameter()), ctx[6])
    _splash_apply_stats(w, stats)
    return int(kept)


def splash_update_particles(w, n, table, radius, inv, bottom, center, gravity,
                            high, margin, sdt_old=None, sdt_dt=0.0):
    f = _get("shalou_splash_update_particles")
    if f is None or n <= 0:
        return None
    global _FILL_PACKED_OK
    fp = _get("shalou_splash_update_particles_fill_packed")
    _FILL_PACKED_OK = fp is not None
    if fp is None:
        fp = _get("shalou_splash_update_particles_packed")
    try:
        ctx = getattr(w, "_splash_native_ctx", None)
        if (ctx is None or ctx[1] < n or ctx[2] is not table
                or ctx[3] != table.size):
            ctx = _splash_ctx(w, n, table)
            if ctx is None:
                return None
        pn = w.pn
        pctx = getattr(w, "_splash_particles_ctx", None)
        if (pctx is None or pctx[0] is not w.px or pctx[1] is not w.py
                or pctx[2] is not w.psz or pctx[3] < pn):
            px, py, psz = w.px, w.py, w.psz
            for a in (px, py, psz):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < pn
                        or not a.flags.c_contiguous):
                    return None
            cap = min(px.size, py.size, psz.size)
            pctx = w._splash_particles_ctx = (
                px, py, psz, cap, cap, px.ctypes.data,
                py.ctypes.data, psz.ctypes.data)
        limits = w._splash_limits
        stats = ctx[5]
        if fp is not None:
            gen = getattr(w, "_geom_generation", 0)
            _sdt_old = -1.0 if sdt_old is None else float(sdt_old)
            if not _FILL_PACKED_OK and sdt_old is not None and sdt_old > 0:
                w.sdt[:int(sdt_old)] = float(sdt_dt)
            tok = getattr(w, "_splash_upd_tok", None)
            if (tok is not None and tok[0] is ctx and tok[1] is pctx
                    and tok[2] == gen and tok[3] == gravity
                    and tok[4] == high and tok[5] == margin):
                dd = tok[6]
                dd[0] = float(n)
                dd[14] = float(pn)
                dd[17] = float(sdt_dt)
                dd[18] = _sdt_old
                kept = tok[7](tok[8], tok[9])
                s0 = int(stats[0])
                s1 = int(stats[1])
                s2 = int(stats[2])
                s3 = int(stats[3])
                if s0 or s1 or s2 or s3:
                    target = w._splash_stats
                    if s0:
                        target["glass"] += s0
                    if s1:
                        target["settled"] += s1
                    if s2:
                        target["reentered"] += s2
                    if s3:
                        target["expired"] += s3
                return int(kept)
            st = getattr(w, "_splash_upd_fast", None)
            if st is None or st[0] is not ctx or st[1] is not pctx:
                dd = np.empty(19, dtype=np.float64)
                pp = np.empty(20, dtype=np.uint64)
                ptrs = ctx[8]
                for i in range(15):
                    pp[i] = ptrs[i]
                pp[15] = ctx[4]
                pp[16] = pctx[5]
                pp[17] = pctx[6]
                pp[18] = pctx[7]
                pp[19] = ctx[6]
                st = w._splash_upd_fast = (
                    ctx, pctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd, pp = st[2], st[3]
            dd[0] = n
            dd[1] = ctx[3]
            dd[2] = w._cx
            dd[3] = radius
            dd[4] = radius * radius
            dd[5] = inv
            dd[6] = bottom
            dd[7] = center
            dd[8] = gravity
            dd[9] = limits[0]
            dd[10] = limits[1]
            dd[11] = limits[2]
            dd[12] = limits[3]
            dd[13] = limits[4]
            dd[14] = pn
            dd[15] = high
            dd[16] = margin
            dd[17] = float(sdt_dt)
            dd[18] = _sdt_old
            w._splash_upd_tok = (ctx, pctx, gen, gravity, high, margin,
                                 dd, fp, st[4], st[5])
            kept = fp(st[4], st[5])
        else:
            if sdt_old is not None and sdt_old > 0:
                w.sdt[:int(sdt_old)] = float(sdt_dt)
            kept = f(
                int(n), *ctx[8], ctx[3], ctx[4],
                float(w._cx), float(radius), float(radius * radius), float(inv),
                float(bottom), float(center), float(gravity),
                float(limits[0]), float(limits[1]), float(limits[2]),
                float(limits[3]), float(limits[4]),
                int(pn), pctx[5], pctx[6], pctx[7], float(high), float(margin),
                ctx[6])
        _splash_apply_stats(w, stats)
        return int(kept)
    except Exception:
        return None


_RIBBON_TABLES = None
_RIBBON_OUT = None
_RIBBON_RESULT = None
_RIBBON_PTRS = None
_GRAIN_MODS = None


def _tables():
    global _RIBBON_TABLES, _RIBBON_OUT, _RIBBON_RESULT, _RIBBON_PTRS
    if _RIBBON_TABLES is None:
        from volume_transport import _DEPTH, _LENGTH, _AREA
        from b13_stream import _birth_material, RIBBON_ROWS
        wave_width, wave_sway = _birth_material()[9:11]
        _RIBBON_TABLES = (wave_width, wave_sway, _DEPTH, _LENGTH,
                          len(_DEPTH), float(_AREA[-1]))
        _RIBBON_OUT = np.empty((6, RIBBON_ROWS), dtype=np.float64)
        _RIBBON_RESULT = tuple(_RIBBON_OUT[i] for i in range(6))
        _RIBBON_PTRS = (
            wave_width.ctypes.data, wave_sway.ctypes.data,
            _DEPTH.ctypes.data, _LENGTH.ctypes.data,
            tuple(r.ctypes.data for r in _RIBBON_RESULT))
    return _RIBBON_TABLES


def _flow_params(flow):
    params = getattr(flow, "_shalou_flow_params", None)
    if params is None:
        global _GRAIN_MODS
        if _GRAIN_MODS is None:
            from grain_style import time_scale_for_duration, B13_REFERENCE_RADIUS
            _GRAIN_MODS = (time_scale_for_duration, B13_REFERENCE_RADIUS)
        time_scale_for_duration, reference_radius = _GRAIN_MODS
        period = getattr(flow, "period", flow.end)
        t_scale = time_scale_for_duration(period)
        arch_span = min(0.12 * flow.base.age_at(2.15 * reference_radius),
                        0.125 / t_scale)
        params = np.array([
            flow.end,
            flow.v_end * flow.tip_scale * flow.stretch,
            flow.tail_gravity,
            flow.total, flow.taper, flow.tip, flow.tip_scale, flow.stretch,
            flow.start, flow.flat_start, flow.flat_end, flow.recovery,
            flow.ease_end, flow.tip_start, flow.fall, flow.rise,
            flow.v_start, flow.peak, flow.acc, flow.at_start, flow.charge,
            flow.at_cruise, flow.cruise, flow.reserve_length, flow.drain_span,
            flow.at_flat, flow.v_end,
            flow.base.v0, flow.base.gravity,
            flow.base.lane_factor(0.8, 0.0),
            flow.tail_gravity,
            t_scale, arch_span,
        ], dtype=np.float64)
        if params.shape != (33,):
            return None
        flow._shalou_flow_params = params
        flow._shalou_flow_params_ptr = params.ctypes.data
    return params


def _flow_params_ptr(flow, params):
    ptr = getattr(flow, "_shalou_flow_params_ptr", None)
    if ptr is None:
        ptr = flow._shalou_flow_params_ptr = params.ctypes.data
    return ptr


def ribbon_profile(time, end, half, grain_scale, deepest, first_exit, opening_seed, flow):
    f = _get("shalou_ribbon_profile")
    if f is None or flow is None or type(flow).__name__ != "GentleFlow":
        return None
    fp = _get("shalou_ribbon_profile_packed")
    try:
        st = getattr(flow, "_ribbon_native_static", None)
        if st is None or st[0] != end:
            params = _flow_params(flow)
            if params is None:
                return None
            tables = _tables()
            tab_n, area_last = tables[4], tables[5]
            if end == getattr(flow, "period", None):
                t_scale = float(params[31])
                arch_span = float(params[32])
            else:
                if _GRAIN_MODS is None:
                    from grain_style import time_scale_for_duration, B13_REFERENCE_RADIUS
                    _mods = (time_scale_for_duration, B13_REFERENCE_RADIUS)
                else:
                    _mods = _GRAIN_MODS
                time_scale_for_duration, B13_REFERENCE_RADIUS = _mods
                t_scale = time_scale_for_duration(end)
                arch_span = min(0.12 * flow.base.age_at(2.15 * B13_REFERENCE_RADIUS),
                                0.125 / t_scale)
            p_ww, p_ws, p_depth, p_len, out_ptrs = _RIBBON_PTRS
            st = flow._ribbon_native_static = (
                end, _flow_params_ptr(flow, params), p_ww, p_ws, p_depth, p_len,
                int(tab_n), float(area_last), float(t_scale), float(arch_span),
                out_ptrs)
        seed_shift = (int(opening_seed or 0) * 6364136223846793005) & 16383
        if fp is not None:
            pk = getattr(flow, "_ribbon_packed", None)
            if pk is None or pk[0] is not st:
                dd = np.empty(10, dtype=np.float64)
                pp = np.empty(11, dtype=np.uint64)
                pp[0] = st[1]; pp[1] = st[2]; pp[2] = st[3]
                pp[3] = st[4]; pp[4] = st[5]
                outs = st[10]
                for _i in range(6):
                    pp[5 + _i] = outs[_i]
                dd[8] = float(st[6]); dd[9] = float(st[7])
                pk = flow._ribbon_packed = (st, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd = pk[1]
            dd[0] = time; dd[1] = half; dd[2] = grain_scale; dd[3] = deepest
            dd[4] = first_exit; dd[5] = st[8]; dd[6] = st[9]; dd[7] = seed_shift
            ok = fp(pk[3], pk[4])
        else:
            ok = f(
                float(time), float(half), float(grain_scale), float(deepest),
                float(first_exit), st[8], st[9], float(seed_shift),
                st[1], st[2], st[3], st[4], st[5],
                st[6], st[7], *st[10])
    except Exception:
        return None
    if not ok:
        return None
    return _RIBBON_RESULT


def flow_motion(w, flow, flow_clock, t_in, outlet, scale, pn):
    f = _get("shalou_flow_motion_particles")
    if f is None or flow is None or pn <= 0 or type(flow).__name__ != "GentleFlow":
        return None
    fp = _get("shalou_flow_motion_particles_packed")
    try:
        st = getattr(flow, "_motion_native_static", None)
        if st is None:
            params = _flow_params(flow)
            if params is None:
                return None
            tables = _tables()
            tab_n, area_last = tables[4], tables[5]
            p_depth, p_len = _RIBBON_PTRS[2], _RIBBON_PTRS[3]
            st = flow._motion_native_static = (
                _flow_params_ptr(flow, params), p_depth, p_len,
                int(tab_n), float(area_last), 1.0 / float(area_last))
        ctx = getattr(w, "_motion_ctx", None)
        if ctx is None or ctx[1] < pn:
            pxo, pwp, pbt, pquiet = w.pxo, w.pwp, w.pbt, w.pquiet
            for a in (pxo, pwp, pbt, pquiet):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < pn or not a.flags.c_contiguous):
                    return None
            min_size = min(pxo.size, pwp.size, pbt.size, pquiet.size)
            pts = (_arr_ptr(pxo), _arr_ptr(pwp), _arr_ptr(pbt), _arr_ptr(pquiet))
            ctx = w._motion_ctx = (None, min_size, (pxo, pwp, pbt, pquiet),
                                   pts, None, None, 0, 0)
        y, v = ctx[4], ctx[5]
        if y is None or y.size < pn:
            cap = max(pn, getattr(w, "_p_cap", pn))
            y = w._native_motion_y = np.empty(cap, dtype=np.float64)
            v = w._native_motion_v = np.empty(cap, dtype=np.float64)
            ctx = w._motion_ctx = (ctx[0], ctx[1], ctx[2], ctx[3],
                                   y, v, _arr_ptr(y), _arr_ptr(v))
        if fp is not None:
            pk = getattr(w, "_flow_motion_packed", None)
            if pk is None or pk[0] is not ctx or pk[1] is not st:
                dd = np.empty(8, dtype=np.float64)
                pp = np.empty(9, dtype=np.uint64)
                pts = ctx[3]
                pp[0] = pts[0]; pp[1] = pts[1]; pp[2] = pts[2]; pp[3] = pts[3]
                pp[4] = st[0]; pp[5] = st[1]; pp[6] = st[2]
                pp[7] = ctx[6]; pp[8] = ctx[7]
                dd[5] = float(st[3]); dd[6] = float(st[4]); dd[7] = float(st[5])
                pk = w._flow_motion_packed = (
                    ctx, st, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd = pk[2]
            dd[0] = pn; dd[1] = flow_clock; dd[2] = t_in
            dd[3] = outlet; dd[4] = scale
            fp(pk[4], pk[5])
        else:
            f(int(pn), ctx[3][0], ctx[3][1], ctx[3][2], ctx[3][3],
              float(flow_clock), float(t_in), float(outlet), float(scale),
              st[0], st[1], st[2], st[3], st[4], st[5],
              ctx[6], ctx[7])
        views = getattr(w, "_motion_views", None)
        if views is None or views[0] is not y or views[1] != pn:
            views = w._motion_views = (y, pn, y[:pn], v[:pn], (y[:pn], v[:pn]))
        return views[4]
    except Exception:
        return None


def flow_motion_arrays(age, lane, jitter, birth, bulk_mask, flow, outlet, scale):
    """Array-level entry point used by equivalence tests and callers with arrays."""
    f = _get("shalou_flow_motion")
    if f is None or flow is None or type(flow).__name__ != "GentleFlow":
        return None
    pn = len(age)
    if pn <= 0:
        return None
    try:
        params = _flow_params(flow)
        if params is None:
            return None
        _, _, depth_tab, length_tab, tab_n, area_last = _tables()
        aa = np.ascontiguousarray(age, dtype=np.float64)
        la = np.ascontiguousarray(lane, dtype=np.float64)
        ja = np.ascontiguousarray(jitter, dtype=np.float64)
        ba = np.ascontiguousarray(birth, dtype=np.float64)
        ma = np.ascontiguousarray(bulk_mask, dtype=np.bool_)
        y = np.empty(pn, dtype=np.float64)
        v = np.empty(pn, dtype=np.float64)
        p_depth, p_len = _RIBBON_PTRS[2], _RIBBON_PTRS[3]
        f(int(pn), aa.ctypes.data, la.ctypes.data, ja.ctypes.data,
          ba.ctypes.data, ma.ctypes.data, _flow_params_ptr(flow, params),
          float(outlet), float(scale), p_depth, p_len, int(tab_n),
          float(area_last), 1.0 / float(area_last),
          y.ctypes.data, v.ctypes.data)
        return y, v
    except Exception:
        return None


def flow_motion_one(w, flow, age, lane, jitter, birth, outlet, scale):
    f = _get("shalou_flow_motion_one")
    if f is None or flow is None or type(flow).__name__ != "GentleFlow":
        return None
    fp = _get("shalou_flow_motion_one_packed")
    try:
        st = getattr(flow, "_motion_native_static", None)
        if st is None:
            params = _flow_params(flow)
            if params is None:
                return None
            tables = _tables()
            tab_n, area_last = tables[4], tables[5]
            p_depth, p_len = _RIBBON_PTRS[2], _RIBBON_PTRS[3]
            st = flow._motion_native_static = (
                _flow_params_ptr(flow, params), p_depth, p_len,
                int(tab_n), float(area_last), 1.0 / float(area_last))
        out = getattr(w, "_native_motion_one", None)
        if out is None:
            out = w._native_motion_one = np.empty(2, dtype=np.float64)
            w._native_motion_one_ptr = _arr_ptr(out)
        optr = w._native_motion_one_ptr
        if fp is not None:
            pk = getattr(w, "_flow_motion_one_packed", None)
            if pk is None or pk[0] is not st or pk[1] != optr:
                dd = np.empty(10, dtype=np.float64)
                pp = np.empty(4, dtype=np.uint64)
                pp[0] = st[0]; pp[1] = st[1]; pp[2] = st[2]; pp[3] = optr
                dd[7] = float(st[3]); dd[8] = float(st[4]); dd[9] = float(st[5])
                pk = w._flow_motion_one_packed = (
                    st, optr, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd = pk[2]
            dd[0] = age; dd[1] = lane; dd[2] = jitter; dd[3] = birth
            dd[4] = 1.0; dd[5] = outlet; dd[6] = scale
            fp(pk[4], pk[5])
        else:
            f(float(age), float(lane), float(jitter), float(birth), 1,
              st[0], float(outlet), float(scale), st[1], st[2], st[3],
              st[4], st[5], optr)
        return float(out[0]), float(out[1])
    except Exception:
        return None


def contact_quads(w, band, profile, apex, half, height, outlet, cx, bottom,
                  diameter, uv_height, material):
    f = _get("shalou_contact_quads")
    if f is None:
        return False
    fp = _get("shalou_contact_quads_packed")
    try:
        shape0 = getattr(profile, "_shape_np", None)
        fast = getattr(w, "_contact_quads_fast", None)
        if (fast is not None and fast[0] is band and fast[1] is shape0
                and fast[2] == (1 if material else 0)):
            if fp is not None:
                pk = getattr(w, "_contact_quads_packed", None)
                if pk is None or pk[0] is not fast:
                    dd = np.empty(16, dtype=np.float64)
                    pp = np.empty(4, dtype=np.uint64)
                    dd[0] = fast[3]; dd[1] = fast[4]; dd[2] = fast[5]
                    dd[3] = fast[6]; dd[4] = fast[9]; dd[14] = fast[2]
                    dd[15] = fast[12]
                    pp[0] = fast[7]; pp[1] = fast[8]
                    pp[2] = fast[10]; pp[3] = fast[11]
                    pk = w._contact_quads_packed = (
                        fast, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
                dd = pk[1]
                dd[5] = profile.radius
                dd[6] = apex; dd[7] = half; dd[8] = height
                dd[9] = outlet; dd[10] = cx; dd[11] = bottom
                dd[12] = diameter; dd[13] = uv_height
                return bool(fp(pk[3], pk[4]))
            ok = f(
                int(fast[3]), fast[4], fast[5], int(fast[6]),
                fast[7], fast[8], int(fast[9]), fast[10],
                float(profile.radius), float(apex), float(half), float(height),
                float(outlet), float(cx), float(bottom), float(diameter),
                float(uv_height), fast[2], fast[11], fast[12])
            return bool(ok)
        v = getattr(band, "_v", None)
        if (not hasattr(v, "typecode") or v.typecode != "f"
                or len(v) < 128):
            return False
        shape = getattr(profile, "_shape_np", None)
        if (not isinstance(shape, np.ndarray) or shape.dtype != np.float64
                or not shape.flags.c_contiguous or shape.size < 2):
            return False
        ctx = getattr(w, "_contact_quads_ctx", None)
        if ctx is None or ctx[0] is not band or ctx[1] is not v:
            view = np.frombuffer(v, dtype=np.float32)
            if not view.flags.writeable:
                return False
            ctx = w._contact_quads_ctx = (
                band, v, view, view.ctypes.data, len(view))
        lift = getattr(profile.heap, "lift", None)
        if lift:
            fn = lift[1]
            sh = getattr(fn, "__self__", None)
            if sh is None:
                return False
            sc = getattr(w, "_contact_shoulder_ctx", None)
            if sc is None or sc[0] is not sh:
                xs = np.ascontiguousarray(sh.xs, dtype=np.float64)
                vals = np.ascontiguousarray(sh.values, dtype=np.float64)
                sc = w._contact_shoulder_ctx = (
                    sh, float(sh.width), xs, vals, xs.ctypes.data,
                    vals.ctypes.data, len(xs))
            has_lift = 1
            lift_scale = float(lift[0])
            sh_width, nsh = sc[1], sc[6]
            sh_xs_ptr, sh_vals_ptr = sc[4], sc[5]
        else:
            has_lift = 0
            lift_scale = sh_width = 0.0
            nsh = 0
            sh_xs_ptr = sh_vals_ptr = 0
        sptr = getattr(profile, "_shape_ptr", None)
        if sptr is None:
            sptr = shape.ctypes.data
        mat_flag = 1 if material else 0
        nquads = int(ctx[4] // 16)
        ok = f(
            int(has_lift), lift_scale, sh_width, int(nsh),
            sh_xs_ptr, sh_vals_ptr, int(shape.size), sptr,
            float(profile.radius), float(apex), float(half), float(height),
            float(outlet), float(cx), float(bottom), float(diameter),
            float(uv_height), mat_flag, ctx[3], nquads)
        if ok and isinstance(shape, np.ndarray) and shape is shape0:
            try:
                w._contact_quads_fast = (
                    band, shape, mat_flag, int(has_lift), lift_scale, sh_width,
                    int(nsh), sh_xs_ptr, sh_vals_ptr, int(shape.size), sptr,
                    ctx[3], nquads)
            except Exception:
                pass
        return bool(ok)
    except Exception:
        return False


def _rough_ptr(w, rough_arr):
    if (isinstance(rough_arr, np.ndarray) and rough_arr.dtype == np.float64
            and rough_arr.flags.c_contiguous):
        return _arr_ptr(rough_arr), len(rough_arr)
    n = len(rough_arr)
    last = getattr(w, "_rough_native_cache", None)
    if last is not None and last[0] is rough_arr and last[2] == n:
        return last[1], n
    scratch = getattr(w, "_upper_rough_buf", None)
    if scratch is None or scratch.size != n:
        scratch = w._upper_rough_buf = np.empty(max(n, 1), dtype=np.float64)
        w._upper_rough_buf_ptr = scratch.ctypes.data
    if n:
        scratch[:n] = rough_arr
    ptr = w._upper_rough_buf_ptr
    w._rough_native_cache = (rough_arr, ptr, n)
    w._rough_native_scratch = (rough_arr, scratch, ptr)
    return ptr, n


def upper_quads(w, carve, band, cx, Ri, level, d, b, half_chord, top, band_w,
                rough_arr, nr, env, walls, n):
    f = _get("shalou_upper_quads")
    if f is None:
        return False
    fp = _get("shalou_upper_quads_packed")
    try:
        fc = getattr(w, "_upper_quads_fast", None)
        if fp is not None:
            if (fc is not None and fc[0] is fp and fc[1] is carve
                    and fc[2] is band and fc[3] is walls
                    and fc[4] is rough_arr):
                dd = fc[5]
                dd[0] = cx; dd[1] = Ri; dd[2] = level; dd[3] = d
                dd[4] = b; dd[5] = half_chord; dd[6] = top; dd[7] = band_w
                dd[9] = env
                return bool(fp(fc[7], fc[8]))
        elif (fc is not None and fc[0] is f and fc[1] is carve
                and fc[2] is band and fc[3] is walls
                and fc[4] is rough_arr):
            args = fc[5]
            args[0] = float(cx)
            args[1] = float(Ri)
            args[2] = float(level)
            args[3] = float(d)
            args[4] = float(b)
            args[5] = float(half_chord)
            args[6] = float(top)
            args[7] = float(band_w)
            args[10] = float(env)
            return bool(f(*args))
        v = getattr(carve, "_v", None)
        bv = getattr(band, "_v", None)
        if (not hasattr(v, "typecode") or v.typecode != "f"
                or not hasattr(bv, "typecode") or bv.typecode != "f"):
            return False
        views = getattr(w, "_upper_native_views", None)
        if views is None or views[0] is not carve or views[1] is not band:
            try:
                cv = np.frombuffer(v, dtype=np.float32)
                bvv = np.frombuffer(bv, dtype=np.float32)
            except Exception:
                return False
            if not cv.flags.writeable or not bvv.flags.writeable:
                return False
            views = w._upper_native_views = (
                carve, band, cv, bvv, cv.ctypes.data, bvv.ctypes.data)
        if isinstance(rough_arr, np.ndarray) and rough_arr.dtype == np.float64 \
                and rough_arr.flags.c_contiguous:
            rptr = _arr_ptr(rough_arr)
            rlen = len(rough_arr)
        else:
            rptr, rlen = _rough_ptr(w, rough_arr)
        wa = getattr(w, "_upper_walls_native", None)
        if wa is None or wa[0] is not walls:
            wa = w._upper_walls_native = (
                walls, np.ascontiguousarray(walls, dtype=np.float64))
            wa = w._upper_walls_native = (walls, wa[1], wa[1].ctypes.data)
        walls_ptr = wa[2]
        if fp is not None:
            dd = np.empty(14, dtype=np.float64)
            pp = np.empty(4, dtype=np.uint64)
            dd[0] = cx; dd[1] = Ri; dd[2] = level; dd[3] = d
            dd[4] = b; dd[5] = half_chord; dd[6] = top; dd[7] = band_w
            dd[8] = rlen; dd[9] = env; dd[10] = len(wa[1]); dd[11] = n
            dd[12] = len(carve); dd[13] = len(band)
            pp[0] = rptr; pp[1] = walls_ptr
            pp[2] = views[4]; pp[3] = views[5]
            dptr = _arr_ptr(dd)
            pptr = _arr_ptr(pp)
            w._upper_quads_fast = (
                fp, carve, band, walls, rough_arr, dd, pp, dptr, pptr)
            return bool(fp(dptr, pptr))
        args = [
            float(cx), float(Ri), float(level), float(d), float(b),
            float(half_chord), float(top), float(band_w),
            rptr, int(rlen), float(env), walls_ptr, len(wa[1]),
            int(n), views[4], int(len(carve)), views[5], int(len(band))]
        ok = bool(f(*args))
        if ok:
            w._upper_quads_fast = (f, carve, band, walls, rough_arr, args)
        return ok
    except Exception:
        return False


def mound_draw(w, carve, band, profile, fixed, cx, bottom, top, apex, strength,
               diameter, max_width, band_w, flow):
    f = _get("shalou_mound_draw")
    if f is None or profile is None:
        return None
    fp = _get("shalou_mound_draw_packed")
    try:
        fc = getattr(w, "_mound_draw_fast", None)
        if fp is not None:
            if (fc is not None and fc[0] is fp and fc[1] is carve
                    and fc[2] is band and fc[3] is profile
                    and fc[4] is fixed and fc[5] is flow):
                dd = fc[6]
                dd[0] = cx
                dd[2] = bottom
                dd[3] = top
                dd[4] = apex
                dd[5] = strength
                dd[6] = diameter
                dd[7] = max_width
                dd[8] = band_w
                if not fp(fc[8], fc[9]):
                    return None
                out = fc[10]
                return int(out[0]), int(out[1])
        elif (fc is not None and fc[0] is f and fc[1] is carve
                and fc[2] is band and fc[3] is profile
                and fc[4] is fixed and fc[5] is flow):
            args = fc[6]
            args[0] = float(cx)
            args[2] = float(bottom)
            args[3] = float(top)
            args[4] = float(apex)
            args[5] = float(strength)
            args[6] = float(diameter)
            args[7] = float(max_width)
            args[8] = float(band_w)
            if not f(*args):
                return None
            out = fc[7]
            return int(out[0]), int(out[1])
        heap = getattr(profile, "heap", None)
        columns = getattr(heap, "columns", None)
        if columns is None:
            return None
        v = getattr(carve, "_v", None)
        bv = getattr(band, "_v", None)
        if (not hasattr(v, "typecode") or v.typecode != "f"
                or not hasattr(bv, "typecode") or bv.typecode != "f"
                or len(carve) != len(band)):
            return None
        views = getattr(w, "_mound_native_views", None)
        if views is None or views[0] is not carve or views[1] is not band:
            try:
                cv = np.frombuffer(v, dtype=np.float32)
                bvv = np.frombuffer(bv, dtype=np.float32)
            except Exception:
                return None
            if not cv.flags.writeable or not bvv.flags.writeable:
                return None
            views = w._mound_native_views = (
                carve, band, cv, bvv, cv.ctypes.data, bvv.ctypes.data)
        shape = getattr(profile, "_shape_np", None)
        if (isinstance(shape, np.ndarray) and shape.dtype == np.float64
                and shape.flags.c_contiguous and shape.size >= 2):
            shape_len = shape.size
            sptr = getattr(profile, "_shape_ptr", None)
            if sptr is None:
                sptr = shape.ctypes.data
        else:
            shape = profile.shape
            shape_len = len(shape)
            sbuf = getattr(w, "_native_shape_buf", None)
            if sbuf is None or sbuf.size != shape_len:
                sbuf = w._native_shape_buf = np.empty(shape_len, dtype=np.float64)
                w._native_shape_buf_ptr = sbuf.ctypes.data
            if shape_len:
                sbuf[:] = shape
            sptr = w._native_shape_buf_ptr
        fa = getattr(w, "_native_fixed_knots", None)
        if fa is None or fa[0] is not fixed:
            fa_arr = np.ascontiguousarray(fixed, dtype=np.float64)
            fa = w._native_fixed_knots = (fixed, fa_arr, fa_arr.ctypes.data)
        fixed_ptr = fa[2]
        lift = getattr(heap, "lift", None)
        has_lift = 1 if lift else 0
        lift_scale = float(lift[0]) if lift else 1.0
        shoulder = getattr(columns, "shoulder", None)
        if has_lift and shoulder is None:
            return None
        if shoulder is not None:
            sa = getattr(w, "_native_shoulder", None)
            if sa is None or sa[0] is not shoulder:
                xs_arr = np.ascontiguousarray(shoulder.xs, dtype=np.float64)
                vs_arr = np.ascontiguousarray(shoulder.values, dtype=np.float64)
                sa = w._native_shoulder = (
                    shoulder, float(shoulder.width), xs_arr, vs_arr,
                    xs_arr.ctypes.data, vs_arr.ctypes.data)
            sh_width = sa[1]
            sh_xs_ptr, sh_vals_ptr, nsh = sa[4], sa[5], len(sa[2])
        else:
            sh_width = 0.0
            if getattr(w, "_native_empty_double", None) is None:
                w._native_empty_double = np.zeros(1, dtype=np.float64)
                w._native_empty_double2 = np.zeros(1, dtype=np.float64)
                w._native_empty_double_ptr = w._native_empty_double.ctypes.data
                w._native_empty_double2_ptr = w._native_empty_double2.ctypes.data
            sh_xs_ptr = w._native_empty_double_ptr
            sh_vals_ptr = w._native_empty_double2_ptr
            nsh = 0
        if flow is not None:
            max_nodes = int(getattr(flow, "_max_nodes", 0))
            if max_nodes <= 0:
                return None
            buf = getattr(flow, "_native_v", None)
            if buf is None or len(buf) != max_nodes * 2 * 7:
                from array import array
                buf = array("f", [0.0]) * (max_nodes * 2 * 7)
                flow._native_v = buf
                fv = np.frombuffer(buf, dtype=np.float32)
                flow._native_v_np = fv
                flow._native_v_ptr = fv.ctypes.data
            fv = getattr(flow, "_native_v_np", None)
            if fv is None or not fv.flags.writeable:
                return None
            fv_ptr = flow._native_v_ptr
            gcx, g_radius, gbase, _ = flow["sand_geometry"]
            fcx, frad, fbase = float(gcx), float(g_radius), float(gbase)
        else:
            max_nodes = 0
            if getattr(w, "_native_empty_float", None) is None:
                w._native_empty_float = np.zeros(1, dtype=np.float32)
                w._native_empty_float_ptr = w._native_empty_float.ctypes.data
            fv_ptr = w._native_empty_float_ptr
            fcx = frad = fbase = 0.0
        out = getattr(w, "_mound_native_out", None)
        if out is None:
            out = w._mound_native_out = np.zeros(2, dtype=np.int32)
            w._mound_native_out_ptr = out.ctypes.data
        if fp is not None:
            dd = np.empty(21, dtype=np.float64)
            pp = np.empty(8, dtype=np.uint64)
            dd[0] = cx; dd[1] = profile.radius; dd[2] = bottom; dd[3] = top
            dd[4] = apex; dd[5] = strength; dd[6] = diameter
            dd[7] = max_width; dd[8] = band_w
            dd[9] = shape_len; dd[10] = len(fa[1])
            dd[11] = has_lift; dd[12] = lift_scale; dd[13] = sh_width
            dd[14] = nsh; dd[15] = len(carve); dd[16] = len(band)
            dd[17] = fcx; dd[18] = frad; dd[19] = fbase
            dd[20] = max_nodes
            pp[0] = sptr; pp[1] = fixed_ptr
            pp[2] = sh_xs_ptr; pp[3] = sh_vals_ptr
            pp[4] = views[4]; pp[5] = views[5]
            pp[6] = fv_ptr; pp[7] = w._mound_native_out_ptr
            dptr = _arr_ptr(dd)
            pptr = _arr_ptr(pp)
            w._mound_draw_fast = (
                fp, carve, band, profile, fixed, flow, dd, pp, dptr, pptr, out)
            if not fp(dptr, pptr):
                return None
            return int(out[0]), int(out[1])
        args = [
            float(cx), float(profile.radius), float(bottom), float(top),
            float(apex), float(strength), float(diameter), float(max_width),
            float(band_w), sptr, shape_len,
            fixed_ptr, len(fa[1]),
            int(has_lift), float(lift_scale), float(sh_width),
            sh_xs_ptr, sh_vals_ptr, nsh,
            views[4], int(len(carve)), views[5], int(len(band)),
            fcx, frad, fbase,
            fv_ptr, int(max_nodes), w._mound_native_out_ptr]
        if not f(*args):
            return None
        w._mound_draw_fast = (f, carve, band, profile, fixed, flow, args, out)
        return int(out[0]), int(out[1])
    except Exception:
        return None


def particle_step(w, pn, c, motion=None):
    f = _get("shalou_particle_step")
    if f is None or pn <= 0:
        return None
    try:
        ctx = getattr(w, "_particle_native_ctx", None)
        if ctx is None or ctx[1] < pn:
            px, py, pvy = w.px, w.py, w.pvy
            pxo, pwp, pwa, psz, pdt = w.pxo, w.pwp, w.pwa, w.psz, w.pdt
            for a in (px, py, pvy):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.size < pn or not a.flags.c_contiguous
                        or not a.flags.writeable):
                    return None
            for a in (pxo, pwp, pwa, psz, pdt):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.size < pn or not a.flags.c_contiguous):
                    return None
            min_size = min(a.size for a in (px, py, pvy, pxo, pwp, pwa, psz, pdt))
            pts = (px.ctypes.data, py.ctypes.data, pvy.ctypes.data,
                   pxo.ctypes.data, pwp.ctypes.data, pwa.ctypes.data,
                   psz.ctypes.data, pdt.ctypes.data)
            hit_idx = np.empty(max(pn, getattr(w, "_p_cap", pn)), dtype=np.int64)
            hit_dt = np.empty(hit_idx.size, dtype=np.float64)
            out = np.empty(8, dtype=np.float64)
            w._native_hit_idx = hit_idx
            w._native_hit_dt = hit_dt
            w._native_step_out = out
            ctx = w._particle_native_ctx = (
                None, min_size, pts, hit_idx, hit_dt, out,
                hit_idx.ctypes.data, hit_dt.ctypes.data, out.ctypes.data)
        hit_idx, hit_dt, out = ctx[3], ctx[4], ctx[5]
        if hit_idx.size < pn:
            cap = max(pn, getattr(w, "_p_cap", pn))
            hit_idx = w._native_hit_idx = np.empty(cap, dtype=np.int64)
            hit_dt = w._native_hit_dt = np.empty(cap, dtype=np.float64)
            ctx = w._particle_native_ctx = (
                ctx[0], ctx[1], ctx[2], hit_idx, hit_dt, out,
                hit_idx.ctypes.data, hit_dt.ctypes.data, ctx[8])
        if motion is not None:
            my, mv = motion
            if (not isinstance(my, np.ndarray) or not isinstance(mv, np.ndarray)
                    or my.dtype != np.float64 or mv.dtype != np.float64
                    or my.size < pn or mv.size < pn
                    or not my.flags.c_contiguous or not mv.flags.c_contiguous):
                return None
            my_ptr = my.ctypes.data
            mv_ptr = mv.ctypes.data
        else:
            dummy = getattr(w, "_native_dummy1", None)
            if dummy is None:
                dummy = w._native_dummy1 = np.zeros(1, dtype=np.float64)
                w._native_dummy1_ptr = dummy.ctypes.data
            my_ptr = mv_ptr = w._native_dummy1_ptr
        curve = c.get("curve")
        if curve is not None and len(curve[0]) > 1:
            cx_arr, cy_arr, x0, scale, n1 = curve
            if (not isinstance(cx_arr, np.ndarray) or cx_arr.dtype != np.float64
                    or not cx_arr.flags.c_contiguous):
                cx_arr = np.ascontiguousarray(cx_arr, dtype=np.float64)
            if (not isinstance(cy_arr, np.ndarray) or cy_arr.dtype != np.float64
                    or not cy_arr.flags.c_contiguous):
                cy_arr = np.ascontiguousarray(cy_arr, dtype=np.float64)
            has_curve = 1
            curve_n = len(cx_arr)
            cx_ptr = cx_arr.ctypes.data
            cy_ptr = cy_arr.ctypes.data
        else:
            has_curve = 0
            curve_n = 0
            cx_ptr = cy_ptr = my_ptr
            x0 = scale = n1 = 0.0
        quiet = c.get("quiet")
        if quiet is not None:
            if (not isinstance(quiet, np.ndarray) or quiet.dtype != np.float64
                    or quiet.size < pn or not quiet.flags.c_contiguous):
                return None
            has_quiet = 1
            quiet_ptr = quiet.ctypes.data
        else:
            has_quiet = 0
            quiet_ptr = my_ptr
        sprite_pitch = (float(c["sprite_pitch"])
                        if "sprite_pitch" in c else -1.0)
        pts = ctx[2]
        nhit = f(
            int(pn), pts[0], pts[1], pts[2], pts[3], pts[4], pts[5],
            pts[6], pts[7],
            1 if motion is not None else 0, my_ptr, mv_ptr,
            float(c["g"]), float(c["g_abs"]), float(c["mound_top"]),
            float(c["contact_ceiling"]), float(c["kill_inset"]),
            float(c["shrink_ramp"]), float(c["gen_y"]), float(c["lower_cut"]),
            float(c["lower_top"]), float(c["lower_center"]),
            float(c["tube_lim"]), float(c["Ri2"]), float(c["lower_bot"]),
            float(c["source_speed"]), float(c["shrink_min"]),
            float(c["shrink_sat"]), float(c["source_speed_squared"]),
            float(c["cx"]), float(c["peak_offset"]), sprite_pitch,
            int(has_curve), int(curve_n), cx_ptr, cy_ptr,
            float(x0), float(scale), float(n1),
            int(has_quiet), quiet_ptr,
            ctx[6], ctx[7], ctx[8])
        return hit_idx[:nhit], hit_dt[:nhit], float(out[0])
    except Exception:
        return None


def particle_step_fast(w, pn, g, g_abs, mound_top, contact_ceiling,
                       kill_inset, shrink_ramp, gen_y, lower_cut,
                       lower_top, lower_center, tube_lim, Ri2, lower_bot,
                       source_speed, shrink_min, shrink_sat,
                       source_speed_squared, cx, peak_offset, sprite_pitch,
                       curve, quiet, motion):
    f = _get("shalou_particle_step")
    if f is None or pn <= 0:
        return None
    fp = _get("shalou_particle_step_packed")
    try:
        ctx = getattr(w, "_particle_native_ctx", None)
        if ctx is None or ctx[1] < pn:
            px, py, pvy = w.px, w.py, w.pvy
            pxo, pwp, pwa, psz, pdt = w.pxo, w.pwp, w.pwa, w.psz, w.pdt
            for a in (px, py, pvy):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.size < pn or not a.flags.c_contiguous
                        or not a.flags.writeable):
                    return None
            for a in (pxo, pwp, pwa, psz, pdt):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.size < pn or not a.flags.c_contiguous):
                    return None
            min_size = min(a.size for a in (px, py, pvy, pxo, pwp, pwa, psz, pdt))
            pts = (_arr_ptr(px), _arr_ptr(py), _arr_ptr(pvy),
                   _arr_ptr(pxo), _arr_ptr(pwp), _arr_ptr(pwa),
                   _arr_ptr(psz), _arr_ptr(pdt))
            hit_idx = np.empty(max(pn, getattr(w, "_p_cap", pn)), dtype=np.int64)
            hit_dt = np.empty(hit_idx.size, dtype=np.float64)
            out = np.empty(8, dtype=np.float64)
            w._native_hit_idx = hit_idx
            w._native_hit_dt = hit_dt
            w._native_step_out = out
            ctx = w._particle_native_ctx = (
                None, min_size, pts, hit_idx, hit_dt, out,
                hit_idx.ctypes.data, hit_dt.ctypes.data, out.ctypes.data)
        hit_idx, hit_dt, out = ctx[3], ctx[4], ctx[5]
        if hit_idx.size < pn:
            cap = max(pn, getattr(w, "_p_cap", pn))
            hit_idx = w._native_hit_idx = np.empty(cap, dtype=np.int64)
            hit_dt = w._native_hit_dt = np.empty(cap, dtype=np.float64)
            ctx = w._particle_native_ctx = (
                ctx[0], ctx[1], ctx[2], hit_idx, hit_dt, out,
                hit_idx.ctypes.data, hit_dt.ctypes.data, ctx[8])
        if motion is not None:
            my, mv = motion
            mviews = getattr(w, "_motion_views", None)
            mctx = getattr(w, "_motion_ctx", None)
            if (mviews is not None and mctx is not None
                    and mviews[1] == pn and mviews[2] is my and mviews[3] is mv
                    and my.size >= pn and mv.size >= pn):
                my_ptr, mv_ptr = mctx[6], mctx[7]
            else:
                if (not isinstance(my, np.ndarray) or not isinstance(mv, np.ndarray)
                        or my.dtype != np.float64 or mv.dtype != np.float64
                        or my.size < pn or mv.size < pn
                        or not my.flags.c_contiguous or not mv.flags.c_contiguous):
                    return None
                my_ptr = _arr_ptr(my)
                mv_ptr = _arr_ptr(mv)
        else:
            dummy = getattr(w, "_native_dummy1", None)
            if dummy is None:
                dummy = w._native_dummy1 = np.zeros(1, dtype=np.float64)
                w._native_dummy1_ptr = _arr_ptr(dummy)
            my_ptr = mv_ptr = w._native_dummy1_ptr
        if curve is not None and len(curve[0]) > 1:
            cx_arr, cy_arr, x0, scale, n1 = curve
            pc = getattr(w, "_particle_curve_ptrs", None)
            if (pc is not None and pc[0] is cx_arr and pc[1] is cy_arr
                    and pc[2] == len(cx_arr)):
                cx_ptr, cy_ptr = pc[3], pc[4]
                curve_n = pc[2]
            elif (isinstance(cx_arr, np.ndarray) and cx_arr.dtype == np.float64
                    and cx_arr.flags.c_contiguous
                    and isinstance(cy_arr, np.ndarray) and cy_arr.dtype == np.float64
                    and cy_arr.flags.c_contiguous):
                curve_n = len(cx_arr)
                cx_ptr = _arr_ptr(cx_arr)
                cy_ptr = _arr_ptr(cy_arr)
                w._particle_curve_ptrs = (cx_arr, cy_arr, curve_n, cx_ptr, cy_ptr)
            else:
                if (not isinstance(cx_arr, np.ndarray) or cx_arr.dtype != np.float64
                        or not cx_arr.flags.c_contiguous):
                    cx_arr = np.ascontiguousarray(cx_arr, dtype=np.float64)
                if (not isinstance(cy_arr, np.ndarray) or cy_arr.dtype != np.float64
                        or not cy_arr.flags.c_contiguous):
                    cy_arr = np.ascontiguousarray(cy_arr, dtype=np.float64)
                curve_n = len(cx_arr)
                cx_ptr = _arr_ptr(cx_arr)
                cy_ptr = _arr_ptr(cy_arr)
                w._particle_curve_ptrs = (cx_arr, cy_arr, curve_n, cx_ptr, cy_ptr)
            has_curve = 1
        else:
            has_curve = 0
            curve_n = 0
            cx_ptr = cy_ptr = my_ptr
            x0 = scale = n1 = 0.0
        if quiet is not None:
            pq = getattr(w, "pquiet", None)
            if (pq is not None and getattr(quiet, "base", None) is pq
                    and quiet.dtype == np.float64 and quiet.flags.c_contiguous
                    and quiet.size >= pn):
                qptr = getattr(w, "_pquiet_ptr_pair", None)
                if qptr is None or qptr[0] is not pq:
                    qptr = w._pquiet_ptr_pair = (pq, _arr_ptr(pq))
                quiet_ptr = qptr[1]
                has_quiet = 1
            else:
                if (not isinstance(quiet, np.ndarray) or quiet.dtype != np.float64
                        or quiet.size < pn or not quiet.flags.c_contiguous):
                    return None
                has_quiet = 1
                quiet_ptr = _arr_ptr(quiet)
        else:
            has_quiet = 0
            quiet_ptr = my_ptr
        pts = ctx[2]
        if fp is not None:
            st = getattr(w, "_particle_packed_fast", None)
            if st is None or st[0] is not ctx:
                dd = np.empty(28, dtype=np.float64)
                pp = np.empty(16, dtype=np.uint64)
                for i in range(8):
                    pp[i] = pts[i]
                pp[13] = ctx[6]
                pp[14] = ctx[7]
                pp[15] = ctx[8]
                st = w._particle_packed_fast = (
                    ctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd, pp = st[1], st[2]
            dd[0] = pn
            dd[1] = g; dd[2] = g_abs; dd[3] = mound_top
            dd[4] = contact_ceiling; dd[5] = kill_inset
            dd[6] = shrink_ramp; dd[7] = gen_y; dd[8] = lower_cut
            dd[9] = lower_top; dd[10] = lower_center; dd[11] = tube_lim
            dd[12] = Ri2; dd[13] = lower_bot; dd[14] = source_speed
            dd[15] = shrink_min; dd[16] = shrink_sat
            dd[17] = source_speed_squared; dd[18] = cx
            dd[19] = peak_offset; dd[20] = sprite_pitch
            dd[21] = 1 if motion is not None else 0
            dd[22] = has_curve; dd[23] = curve_n
            dd[24] = x0; dd[25] = scale; dd[26] = n1
            dd[27] = has_quiet
            pp[8] = my_ptr; pp[9] = mv_ptr
            pp[10] = cx_ptr; pp[11] = cy_ptr; pp[12] = quiet_ptr
            nhit = fp(st[3], st[4])
        else:
            nhit = f(
                int(pn), pts[0], pts[1], pts[2], pts[3], pts[4], pts[5],
                pts[6], pts[7],
                1 if motion is not None else 0, my_ptr, mv_ptr,
                g, g_abs, mound_top, contact_ceiling, kill_inset, shrink_ramp,
                gen_y, lower_cut, lower_top, lower_center, tube_lim, Ri2,
                lower_bot, source_speed, shrink_min, shrink_sat,
                source_speed_squared, cx, peak_offset, sprite_pitch,
                int(has_curve), int(curve_n), cx_ptr, cy_ptr,
                x0, scale, n1,
                int(has_quiet), quiet_ptr,
                ctx[6], ctx[7], ctx[8])
        return hit_idx[:nhit], hit_dt[:nhit], float(out[0])
    except Exception:
        return None


def physics_step_fast(w, flow, flow_clock, t_in, outlet, scale, pn,
                      g, g_abs, mound_top, contact_ceiling,
                      kill_inset, shrink_ramp, gen_y, lower_cut,
                      lower_top, lower_center, tube_lim, Ri2, lower_bot,
                      source_speed, shrink_min, shrink_sat,
                      source_speed_squared, cx, peak_offset, sprite_pitch,
                      curve, quiet, frame_dt=None, n_old=None):
    """One native entry per physics frame: flow motion + particle step."""
    fp = _get("shalou_physics_step_packed")
    if fp is None or pn <= 0 or flow is None or type(flow).__name__ != "GentleFlow":
        return None
    try:
        has_curve_in = curve is not None and len(curve[0]) > 1
        curve_x_in = curve[0] if has_curve_in else None
        curve_y_in = curve[1] if has_curve_in else None
        tok = getattr(w, "_phys_step_tok", None)
        if (tok is not None and tok[0] is flow and tok[8] is fp
                and tok[1] is curve_x_in and tok[2] is curve_y_in
                and tok[3] is quiet
                and tok[5] is getattr(w, "_particle_native_ctx", None)
                and tok[16] == getattr(w, "_geom_generation", 0)):
            dd = tok[9]
            dd[0] = float(pn)
            dd[3] = float(mound_top)
            dd[4] = float(contact_ceiling)
            dd[19] = float(peak_offset)
            dd[27] = float(flow_clock)
            if frame_dt is not None and n_old is not None:
                dd[31] = float(frame_dt)
                dd[34] = float(n_old)
            else:
                dd[34] = -1.0
            nhit = fp(tok[11], tok[12])
            out = tok[15]
            return (int(nhit), float(out[0]), int(out[1]), float(out[2]),
                    float(out[3]), int(out[4]), tok[17])
        st = getattr(flow, "_motion_native_static", None)
        if st is None:
            params = _flow_params(flow)
            if params is None:
                return None
            tables = _tables()
            tab_n, area_last = tables[4], tables[5]
            p_depth, p_len = _RIBBON_PTRS[2], _RIBBON_PTRS[3]
            st = flow._motion_native_static = (
                _flow_params_ptr(flow, params), p_depth, p_len,
                int(tab_n), float(area_last), 1.0 / float(area_last))
        mctx = getattr(w, "_motion_ctx", None)
        if mctx is None or mctx[1] < pn:
            pxo, pwp, pbt, pquiet = w.pxo, w.pwp, w.pbt, w.pquiet
            for a in (pxo, pwp, pbt, pquiet):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < pn or not a.flags.c_contiguous):
                    return None
            min_size = min(pxo.size, pwp.size, pbt.size, pquiet.size)
            pts = (_arr_ptr(pxo), _arr_ptr(pwp), _arr_ptr(pbt), _arr_ptr(pquiet))
            mctx = w._motion_ctx = (
                None, min_size, (pxo, pwp, pbt, pquiet), pts, None, None, 0, 0)
        my, mv = mctx[4], mctx[5]
        if my is None or my.size < pn:
            cap = max(pn, getattr(w, "_p_cap", pn))
            my = w._native_motion_y = np.empty(cap, dtype=np.float64)
            mv = w._native_motion_v = np.empty(cap, dtype=np.float64)
            mctx = w._motion_ctx = (
                mctx[0], mctx[1], mctx[2], mctx[3], my, mv,
                _arr_ptr(my), _arr_ptr(mv))
            w._motion_views = None
        ctx = getattr(w, "_particle_native_ctx", None)
        if ctx is None or ctx[1] < pn:
            px, py, pvy = w.px, w.py, w.pvy
            pxo, pwp, pwa, psz, pdt = w.pxo, w.pwp, w.pwa, w.psz, w.pdt
            for a in (px, py, pvy):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.size < pn or not a.flags.c_contiguous
                        or not a.flags.writeable):
                    return None
            for a in (pxo, pwp, pwa, psz, pdt):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.size < pn or not a.flags.c_contiguous):
                    return None
            min_size = min(a.size for a in (px, py, pvy, pxo, pwp, pwa, psz, pdt))
            pts = (_arr_ptr(px), _arr_ptr(py), _arr_ptr(pvy),
                   _arr_ptr(pxo), _arr_ptr(pwp), _arr_ptr(pwa),
                   _arr_ptr(psz), _arr_ptr(pdt))
            hit_idx = np.empty(max(pn, getattr(w, "_p_cap", pn)), dtype=np.int64)
            hit_dt = np.empty(hit_idx.size, dtype=np.float64)
            out = np.empty(8, dtype=np.float64)
            w._native_hit_idx = hit_idx
            w._native_hit_dt = hit_dt
            w._native_step_out = out
            ctx = w._particle_native_ctx = (
                None, min_size, pts, hit_idx, hit_dt, out,
                hit_idx.ctypes.data, hit_dt.ctypes.data, out.ctypes.data)
            w._particle_packed_fast = None
        hit_idx, hit_dt, out = ctx[3], ctx[4], ctx[5]
        if hit_idx.size < pn:
            cap = max(pn, getattr(w, "_p_cap", pn))
            hit_idx = w._native_hit_idx = np.empty(cap, dtype=np.int64)
            hit_dt = w._native_hit_dt = np.empty(cap, dtype=np.float64)
            ctx = w._particle_native_ctx = (
                ctx[0], ctx[1], ctx[2], hit_idx, hit_dt, out,
                hit_idx.ctypes.data, hit_dt.ctypes.data, ctx[8])
            w._particle_packed_fast = None
        pts = ctx[2]
        if curve is not None and len(curve[0]) > 1:
            cx_arr, cy_arr, x0, scale_c, n1 = curve
            pc = getattr(w, "_particle_curve_ptrs", None)
            if (pc is not None and pc[0] is cx_arr and pc[1] is cy_arr
                    and pc[2] == len(cx_arr)):
                cx_ptr, cy_ptr, curve_n = pc[3], pc[4], pc[2]
            elif (isinstance(cx_arr, np.ndarray) and cx_arr.dtype == np.float64
                    and cx_arr.flags.c_contiguous
                    and isinstance(cy_arr, np.ndarray) and cy_arr.dtype == np.float64
                    and cy_arr.flags.c_contiguous):
                curve_n = len(cx_arr)
                cx_ptr = _arr_ptr(cx_arr)
                cy_ptr = _arr_ptr(cy_arr)
                w._particle_curve_ptrs = (
                    cx_arr, cy_arr, curve_n, cx_ptr, cy_ptr)
            else:
                return None
            has_curve = 1
        else:
            has_curve = 0
            curve_n = 0
            cx_ptr = cy_ptr = mctx[6]
            x0 = scale_c = n1 = 0.0
        if quiet is not None:
            pq = getattr(w, "pquiet", None)
            if (pq is not None and getattr(quiet, "base", None) is pq
                    and quiet.dtype == np.float64 and quiet.flags.c_contiguous
                    and quiet.size >= pn):
                qptr = getattr(w, "_pquiet_ptr_pair", None)
                if qptr is None or qptr[0] is not pq:
                    qptr = w._pquiet_ptr_pair = (pq, _arr_ptr(pq))
                quiet_ptr = qptr[1]
            else:
                if (not isinstance(quiet, np.ndarray) or quiet.dtype != np.float64
                        or quiet.size < pn or not quiet.flags.c_contiguous):
                    return None
                quiet_ptr = _arr_ptr(quiet)
            has_quiet = 1
        else:
            has_quiet = 0
            quiet_ptr = mctx[6]
        ptr_key = (cx_ptr, cy_ptr, quiet_ptr)
        pmass = getattr(w, "pmass", None)
        if (not isinstance(pmass, np.ndarray) or pmass.dtype != np.float64
                or pmass.size < pn or not pmass.flags.c_contiguous):
            return None
        rows = getattr(w, "_native_hit_rows", None)
        if rows is None or rows.size < hit_idx.size * 4:
            rows = w._native_hit_rows = np.empty(hit_idx.size * 4,
                                                 dtype=np.float64)
            w._native_hit_rows_ptr = rows.ctypes.data
        rows_ptr = w._native_hit_rows_ptr
        pm_ptr = _arr_ptr(pmass)
        pk = getattr(w, "_physics_fused_packed", None)
        if (pk is None or pk[0] is not mctx or pk[1] is not ctx
                or pk[2] != st or pk[3] != ptr_key
                or pk[4] != rows_ptr or pk[5] != pm_ptr):
            dd = np.empty(36, dtype=np.float64)
            pp = np.empty(21, dtype=np.uint64)
            for i in range(8):
                pp[i] = pts[i]
            pp[8] = rows_ptr
            pp[9] = pm_ptr
            pp[10] = cx_ptr
            pp[11] = cy_ptr
            pp[12] = quiet_ptr
            mpts = mctx[3]
            pp[13] = mpts[2]
            pp[14] = mpts[3]
            pp[15] = st[0]
            pp[16] = st[1]
            pp[17] = st[2]
            pp[18] = ctx[6]
            pp[19] = ctx[7]
            pp[20] = ctx[8]
            pk = w._physics_fused_packed = (
                mctx, ctx, st, ptr_key, rows_ptr, pm_ptr,
                dd, pp, _arr_ptr(dd), _arr_ptr(pp))
        dd, pp = pk[6], pk[7]
        dd[0] = float(pn)
        dd[1] = float(g)
        dd[2] = float(g_abs)
        dd[3] = float(mound_top)
        dd[4] = float(contact_ceiling)
        dd[5] = float(kill_inset)
        dd[6] = float(shrink_ramp)
        dd[7] = float(gen_y)
        dd[8] = float(lower_cut)
        dd[9] = float(lower_top)
        dd[10] = float(lower_center)
        dd[11] = float(tube_lim)
        dd[12] = float(Ri2)
        dd[13] = float(lower_bot)
        dd[14] = float(source_speed)
        dd[15] = float(shrink_min)
        dd[16] = float(shrink_sat)
        dd[17] = float(source_speed_squared)
        dd[18] = float(cx)
        dd[19] = float(peak_offset)
        dd[20] = float(sprite_pitch)
        dd[21] = float(has_curve)
        dd[22] = float(curve_n)
        dd[23] = float(x0)
        dd[24] = float(scale_c)
        dd[25] = float(n1)
        dd[26] = float(has_quiet)
        dd[27] = float(flow_clock)
        dd[28] = float(t_in)
        dd[29] = float(outlet)
        dd[30] = float(scale)
        if frame_dt is not None and n_old is not None:
            dd[31] = float(frame_dt)
            dd[34] = float(n_old)
        else:
            dd[31] = 0.0
            dd[34] = -1.0
        dd[32] = float(st[3])
        dd[33] = float(st[4])
        w._phys_step_tok = (
            flow, curve_x_in, curve_y_in, quiet, getattr(w, "_p_cap", 0),
            ctx, mctx, st, fp, dd, pp, pk[8], pk[9], hit_idx, hit_dt, out,
            getattr(w, "_geom_generation", 0), rows)
        nhit = fp(pk[8], pk[9])
        return (int(nhit), float(out[0]), int(out[1]), float(out[2]),
                float(out[3]), int(out[4]), rows)
    except Exception:
        return None


def splash_appearance(w, vertices, scale, grain, contact):
    f = _get("shalou_splash_appearance")
    if f is None:
        return None
    n = w._sn
    if n <= 0 or getattr(vertices, "typecode", None) != "f":
        return None
    palette_key = (w.sand_base, w.sand_light)
    ctx = getattr(w, "_app_native_ctx", None)
    if (ctx is None or ctx[1] < n or ctx[2] is not vertices
            or ctx[9][0].size < n or ctx[13] != palette_key):
        inputs = (w.sx, w.sy, w.svx, w.svy, w.srest, w.sstill,
                  w.sgd, w.shh, w.srw, w.srh)
        for a in inputs:
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or a.size < n or not a.flags.c_contiguous):
                return None
        try:
            v = np.frombuffer(vertices, dtype=np.float32)
        except Exception:
            return None
        palette = np.asarray((*w.sand_base, *w.sand_light), dtype=np.float64)
        if palette.shape != (6,):
            return None
        palette_ptr = palette.ctypes.data
        cap = max(n, 512)
        buf = getattr(w, "_splash_app_buf", None)
        if buf is None or buf[0].size < n:
            buf = w._splash_app_buf = (
                np.empty(cap, dtype=np.float64),
                np.empty(cap, dtype=np.float64),
                np.empty((cap, 4), dtype=np.uint8))
            buf_ptrs = (buf[0].ctypes.data, buf[1].ctypes.data,
                        buf[2].ctypes.data)
            w._splash_app_ptrs = buf_ptrs
        else:
            buf_ptrs = getattr(w, "_splash_app_ptrs", None)
            if buf_ptrs is None:
                buf_ptrs = (buf[0].ctypes.data, buf[1].ctypes.data,
                            buf[2].ctypes.data)
                w._splash_app_ptrs = buf_ptrs
        min_size = min(a.size for a in inputs)
        ptrs = tuple(a.ctypes.data for a in inputs)
        ctx = w._app_native_ctx = (
            None, min_size, vertices, v, v.size, v.ctypes.data,
            ptrs, palette, palette_ptr, buf, buf_ptrs[0], buf_ptrs[1],
            buf_ptrs[2], palette_key)
    v = ctx[3]
    if v.size < 1:
        return None
    strength = max(0., min(1.5, grain / .35))
    center = half = coverage = 0.
    if contact is not None:
        center, half, clearance = contact
        coverage = max(0., min(1., (2.1 * half - clearance) / max(1., .65 * half)))
    ok = f(
        int(n), *ctx[6], int(v.size), ctx[5], ctx[8], float(scale),
        float(strength), float(center), float(half), float(coverage),
        ctx[10], ctx[11], ctx[12])
    if not ok:
        return None
    hw, hh, colours = ctx[9]
    return hw[:n], hh[:n], colours[:n]


def splash_render_direct(w, vertices, scale, grain, contact, chunk,
                         bounds_ptrs, tint_ptrs, chunks):
    """Fused splash appearance + bounds/tint write into chunk buffers."""
    f = _get("shalou_splash_render_direct")
    if f is None:
        return False
    try:
        n = w._sn
        if (n <= 0 or getattr(vertices, "typecode", None) != "f"
                or chunk <= 0 or chunks <= 0 or n > chunk * chunks):
            return False
        for a in (bounds_ptrs, tint_ptrs):
            if (not isinstance(a, np.ndarray) or a.dtype != np.uint64
                    or a.ndim != 1 or not a.flags.c_contiguous
                    or not a.flags.writeable or a.size < chunks):
                return False
        palette_key = (w.sand_base, w.sand_light)
        ctx = getattr(w, "_app_direct_ctx", None)
        if (ctx is None or ctx[1] < n or ctx[2] is not vertices
                or ctx[8] != palette_key):
            inputs = (w.sx, w.sy, w.svx, w.svy, w.srest, w.sstill,
                      w.sgd, w.shh, w.srw, w.srh)
            for a in inputs:
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < n or not a.flags.c_contiguous):
                    return False
            try:
                v = np.frombuffer(vertices, dtype=np.float32)
            except Exception:
                return False
            if v.size < 1:
                return False
            palette = np.asarray((*w.sand_base, *w.sand_light), dtype=np.float64)
            if palette.shape != (6,):
                return False
            ctx = w._app_direct_ctx = (
                inputs, min(a.size for a in inputs), vertices, v, v.size,
                tuple(a.ctypes.data for a in inputs), palette, palette.ctypes.data,
                palette_key)
        v = ctx[3]
        if v.size < 1:
            return False
        strength = max(0., min(1.5, grain / .35))
        center = half = coverage = 0.
        if contact is not None:
            center, half, clearance = contact
            coverage = max(0., min(1., (2.1 * half - clearance)
                                   / max(1., .65 * half)))
        ok = f(
            int(n), *ctx[5], int(v.size), v.ctypes.data, ctx[7], float(scale),
            float(strength), float(center), float(half), float(coverage),
            int(chunk), bounds_ptrs.ctypes.data, tint_ptrs.ctypes.data,
            int(chunks))
        return bool(ok)
    except Exception:
        return False


def splash_render_packed_ready():
    return _get("shalou_splash_render_packed") is not None


def splash_render_packed(w, vertices, scale, grain, contact, chunk,
                         data_ptrs, chunks, data_ptrs_ptr=None):
    """Fused appearance+bounds+tint into packed 20-byte slots (4 bounds texels + tint)."""
    f = _get("shalou_splash_render_packed")
    if f is None:
        return False
    fp = _get("shalou_splash_render_packed_packed")
    try:
        n = w._sn
        if (n <= 0 or getattr(vertices, "typecode", None) != "f"
                or chunk <= 0 or chunks <= 0 or n > chunk * chunks):
            return False
        if (not isinstance(data_ptrs, np.ndarray) or data_ptrs.dtype != np.uint64
                or data_ptrs.ndim != 1 or not data_ptrs.flags.c_contiguous
                or not data_ptrs.flags.writeable or data_ptrs.size < chunks):
            return False
        palette_key = (w.sand_base, w.sand_light)
        ctx = getattr(w, "_app_packed_ctx", None)
        if (ctx is None or ctx[1] < n or ctx[2] is not vertices
                or ctx[8] != palette_key):
            inputs = (w.sx, w.sy, w.svx, w.svy, w.srest, w.sstill,
                      w.sgd, w.shh, w.srw, w.srh)
            for a in inputs:
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < n or not a.flags.c_contiguous):
                    return False
            try:
                v = np.frombuffer(vertices, dtype=np.float32)
            except Exception:
                return False
            if v.size < 1:
                return False
            palette = np.asarray((*w.sand_base, *w.sand_light), dtype=np.float64)
            if palette.shape != (6,):
                return False
            ctx = w._app_packed_ctx = (
                inputs, min(a.size for a in inputs), vertices, v, v.size,
                _arr_ptr(v), tuple(_arr_ptr(a) for a in inputs), palette,
                palette_key, _arr_ptr(palette))
        v = ctx[3]
        if v.size < 1:
            return False
        strength = max(0., min(1.5, grain / .35))
        center = half = coverage = 0.
        if contact is not None:
            center, half, clearance = contact
            coverage = max(0., min(1., (2.1 * half - clearance)
                                   / max(1., .65 * half)))
        pptr = data_ptrs_ptr if data_ptrs_ptr is not None else _arr_ptr(data_ptrs)
        if fp is not None:
            st = getattr(w, "_app_packed_fast", None)
            if st is None or st[0] is not ctx:
                dd = np.empty(9, dtype=np.float64)
                pp = np.empty(13, dtype=np.uint64)
                in_ptrs = ctx[6]
                for i in range(10):
                    pp[i] = in_ptrs[i]
                pp[10] = ctx[5]
                pp[11] = ctx[9]
                st = w._app_packed_fast = (
                    ctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd, pp = st[1], st[2]
            dd[0] = n
            dd[1] = v.size
            dd[2] = scale
            dd[3] = strength
            dd[4] = center
            dd[5] = half
            dd[6] = coverage
            dd[7] = chunk
            dd[8] = chunks
            pp[12] = pptr
            ok = fp(st[3], st[4])
        else:
            ok = f(
                int(n), *ctx[6], int(v.size), ctx[5], ctx[9], float(scale),
                float(strength), float(center), float(half), float(coverage),
                int(chunk), pptr, int(chunks))
        return bool(ok)
    except Exception:
        return False


def marker_vertices_ready():
    return _get("shalou_markers_packed") is not None


def markers(w, upper_height, h_mound, color_base, color_light, phase_base,
            jits, pool_len, up_count, low_count, shape_nodes, up_start,
            inset, size, size_big, alpha, vout_ptr=0, upper_lvl=None,
            upper_frac=None):
    """Native surface-marker geometry + RGBA in pool order; list of 8*n floats."""
    f = _get("shalou_markers_packed")
    if f is None or pool_len <= 0 or pool_len > 64:
        return None
    try:
        prof = getattr(w, "_mound_profile", None)
        if prof is None:
            return None
        lift = getattr(prof.heap, "lift", None)
        sh = None
        lift_scale = 0.0
        if lift:
            fn = lift[1]
            sh = getattr(fn, "__self__", None)
            if sh is None:
                return None
            lift_scale = float(lift[0])
        walls = w._upper_wall_weights
        key = (jits, color_base, color_light, walls, shape_nodes,
               up_count, low_count, pool_len, up_start, inset, size,
               size_big, alpha, sh, lift_scale)
        ctx = getattr(w, "_marker_packed", None)
        if ctx is None or ctx[0] != key:
            p = np.zeros(30, dtype=np.float64)
            ptrs = np.zeros(11, dtype=np.uint64)
            jarr = np.ascontiguousarray(jits, dtype=np.float64)
            if jarr.ndim != 1 or jarr.size < max(up_count, low_count):
                return None
            cb = np.ascontiguousarray(color_base, dtype=np.float64)
            cl = np.ascontiguousarray(color_light, dtype=np.float64)
            if cb.size != 3 or cl.size != 3:
                return None
            warr = np.ascontiguousarray(walls, dtype=np.float64)
            dummy = np.zeros(1, dtype=np.float64)
            if sh is not None:
                xs = np.ascontiguousarray(sh.xs, dtype=np.float64)
                vals = np.ascontiguousarray(sh.values, dtype=np.float64)
                if xs.size != vals.size or xs.size < 2:
                    return None
                sh_xs_ptr, sh_vals_ptr, nsh = xs.ctypes.data, vals.ctypes.data, xs.size
                has_lift, sh_width = 1, float(sh.width)
            else:
                xs = vals = None
                sh_xs_ptr = sh_vals_ptr = dummy.ctypes.data
                nsh = 0
                has_lift, sh_width = 0, 0.0
            out = np.empty(64 * 8, dtype=np.float64)
            out_n = np.zeros(1, dtype=np.int32)
            p[0] = up_count; p[1] = low_count; p[2] = pool_len
            p[3] = shape_nodes; p[7] = has_lift; p[8] = lift_scale
            p[9] = sh_width; p[10] = nsh; p[12] = warr.size
            p[25] = up_start; p[26] = inset; p[27] = size
            p[28] = size_big; p[29] = alpha
            ptrs[1] = sh_xs_ptr; ptrs[2] = sh_vals_ptr
            ptrs[3] = jarr.ctypes.data; ptrs[5] = warr.ctypes.data
            ptrs[6] = cb.ctypes.data; ptrs[7] = cl.ctypes.data
            ptrs[8] = out.ctypes.data; ptrs[9] = out_n.ctypes.data
            ctx = w._marker_packed = (
                key, p, ptrs, jarr, cb, cl, warr, xs, vals, dummy, out, out_n,
                _arr_ptr(p), _arr_ptr(ptrs))

        _, p, ptrs, jarr, cb, cl, warr, xs, vals, dummy, out, out_n, p_ptr, ptrs_ptr = ctx
        shape = getattr(prof, "_shape_np", None)
        sptr = getattr(prof, "_shape_ptr", None)
        if (sptr is None or not isinstance(shape, np.ndarray)
                or shape.size < 2 or shape.size > 1024):
            shape = np.ascontiguousarray(prof.shape, dtype=np.float64)
            if shape.size < 2 or shape.size > 1024:
                return None
            sptr = shape.ctypes.data
        p[6] = shape.size
        ptrs[0] = sptr
        rough = w._upper_rough_now()
        if rough is not None and len(rough):
            rc = getattr(w, "_marker_rough_cache", None)
            if rc is not None and rc[0] is rough and rc[2] == len(rough):
                rptr, nr = rc[1], rc[2]
            elif (isinstance(rough, np.ndarray) and rough.dtype == np.float64
                    and rough.flags.c_contiguous):
                nr = rough.size
                rptr = _arr_ptr(rough)
                w._marker_rough_cache = (rough, rptr, nr)
            else:
                rptr, nr = _rough_ptr(w, rough)
        else:
            rptr, nr = dummy.ctypes.data, 0
        p[11] = nr
        ptrs[4] = rptr
        p[4] = float(w._R_inner)
        p[5] = float(w._cx)
        if upper_height > 0.0 and up_count > 0:
            frac = 1.0 - (w._upper_sand_fraction() if upper_frac is None
                          else upper_frac)
            d, b = w._upper_funnel_params(frac, upper_height)
            lvl = float(w._upper_level_for(upper_height)
                        if upper_lvl is None else upper_lvl)
            p[13] = float(upper_height); p[14] = float(frac)
            p[15] = float(d); p[16] = float(b)
            p[17] = lvl; p[18] = lvl; p[19] = float(w._upper_sand_bot)
        else:
            p[13] = float(upper_height)
            p[14] = p[15] = p[16] = p[17] = p[18] = p[19] = 0.0
        p[20] = float(h_mound)
        p[21] = float(w._lower_sand_bot)
        p[22] = float(w._mound_apex())
        p[23] = float(prof.radius)
        p[24] = float(phase_base)
        ptrs[10] = int(vout_ptr)
        if not f(p_ptr, ptrs_ptr):
            return None
        n_used = int(out_n[0])
        if n_used < 0 or n_used > pool_len:
            return None
        if vout_ptr:
            return n_used
        return out[:n_used * 8].tolist(), n_used
    except Exception:
        return None

def neck_quads(w, band, side, cx, su, anchor, upper_sand_bot):
    """Fill the packed quad band from the neck side polyline (default path)."""
    f = _get("shalou_neck_quads")
    if f is None:
        return False
    fp = _get("shalou_neck_quads_packed")
    try:
        v = getattr(band, "_v", None)
        if not hasattr(v, "typecode") or v.typecode != "f":
            return False
        nq = len(band)
        if nq <= 0 or len(v) < nq * 16:
            return False
        ctx = getattr(w, "_neck_quads_ctx", None)
        if ctx is None or ctx[0] is not band or ctx[1] is not v:
            view = np.frombuffer(v, dtype=np.float32)
            if not view.flags.writeable or view.size < nq * 16:
                return False
            ctx = w._neck_quads_ctx = (band, v, view, view.ctypes.data)
        nside = len(side)
        if nside < 0:
            return False
        if nside:
            from array import array as _array
            flat = _array("d", [c for pair in side for c in pair])
            addr = flat.buffer_info()[0]
        else:
            addr = 0
        uv_mode = 1 if su is not None else 0
        if fp is not None:
            st = getattr(w, "_neck_quads_packed", None)
            if st is None or st[0] is not ctx:
                dd = np.empty(7, dtype=np.float64)
                pp = np.empty(2, dtype=np.uint64)
                pp[0] = ctx[3]
                st = w._neck_quads_packed = (ctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd, pp = st[1], st[2]
            dd[0] = nq; dd[1] = nside; dd[2] = cx; dd[3] = uv_mode
            dd[4] = su if su is not None else 0.0
            dd[5] = anchor; dd[6] = upper_sand_bot
            pp[1] = addr
            ok = fp(st[3], st[4])
        else:
            ok = f(int(nq), ctx[3], int(nside), addr, float(cx), int(uv_mode),
                   float(su) if su is not None else 0.0, float(anchor),
                   float(upper_sand_bot))
        return bool(ok)
    except Exception:
        return False


_MOUND_LIFT_CACHE = {}
_MOUND_COL_OUT = None


def _mound_query_ctx(profile):
    ctx = getattr(profile, "_native_contact", None)
    if ctx is not None:
        return ctx
    shape = getattr(profile, "_shape_np", None)
    if (not isinstance(shape, np.ndarray) or shape.dtype != np.float64
            or not shape.flags.c_contiguous or shape.size < 2):
        return None
    sptr = getattr(profile, "_shape_ptr", None)
    if sptr is None:
        sptr = shape.ctypes.data
    radius = float(profile.radius)
    lift = getattr(profile.heap, "lift", None)
    if lift:
        fn = lift[1]
        sh = getattr(fn, "__self__", None)
        if sh is None:
            return None
        key = id(sh)
        lc = _MOUND_LIFT_CACHE.get(key)
        if lc is None or lc[0] is not sh:
            xs = np.ascontiguousarray(sh.xs, dtype=np.float64)
            vals = np.ascontiguousarray(sh.values, dtype=np.float64)
            if xs.size != vals.size or xs.size < 2:
                return None
            lc = (sh, float(sh.width), xs, vals, xs.ctypes.data,
                  vals.ctypes.data, xs.size)
            if len(_MOUND_LIFT_CACHE) >= 32:
                _MOUND_LIFT_CACHE.clear()
            _MOUND_LIFT_CACHE[key] = lc
        has_lift, lift_scale = 1, float(lift[0])
        sh_width, sh_xs_ptr, sh_vals_ptr, nsh = lc[1], lc[4], lc[5], lc[6]
    else:
        has_lift = 0
        lift_scale = sh_width = 0.0
        sh_xs_ptr = sh_vals_ptr = 0
        nsh = 0
    ctx = (sptr, int(shape.size), radius, int(has_lift), lift_scale,
           sh_width, sh_xs_ptr, sh_vals_ptr, int(nsh))
    try:
        profile._native_contact = ctx
    except Exception:
        pass
    return ctx


_SPLASH_EMIT_FIELDS = ("sx", "sy", "svx", "svy", "shw", "shh", "sgd",
                       "srest", "sstill", "shas", "saway", "srw", "srh",
                       "stag", "sdt")


def splash_emit_prepare(w, profile, cx, lower_bot, lift_px):
    """Validate/caches for the batched air-splash native emitter.

    Must be called before consuming splash RNG draws; returns None so the
    caller can keep the Python fallback path when unavailable.
    """
    fp = _get("shalou_splash_emit_batch_packed")
    if fp is None or profile is None:
        return None
    try:
        g = getattr(profile, "_native_contact", None)
        if g is None:
            g = _mound_query_ctx(profile)
        if g is None:
            return None
        cap = getattr(w, "_s_cap", 0)
        ctx = getattr(w, "_splash_emit_ctx", None)
        if (ctx is not None and ctx[0] is g and ctx[1] == cx
                and ctx[2] == lower_bot and ctx[3] == lift_px
                and ctx[4] == cap):
            return ctx[5]
        arrays = tuple(getattr(w, name, None) for name in _SPLASH_EMIT_FIELDS)
        n = getattr(w, "_sn", 0)
        for a in arrays:
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or not a.flags.c_contiguous
                    or not a.flags.writeable or a.size < n or a.size != cap):
                return None
        dd = np.empty(12, dtype=np.float64)
        pp = np.empty(20, dtype=np.uint64)
        counts = np.zeros(2, dtype=np.int32)
        dd[2] = float(g[2])
        dd[3] = float(g[3])
        dd[4] = float(g[4])
        dd[5] = float(g[5])
        dd[6] = float(g[1])
        dd[7] = float(g[8])
        dd[8] = float(cx)
        dd[9] = float(lower_bot)
        dd[10] = float(lift_px)
        dd[11] = float(cap)
        for i, a in enumerate(arrays):
            pp[1 + i] = _arr_ptr(a)
        pp[16] = g[0]
        pp[17] = g[6]
        pp[18] = g[7]
        pp[19] = _arr_ptr(counts)
        token = (dd, pp, _arr_ptr(dd), _arr_ptr(pp), fp, counts)
        w._splash_emit_ctx = (g, cx, lower_bot, lift_px, cap, token, arrays)
        return token
    except Exception:
        return None


def splash_emit_batch(prep, desc, count, start, cap=0.0):
    """Append air splashes from desc (stride 16) at start; returns
    (accepted, pool_full) or None on failure (caller still owns _sn)."""
    if prep is None or count <= 0:
        return (0, 0)
    try:
        if (not isinstance(desc, np.ndarray) or desc.dtype != np.float64
                or not desc.flags.c_contiguous or desc.size < count * 16):
            return None
        dd, pp, dd_ptr, pp_ptr, fp, counts = prep
        dd[0] = float(count)
        dd[1] = float(start)
        dd[11] = float(cap)
        pp[0] = _arr_ptr(desc)
        fp(dd_ptr, pp_ptr)
        return (int(counts[0]), int(counts[1]))
    except Exception:
        return None


def splash_carry(w, rise, dt, heights, inv):
    """Fast raw-pointer wrapper for splash.c splash_carry."""
    fp = _get("shalou_splash_carry_packed")
    if fp is None:
        return False
    try:
        n = w._sn
        if n <= 0:
            return False
        if (not isinstance(heights, np.ndarray) or heights.dtype != np.float64
                or heights.ndim != 1 or not heights.flags.c_contiguous
                or not heights.flags.aligned or heights.size < 1):
            return False
        cap = getattr(w, "_s_cap", 0)
        ctx = getattr(w, "_splash_carry_ctx", None)
        if (ctx is not None and ctx[0] is heights and ctx[1] == cap
                and n <= ctx[2]):
            dd, pp = ctx[3], ctx[4]
        else:
            arrays = (w.sx, w.sy, w.svx, w.srest, w.shas, w.sgd, w.shw, w.shh)
            for i, a in enumerate(arrays):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < n or not a.flags.c_contiguous
                        or not a.flags.aligned
                        or (i < 2 and not a.flags.writeable)):
                    return False
            min_size = min(a.size for a in arrays)
            dd = np.empty(10, dtype=np.float64)
            pp = np.empty(9, dtype=np.uint64)
            for i, a in enumerate(arrays):
                pp[i] = _arr_ptr(a)
            pp[8] = _arr_ptr(heights)
            radius = getattr(w, "_lower_radius", w._R_inner)
            dd[2] = float(w._cx)
            dd[3] = float(w._lower_y_c)
            dd[4] = float(radius)
            dd[5] = float(w._lower_sand_bot)
            dd[6] = float(inv)
            dd[7] = float(w._taper["t_in"])
            ctx = (heights, cap, min_size, dd, pp, _arr_ptr(dd), _arr_ptr(pp),
                   arrays, radius, heights.size)
            w._splash_carry_ctx = ctx
        radius = ctx[8]
        shift = min(rise - .20 * radius * dt, .035 * radius)
        dd[0] = float(n)
        dd[1] = float(heights.size) if ctx[9] != heights.size else float(ctx[9])
        dd[8] = float(rise)
        dd[9] = float(shift)
        fp(ctx[5], ctx[6])
        return True
    except Exception:
        return False


def fill_frame_dt(w, pn, dt, sn, edt):
    f = _get("shalou_fill_frame_dt")
    if f is None or pn < 0 or sn < 0:
        return False
    try:
        pdt = w.pdt
        sdt = w.sdt
        if (not isinstance(pdt, np.ndarray) or pdt.dtype != np.float64
                or pdt.size < pn
                or not isinstance(sdt, np.ndarray) or sdt.dtype != np.float64
                or sdt.size < sn):
            return False
        tok = getattr(w, "_fill_dt_tok", None)
        if tok is None or tok[0] is not pdt or tok[1] is not sdt:
            tok = (pdt, sdt, _arr_ptr(pdt), _arr_ptr(sdt))
            w._fill_dt_tok = tok
        f(tok[2], int(pn), float(dt), tok[3], int(sn), float(edt))
        return True
    except Exception:
        return False


def gentle_cohorts(flow, start_arg, end_arg, rate):
    """Native GentleFlow.cohorts fast path; returns (cohorts, mass(end))."""
    fp = _get("shalou_cohorts_packed")
    if fp is None or flow is None:
        return None
    try:
        fend = flow.end
        if end_arg >= fend or end_arg <= start_arg:
            return None
        if start_arg < flow.start or end_arg - start_arg > 0.25:
            return None
        if flow.reserve_length != 0.0:
            return None
        if flow.tip_scale > 1.0 and end_arg > flow.tip_start:
            return None
        tok = getattr(flow, "_cohort_native", None)
        if tok is None or tok[0] is not flow:
            par = np.array([
                flow.end, flow.start, flow.rise, flow.flat_start,
                flow.flat_end, flow.recovery, flow.ease_end, flow.tip_start,
                flow.fall, flow.at_start, flow.v_start, flow.peak, flow.acc,
                flow.at_flat, flow.cruise, flow.v_end, flow.total, flow.taper,
                flow.charge, flow.at_cruise, flow.edge_share,
            ], dtype=np.float64)
            cap = 512
            ob = np.empty(cap, dtype=np.float64)
            om = np.empty(cap, dtype=np.float64)
            oe = np.empty(cap, dtype=np.float64)
            st = np.zeros(1, dtype=np.float64)
            dd = np.empty(4, dtype=np.float64)
            pp = np.empty(5, dtype=np.uint64)
            dd[3] = float(cap)
            pp[0] = _arr_ptr(par)
            pp[1] = _arr_ptr(ob)
            pp[2] = _arr_ptr(om)
            pp[3] = _arr_ptr(oe)
            pp[4] = _arr_ptr(st)
            tok = flow._cohort_native = (
                flow, par, ob, om, oe, st, dd, pp,
                _arr_ptr(dd), _arr_ptr(pp), flow.end, flow.start,
                flow.tip_scale, flow.tip_start, flow.reserve_length)
        dd, pp, ob, om, oe = tok[6], tok[7], tok[2], tok[3], tok[4]
        dd[0] = float(start_arg)
        dd[1] = float(end_arg)
        dd[2] = float(rate)
        n = fp(tok[8], tok[9])
        if n < 0:
            return None
        if n == 0:
            cohorts = []
        elif n == 1:
            cohorts = [(float(ob[0]), float(om[0]), float(oe[0]))]
        else:
            bs = ob[:n].tolist()
            ms = om[:n].tolist()
            es = oe[:n].tolist()
            cohorts = list(zip(bs, ms, es))
        return cohorts, float(tok[5][0])
    except Exception:
        return None


def settle_frame(w, profile, n, landed, base, inset, fallback=0.0):
    """Fused apex + contact-curve sample + settle/compact in one packed call."""
    fp = _get("shalou_settle_frame_packed")
    if fp is None or profile is None or n <= 0:
        return None
    try:
        if not getattr(w, "_sand_active", False):
            return None
        gen = w._geom_generation
        heap = profile.heap
        low = heap.low
        high = heap.high
        tok = getattr(w, "_settle_frame_tok", None)
        if tok is not None:
            if (tok[0] is not profile or tok[19] != gen
                    or tok[5] is not low or tok[6] is not high
                    or getattr(w, "_curve_sample_tok", None) is not tok[4]
                    or getattr(w, "_pf_native_ctx", None) is not tok[10]
                    or getattr(w, "_settle_keep_idx", None) is not tok[12]):
                tok = None
        if tok is None:
            ys = getattr(w, "_mound_curve_ys", None)
            axes = getattr(w, "_mound_curve_axes", None)
            ctok = getattr(w, "_curve_sample_tok", None)
            if (ys is None or ctok is None or axes is None
                    or ctok[1] is not ys):
                return None
            cols = ctok[0]
            heap_cols = getattr(heap, "columns", None)
            if cols is not heap_cols:
                return None
            shape = getattr(profile, "_shape_np", None)
            if shape is None or ctok[2] is not shape or ctok[3] != base:
                return None
            st = ctok[4]
            xs = axes[4]
            nx = xs.size
            if (not isinstance(ys, np.ndarray) or ys.dtype != np.float64
                    or not ys.flags.c_contiguous or ys.size < nx
                    or not isinstance(xs, np.ndarray) or xs.dtype != np.float64
                    or not xs.flags.c_contiguous or st[4] != nx):
                return None
            if base is None:
                offset = 0.0
                add = 0
            else:
                offset = float(base)
                add = 1
            pctx = getattr(w, "_pf_native_ctx", None)
            if pctx is None:
                pctx = _particle_field_ptrs(w)
            if pctx is None or pctx[4] < n:
                return None
            keep = getattr(w, "_settle_keep_idx", None)
            if keep is None or keep.size < n:
                keep = w._settle_keep_idx = np.empty(
                    max(n, getattr(w, "_p_cap", n)), dtype=np.int32)
                w._settle_keep_idx_ptr = keep.ctypes.data
            lctx = _mound_area_native(low)
            hctx = _mound_area_native(high)
            starts = heap.starts
            ends = heap.ends
            weights = heap.weights
            dd = np.empty(19, dtype=np.float64)
            pp = np.empty(20, dtype=np.uint64)
            dd[1] = float(nx)
            dd[3] = float(add)
            dd[9] = float(lctx[7])
            dd[10] = float(hctx[7])
            dd[11] = float(shape.size)
            dd[12] = float(starts.size)
            dd[13] = float(lctx[4])
            dd[14] = float(hctx[4])
            pp[0] = lctx[5]
            pp[1] = lctx[6]
            pp[2] = hctx[5]
            pp[3] = hctx[6]
            pps = st[10]
            pp[4] = pps[0]
            pp[5] = pps[1]
            pp[6] = pps[2]
            pp[7] = pps[3]
            pp[8] = pps[4]
            pp[9] = pps[5]
            pp[10] = _arr_ptr(starts)
            pp[11] = _arr_ptr(ends)
            pp[12] = _arr_ptr(weights)
            pp[13] = _arr_ptr(xs)
            pp[14] = _arr_ptr(ys)
            dd[18] = float(pctx[5])
            pp[15] = pctx[3]
            pp[16] = _arr_ptr(w.px)
            pp[17] = _arr_ptr(w.py)
            pp[18] = w._settle_keep_idx_ptr
            pp[19] = _SETTLE_STATS_PTR
            tok = (profile, cols, ys, shape, ctok, low, high, starts, ends,
                   weights, pctx, xs, keep, lctx, hctx,
                   dd, pp, _arr_ptr(dd), _arr_ptr(pp), gen,
                   xs, axes[5], axes[6], nx)
            w._settle_frame_tok = tok
        dd = tok[15]
        dd[0] = float(n)
        dd[2] = float(landed)
        dd[4] = float(heap.weight)
        cap = float(heap.capacity)
        dd[5] = cap
        dd[6] = float(heap.minimum)
        dd[7] = float(heap.maximum)
        tol = cap * 1e-11
        if tol < 1e-12:
            tol = 1e-12
        dd[8] = tol
        dd[15] = 0.0 if base is None else float(base)
        dd[16] = float(inset)
        dd[17] = float(fallback)
        count = fp(tok[17], tok[18])
        if count < 0:
            return None
        apex = float(_SETTLE_STATS[0])
        t = w.elapsed
        w._apex_now = apex
        w._apex_elapsed = t
        w._mound_shape_cache = (gen, t, apex)
        w._apex_prof_cache = (profile, w._mound_shape_version,
                              w._sand_landed, gen, apex)
        nx = tok[23]
        w._mound_curve_cache = (gen, t, (tok[20], tok[2], tok[21], tok[22], nx - 1))
        w._curve_cmax = None
        return int(count)
    except Exception:
        return None


def fsum_prefix(arr, n):
    """Exact math.fsum(arr[:n]) via native Shewchuk summation."""
    f = _get("shalou_fsum_prefix")
    if f is None or n <= 0 or not _f64(arr, n):
        return None
    try:
        v = f(_arr_ptr(arr), int(n))
        if v != v:
            return None
        return float(v)
    except Exception:
        return None


def mound_contact(profile, dx, apex):
    f = _get("shalou_mound_contact")
    if f is None:
        return None
    try:
        ctx = _mound_query_ctx(profile)
        if ctx is None:
            return None
        return float(f(
            float(dx), float(apex), ctx[2], ctx[0], ctx[1], ctx[3],
            ctx[4], ctx[5], ctx[6], ctx[7], ctx[8]))
    except Exception:
        return None


_CONTACT_XS = None
_CONTACT_OUT = None


def mound_contact_many(profile, dxs, apex, offset=None):
    """Contact heights for a list of dx offsets (flares); returns a Python list
    of floats (copy) or None to fall back to the Python profile."""
    fp = _get("shalou_mound_contact_many_packed")
    try:
        n = len(dxs)
        if n <= 0:
            return []
        ctx = getattr(profile, "_native_contact", None)
        if ctx is None:
            ctx = _mound_query_ctx(profile)
        if ctx is None:
            return None
        global _CONTACT_XS, _CONTACT_OUT
        if _CONTACT_XS is None or _CONTACT_XS.size < n:
            cap = max(256, n)
            _CONTACT_XS = np.empty(cap, dtype=np.float64)
            _CONTACT_OUT = np.empty(cap, dtype=np.float64)
        xs = _CONTACT_XS
        out = _CONTACT_OUT
        if fp is not None:
            st = getattr(profile, "_contact_many_fast", None)
            if (st is None or st[0] is not ctx or st[1] is not xs
                    or st[2] is not out or st[7] is not fp):
                dd = np.empty(9, dtype=np.float64)
                pp = np.empty(5, dtype=np.uint64)
                dd[2] = float(ctx[2])
                dd[3] = float(ctx[3])
                dd[4] = float(ctx[4])
                dd[5] = float(ctx[5])
                dd[6] = 0.0
                dd[7] = float(ctx[1])
                dd[8] = float(ctx[8])
                pp[0] = xs.ctypes.data
                pp[1] = ctx[0]
                pp[2] = ctx[6]
                pp[3] = ctx[7]
                pp[4] = out.ctypes.data
                st = profile._contact_many_fast = (
                    ctx, xs, out, dd, pp, _arr_ptr(dd), _arr_ptr(pp), fp)
            dd = st[3]
            dd[0] = float(n)
            dd[1] = float(apex)
            dd[6] = 0.0 if offset is None else float(offset)
            xs[:n] = dxs
            if not fp(st[5], st[6]):
                return None
            return out[:n].tolist()
        f = _get("shalou_mound_contact_many")
        if f is None:
            return None
        xs[:n] = dxs
        ok = f(int(n), xs.ctypes.data, float(apex),
               ctx[2], ctx[0], ctx[1], ctx[3], ctx[4], ctx[5],
               ctx[6], ctx[7], ctx[8], out.ctypes.data)
        if not ok:
            return None
        vals = out[:n].tolist()
        if offset is not None:
            off = float(offset)
            vals = [off + v for v in vals]
        return vals
    except Exception:
        return None


def mound_column(profile, dx, apex):
    global _MOUND_COL_OUT
    f = _get("shalou_mound_column")
    if f is None:
        return None
    try:
        ctx = _mound_query_ctx(profile)
        if ctx is None:
            return None
        out = _MOUND_COL_OUT
        if out is None:
            out = _MOUND_COL_OUT = np.empty(5, dtype=np.float64)
        if not f(float(dx), float(apex), ctx[2], ctx[0], ctx[1], ctx[3],
                 ctx[4], ctx[5], ctx[6], ctx[7], ctx[8], out.ctypes.data):
            return None
        return (float(out[0]), bool(out[1]), float(out[2]),
                float(out[3]), float(out[4]))
    except Exception:
        return None


def ribbon_pack(stream, ribbon_data, cx, outlet, scale, surface_y):
    f = _get("shalou_ribbon_pack")
    if f is None or ribbon_data is None:
        return False
    fp = _get("shalou_ribbon_pack_packed")
    try:
        z, centers, radii, fade, tex_v, lip = ribbon_data
        n = len(z)
        sx = stream.surface_x
        data = stream.ribbon.data
        ids = (id(z), id(centers), id(radii), id(fade), id(tex_v), id(lip),
               id(sx), id(data), id(surface_y))
        ctx = getattr(stream, "_pack_native_ctx", None)
        if ctx is None or ctx[0] != ids:
            if (n <= 0 or data.ndim != 2 or data.shape[1] != 8
                    or data.dtype != np.float32 or not data.flags.c_contiguous
                    or not data.flags.writeable or 2 * n > data.shape[0]):
                return False
            if (not isinstance(surface_y, np.ndarray)
                    or surface_y.dtype != np.float64
                    or not surface_y.flags.c_contiguous
                    or surface_y.size < len(sx)):
                return False
            for a in (z, centers, radii, fade, tex_v, lip, sx):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or not a.flags.c_contiguous):
                    return False
            ptrs = tuple(a.ctypes.data for a in
                         (z, centers, radii, fade, tex_v, lip))
            ctx = stream._pack_native_ctx = (
                ids, ptrs, n, len(sx), sx.ctypes.data,
                surface_y.ctypes.data, data.ctypes.data, data.shape[0],
                (z, centers, radii, fade, tex_v, lip, sx, data, surface_y))
        if fp is not None:
            pk = getattr(stream, "_pack_packed_ctx", None)
            if pk is None or pk[0] is not ctx:
                dd = np.empty(6, dtype=np.float64)
                pp = np.empty(9, dtype=np.uint64)
                ptrs = ctx[1]
                for _i in range(6):
                    pp[_i] = ptrs[_i]
                pp[6] = ctx[4]; pp[7] = ctx[5]; pp[8] = ctx[6]
                dd[4] = float(ctx[3]); dd[5] = float(ctx[7])
                pk = stream._pack_packed_ctx = (ctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            dd, pp = pk[1], pk[2]
            dd[0] = n; dd[1] = cx; dd[2] = outlet; dd[3] = scale
            ok = fp(pk[3], pk[4])
        else:
            ok = f(
                int(n), ctx[1][0], ctx[1][1], ctx[1][2], ctx[1][3],
                ctx[1][4], ctx[1][5], float(cx), float(outlet), float(scale),
                int(ctx[3]), ctx[4], ctx[5], ctx[6], int(ctx[7]))
        return bool(ok)
    except Exception:
        return False


def surface_from_carve(stream, vertices, floor):
    fm = _get("shalou_surface_from_carve_min")
    fmp = _get("shalou_surface_from_carve_min_packed")
    f = _get("shalou_surface_from_carve")
    if f is None or getattr(vertices, "typecode", None) != "f":
        return None
    try:
        stream._native_surface_min = None
        sx = stream.surface_x
        bowl = stream.bowl
        n = len(sx)
        ctx = getattr(stream, "_surface_native_ctx", None)
        if (ctx is None or ctx[0] is not vertices or ctx[1] is not sx
                or ctx[2] is not bowl or ctx[3] != n):
            v = np.frombuffer(vertices, dtype=np.float32)
            out = np.empty(n, dtype=np.float64)
            min_arr = np.empty(1, dtype=np.float64)
            stream._native_surface_y = out
            stream._native_surface_y_np = out
            stream._native_surface_min_arr = min_arr
            ctx = stream._surface_native_ctx = (
                vertices, sx, bowl, n, v, v.size, v.ctypes.data,
                sx.ctypes.data, bowl.ctypes.data, out, out.ctypes.data,
                min_arr, min_arr.ctypes.data)
        if fmp is not None:
            pk = getattr(stream, "_surface_packed", None)
            if pk is None or pk[0] is not ctx:
                dd = np.empty(3, dtype=np.float64)
                pp = np.empty(5, dtype=np.uint64)
                dd[0] = float(ctx[5]); dd[1] = float(n)
                pp[0] = ctx[6]; pp[1] = ctx[7]; pp[2] = ctx[8]
                pp[3] = ctx[10]; pp[4] = ctx[12]
                pk = stream._surface_packed = (ctx, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
            pk[1][2] = floor
            ok = fmp(pk[3], pk[4])
            if ok:
                stream._native_surface_min = float(ctx[11][0])
                return ctx[9]
            return None
        if fm is not None:
            ok = fm(int(ctx[5]), ctx[6], int(n), ctx[7], ctx[8], float(floor),
                    ctx[10], ctx[12])
            if ok:
                stream._native_surface_min = float(ctx[11][0])
                return ctx[9]
            return None
        ok = f(
            int(ctx[5]), ctx[6], int(n), ctx[7], ctx[8], float(floor), ctx[10])
        return ctx[9] if ok else None
    except Exception:
        return None


_BOUNDS_CTX = None


_LAUNCH_COLS_CTX = None


def launch_columns(profile, dxs, apex, out_y, out_roof, out_keep):
    """Batch _MoundProfile.column + bounds(x)[1] for splash emitter bursts."""
    f = _get("shalou_launch_columns")
    if f is None or profile is None:
        return False
    global _LAUNCH_COLS_CTX
    try:
        shape = getattr(profile, "_shape_np", None)
        if (not isinstance(shape, np.ndarray) or shape.dtype != np.float64
                or not shape.flags.c_contiguous or shape.size < 2):
            return False
        lift = getattr(profile.heap, "lift", None)
        if lift:
            fn = lift[1]
            sh = getattr(fn, "__self__", None)
            if sh is None:
                return False
            has_lift = 1
            lift_scale = float(lift[0])
            sh_width = float(sh.width)
            sh_xs = np.ascontiguousarray(sh.xs, dtype=np.float64)
            sh_vals = np.ascontiguousarray(sh.values, dtype=np.float64)
            if sh_xs.size != sh_vals.size or sh_xs.size < 2:
                return False
            sh_xs_ptr = _arr_ptr(sh_xs)
            sh_vals_ptr = _arr_ptr(sh_vals)
            nsh = int(sh_xs.size)
        else:
            has_lift = 0
            lift_scale = sh_width = 0.0
            sh_xs_ptr = sh_vals_ptr = 0
            nsh = 0
        ctx = _LAUNCH_COLS_CTX
        if (ctx is None or ctx[0] is not profile or ctx[1] is not shape
                or ctx[2] != has_lift or ctx[3] != lift_scale
                or ctx[4] != sh_width or ctx[5] is not (sh_xs if lift else None)
                or ctx[6] is not (sh_vals if lift else None)):
            ctx = _LAUNCH_COLS_CTX = (
                profile, shape, has_lift, lift_scale, sh_width,
                sh_xs if lift else None, sh_vals if lift else None,
                shape.size, _arr_ptr(shape), float(profile.radius),
                sh_xs_ptr, sh_vals_ptr, nsh)
        n = int(dxs.size)
        if n <= 0 or out_y.size < n or out_roof.size < n or out_keep.size < n:
            return False
        ok = f(n, _arr_ptr(dxs), ctx[8], ctx[7], ctx[9], float(apex),
               ctx[2], ctx[3], ctx[4], ctx[10], ctx[11], ctx[12],
               _arr_ptr(out_y), _arr_ptr(out_roof), _arr_ptr(out_keep))
        return bool(ok)
    except Exception:
        return False


def splash_bounds_all(count, xs, ys, hws, hhs, chunk, ptrs_arr, chunks):
    f = _get("shalou_splash_bounds_all")
    if f is None or count <= 0:
        return False
    global _BOUNDS_CTX
    try:
        ctx = _BOUNDS_CTX
        if (ctx is None or ctx[0] is not xs or ctx[1] is not ys
                or ctx[2] is not hws or ctx[3] is not hhs
                or ctx[4] is not ptrs_arr):
            for a in (xs, ys, hws, hhs):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or not a.flags.c_contiguous):
                    return False
            if (not isinstance(ptrs_arr, np.ndarray) or ptrs_arr.dtype != np.uint64
                    or not ptrs_arr.flags.c_contiguous
                    or not ptrs_arr.flags.writeable):
                return False
            ctx = _BOUNDS_CTX = (
                xs, ys, hws, hhs, ptrs_arr, xs.size, ys.size, hws.size,
                hhs.size, xs.ctypes.data, ys.ctypes.data, hws.ctypes.data,
                hhs.ctypes.data, ptrs_arr.ctypes.data, ptrs_arr.size)
        if (count > ctx[5] or count > ctx[6] or count > ctx[7]
                or count > ctx[8] or chunks > ctx[14]):
            return False
        ok = f(int(count), ctx[9], ctx[10], ctx[11], ctx[12], int(chunk),
               ctx[13], int(chunks))
        return ok == 1
    except Exception:
        return False


def project_contact(w, px, py, n, xs, ys, ceiling, band, overlap):
    f = _get("shalou_project_contact")
    if f is None or n <= 0:
        return None
    try:
        ctx = getattr(w, "_project_native_ctx", None)
        if (ctx is None or ctx[0] is not px or ctx[1] is not py
                or ctx[2] is not xs or ctx[3] is not ys
                or ctx[4] < n or ctx[6] is None or ctx[6].size < n):
            if (not isinstance(px, np.ndarray) or px.dtype != np.float64
                    or not px.flags.c_contiguous
                    or not isinstance(py, np.ndarray) or py.dtype != np.float64
                    or not py.flags.c_contiguous
                    or not isinstance(xs, np.ndarray) or xs.dtype != np.float64
                    or not xs.flags.c_contiguous
                    or not isinstance(ys, np.ndarray) or ys.dtype != np.float64
                    or not ys.flags.c_contiguous or ys.size != xs.size):
                return None
            cap = min(px.size, py.size)
            if cap < n:
                return None
            buf = getattr(w, "_native_contact_y", None)
            if buf is None or buf.size < cap:
                size = max(cap, getattr(w, "_p_cap", cap))
                buf = w._native_contact_y = np.empty(size, dtype=np.float64)
                w._native_contact_y_ptr = buf.ctypes.data
            elif buf.size < n:
                buf = w._native_contact_y = np.empty(cap, dtype=np.float64)
                w._native_contact_y_ptr = buf.ctypes.data
            ctx = w._project_native_ctx = (
                px, py, xs, ys, cap, xs.size, buf,
                _arr_ptr(px), _arr_ptr(py), _arr_ptr(xs), _arr_ptr(ys),
                w._native_contact_y_ptr)
        touched = f(int(n), ctx[7], ctx[8], int(ctx[5]), ctx[9], ctx[10],
                    float(ceiling), float(band), float(overlap), ctx[11])
        if touched <= 0:
            return None
        return ctx[6][:n]
    except Exception:
        return None


def pack_grains(batch, grains, first, n, cx, outlet, scale, surface_x, surface_y):
    f = _get("shalou_pack_grains")
    if f is None or n <= 0:
        return False
    try:
        data = batch.data
        gx, gd, gr, gt = grains.x, grains.depth, grains.radius, grains.tone
        gs = grains.stretch
        for a in (gx, gd, gr, gt):
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or not a.flags.c_contiguous or a.size < first + n):
                return False
        if gs is not None:
            if (not isinstance(gs, np.ndarray) or gs.dtype != np.float64
                    or not gs.flags.c_contiguous or gs.size < first + n):
                return False
            has_stretch = 1
            gs_ptr = gs.ctypes.data + first * 8
        else:
            has_stretch = 0
            gs_ptr = gx.ctypes.data
        if (not isinstance(surface_x, np.ndarray) or surface_x.dtype != np.float64
                or not surface_x.flags.c_contiguous
                or not isinstance(surface_y, np.ndarray)
                or surface_y.dtype != np.float64 or not surface_y.flags.c_contiguous
                or surface_y.size != surface_x.size or surface_x.size < 2):
            return False
        if (data.dtype != np.float32 or not data.flags.c_contiguous
                or not data.flags.writeable or data.ndim != 2
                or data.shape[1] != 8 or data.shape[0] < n):
            return False
        ok = f(
            int(n), gx.ctypes.data + first * 8, gd.ctypes.data + first * 8,
            gr.ctypes.data + first * 8, gt.ctypes.data + first * 8,
            gs_ptr, int(has_stretch), float(cx), float(outlet), float(scale),
            int(surface_x.size), surface_x.ctypes.data, surface_y.ctypes.data,
            data.ctypes.data, int(data.shape[0]))
        return bool(ok)
    except Exception:
        return False


_AXES_CACHE = {}
_SHAPE_SCRATCH = None
_SHAPE_PTR = None


def _axes_entry(axes, n):
    key = id(axes)
    actx = _AXES_CACHE.get(key)
    if actx is not None and actx[0] is axes:
        return actx
    left, right, t, floor, roof = axes
    if len(left) < n or len(right) < n or len(t) < n or len(floor) < n or len(roof) < n:
        return None
    for a in (left, right, t, floor, roof):
        if not isinstance(a, np.ndarray) or not a.flags.c_contiguous:
            return None
    if (left.dtype != np.int64 or right.dtype != np.int64
            or t.dtype != np.float64 or floor.dtype != np.float64
            or roof.dtype != np.float64):
        return None
    actx = (axes, left.ctypes.data, right.ctypes.data, t.ctypes.data,
            floor.ctypes.data, roof.ctypes.data,
            (left, right, t, floor, roof))
    if len(_AXES_CACHE) >= 64:
        _AXES_CACHE.clear()
    _AXES_CACHE[key] = actx
    return actx


def sample_heights_fast(w, profile, n, apex, out, base, corridor=None):
    """Direct cached packed call for VolumeColumns.sample_heights(..., out=...).

    When corridor=(lo, hi) is given the packed kernel also writes
    max(out[lo:hi+1]) into _SAMPLE_STATS[0].
    """
    try:
        heap = getattr(profile, "heap", None)
        cols = getattr(heap, "columns", None) if heap is not None else None
        if cols is None:
            return None
        shape = getattr(profile, "_shape_np", None)
        tok = getattr(w, "_curve_sample_tok", None)
        if (tok is not None and tok[0] is cols and tok[1] is out
                and tok[2] is shape and tok[3] == base):
            st = tok[4]
            dd = st[5]
            if corridor is None:
                dd[5] = -1.0
            else:
                if not _CORRIDOR_READY:
                    _SAMPLE_STATS[0] = float("nan")
                dd[5] = float(corridor[0])
                dd[6] = float(corridor[1])
            dd[1] = apex
            st[6](st[7], st[8])
            return out
        if corridor is not None:
            _SAMPLE_STATS[0] = float("nan")
        got = cols.sample_heights(profile, n, apex, out=out, base=base)
        if got is None:
            return None
        st = getattr(cols, "_sample_last_state", None)
        if st is not None and st[1] is out and st[4] == n and st[3] == (base is None):
            w._curve_sample_tok = (cols, out, shape, base, st)
            if corridor is not None:
                dd = st[5]
                if not _CORRIDOR_READY:
                    _SAMPLE_STATS[0] = float("nan")
                dd[5] = float(corridor[0])
                dd[6] = float(corridor[1])
                dd[1] = apex
                if st[6](st[7], st[8]):
                    return out
        return got
    except Exception:
        return None


def fill_contact_table_fast(w, profile, table, x_offset, inv, apex):
    """Direct cached packed call for _MoundProfile.fill_contact_table."""
    try:
        heap = getattr(profile, "heap", None)
        cols = getattr(heap, "columns", None) if heap is not None else None
        if cols is None:
            return False
        shape = getattr(profile, "_shape_np", None)
        n = len(table)
        tok = getattr(w, "_ctab_sample_tok", None)
        if (tok is not None and tok[0] is cols and tok[1] is table
                and tok[2] is shape and tok[3] == x_offset
                and tok[4] == inv and tok[5] == n):
            st = tok[6]
            dd = st[5]
            dd[1] = apex
            st[6](st[7], st[8])
            return True
        got = cols.sample_heights(profile, n, apex, x_offset, inv, out=table)
        if got is None:
            return False
        st = getattr(cols, "_sample_last_state", None)
        if st is not None and st[1] is table and st[4] == n:
            w._ctab_sample_tok = (cols, table, shape, x_offset, inv, n, st)
        return True
    except Exception:
        return False


def sample_heights(profile, n, apex, axes, out=None, base=None, owner=None):
    global _SHAPE_SCRATCH, _SHAPE_PTR
    if owner is not None and out is not None:
        shape = getattr(profile, "_shape_np", None)
        base_none = base is None
        st = getattr(owner, "_sample_last_state", None)
        if (st is not None and st[0] is axes and st[1] is out
                and st[2] is shape and st[3] == base_none and st[4] == n):
            dd = st[5]
            dd[1] = apex
            if st[6](st[7], st[8]):
                return st[9]
            return None
        states = getattr(owner, "_sample_fast", None)
        if states is not None:
            for st in states:
                if (st[0] is axes and st[1] is out and st[2] is shape
                        and st[3] == base_none and st[4] == n):
                    owner._sample_last_state = st
                    dd = st[5]
                    dd[1] = apex
                    if st[6](st[7], st[8]):
                        return st[9]
                    return None
    f = _get("shalou_sample_heights")
    if f is None or n <= 0:
        return None
    try:
        shape = getattr(profile, "_shape_np", None)
        if (isinstance(shape, np.ndarray) and shape.dtype == np.float64
                and shape.flags.c_contiguous and shape.size >= 2):
            nshape = shape.size
            sptr = getattr(profile, "_shape_ptr", None)
            if sptr is None:
                sptr = shape.ctypes.data
        else:
            shape = profile.shape
            nshape = len(shape)
            if nshape < 2:
                return None
            if _SHAPE_SCRATCH is None or _SHAPE_SCRATCH.size < nshape:
                _SHAPE_SCRATCH = np.empty(max(nshape, 128), dtype=np.float64)
                _SHAPE_PTR = _SHAPE_SCRATCH.ctypes.data
            _SHAPE_SCRATCH[:nshape] = shape
            sptr = _SHAPE_PTR
        if owner is not None:
            last = getattr(owner, "_sample_last", None)
            if last is not None and last[0] is axes:
                actx = last[1]
            else:
                ctx = getattr(owner, "_sample_native_ctx", None)
                if ctx is None:
                    ctx = owner._sample_native_ctx = {}
                key = id(axes)
                actx = ctx.get(key)
                if actx is None or actx[0] is not axes:
                    actx = _axes_entry(axes, n)
                    if actx is None:
                        return None
                    ctx[key] = actx
                    if len(ctx) > 4:
                        for stale in [k for k in ctx if k != key]:
                            del ctx[stale]
                owner._sample_last = (axes, actx)
            if len(actx[6][0]) < n:
                return None
        else:
            actx = _axes_entry(axes, n)
            if actx is None:
                return None
        if out is not None:
            if (not isinstance(out, np.ndarray) or out.dtype != np.float64
                    or not out.flags.c_contiguous or not out.flags.writeable
                    or out.size < n):
                return None
            target = out
        else:
            target = np.empty(n, dtype=np.float64)
        if base is None:
            offset = 0.0
            add = 0
        else:
            offset = float(base)
            add = 1
        tptr = _arr_ptr(target)
        ok = f(nshape, sptr, float(apex), n, actx[1], actx[2], actx[3],
               actx[4], actx[5], tptr, offset, add)
        if not ok:
            return None
        if owner is not None and out is not None:
            try:
                global _CORRIDOR_READY
                fp = _get("shalou_sample_heights_corridor_packed")
                _CORRIDOR_READY = fp is not None
                if fp is None:
                    fp = _get("shalou_sample_heights_packed")
                if fp is not None:
                    states = getattr(owner, "_sample_fast", None)
                    if states is None:
                        states = owner._sample_fast = []
                    dd = np.empty(8, dtype=np.float64)
                    pp = np.empty(8, dtype=np.uint64)
                    dd[0] = float(nshape)
                    dd[2] = float(n)
                    dd[3] = float(offset)
                    dd[4] = float(add)
                    dd[5] = -1.0
                    dd[6] = 0.0
                    pp[0] = sptr
                    pp[1] = actx[1]
                    pp[2] = actx[2]
                    pp[3] = actx[3]
                    pp[4] = actx[4]
                    pp[5] = actx[5]
                    pp[6] = tptr
                    pp[7] = _SAMPLE_STATS_PTR
                    entry = (axes, out, shape, base is None, n,
                             dd, fp, _arr_ptr(dd), _arr_ptr(pp), target, pp)
                    placed = False
                    bn = base is None
                    for i, old in enumerate(states):
                        if (old[0] is axes and old[1] is out and old[4] == n
                                and old[3] == bn):
                            states[i] = entry
                            placed = True
                            break
                    if not placed:
                        if len(states) >= 4:
                            del states[0]
                        states.append(entry)
                    owner._sample_last_state = entry
            except Exception:
                pass
        return target
    except Exception:
        return None


_BLEND_PROFILE_STATS = None
_BLEND_PROFILE_STATS_PTR = None


def blend_profile_fast(low, high, weight, inclination, columns, lift=None,
                       closing=0.0, landed=0.0, reuse=False):
    f = _get("shalou_blend_profile")
    if f is None:
        return None
    global _BLEND_PROFILE_STATS, _BLEND_PROFILE_STATS_PTR
    try:
        if reuse and closing != 0.0:
            cc = getattr(columns, "_blend_close_fast", None)
            if (cc is not None and cc[0] is low and cc[1] is high
                    and cc[2] is lift and cc[3] is f):
                dd, pp, fp = cc[4], cc[5], cc[6]
                dd[1] = float(weight)
                dd[2] = float(inclination)
                dd[8] = float(closing)
                room = 1.0 - float(landed)
                if room < 0.0:
                    room = 0.0
                dd[9] = room
                if fp(cc[7], cc[8]):
                    st = _BLEND_PROFILE_STATS
                    return (cc[9], cc[10], cc[11], float(st[0]),
                            float(st[1]), float(st[2]))
                return None
        if reuse and closing == 0.0:
            fc = getattr(columns, "_blend_fast_ctx", None)
            if (fc is not None and fc[0] is low and fc[1] is high
                    and fc[2] is lift):
                dd, pp, fp = fc[3], fc[4], fc[5]
                dd[1] = float(weight)
                dd[2] = float(inclination)
                if fp(fc[6], fc[7]):
                    st = _BLEND_PROFILE_STATS
                    return fc[8], fc[9], fc[10], float(st[0]), float(st[1]), float(st[2])
                return None
        low_arr = getattr(low, "_shape_np", None)
        high_arr = getattr(high, "_shape_np", None)
        if (not isinstance(low_arr, np.ndarray) or not isinstance(high_arr, np.ndarray)
                or low_arr.dtype != np.float64 or high_arr.dtype != np.float64
                or not low_arr.flags.c_contiguous or not high_arr.flags.c_contiguous
                or low_arr.size != high_arr.size or low_arr.size < 2):
            return None
        nshape = low_arr.size
        m = 2 * nshape - 1
        ctx = getattr(columns, "_native_blend_ctx", None)
        if (ctx is None or ctx[0] is not columns.bottom or ctx[1] is not columns.top
                or ctx[2] is not columns.weights):
            bottom, top, weights = columns.bottom, columns.top, columns.weights
            for a in (bottom, top, weights):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or not a.flags.c_contiguous or a.size != m):
                    return None
            ctx = (bottom, top, weights, m, bottom.ctypes.data,
                   top.ctypes.data, weights.ctypes.data, None, 0, 0.0)
            columns._native_blend_ctx = ctx
        if ctx[3] != m:
            return None
        if lift:
            extra = getattr(columns, "extra", None)
            if ctx[7] is not extra:
                if (not isinstance(extra, np.ndarray) or extra.dtype != np.float64
                        or not extra.flags.c_contiguous or extra.size != m):
                    return None
                ctx = (ctx[0], ctx[1], ctx[2], m, ctx[4], ctx[5], ctx[6],
                       extra, extra.ctypes.data, float(columns.extra_capacity))
                columns._native_blend_ctx = ctx
            has_lift, lift_scale, extra_cap, extra_ptr = 1, float(lift[0]), ctx[9], ctx[8]
        else:
            has_lift, lift_scale, extra_cap, extra_ptr = 0, 0.0, 0.0, 0
        if closing != 0.0:
            cctx = getattr(columns, "_native_close_ctx", None)
            if cctx is not None and cctx[0] != nshape:
                cctx = None
            if cctx is None or (getattr(columns, "lip", None) is not None) != bool(cctx[1]):
                bank = getattr(columns, "bank", None)
                inner = getattr(columns, "inner", None)
                lip = getattr(columns, "lip", None)
                if (bank is None or inner is None or len(bank) != nshape
                        or len(inner) != nshape):
                    return None
                if not isinstance(bank, np.ndarray):
                    bank = np.ascontiguousarray(bank, dtype=np.float64)
                    columns._native_bank_arr = bank
                if not isinstance(inner, np.ndarray):
                    inner = np.ascontiguousarray(inner, dtype=np.float64)
                    columns._native_inner_arr = inner
                if lip is not None:
                    if len(lip) != nshape:
                        return None
                    if not isinstance(lip, np.ndarray):
                        lip = np.ascontiguousarray(lip, dtype=np.float64)
                        columns._native_lip_arr = lip
                    lip_ptr = lip.ctypes.data
                    has_lip = 1
                else:
                    lip = inner
                    lip_ptr = 0
                    has_lip = 0
                cctx = columns._native_close_ctx = (
                    nshape, has_lip, bank, inner, lip, bank.ctypes.data,
                    inner.ctypes.data, lip.ctypes.data, lip_ptr)
            else:
                nshape_c, has_lip, bank, inner, lip, bptr, iptr, lptr, lip_ptr = cctx
            bank_ptr = cctx[5]
            inner_ptr = cctx[6]
            lip_ptr = cctx[7]
            room = max(0.0, 1.0 - landed)
            last = 0.009 if cctx[1] else 0.004
        else:
            has_lip = 0
            bank_ptr = lip_ptr = inner_ptr = 0
            room = last = 0.0
        if reuse or getattr(columns, "reuse_blend_buffers", False):
            bufs = getattr(columns, "_blend_buffers", None)
            if bufs is None or bufs[0].size != nshape:
                shape = np.empty(nshape, dtype=np.float64)
                starts = np.empty(m, dtype=np.float64)
                ends = np.empty(m, dtype=np.float64)
                bufs = columns._blend_buffers = (
                    shape, starts, ends, shape.ctypes.data,
                    starts.ctypes.data, ends.ctypes.data)
            shape, starts, ends, sp, stp, enp = bufs
        else:
            shape = np.empty(nshape, dtype=np.float64)
            starts = np.empty(m, dtype=np.float64)
            ends = np.empty(m, dtype=np.float64)
            sp = shape.ctypes.data
            stp = starts.ctypes.data
            enp = ends.ctypes.data
        if _BLEND_PROFILE_STATS is None:
            _BLEND_PROFILE_STATS = np.empty(4, dtype=np.float64)
            _BLEND_PROFILE_STATS_PTR = _BLEND_PROFILE_STATS.ctypes.data
        base_capacity = float(low.heap.capacity)
        low_ptr = getattr(low, "_shape_ptr", None)
        high_ptr = getattr(high, "_shape_ptr", None)
        if low_ptr is None:
            low_ptr = low_arr.ctypes.data
        if high_ptr is None:
            high_ptr = high_arr.ctypes.data
        fp = _get("shalou_blend_profile_packed")
        if reuse and closing == 0.0 and fp is not None and not has_lip:
            dd = np.zeros(12, dtype=np.float64)
            pp = np.zeros(12, dtype=np.uint64)
            dd[0] = float(nshape)
            dd[1] = float(weight)
            dd[2] = float(inclination)
            dd[3] = float(m)
            dd[4] = float(has_lift)
            dd[5] = lift_scale
            dd[6] = extra_cap
            dd[7] = base_capacity
            dd[8] = 0.0
            dd[9] = 0.0
            dd[10] = 0.0
            dd[11] = 0.0
            pp[0] = low_ptr
            pp[1] = high_ptr
            pp[2] = ctx[4]
            pp[3] = ctx[5]
            pp[4] = extra_ptr if extra_ptr else 0
            pp[5] = 0
            pp[6] = 0
            pp[7] = 0
            pp[8] = sp
            pp[9] = stp
            pp[10] = enp
            pp[11] = _BLEND_PROFILE_STATS_PTR
            dd_ptr = _arr_ptr(dd)
            pp_ptr = _arr_ptr(pp)
            columns._blend_fast_ctx = (low, high, lift, dd, pp, fp, dd_ptr,
                                       pp_ptr, shape, starts, ends)
            ok = fp(dd_ptr, pp_ptr)
        elif reuse and closing != 0.0 and fp is not None:
            dd = np.zeros(12, dtype=np.float64)
            pp = np.zeros(12, dtype=np.uint64)
            dd[0] = float(nshape)
            dd[1] = float(weight)
            dd[2] = float(inclination)
            dd[3] = float(m)
            dd[4] = float(has_lift)
            dd[5] = lift_scale
            dd[6] = extra_cap
            dd[7] = base_capacity
            dd[8] = float(closing)
            dd[9] = float(room)
            dd[10] = float(last)
            dd[11] = float(has_lip)
            pp[0] = low_ptr
            pp[1] = high_ptr
            pp[2] = ctx[4]
            pp[3] = ctx[5]
            pp[4] = extra_ptr if extra_ptr else 0
            pp[5] = bank_ptr
            pp[6] = lip_ptr
            pp[7] = inner_ptr
            pp[8] = sp
            pp[9] = stp
            pp[10] = enp
            pp[11] = _BLEND_PROFILE_STATS_PTR
            dd_ptr = _arr_ptr(dd)
            pp_ptr = _arr_ptr(pp)
            columns._blend_close_fast = (
                low, high, lift, f, dd, pp, fp, dd_ptr, pp_ptr,
                shape, starts, ends)
            ok = fp(dd_ptr, pp_ptr)
        else:
            ok = f(
                int(nshape), low_ptr, high_ptr,
                float(weight), float(inclination), int(m),
                ctx[4], ctx[5], int(has_lift), lift_scale, extra_cap, extra_ptr,
                base_capacity, float(closing), float(room), float(last),
                int(has_lip), bank_ptr, lip_ptr, inner_ptr,
                sp, stp, enp, _BLEND_PROFILE_STATS_PTR)
        if not ok:
            return None
        st = _BLEND_PROFILE_STATS
        return shape, starts, ends, float(st[0]), float(st[1]), float(st[2])
    except Exception:
        return None


_BLEND_OUT = None


_BH_CTX = None
_APEX_OUT = None


def _mound_area_native(a):
    ctx = getattr(a, "_native_ctx", None)
    if ctx is not None and ctx[0] is a.heights and ctx[1] is a.areas:
        return ctx
    hn = np.asarray(a.heights, dtype=np.float64)
    an = np.asarray(a.areas, dtype=np.float64)
    ctx = (a.heights, a.areas, hn, an, len(hn), _arr_ptr(hn), _arr_ptr(an),
           float(a.capacity))
    try:
        a._native_ctx = ctx
    except Exception:
        pass
    return ctx


_APEX_FAST = None


def blend_apex(obj, area):
    global _BH_CTX, _APEX_OUT, _APEX_FAST
    try:
        starts, ends, weights = obj.starts, obj.ends, obj.weights
        fc = _APEX_FAST
        if (fc is not None and fc[0] is obj and fc[1] is obj.low
                and fc[2] is obj.high and fc[3] is starts
                and fc[4] is ends and fc[5] is weights):
            dd, pp, fp = fc[6], fc[7], fc[8]
            capacity = float(obj.capacity)
            tol = capacity * 1e-11
            if tol < 1e-12:
                tol = 1e-12
            dd[0] = float(area)
            dd[1] = float(obj.weight)
            dd[2] = capacity
            dd[3] = float(obj.minimum)
            dd[4] = float(obj.maximum)
            dd[5] = tol
            if fp(fc[9], fc[10]):
                return float(fc[11][0]), int(fc[12][0])
            return None
    except Exception:
        pass
    f = _get("shalou_blend_apex")
    if f is None:
        return None
    try:
        starts, ends, weights = obj.starts, obj.ends, obj.weights
        ctx = _BH_CTX
        if (ctx is None or ctx[0] is not starts or ctx[1] is not ends
                or ctx[2] is not weights):
            n = starts.size
            if (not isinstance(starts, np.ndarray) or starts.dtype != np.float64
                    or not starts.flags.c_contiguous
                    or not isinstance(ends, np.ndarray) or ends.dtype != np.float64
                    or not ends.flags.c_contiguous or ends.size != n
                    or not isinstance(weights, np.ndarray)
                    or weights.dtype != np.float64 or not weights.flags.c_contiguous
                    or weights.size != n):
                return None
            ctx = _BH_CTX = (
                starts, ends, weights, n, _arr_ptr(starts),
                _arr_ptr(ends), _arr_ptr(weights))
        lctx = _mound_area_native(obj.low)
        hctx = _mound_area_native(obj.high)
        if _APEX_OUT is None:
            h_arr = np.empty(1, dtype=np.float64)
            it_arr = np.empty(1, dtype=np.int32)
            _APEX_OUT = (h_arr, it_arr, _arr_ptr(h_arr), _arr_ptr(it_arr))
        h_out, it_out, h_ptr, it_ptr = _APEX_OUT
        capacity = float(obj.capacity)
        tol = capacity * 1e-11
        if tol < 1e-12:
            tol = 1e-12
        fp = _get("shalou_blend_apex_packed")
        if fp is not None:
            dd = np.zeros(12, dtype=np.float64)
            pp = np.zeros(9, dtype=np.uint64)
            dd[0] = float(area)
            dd[1] = float(obj.weight)
            dd[2] = capacity
            dd[3] = float(obj.minimum)
            dd[4] = float(obj.maximum)
            dd[5] = tol
            dd[6] = float(lctx[4])
            dd[7] = float(hctx[4])
            dd[8] = lctx[7]
            dd[9] = hctx[7]
            dd[10] = float(ctx[3])
            pp[0] = lctx[5]; pp[1] = lctx[6]
            pp[2] = hctx[5]; pp[3] = hctx[6]
            pp[4] = ctx[4]; pp[5] = ctx[5]; pp[6] = ctx[6]
            pp[7] = h_ptr; pp[8] = it_ptr
            dd_ptr = _arr_ptr(dd)
            pp_ptr = _arr_ptr(pp)
            _APEX_FAST = (obj, obj.low, obj.high, starts, ends, weights,
                          dd, pp, fp, dd_ptr, pp_ptr, h_out, it_out)
            ok = fp(dd_ptr, pp_ptr)
        else:
            ok = f(
                float(area), float(obj.weight), capacity,
                float(obj.minimum), float(obj.maximum), tol,
                int(lctx[4]), lctx[5], lctx[6], lctx[7],
                int(hctx[4]), hctx[5], hctx[6], hctx[7],
                int(ctx[3]), ctx[4], ctx[5], ctx[6], h_ptr, it_ptr)
        if not ok:
            return None
        return float(h_out[0]), int(it_out[0])
    except Exception:
        return None




def blend_height_area(obj, area, height, lo, hi, tolerance):
    f = _get("shalou_blend_height")
    if f is None:
        return None
    global _BLEND_OUT, _BH_CTX
    try:
        starts, ends, weights = obj.starts, obj.ends, obj.weights
        ctx = _BH_CTX
        if (ctx is None or ctx[0] is not starts or ctx[1] is not ends
                or ctx[2] is not weights):
            n = starts.size
            if (not isinstance(starts, np.ndarray) or starts.dtype != np.float64
                    or not starts.flags.c_contiguous
                    or not isinstance(ends, np.ndarray) or ends.dtype != np.float64
                    or not ends.flags.c_contiguous or ends.size != n
                    or not isinstance(weights, np.ndarray)
                    or weights.dtype != np.float64 or not weights.flags.c_contiguous
                    or weights.size != n):
                return None
            ctx = _BH_CTX = (
                starts, ends, weights, n, _arr_ptr(starts),
                _arr_ptr(ends), _arr_ptr(weights))
        if _BLEND_OUT is None:
            it_arr = np.empty(1, dtype=np.int32)
            h_arr = np.empty(1, dtype=np.float64)
            _BLEND_OUT = (it_arr, h_arr, it_arr.ctypes.data, h_arr.ctypes.data)
        it_out, h_out, it_ptr, h_ptr = _BLEND_OUT
        ok = f(int(ctx[3]), ctx[4], ctx[5], ctx[6],
               float(area), float(height), float(lo), float(hi), float(tolerance),
               it_ptr, h_ptr)
        if not ok:
            return None
        return float(h_out[0]), int(it_out[0])
    except Exception:
        return None


_PARTICLE_PTR_CTX = None


def _particle_field_ptrs(w):
    ctx = getattr(w, "_pf_native_ctx", None)
    if ctx is not None:
        return ctx
    fields = tuple(getattr(w, k) for k in _P_FIELDS)
    for a in fields:
        if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                or a.ndim != 1 or not a.flags.c_contiguous):
            return None
    min_size = min(a.size for a in fields)
    ptrs = np.empty(len(fields), dtype=np.uint64)
    for i, a in enumerate(fields):
        ptrs[i] = a.ctypes.data
    ctx = (fields, fields, ptrs, ptrs.ctypes.data, min_size, len(fields))
    w._pf_native_ctx = ctx
    return ctx


def hit_views(w, nhit):
    ctx = getattr(w, "_particle_native_ctx", None)
    if ctx is None or nhit < 0:
        return None
    return ctx[3][:nhit], ctx[4][:nhit]


def compact_hits(w, n, nhit):
    f = _get("shalou_compact_fields")
    if f is None or n <= 0 or nhit <= 0:
        return False
    pctx = getattr(w, "_particle_native_ctx", None)
    fctx = getattr(w, "_pf_native_ctx", None)
    tok = getattr(w, "_compact_hit_tok", None)
    if tok is not None and tok[0] is pctx and tok[1] is fctx:
        return bool(tok[2](n, nhit, tok[3], tok[4], tok[5]))
    if pctx is None:
        return False
    if fctx is None:
        fctx = _particle_field_ptrs(w)
    if fctx is None or fctx[4] < n:
        return False
    tok = w._compact_hit_tok = (pctx, fctx, f, pctx[6], fctx[5], fctx[3])
    try:
        return bool(f(n, nhit, pctx[6], int(fctx[5]), fctx[3]))
    except Exception:
        return False


def compact_fields(w, n, hits):
    f = _get("shalou_compact_fields")
    if f is None or n <= 0:
        return False
    if (not isinstance(hits, np.ndarray) or hits.dtype != np.int64
            or not hits.flags.c_contiguous):
        return False
    try:
        ctx = _particle_field_ptrs(w)
        if ctx is None or ctx[4] < n:
            return False
        nhits = hits.size
        pctx = getattr(w, "_particle_native_ctx", None)
        if (pctx is not None and hits.base is pctx[3]
                and hits.ndim == 1 and hits.strides == (8,)):
            hptr = pctx[6]
        else:
            hptr = hits.ctypes.data
        ok = f(int(n), int(nhits), hptr, int(ctx[5]), ctx[3])
        return bool(ok)
    except Exception:
        return False


def settle_cohorts(w, n, xs, ys, fallback, inset):
    f = _get("shalou_settle_cohorts")
    if f is None or n <= 0:
        return None
    fp = _get("shalou_settle_cohorts_packed")
    try:
        sc = getattr(w, "_settle_ctx", None)
        if (sc is not None and sc[0] is w.px and sc[1] is w.py
                and sc[2] is xs and sc[3] is ys and sc[4] >= n
                and sc[5] is getattr(w, "_pf_native_ctx", None)):
            if fp is not None:
                pk = getattr(w, "_settle_packed", None)
                if pk is None or pk[0] is not sc:
                    dd = np.empty(5, dtype=np.float64)
                    pp = np.empty(6, dtype=np.uint64)
                    dd[1] = float(sc[6]); dd[4] = float(sc[11])
                    pp[0] = sc[7]; pp[1] = sc[8]; pp[2] = sc[9]
                    pp[3] = sc[10]; pp[4] = sc[12]; pp[5] = sc[13]
                    pk = w._settle_packed = (sc, dd, pp, _arr_ptr(dd), _arr_ptr(pp))
                dd = pk[1]
                dd[0] = n; dd[2] = fallback; dd[3] = inset
                count = fp(pk[3], pk[4])
            else:
                count = f(int(n), int(sc[6]), sc[7], sc[8], float(fallback),
                          float(inset), sc[9], sc[10], int(sc[11]), sc[12],
                          sc[13])
            return None if count < 0 else int(count)
        px, py = w.px, w.py
        for a in (px, py):
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or not a.flags.c_contiguous or a.size < n):
                return None
        if len(xs):
            if (not isinstance(xs, np.ndarray) or xs.dtype != np.float64
                    or not xs.flags.c_contiguous
                    or not isinstance(ys, np.ndarray) or ys.dtype != np.float64
                    or not ys.flags.c_contiguous or ys.size != xs.size):
                return None
            nx = xs.size
            xptr = _arr_ptr(xs)
            yptr = _arr_ptr(ys)
        else:
            nx = 0
            xptr = yptr = _arr_ptr(px)
        pctx = _particle_field_ptrs(w)
        if pctx is None or pctx[4] < n:
            return None
        cap = min(px.size, py.size)
        keep = getattr(w, "_settle_keep_idx", None)
        if keep is None or keep.size < cap:
            keep = w._settle_keep_idx = np.empty(max(cap, getattr(w, "_p_cap", cap)),
                                                  dtype=np.int32)
            w._settle_keep_idx_ptr = keep.ctypes.data
        sc = w._settle_ctx = (
            px, py, xs, ys, cap, pctx, nx, xptr, yptr, _arr_ptr(px), _arr_ptr(py),
            pctx[5], pctx[3], w._settle_keep_idx_ptr, keep)
        count = f(int(n), int(nx), xptr, yptr, float(fallback), float(inset),
                  sc[9], sc[10], int(pctx[5]), pctx[3], sc[13])
        if count < 0:
            return None
        return int(count)
    except Exception:
        return None


def upper_level(w, upper_height, d, b, has_guess, guess):
    f = _get("shalou_upper_level_packed")
    if f is None:
        return None
    try:
        cols = w._upper_columns()
        n = len(cols)
        if n <= 0 or n > 260:
            return None
        rough = w._upper_rough_now()
        walls = w._upper_wall_weights
        out = getattr(w, "_upper_level_out", None)
        st = getattr(w, "_ul_packed", None)
        if (st is None or st[0] is not cols or st[1] is not rough
                or st[2] is not walls or st[3] is not out):
            ctx = getattr(w, "_upper_cols_native", None)
            if ctx is None or ctx[0] is not cols:
                dx = np.empty(n, dtype=np.float64)
                fl = np.empty(n, dtype=np.float64)
                rf = np.empty(n, dtype=np.float64)
                wt = np.empty(n, dtype=np.float64)
                for i, c in enumerate(cols):
                    dx[i] = c[0]
                    fl[i] = c[1]
                    rf[i] = c[2]
                    wt[i] = c[3]
                ctx = w._upper_cols_native = (
                    cols, dx, fl, rf, wt,
                    dx.ctypes.data, fl.ctypes.data,
                    rf.ctypes.data, wt.ctypes.data)
            nr = 0 if rough is None else len(rough)
            if nr:
                rptr, nr = _rough_ptr(w, rough)
            else:
                if getattr(w, "_upper_level_empty", None) is None:
                    w._upper_level_empty = np.zeros(1, dtype=np.float64)
                    w._upper_level_empty_ptr = w._upper_level_empty.ctypes.data
                rptr = w._upper_level_empty_ptr
            wa = getattr(w, "_upper_level_walls", None)
            if wa is None or wa[0] is not walls:
                arr = np.ascontiguousarray(walls, dtype=np.float64)
                wa = w._upper_level_walls = (walls, arr, arr.ctypes.data)
            nwalls = len(wa[1])
            if nr and nwalls < n:
                return None
            if out is None:
                out = w._upper_level_out = (np.empty(1, dtype=np.float64),
                                            np.empty(1, dtype=np.int32))
                out = w._upper_level_out = (out[0], out[1],
                                            out[0].ctypes.data, out[1].ctypes.data)
            dd = np.empty(9, dtype=np.float64)
            pp = np.empty(8, dtype=np.uint64)
            pp[0] = ctx[5]; pp[1] = ctx[6]; pp[2] = ctx[7]; pp[3] = ctx[8]
            pp[4] = rptr; pp[5] = wa[2]; pp[6] = out[3]; pp[7] = out[2]
            dd[0] = float(w._R_inner); dd[6] = float(n)
            dd[7] = float(nr); dd[8] = float(nwalls)
            st = w._ul_packed = (cols, rough, walls, out, dd, pp,
                                 _arr_ptr(dd), _arr_ptr(pp), out[0])
        dd, pp = st[4], st[5]
        dd[1] = upper_height
        dd[2] = d
        dd[3] = b
        dd[4] = 1.0 if has_guess else 0.0
        dd[5] = guess if has_guess else 0.0
        ok = f(st[6], st[7])
        return float(st[8][0]) if ok else None
    except Exception:
        return None


_SAMPLE_TABLES = None
_SAMPLE_OUT = None


def _warm_native_calls():
    """Invoke each hot binding once with harmless zero-work inputs so the
    ctypes/libffi dispatch and lazy symbol binding do not land in a frame."""
    d = np.zeros(64, dtype=np.float64)
    di = np.zeros(16, dtype=np.int32)
    dp = _arr_ptr(d)
    dip = _arr_ptr(di)
    def call(key, *args):
        f = _get(key)
        if f is None:
            return None
        try:
            res = f(*args)
        except Exception as exc:
            if os.environ.get("HG_WARM_DEBUG"):
                print("WARMFAIL", key, repr(exc))
            return None
        if os.environ.get("HG_WARM_DEBUG"):
            print("WARM", key, res)
        return res
    call("shalou_splash_update", 0, *([dp] * 15), 0, dp,
         *([0.0] * 12), 0, dp, dp, *([0.0] * 4), dip)
    call("shalou_splash_update_particles", 0, *([dp] * 15), 0, dp,
         *([0.0] * 12), 0, dp, dp, dp, 0.0, 0.0, dip)
    call("shalou_jet_rows", 0, dp, dp, dp, 0.0, dp, dp, dp)
    call("shalou_ribbon_profile", *([0.0] * 8), *([dp] * 5), 0, 0.0,
         *([dp] * 6))
    call("shalou_flow_motion", 0, *([dp] * 6), 0.0, 0.0, dp, dp, 0, 0.0, 0.0,
         dp, dp)
    call("shalou_flow_motion_particles", 0, *([dp] * 4), 0.0, 0.0, 0.0, 0.0,
         dp, dp, dp, 0, 0.0, 0.0, dp, dp)
    call("shalou_flow_motion_one", 0.0, 0.0, 0.0, 0.0, 0, dp, 0.0, 0.0,
         dp, dp, 0, 0.0, 0.0, dp)
    call("shalou_upper_quads", *([0.0] * 8), dp, 0, 0.0, dp, 0, 0,
         dp, 0, dp, 0)
    call("shalou_mound_draw", *([0.0] * 9), dp, 0, dp, 0, 0, 0.0, 0.0,
         dp, dp, 0, dp, 0, dp, 0, 0.0, 0.0, 0.0, dp, 0, dip)
    call("shalou_particle_step", 0, *([dp] * 8), 0, dp, dp,
         *([0.0] * 20), 0, 0, dp, dp, 0.0, 0.0, 0.0, 0, dp, dp, dp, dp)
    call("shalou_splash_appearance", 0, *([dp] * 10), 0, dp, dp,
         *([0.0] * 5), dp, dp, dip)
    call("shalou_splash_render_direct", 0, *([dp] * 10), 0, dp, dp,
         *([0.0] * 5), 0, dp, dp, 0)
    call("shalou_splash_render_packed", 0, *([dp] * 10), 0, dp, dp,
         *([0.0] * 5), 0, dp, 0)
    call("shalou_neck_quads", 0, dp, 0, 0, 0.0, 0, 0.0, 0.0, 0.0)
    call("shalou_ribbon_pack", 0, *([dp] * 6), 0.0, 0.0, 0.0, 0, dp, dp, dp, 0)
    call("shalou_sample_heights", 2, dp, 0.0, 0, *([dp] * 6), 0.0, 0)
    call("shalou_compact_fields", 0, 0, dp, 0, dp)
    call("shalou_settle_cohorts", 0, 0, dp, dp, 0.0, 0.0, dp, dp, 0, dp, dp)
    call("shalou_pack_grains", 0, *([dp] * 5), 0, 0.0, 0.0, 0.0, 0,
         dp, dp, dp, 0)
    call("shalou_contact_quads", 0, 0.0, 0.0, 0, dp, dp, 0, dp,
         *([0.0] * 9), 0, dp, 0)
    call("shalou_project_contact", 0, dp, dp, 0, dp, dp, 0.0, 0.0, 0.0, dp)
    call("shalou_launch_columns", 0, dp, dp, 2, 1.0, 0.0, 0, 0.0, 0.0,
         dp, dp, 0, dp, dp, dp)
    # Execute loop bodies once: zero-length warm calls only bind the symbol,
    # and the device translates the actual loop code on its first real call.
    st = _sample_tables()
    if st is not None:
        nw = 16
        ser = np.arange(nw, dtype=np.int64)
        zi = np.zeros(nw, dtype=np.int64)
        zf = np.zeros(nw, dtype=np.float64)
        of = np.ones(nw, dtype=np.float64)
        ob = np.ones(nw, dtype=np.uint8)
        oi = np.empty(nw, dtype=np.int64)
        ofs = [np.empty(nw, dtype=np.float64) for _ in range(5)]
        call("shalou_sample_grains_core", int(nw),
             ser.ctypes.data, zi.ctypes.data, zf.ctypes.data, zf.ctypes.data,
             of.ctypes.data, zf.ctypes.data, ob.ctypes.data, of.ctypes.data,
             zf.ctypes.data,
             1.0, 20.0, 1.0, 100.0, 0.0, 1.0, 10.0, 0.0, 2.0, 1.0,
             st[1][0], st[1][1], st[1][2], st[1][3], st[1][4],
             oi.ctypes.data, *[a.ctypes.data for a in ofs])
    tt = _tail_tables()
    if tt is not None:
        nt = 8
        zf = np.zeros(nt, dtype=np.float64)
        pq = np.zeros(nt, dtype=np.float64)
        oi = np.empty(32, dtype=np.int64)
        ofs = [np.empty(32, dtype=np.float64) for _ in range(5)]
        need = ctypes.c_int(0)
        needp = ctypes.c_void_p(ctypes.addressof(need))
        for combine in (0, 1):
            bl = 4 if combine else 0
            bi = np.zeros(max(bl, 1), dtype=np.int64)
            bf = np.zeros(max(bl, 1), dtype=np.float64)
            bptr = bi.ctypes.data if bl else 0
            fptr = bf.ctypes.data if bl else 0
            call("shalou_tail_packet", int(nt),
                 zf.ctypes.data, zf.ctypes.data, zf.ctypes.data,
                 zf.ctypes.data, zf.ctypes.data, pq.ctypes.data,
                 0.0, 0.0, 1.0, tt[2], 1.0, 20.0, 400.0, 1.0, 1.0, 0,
                 tt[1][0], tt[1][1], tt[1][2], tt[1][3], tt[1][4],
                 1e9 if combine else 0.0, combine, bl,
                 bptr, fptr, fptr, fptr, fptr, fptr,
                 32, needp, oi.ctypes.data, *[a.ctypes.data for a in ofs])
    try:
        from volume_transport import gentle_flow as _gf
        _fl = _gf(10.0, 20.0, 500.0)
        _pr = _flow_params(_fl)
        _tb = _tables()
        if _pr is not None and _tb is not None and _RIBBON_PTRS is not None:
            _tdf = _get("shalou_tail_distance_array")
            if _tdf is not None:
                _lo = _fl.tip_start + 0.001
                _hi = _fl.end - 0.001
                if not (_hi > _lo):
                    _lo, _hi = 0.0, _fl.end - 0.001
                _t8 = np.linspace(_lo, _hi, 8)
                _o8 = np.empty(8, dtype=np.float64)
                call("shalou_tail_distance_array", 8,
                     _flow_params_ptr(_fl, _pr), _t8.ctypes.data,
                     _RIBBON_PTRS[2], _RIBBON_PTRS[3], int(_tb[4]),
                     float(_tb[5]), _o8.ctypes.data)
    except Exception:
        pass
    lx = np.zeros(8, dtype=np.float64)
    lshape = np.zeros(2, dtype=np.float64)
    lout_y = np.empty(8, dtype=np.float64)
    lout_r = np.empty(8, dtype=np.float64)
    lout_k = np.empty(8, dtype=np.uint8)
    call("shalou_launch_columns", 8, lx.ctypes.data, lshape.ctypes.data, 2,
         1.0, 0.5, 0, 0.0, 0.0, 0, 0, 0,
         lout_y.ctypes.data, lout_r.ctypes.data, lout_k.ctypes.data)
    # Additional loop-body warmups: kernels whose first real call lands
    # inside a measured frame (first impact, opening burst or tail).
    # pack_grains (tail CPU path)
    npk = 8
    pk_gx = np.linspace(-1.0, 1.0, npk)
    pk_gd = np.zeros(npk, dtype=np.float64)
    pk_gr = np.ones(npk, dtype=np.float64)
    pk_gt = np.zeros(npk, dtype=np.float64)
    pk_gs = np.ones(npk, dtype=np.float64)
    pk_sx = np.array([0.0, 1.0], dtype=np.float64)
    pk_sy = np.zeros(2, dtype=np.float64)
    pk_data = np.zeros((npk, 8), dtype=np.float32)
    call("shalou_pack_grains", int(npk), pk_gx.ctypes.data, pk_gd.ctypes.data,
         pk_gr.ctypes.data, pk_gt.ctypes.data, pk_gs.ctypes.data, 1,
         0.0, 0.0, 1.0, 2, pk_sx.ctypes.data, pk_sy.ctypes.data,
         pk_data.ctypes.data, int(npk))
    # surface_from_carve
    sc_v = np.zeros(32, dtype=np.float32)
    sc_v[0] = 0.0; sc_v[1] = 5.0; sc_v[4] = 10.0; sc_v[5] = 6.0
    sc_x = np.arange(8, dtype=np.float64)
    sc_bowl = np.zeros(8, dtype=np.float64)
    sc_out = np.empty(8, dtype=np.float64)
    call("shalou_surface_from_carve", 32, sc_v.ctypes.data, 8,
         sc_x.ctypes.data, sc_bowl.ctypes.data, 0.0, sc_out.ctypes.data)
    # project_contact
    pj_px = np.zeros(8, dtype=np.float64)
    pj_py = np.ones(8, dtype=np.float64)
    pj_xs = np.array([0.0, 1.0], dtype=np.float64)
    pj_ys = np.zeros(2, dtype=np.float64)
    pj_out = np.empty(8, dtype=np.float64)
    call("shalou_project_contact", 8, pj_px.ctypes.data, pj_py.ctypes.data,
         2, pj_xs.ctypes.data, pj_ys.ctypes.data, 2.0, 1.0, 0.1,
         pj_out.ctypes.data)
    # contact_quads
    cq_shape = np.zeros(2, dtype=np.float64)
    cq_data = np.zeros((8, 16), dtype=np.float32)
    call("shalou_contact_quads", 0, 0.0, 0.0, 0, 0, 0, 2,
         cq_shape.ctypes.data, 1.0, 0.6, 0.5, 1.0, 3.0, 0.0, 0.0, 2.0, 2.0,
         1, cq_data.ctypes.data, 8)
    # mound_draw (fixed knots + flow surface loops)
    md_shape = np.zeros(2, dtype=np.float64)
    md_fx = np.linspace(-0.9, 0.9, 8, dtype=np.float64)
    md_cv = np.zeros(16 * 16, dtype=np.float32)
    md_bv = np.zeros(16 * 16, dtype=np.float32)
    md_fv = np.zeros(16 * 2 * 7, dtype=np.float32)
    md_cnt = np.zeros(2, dtype=np.int32)
    call("shalou_mound_draw", 0.0, 1.0, 0.0, 1.0, 0.6, 1.0, 2.0, 1.0, 1.0,
         md_shape.ctypes.data, 2, md_fx.ctypes.data, 8, 0, 0.0, 0.0, 0, 0, 0,
         md_cv.ctypes.data, 16, md_bv.ctypes.data, 16,
         0.0, 1.0, 0.0, md_fv.ctypes.data, 16, md_cnt.ctypes.data)
    # neck_quads
    nq_v = np.zeros(4 * 16, dtype=np.float32)
    nq_side = np.array([2.0, 0.0, 2.0, 1.0, 2.0, 2.0], dtype=np.float64)
    call("shalou_neck_quads", 4, nq_v.ctypes.data, 3, nq_side.ctypes.data,
         0.0, 1, 0.5, 0.0, 2.0)
    # flow_motion_particles: steady cruise and tail-mode paths
    try:
        from volume_transport import gentle_flow as _gf2
        _fm = _gf2(10.0, 20.0, 500.0)
        _fmp = _flow_params(_fm)
        _fmt = _tables()
        if _fmp is not None and _fmt is not None and _RIBBON_PTRS is not None:
            nfm = 8
            fm_xo = np.zeros(nfm, dtype=np.float64)
            fm_wp = np.full(nfm, 3.141592653589793, dtype=np.float64)
            fm_bt = np.zeros(nfm, dtype=np.float64)
            fm_bq = np.full(nfm, 2.0, dtype=np.float64)
            fm_y = np.empty(nfm, dtype=np.float64)
            fm_v = np.empty(nfm, dtype=np.float64)
            fm_base = (nfm, fm_xo.ctypes.data, fm_wp.ctypes.data,
                       fm_bt.ctypes.data, fm_bq.ctypes.data,
                       1.0, 20.0, 600.0, 1.0, _flow_params_ptr(_fm, _fmp),
                       _RIBBON_PTRS[2], _RIBBON_PTRS[3], int(_fmt[4]),
                       float(_fmt[5]), 1.0 / float(_fmt[5]),
                       fm_y.ctypes.data, fm_v.ctypes.data)
            call("shalou_flow_motion_particles", *fm_base)
            fm_bt[:] = _fm.tip_start + 0.01
            call("shalou_flow_motion_particles",
                 nfm, fm_xo.ctypes.data, fm_wp.ctypes.data,
                 fm_bt.ctypes.data, fm_bq.ctypes.data,
                 _fm.tip_start + 0.1, 20.0, 600.0, 1.0,
                 _flow_params_ptr(_fm, _fmp),
                 _RIBBON_PTRS[2], _RIBBON_PTRS[3], int(_fmt[4]),
                 float(_fmt[5]), 1.0 / float(_fmt[5]),
                 fm_y.ctypes.data, fm_v.ctypes.data)
    except Exception:
        pass
    # splash_update_particles (ballistic, rolling, still branches)
    nsp = 4
    sp_f = [np.zeros(nsp, dtype=np.float64) for _ in range(15)]
    sp_f[2][1] = 50.0        # svx rolling
    sp_f[4][:] = 1.0         # sgd
    sp_f[5][:] = 1.5         # shw
    sp_f[6][:] = 1.5         # shh
    sp_f[7][1] = 0.05        # srest
    sp_f[9][2] = 1.0         # shas (still)
    sp_f[10][:] = 0.02       # sdt
    sp_f[13][:] = 1.5        # srw
    sp_f[14][:] = 1.5        # srh
    sp_sx = np.array([0.0, 0.5, -0.5, 0.0], dtype=np.float64)
    sp_sy = np.array([0.0, 0.3, 0.3, 1.0], dtype=np.float64)
    sp_heights = np.zeros(129, dtype=np.float64)
    sp_px = np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float64)
    sp_py = np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float64)
    sp_psz = np.full(nsp, 2.0, dtype=np.float64)
    sp_stats = np.zeros(4, dtype=np.int32)
    call("shalou_splash_update_particles", int(nsp),
         sp_f[0].ctypes.data, sp_f[1].ctypes.data, sp_f[2].ctypes.data,
         sp_f[3].ctypes.data, sp_f[4].ctypes.data, sp_f[5].ctypes.data,
         sp_f[6].ctypes.data, sp_f[7].ctypes.data, sp_f[8].ctypes.data,
         sp_f[9].ctypes.data, sp_f[10].ctypes.data, sp_f[11].ctypes.data,
         sp_f[12].ctypes.data, sp_f[13].ctypes.data, sp_f[14].ctypes.data,
         129, sp_heights.ctypes.data,
         0.0, 10.0, 100.0, 6.4, 0.0, 0.0, 450.0,
         10.0, 0.5, 10.0, 1.0, 1.0,
         1, sp_px.ctypes.data, sp_py.ctypes.data, sp_psz.ctypes.data,
         10.0, 0.1, sp_stats.ctypes.data)
    # splash_render_packed (appearance branches + packed slot writes)
    nsa = 4
    sa = [np.zeros(nsa, dtype=np.float64) for _ in range(10)]
    sa[0][:] = [0.0, 5.0, 10.0, 15.0]      # x
    sa[1][:] = [4.0, 5.0, 6.0, 7.0]        # y
    sa[2][:] = [10.0, -8.0, 0.0, 12.0]     # vx
    sa[3][:] = [5.0, -3.0, 0.0, -2.0]      # vy
    sa[4][1] = 0.2                          # rest (rolling)
    sa[5][2] = 0.3                          # still
    sa[6][:] = [0.1, 0.9, 0.5, 0.7]         # seeds
    sa[7][:] = 2.0                          # half_height
    sa[8][:] = 1.5                          # width
    sa[9][:] = 1.5                          # height
    sa_verts = np.zeros(32, dtype=np.float32)
    sa_verts[0] = 0.0; sa_verts[1] = 5.0
    sa_verts[4] = 10.0; sa_verts[5] = 6.0
    sa_verts[16] = 10.0; sa_verts[17] = 6.0
    sa_verts[20] = 20.0; sa_verts[21] = 5.5
    sa_pal = np.asarray((0.8, 0.6, 0.3, 0.95, 0.82, 0.58), dtype=np.float64)
    sa_data = np.zeros(64 * 20, dtype=np.uint8)
    sa_ptrs = np.array([sa_data.ctypes.data], dtype=np.uint64)
    call("shalou_splash_render_packed", int(nsa),
         sa[0].ctypes.data, sa[1].ctypes.data, sa[2].ctypes.data,
         sa[3].ctypes.data, sa[4].ctypes.data, sa[5].ctypes.data,
         sa[6].ctypes.data, sa[7].ctypes.data, sa[8].ctypes.data,
         sa[9].ctypes.data,
         32, sa_verts.ctypes.data, sa_pal.ctypes.data,
         1.0, 1.0, 0.0, 20.0, 20.0,
         64, sa_ptrs.ctypes.data, 1)
    # packed entries need small pointer tables
    dd = np.zeros(12, dtype=np.float64)
    pp = np.zeros(12, dtype=np.uint64)
    for j in range(12):
        pp[j] = dp
    pp[11] = dip
    ddp = _arr_ptr(dd)
    ppp = _arr_ptr(pp)
    call("shalou_blend_profile_packed", ddp, ppp)
    call("shalou_blend_apex_packed", ddp, ppp)
    call("shalou_upper_level_packed", ddp, ppp)
    call("shalou_rough_blend", 1, 0, 0.0, dp, dp)
    p = np.zeros(30, dtype=np.float64)
    ptrs = np.zeros(11, dtype=np.uint64)
    p[6] = 2.0
    p[23] = 1.0
    for j in range(11):
        ptrs[j] = dp
    ptrs[9] = dip
    pptr = _arr_ptr(p)
    ptrsp = _arr_ptr(ptrs)
    call("shalou_markers_packed", pptr, ptrsp)
    # First tail/tail-stream calls used to bind these lazily inside a frame.
    call("shalou_surface_from_carve", 0, dp, 0, dp, dp, 0.0, dp)
    call("shalou_sample_grains_core", 0, *([dp] * 9), *([0.0] * 10), *([dp] * 11))
    call("shalou_tail_packet", 0, *([dp] * 6), *([0.0] * 9), 0,
         *([dp] * 5), 0.0, 0, 0, *([dp] * 6), 0, dp, *([dp] * 6))
    try:
        from b13_stream import _BirthWindow
        from grain_style import hourglass_transit
        win = _BirthWindow(10., hourglass_transit(10., 30.), 100., 0, 0.0)
        _tab = np.zeros((8, 16), dtype=np.float32)
        _views = win.store(0, 8, _tab)
        res = len(_views) == 9 and _views[0].size == 8
        if os.environ.get("HG_WARM_DEBUG"):
            print("WARM shalou_birth_generate", res)
    except Exception as exc:
        if os.environ.get("HG_WARM_DEBUG"):
            print("WARMFAIL shalou_birth_generate", repr(exc))


def warm_stream_native():
    """Allocate persistent stream/tail scratch buffers before the first frame."""
    global _SAMPLE_OUT, _TAIL_OUT
    _tables()
    _sample_tables()
    if _SAMPLE_OUT is None:
        cap = 8192
        arrs = (np.empty(cap, dtype=np.int64),
                np.empty(cap, dtype=np.float64),
                np.empty(cap, dtype=np.float64),
                np.empty(cap, dtype=np.float64),
                np.empty(cap, dtype=np.float64),
                np.empty(cap, dtype=np.float64))
        _SAMPLE_OUT = (arrs[0], arrs[1], arrs[2], arrs[3],
                       arrs[4], arrs[5], arrs,
                       tuple(a.ctypes.data for a in arrs))
    _tail_tables()
    if _TAIL_OUT is None:
        cap = _TAIL_OUT_CAP
        o = (np.empty(cap, dtype=np.int64),
             np.empty(cap, dtype=np.float64),
             np.empty(cap, dtype=np.float64),
             np.empty(cap, dtype=np.float64),
             np.empty(cap, dtype=np.float64),
             np.empty(cap, dtype=np.float64))
        _TAIL_OUT = (o[0], o[1], o[2], o[3], o[4], o[5], o,
                     tuple(a.ctypes.data for a in o))
    _warm_native_calls()


def _birth_cfg(window):
    cfg = getattr(window, "_native_birth_cfg", None)
    if cfg is not None:
        return cfg
    from b13_stream import _birth_material
    m = _birth_material()
    arrays = (m[0], m[1], m[2], m[8], m[9], m[10])
    for a, need in zip(arrays, (16384, 16384, 16384, 16384, 512, 512)):
        if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                or a.ndim != 1 or not a.flags.c_contiguous or a.size < need):
            return None
    cols = (m[5], m[6], m[7], m[4], m[3])
    for a in cols:
        if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                or a.ndim != 1 or not a.flags.c_contiguous or a.size < 16384):
            return None
    tr = window.transit
    cfg = (arrays, tuple(a.ctypes.data for a in arrays),
           float(window.end), float(window.rate), int(window.seed_shift),
           float(window.first_exit), float(window.scale), float(window.pinch),
           float(window.arch), float(tr.packing_start), float(tr.packing_span),
           float(tr.packed_speed), cols,
           tuple(a.ctypes.data for a in cols))
    window._native_birth_cfg = cfg
    return cfg


def birth_generate_into(window, start, stop, dests):
    f = _get("shalou_birth_generate")
    if f is None:
        return False
    try:
        n = int(stop) - int(start)
        if n <= 0 or len(dests) != 9:
            return False
        cfg = _birth_cfg(window)
        if cfg is None:
            return False
        d0, d1, d2, d3, d4, d5, d6, d7, d8 = dests
        if d0.dtype != np.int64 or d1.dtype != np.int64 or d6.dtype != np.bool_:
            return False
        if (d0.ndim != 1 or d1.ndim != 1 or d6.ndim != 1
                or d0.size < n or d1.size < n or d6.size < n
                or not d0.flags.c_contiguous or not d1.flags.c_contiguous
                or not d6.flags.c_contiguous or not d6.flags.writeable):
            return False
        for a in (d2, d3, d4, d5, d7, d8):
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or a.size < n or not a.flags.c_contiguous
                    or not a.flags.writeable):
                return False
        cfg_arrays, ptrs, end, rate, seed_shift, first_exit, scale, pinch, arch, ps, pspan, pspeed, _cols, _cptrs = cfg
        res = f(int(start), int(stop), rate, seed_shift, first_exit, scale,
                pinch, arch, end, ps, pspan, pspeed,
                ptrs[0], ptrs[1], ptrs[2], ptrs[3], ptrs[4], ptrs[5],
                d0.ctypes.data, d1.ctypes.data, d2.ctypes.data, d3.ctypes.data,
                d4.ctypes.data, d5.ctypes.data, d6.ctypes.data, d7.ctypes.data,
                d8.ctypes.data)
        return res == n
    except Exception:
        return False


def birth_table_fill(window, start, stop, views, table):
    f = _get("shalou_birth_table_fill")
    if f is None:
        return False
    try:
        n = int(stop) - int(start)
        if n <= 0 or len(views) != 9:
            return False
        cfg = _birth_cfg(window)
        if cfg is None:
            return False
        serial, ids, birth, lane, factor, _drift, allowed, narrow, waves = views
        if (serial.dtype != np.int64 or ids.dtype != np.int64
                or allowed.dtype != np.bool_):
            return False
        for a in (birth, lane, factor, narrow, waves):
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or a.size < n or not a.flags.c_contiguous):
                return False
        for a in (serial, ids, allowed):
            if a.ndim != 1 or a.size < n or not a.flags.c_contiguous:
                return False
        if (not isinstance(table, np.ndarray) or table.dtype != np.float32
                or table.ndim != 2 or table.shape[1] != 16
                or table.shape[0] < n or not table.flags.c_contiguous
                or not table.flags.writeable):
            return False
        cptrs = cfg[13]
        res = f(int(n), float(cfg[3]),
                serial.ctypes.data, ids.ctypes.data, birth.ctypes.data,
                lane.ctypes.data, factor.ctypes.data, narrow.ctypes.data,
                waves.ctypes.data, allowed.ctypes.data,
                cptrs[0], cptrs[1], cptrs[2], cptrs[3], cptrs[4],
                table.ctypes.data)
        return res == n
    except Exception:
        return False


def _sample_tables():
    global _SAMPLE_TABLES
    if _SAMPLE_TABLES is None:
        from b13_stream import _birth_material
        from grain_style import STREAM_RELEASE_SPEED
        m = _birth_material()
        arrays = (m[5], m[6], m[7], m[3], m[4])
        for a in arrays:
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or not a.flags.c_contiguous or a.size < 16384):
                return None
        _SAMPLE_TABLES = (arrays, tuple(a.ctypes.data for a in arrays),
                          float(STREAM_RELEASE_SPEED))
    return _SAMPLE_TABLES


def sample_grains_cached(time, half, grain_scale, limit, inlet_lift, t_scale,
                         v0, gravity, packing_start, window, first, last):
    """Native cached-birth grain sampling. Returned views alias scratch buffers
    and stay valid until the next call (caller consumes them in the same frame)."""
    f = _get("shalou_sample_grains_core")
    if f is None:
        return None
    global _SAMPLE_OUT
    try:
        nwin = int(last) - int(first)
        if nwin <= 0:
            return None
        fields = tuple(window.read(first, last))
        if len(fields) != 9:
            return None
        serial, ids, birth, lane, factor, packed, allowed, narrow, waves = fields
        backing = getattr(window, "fields", None)
        vkey = getattr(window, "_native_fields_ok", None)
        if backing is None or vkey is not id(backing):
            for a in (serial, ids, birth, lane, factor, packed, allowed,
                      narrow, waves):
                if (not isinstance(a, np.ndarray) or a.ndim != 1
                        or not a.flags.c_contiguous or a.size < nwin):
                    return None
            if (serial.dtype != np.int64 or ids.dtype != np.int64
                    or allowed.dtype != np.bool_):
                return None
            for a in (birth, lane, factor, packed, narrow, waves):
                if a.dtype != np.float64:
                    return None
            window._native_fields_ok = id(backing)
        elif (serial.size < nwin or ids.size < nwin
                or birth.size < nwin or lane.size < nwin
                or factor.size < nwin or packed.size < nwin
                or allowed.size < nwin or narrow.size < nwin
                or waves.size < nwin):
            return None
        tables = _sample_tables()
        if tables is None:
            return None
        out = _SAMPLE_OUT
        if out is None or out[0].size < nwin:
            cap = max(nwin, 8192)
            arrs = (np.zeros(cap, dtype=np.int64),
                    np.zeros(cap, dtype=np.float64),
                    np.zeros(cap, dtype=np.float64),
                    np.zeros(cap, dtype=np.float64),
                    np.zeros(cap, dtype=np.float64),
                    np.zeros(cap, dtype=np.float64))
            out = _SAMPLE_OUT = (arrs[0], arrs[1], arrs[2], arrs[3],
                                 arrs[4], arrs[5], arrs,
                                 tuple(a.ctypes.data for a in arrs))
        count = f(
            int(nwin), serial.ctypes.data, ids.ctypes.data, birth.ctypes.data,
            lane.ctypes.data, factor.ctypes.data, packed.ctypes.data,
            allowed.ctypes.data, narrow.ctypes.data, waves.ctypes.data,
            float(time), float(half), float(grain_scale), float(limit),
            float(inlet_lift), float(t_scale), float(v0), float(gravity),
            float(packing_start), tables[2],
            tables[1][0], tables[1][1], tables[1][2], tables[1][3], tables[1][4],
            *out[7])
        if count < 0:
            return None
        if count == 0:
            e = np.empty(0, dtype=np.float64)
            return (np.empty(0, dtype=np.int64), e, e, e, e, e)
        return (out[0][:count], out[1][:count], out[2][:count],
                out[3][:count], out[4][:count], out[5][:count])
    except Exception:
        return None


_TAIL_TABLES = None
_TAIL_OUT = None
_TAIL_OUT_CAP = 32768
_TAIL_MATERIAL = None
_TAIL_MATERIAL_PTR = 0
_TAIL_NEED = ctypes.c_int(0)
_TAIL_NEED_PTR = ctypes.c_void_p(ctypes.addressof(_TAIL_NEED))


def _tail_tables():
    global _TAIL_TABLES
    if _TAIL_TABLES is None:
        from b13_stream import _birth_material
        from grain_style import B13_REFERENCE_RADIUS
        m = _birth_material()
        arrays = (m[0], m[1], m[3], m[4], m[8])
        for a in arrays:
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or not a.flags.c_contiguous or a.size < 16384):
                return None
        vol_scale = 4. * B13_REFERENCE_RADIUS ** 3 / 3.
        _TAIL_TABLES = (arrays, tuple(a.ctypes.data for a in arrays),
                        float(vol_scale))
    return _TAIL_TABLES


def tail_packet(w, base, left, flow, scale, grain_scale, seed):
    """Native _tail_packet_grains core. Returned views alias scratch buffers
    and stay valid until the next call (consumed within the same frame)."""
    f = _get("shalou_tail_packet")
    if f is None or flow is None or type(flow).__name__ != "GentleFlow":
        return None
    global _TAIL_OUT
    try:
        n = int(w.pn)
        if n <= 0:
            return None
        pbt, px, py, pmass, pquiet = w.pbt, w.px, w.py, w.pmass, w.pquiet
        actx = getattr(w, "_tail_native_arrs", None)
        if (actx is None or actx[0] is not pbt or actx[1] is not px
                or actx[2] is not py or actx[3] is not pmass
                or actx[4] is not pquiet):
            arrs = (pbt, px, py, pmass, pquiet)
            for a in arrs:
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or not a.flags.c_contiguous):
                    return None
            actx = w._tail_native_arrs = (
                pbt, px, py, pmass, pquiet,
                min(a.size for a in arrs),
                pbt.ctypes.data, px.ctypes.data, py.ctypes.data,
                pmass.ctypes.data, pquiet.ctypes.data)
        elif actx[5] < n:
            return None
        tables = _tail_tables()
        if tables is None:
            return None
        material = None
        fmat = _get("shalou_tail_distance_array")
        if fmat is not None:
            try:
                mst = getattr(flow, "_tail_mat_static", None)
                if mst is None:
                    params = _flow_params(flow)
                    tables0 = _tables()
                    if params is None or tables0 is None or _RIBBON_PTRS is None:
                        mst = False
                    else:
                        mst = flow._tail_mat_static = (
                            _flow_params_ptr(flow, params),
                            _RIBBON_PTRS[2], _RIBBON_PTRS[3],
                            int(tables0[4]), float(tables0[5]))
                if mst:
                    global _TAIL_MATERIAL, _TAIL_MATERIAL_PTR
                    mat_buf = _TAIL_MATERIAL
                    if mat_buf is None or mat_buf.size < n:
                        mat_buf = _TAIL_MATERIAL = np.empty(
                            max(n, 2048), dtype=np.float64)
                        _TAIL_MATERIAL_PTR = mat_buf.ctypes.data
                    if fmat(int(n), mst[0], actx[6], mst[1], mst[2],
                            mst[3], mst[4], _TAIL_MATERIAL_PTR) == 0:
                        material = mat_buf[:n]
            except Exception:
                material = None
        if material is None:
            material = flow.tail_distance(pbt[:n])
            if (not isinstance(material, np.ndarray)
                    or material.dtype != np.float64
                    or material.ndim != 1 or material.size != n
                    or not material.flags.c_contiguous):
                return None
        tip = float(flow.tip)
        half = float(flow.half)
        half_sq = half ** 2
        gs = float(grain_scale)
        gs2 = gs ** 2
        outlet = 2. * w._neck_y - w._taper["y_bot"]
        do_combine = 1 if (left > tip and base is not None and len(base.x) > 0) else 0
        if do_combine:
            bs = base.serial
            bx = base.x
            bd = base.depth
            br = base.radius
            bt = base.tone
            bst = base.stretch
            base_len = len(bx)
            if (bs.dtype != np.int64 or not bs.flags.c_contiguous
                    or bs.ndim != 1 or bs.size < base_len or bst is None):
                return None
            for a in (bx, bd, br, bt, bst):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or not a.flags.c_contiguous
                        or a.size < base_len):
                    return None
            combine_mix = (left / flow.tip - 1.) * .5
            b_ptrs = (bs.ctypes.data, bx.ctypes.data, bd.ctypes.data,
                      br.ctypes.data, bt.ctypes.data, bst.ctypes.data)
        else:
            base_len = 0
            combine_mix = 0.0
            zero = actx[6]
            b_ptrs = (zero, zero, zero, zero, zero, zero)
        out = _TAIL_OUT
        if out is None:
            cap = _TAIL_OUT_CAP
            o = (np.zeros(cap, dtype=np.int64),
                 np.zeros(cap, dtype=np.float64),
                 np.zeros(cap, dtype=np.float64),
                 np.zeros(cap, dtype=np.float64),
                 np.zeros(cap, dtype=np.float64),
                 np.zeros(cap, dtype=np.float64))
            out = _TAIL_OUT = (o[0], o[1], o[2], o[3], o[4], o[5], o,
                               tuple(a.ctypes.data for a in o))
        while True:
            rc = f(
                int(n), actx[6], material.ctypes.data,
                actx[7], actx[8], actx[9], actx[10],
                float(outlet), float(w._cx), float(scale), tables[2], tip,
                half, half_sq, gs, gs2, int(seed),
                tables[1][0], tables[1][1], tables[1][2], tables[1][3],
                tables[1][4],
                float(combine_mix), int(do_combine),
                int(base_len), *b_ptrs,
                int(out[0].size), _TAIL_NEED_PTR, *out[7])
            if rc == 0:
                break
            if rc != 1:
                return None
            need = max(int(_TAIL_NEED.value),
                       out[0].size * 2 if out[0].size else 2048)
            if need <= out[0].size:
                return None
            o = (np.zeros(need, dtype=np.int64),
                 np.zeros(need, dtype=np.float64),
                 np.zeros(need, dtype=np.float64),
                 np.zeros(need, dtype=np.float64),
                 np.zeros(need, dtype=np.float64),
                 np.zeros(need, dtype=np.float64))
            out = _TAIL_OUT = (o[0], o[1], o[2], o[3], o[4], o[5], o,
                               tuple(a.ctypes.data for a in o))
        count = int(_TAIL_NEED.value)
        return (out[0][:count], out[1][:count], out[2][:count],
                out[3][:count], out[4][:count], out[5][:count])
    except Exception:
        return None
