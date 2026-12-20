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
    bind("shalou_ribbon_pack", c_int,
         [c_int] + [P] * 6 + [c_double] * 3 + [c_int, P, P, P, c_int])
    bind("shalou_surface_from_carve", c_int,
         [c_int, P, c_int, P, P, c_double, P])
    bind("shalou_sample_heights", c_int,
         [c_int, P, c_double, c_int, P, P, P, P, P, P, c_double, c_int])
    bind("shalou_blend_profile", c_int,
         [c_int, P, P, c_double, c_double] + [c_int, P, P]
         + [c_int, c_double, c_double, P, c_double]
         + [c_double, c_double, c_double, c_int, P, P, P] + [P] * 4)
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
    bind("shalou_upper_level", c_int,
         [c_double] * 4 + [c_int, c_double] + [c_int] + [P] * 4
         + [c_int, P, c_int, P] + [P, P])
    bind("shalou_sample_grains_core", c_int,
         [c_int] + [P] * 20 + [c_double] * 10)
    bind("shalou_tail_packet", c_int,
         [c_int] + [P] * 6 + [c_double] * 9 + [ctypes.c_longlong]
         + [P] * 5 + [c_double, c_int, c_int] + [P] * 6
         + [c_int, P] + [P] * 6)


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


def _get(key):
    fn = _F.get(key)
    if fn is None:
        if not _TRIED:
            library()
        fn = _F.get(key)
    return fn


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
    for key, value in zip(_SPLASH_KEYS, stats):
        target[key] += int(value)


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
                            high, margin):
    f = _get("shalou_splash_update_particles")
    if f is None or n <= 0:
        return None
    try:
        ctx = _splash_ctx(w, n, table)
        if ctx is None:
            return None
        pn = w.pn
        pctx = getattr(w, "_splash_particles_ctx", None)
        if (pctx is None or pctx[0] is not w.px or pctx[1] is not w.py
                or pctx[2] is not w.psz or pctx[4] < pn):
            if pn > 0:
                px, py, psz = w.px, w.py, w.psz
                for a in (px, py, psz):
                    if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                            or a.ndim != 1 or a.size < pn
                            or not a.flags.c_contiguous):
                        px = py = psz = None
                        break
                if px is None:
                    return None
            else:
                if getattr(w, "_jet_zero", None) is None:
                    w._jet_zero = np.zeros(1, dtype=np.float64)
                px = py = psz = w._jet_zero
            pctx = w._splash_particles_ctx = (
                px, py, psz, pn, max(pn, 0), px.ctypes.data,
                py.ctypes.data, psz.ctypes.data)
        if pn > pctx[3]:
            w._splash_particles_ctx = None
            return splash_update_particles(
                w, n, table, radius, inv, bottom, center, gravity, high, margin)
        limits = w._splash_limits
        stats = ctx[5]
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
    try:
        params = _flow_params(flow)
        if params is None:
            return None
        wave_width, wave_sway, depth_tab, length_tab, tab_n, area_last = _tables()
        if end == getattr(flow, "period", None):
            t_scale = float(params[31])
            arch_span = float(params[32])
        else:
            if _GRAIN_MODS is None:
                from grain_style import time_scale_for_duration, B13_REFERENCE_RADIUS
            else:
                time_scale_for_duration, B13_REFERENCE_RADIUS = _GRAIN_MODS
            t_scale = time_scale_for_duration(end)
            arch_span = min(0.12 * flow.base.age_at(2.15 * B13_REFERENCE_RADIUS),
                            0.125 / t_scale)
        seed_shift = (int(opening_seed or 0) * 6364136223846793005) & 16383
        p_ww, p_ws, p_depth, p_len, out_ptrs = _RIBBON_PTRS
        ok = f(
            float(time), float(half), float(grain_scale), float(deepest),
            float(first_exit), float(t_scale), float(arch_span), float(seed_shift),
            _flow_params_ptr(flow, params), p_ww, p_ws, p_depth, p_len,
            int(tab_n), float(area_last), *out_ptrs)
    except Exception:
        return None
    if not ok:
        return None
    return _RIBBON_RESULT


def flow_motion(w, flow, flow_clock, t_in, outlet, scale, pn):
    f = _get("shalou_flow_motion_particles")
    if f is None or flow is None or pn <= 0 or type(flow).__name__ != "GentleFlow":
        return None
    try:
        params = _flow_params(flow)
        if params is None:
            return None
        _, _, depth_tab, length_tab, tab_n, area_last = _tables()
        ctx = getattr(w, "_motion_ctx", None)
        if ctx is None or ctx[1] < pn:
            pxo, pwp, pbt, pquiet = w.pxo, w.pwp, w.pbt, w.pquiet
            for a in (pxo, pwp, pbt, pquiet):
                if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                        or a.ndim != 1 or a.size < pn or not a.flags.c_contiguous):
                    return None
            min_size = min(pxo.size, pwp.size, pbt.size, pquiet.size)
            pts = (pxo.ctypes.data, pwp.ctypes.data, pbt.ctypes.data,
                   pquiet.ctypes.data)
            ctx = w._motion_ctx = (None, min_size, (pxo, pwp, pbt, pquiet),
                                   pts, None, None, 0, 0)
        y, v = ctx[4], ctx[5]
        if y is None or y.size < pn:
            cap = max(pn, getattr(w, "_p_cap", pn))
            y = w._native_motion_y = np.empty(cap, dtype=np.float64)
            v = w._native_motion_v = np.empty(cap, dtype=np.float64)
            ctx = w._motion_ctx = (ctx[0], ctx[1], ctx[2], ctx[3],
                                   y, v, y.ctypes.data, v.ctypes.data)
        p_depth, p_len = _RIBBON_PTRS[2], _RIBBON_PTRS[3]
        f(int(pn), ctx[3][0], ctx[3][1], ctx[3][2], ctx[3][3],
          float(flow_clock), float(t_in), float(outlet), float(scale),
          _flow_params_ptr(flow, params), p_depth, p_len,
          int(tab_n), float(area_last), 1.0 / float(area_last),
          ctx[6], ctx[7])
        views = getattr(w, "_motion_views", None)
        if views is None or views[0] is not y or views[1] != pn:
            views = w._motion_views = (y, pn, y[:pn], v[:pn])
        return views[2], views[3]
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
    try:
        params = _flow_params(flow)
        if params is None:
            return None
        _, _, depth_tab, length_tab, tab_n, area_last = _tables()
        out = getattr(w, "_native_motion_one", None)
        if out is None:
            out = w._native_motion_one = np.empty(2, dtype=np.float64)
            w._native_motion_one_ptr = out.ctypes.data
        p_depth, p_len = _RIBBON_PTRS[2], _RIBBON_PTRS[3]
        f(float(age), float(lane), float(jitter), float(birth), 1,
          _flow_params_ptr(flow, params),
          float(outlet), float(scale), p_depth, p_len, int(tab_n),
          float(area_last), 1.0 / float(area_last),
          w._native_motion_one_ptr)
        return float(out[0]), float(out[1])
    except Exception:
        return None


def contact_quads(w, band, profile, apex, half, height, outlet, cx, bottom,
                  diameter, uv_height, material):
    f = _get("shalou_contact_quads")
    if f is None:
        return False
    try:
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
        ok = f(
            int(has_lift), lift_scale, sh_width, int(nsh),
            sh_xs_ptr, sh_vals_ptr, int(shape.size), sptr,
            float(profile.radius), float(apex), float(half), float(height),
            float(outlet), float(cx), float(bottom), float(diameter),
            float(uv_height), 1 if material else 0, ctx[3],
            int(ctx[4] // 16))
        return bool(ok)
    except Exception:
        return False


def _rough_ptr(w, rough_arr):
    if (isinstance(rough_arr, np.ndarray) and rough_arr.dtype == np.float64
            and rough_arr.flags.c_contiguous):
        return rough_arr.ctypes.data, len(rough_arr)
    n = len(rough_arr)
    scratch = getattr(w, "_upper_rough_buf", None)
    if scratch is None or scratch.size != n:
        scratch = w._upper_rough_buf = np.empty(max(n, 1), dtype=np.float64)
        w._upper_rough_buf_ptr = scratch.ctypes.data
    if n:
        scratch[:n] = rough_arr
    w._rough_native_scratch = (rough_arr, scratch, w._upper_rough_buf_ptr)
    return w._upper_rough_buf_ptr, n


def upper_quads(w, carve, band, cx, Ri, level, d, b, half_chord, top, band_w,
                rough_arr, nr, env, walls, n):
    f = _get("shalou_upper_quads")
    if f is None:
        return False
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
    cv, bvv = views[2], views[3]
    try:
        if isinstance(rough_arr, np.ndarray) and rough_arr.dtype == np.float64 \
                and rough_arr.flags.c_contiguous:
            rptr = rough_arr.ctypes.data
            rlen = len(rough_arr)
        else:
            rptr, rlen = _rough_ptr(w, rough_arr)
        if nr != rlen:
            nr = rlen
        wa = getattr(w, "_upper_walls_native", None)
        if wa is None or wa[0] is not walls:
            wa = w._upper_walls_native = (
                walls, np.ascontiguousarray(walls, dtype=np.float64))
            wa = w._upper_walls_native = (walls, wa[1], wa[1].ctypes.data)
        walls_ptr = wa[2]
        ok = f(
            float(cx), float(Ri), float(level), float(d), float(b),
            float(half_chord), float(top), float(band_w),
            rptr, int(rlen), float(env), walls_ptr, len(wa[1]),
            int(n), views[4], int(len(carve)), views[5], int(len(band)))
    except Exception:
        return False
    return bool(ok)


def mound_draw(w, carve, band, profile, fixed, cx, bottom, top, apex, strength,
               diameter, max_width, band_w, flow):
    f = _get("shalou_mound_draw")
    if f is None or profile is None:
        return None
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
    try:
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
        ok = f(
            float(cx), float(profile.radius), float(bottom), float(top),
            float(apex), float(strength), float(diameter), float(max_width),
            float(band_w), sptr, shape_len,
            fixed_ptr, len(fa[1]),
            int(has_lift), float(lift_scale), float(sh_width),
            sh_xs_ptr, sh_vals_ptr, nsh,
            views[4], int(len(carve)), views[5], int(len(band)),
            fcx, frad, fbase,
            fv_ptr, int(max_nodes), w._mound_native_out_ptr)
    except Exception:
        return None
    if not ok:
        return None
    return int(out[0]), int(out[1])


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
            out = np.empty(2, dtype=np.float64)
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


def ribbon_pack(stream, ribbon_data, cx, outlet, scale, surface_y):
    f = _get("shalou_ribbon_pack")
    if f is None or ribbon_data is None:
        return False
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
        ok = f(
            int(n), ctx[1][0], ctx[1][1], ctx[1][2], ctx[1][3],
            ctx[1][4], ctx[1][5], float(cx), float(outlet), float(scale),
            int(ctx[3]), ctx[4], ctx[5], ctx[6], int(ctx[7]))
        return bool(ok)
    except Exception:
        return False


def surface_from_carve(stream, vertices, floor):
    f = _get("shalou_surface_from_carve")
    if f is None or getattr(vertices, "typecode", None) != "f":
        return None
    try:
        sx = stream.surface_x
        bowl = stream.bowl
        n = len(sx)
        ctx = getattr(stream, "_surface_native_ctx", None)
        if (ctx is None or ctx[0] is not vertices or ctx[1] is not sx
                or ctx[2] is not bowl or ctx[3] != n):
            v = np.frombuffer(vertices, dtype=np.float32)
            out = np.empty(n, dtype=np.float64)
            stream._native_surface_y = out
            stream._native_surface_y_np = out
            ctx = stream._surface_native_ctx = (
                vertices, sx, bowl, n, v, v.size, v.ctypes.data,
                sx.ctypes.data, bowl.ctypes.data, out, out.ctypes.data)
        ok = f(
            int(ctx[5]), ctx[6], int(n), ctx[7], ctx[8], float(floor), ctx[10])
        return ctx[9] if ok else None
    except Exception:
        return None


_BOUNDS_CTX = None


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
        if (not isinstance(px, np.ndarray) or px.dtype != np.float64
                or not px.flags.c_contiguous or px.size < n
                or not isinstance(py, np.ndarray) or py.dtype != np.float64
                or not py.flags.c_contiguous or py.size < n
                or not isinstance(xs, np.ndarray) or xs.dtype != np.float64
                or not xs.flags.c_contiguous
                or not isinstance(ys, np.ndarray) or ys.dtype != np.float64
                or not ys.flags.c_contiguous or ys.size != xs.size):
            return None
        nx = xs.size
        buf = getattr(w, "_native_contact_y", None)
        if buf is None or buf.size < n:
            cap = max(n, getattr(w, "_p_cap", n))
            buf = w._native_contact_y = np.empty(cap, dtype=np.float64)
            w._native_contact_y_ptr = buf.ctypes.data
        touched = f(int(n), px.ctypes.data, py.ctypes.data, int(nx),
                    xs.ctypes.data, ys.ctypes.data, float(ceiling), float(band),
                    float(overlap), w._native_contact_y_ptr)
        if touched <= 0:
            return None
        return buf[:n]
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


def sample_heights(profile, n, apex, axes, out=None, base=None, owner=None):
    global _SHAPE_SCRATCH, _SHAPE_PTR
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
        ok = f(nshape, sptr, float(apex), int(n), actx[1], actx[2], actx[3],
               actx[4], actx[5], target.ctypes.data, offset, add)
        return target if ok else None
    except Exception:
        return None


_BLEND_PROFILE_STATS = None
_BLEND_PROFILE_STATS_PTR = None


def blend_profile_fast(low, high, weight, inclination, columns, lift=None,
                       closing=0.0, landed=0.0):
    f = _get("shalou_blend_profile")
    if f is None:
        return None
    global _BLEND_PROFILE_STATS, _BLEND_PROFILE_STATS_PTR
    try:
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
        if getattr(columns, "reuse_blend_buffers", False):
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


def blend_height_area(obj, area, height, lo, hi, tolerance):
    f = _get("shalou_blend_height")
    if f is None:
        return None
    global _BLEND_OUT
    try:
        ctx = getattr(obj, "_bh_native_ctx", None)
        if (ctx is None or ctx[0] is not obj.starts or ctx[1] is not obj.ends
                or ctx[2] is not obj.weights):
            starts, ends, weights = obj.starts, obj.ends, obj.weights
            n = starts.size
            if (not isinstance(starts, np.ndarray) or starts.dtype != np.float64
                    or not starts.flags.c_contiguous
                    or not isinstance(ends, np.ndarray) or ends.dtype != np.float64
                    or not ends.flags.c_contiguous or ends.size != n
                    or not isinstance(weights, np.ndarray)
                    or weights.dtype != np.float64 or not weights.flags.c_contiguous
                    or weights.size != n):
                return None
            ctx = obj._bh_native_ctx = (
                starts, ends, weights, n, starts.ctypes.data,
                ends.ctypes.data, weights.ctypes.data)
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
        ok = f(int(n), int(nhits), hits.ctypes.data, int(ctx[5]), ctx[3])
        return bool(ok)
    except Exception:
        return False


def settle_cohorts(w, n, xs, ys, fallback, inset):
    f = _get("shalou_settle_cohorts")
    if f is None or n <= 0:
        return None
    try:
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
            xptr = xs.ctypes.data
            yptr = ys.ctypes.data
        else:
            nx = 0
            xptr = yptr = px.ctypes.data
        ctx = _particle_field_ptrs(w)
        if ctx is None or ctx[4] < n:
            return None
        keep = getattr(w, "_settle_keep_idx", None)
        if keep is None or keep.size < n:
            keep = w._settle_keep_idx = np.empty(max(n, getattr(w, "_p_cap", n)),
                                                  dtype=np.int32)
            w._settle_keep_idx_ptr = keep.ctypes.data
        count = f(int(n), int(nx), xptr, yptr, float(fallback), float(inset),
                  px.ctypes.data, py.ctypes.data, int(ctx[5]), ctx[3],
                  w._settle_keep_idx_ptr)
        if count < 0:
            return None
        return int(count)
    except Exception:
        return None


def upper_level(w, upper_height, d, b, has_guess, guess):
    f = _get("shalou_upper_level")
    if f is None:
        return None
    try:
        cols = w._upper_columns()
        n = len(cols)
        if n <= 0 or n > 260:
            return None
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
                dx.ctypes.data, fl.ctypes.data, rf.ctypes.data, wt.ctypes.data)
        rough = w._upper_rough_now()
        nr = len(rough) if rough else 0
        if nr:
            rptr, nr = _rough_ptr(w, rough)
        else:
            if getattr(w, "_upper_level_empty", None) is None:
                w._upper_level_empty = np.zeros(1, dtype=np.float64)
                w._upper_level_empty_ptr = w._upper_level_empty.ctypes.data
            rptr = w._upper_level_empty_ptr
        walls = w._upper_wall_weights
        wa = getattr(w, "_upper_level_walls", None)
        if wa is None or wa[0] is not walls:
            arr = np.ascontiguousarray(walls, dtype=np.float64)
            wa = w._upper_level_walls = (walls, arr, arr.ctypes.data)
        nwalls = len(wa[1])
        if nr and nwalls < n:
            return None
        out = getattr(w, "_upper_level_out", None)
        if out is None:
            out = w._upper_level_out = (np.empty(1, dtype=np.float64),
                                        np.empty(1, dtype=np.int32))
            out = w._upper_level_out = (out[0], out[1],
                                        out[0].ctypes.data, out[1].ctypes.data)
        ok = f(
            float(w._R_inner), float(upper_height), float(d), float(b),
            1 if has_guess else 0, float(guess if has_guess else 0.0),
            n, ctx[5], ctx[6], ctx[7], ctx[8],
            nr, rptr, nwalls, wa[2], out[3], out[2])
        return float(out[0]) if ok else None
    except Exception:
        return None


_SAMPLE_TABLES = None
_SAMPLE_OUT = None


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
        if (serial.dtype != np.int64 or ids.dtype != np.int64
                or not serial.flags.c_contiguous or not ids.flags.c_contiguous
                or serial.ndim != 1 or ids.ndim != 1
                or serial.size < nwin or ids.size < nwin):
            return None
        for a in (birth, lane, factor, packed, narrow, waves):
            if (a.dtype != np.float64 or a.ndim != 1
                    or not a.flags.c_contiguous or a.size < nwin):
                return None
        if (allowed.dtype != np.bool_ or allowed.ndim != 1
                or not allowed.flags.c_contiguous or allowed.size < nwin):
            return None
        tables = _sample_tables()
        if tables is None:
            return None
        out = _SAMPLE_OUT
        if out is None or out[0].size < nwin:
            cap = max(nwin, 8192)
            arrs = (np.empty(cap, dtype=np.int64),
                    np.empty(cap, dtype=np.float64),
                    np.empty(cap, dtype=np.float64),
                    np.empty(cap, dtype=np.float64),
                    np.empty(cap, dtype=np.float64),
                    np.empty(cap, dtype=np.float64))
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
        arrs = (w.pbt, w.px, w.py, w.pmass, w.pquiet)
        for a in arrs:
            if (not isinstance(a, np.ndarray) or a.dtype != np.float64
                    or a.ndim != 1 or not a.flags.c_contiguous or a.size < n):
                return None
        tables = _tail_tables()
        if tables is None:
            return None
        birth = w.pbt[:n]
        material = flow.tail_distance(birth)
        if (not isinstance(material, np.ndarray) or material.dtype != np.float64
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
            zero = birth.ctypes.data
            b_ptrs = (zero, zero, zero, zero, zero, zero)
        out = _TAIL_OUT
        if out is None:
            cap = 2048
            o = (np.empty(cap, dtype=np.int64),
                 np.empty(cap, dtype=np.float64),
                 np.empty(cap, dtype=np.float64),
                 np.empty(cap, dtype=np.float64),
                 np.empty(cap, dtype=np.float64),
                 np.empty(cap, dtype=np.float64))
            out = _TAIL_OUT = (o[0], o[1], o[2], o[3], o[4], o[5], o,
                               tuple(a.ctypes.data for a in o))
        while True:
            rc = f(
                int(n), birth.ctypes.data, material.ctypes.data,
                w.px.ctypes.data, w.py.ctypes.data, w.pmass.ctypes.data,
                w.pquiet.ctypes.data,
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
            o = (np.empty(need, dtype=np.int64),
                 np.empty(need, dtype=np.float64),
                 np.empty(need, dtype=np.float64),
                 np.empty(need, dtype=np.float64),
                 np.empty(need, dtype=np.float64),
                 np.empty(need, dtype=np.float64))
            out = _TAIL_OUT = (o[0], o[1], o[2], o[3], o[4], o[5], o,
                               tuple(a.ctypes.data for a in o))
        count = int(_TAIL_NEED.value)
        return (out[0][:count], out[1][:count], out[2][:count],
                out[3][:count], out[4][:count], out[5][:count])
    except Exception:
        return None
