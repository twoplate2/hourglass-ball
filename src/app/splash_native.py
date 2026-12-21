"""Optional native passes over the existing splash pool, with no GL calls."""
import ctypes
from functools import lru_cache

import numpy as np


def _library():
    from b13_raster import _load_accumulator
    native = _load_accumulator()
    return getattr(native[0], "splash_library", None) if native else None


@lru_cache(maxsize=1)
def functions():
    lib = _library()
    if not lib or not all(hasattr(lib, s) for s in ("splash_appearance", "splash_carry", "splash_advance")):
        return None

    read = np.ctypeslib.ndpointer(dtype=np.float64, ndim=1, flags="C_CONTIGUOUS")
    write = np.ctypeslib.ndpointer(dtype=np.float64, ndim=1,
                                    flags=("C_CONTIGUOUS", "WRITEABLE"))
    points = np.ctypeslib.ndpointer(dtype=np.float32, ndim=2, flags="C_CONTIGUOUS")
    rgba = np.ctypeslib.ndpointer(dtype=np.uint8, ndim=2, flags=("C_CONTIGUOUS", "WRITEABLE"))
    integer, real = ctypes.c_int, ctypes.c_double
    draw = lib.splash_appearance
    draw.argtypes = [integer] + [read]*10 + [integer, points, read] + [real]*5 + [write, write, rgba]
    draw.restype = None
    move = lib.splash_carry
    move.argtypes = [integer, write, write] + [read]*6 + [integer, read] + [real]*8
    move.restype = None

    def output(dtype):
        return np.ctypeslib.ndpointer(dtype=dtype, ndim=1, flags=("C_CONTIGUOUS", "WRITEABLE"))

    step = lib.splash_advance
    step.argtypes = ([integer] + [write]*8 + [read]*4 + [integer, read] + [real]*10
                     + [integer, read, read] + [real]*4
                     + [output(np.bool_), output(np.uint8), write, output(np.int32)])
    step.restype = None
    return draw, move, step


def _valid(arrays, n):
    return 0 < n <= 0x1fffffff and all(
        isinstance(a, np.ndarray) and a.dtype == np.float64 and a.ndim == 1
        and a.size >= n and a.flags.c_contiguous and a.flags.aligned for a in arrays)


def _valid_cached(w, tag, arrays, n):
    """Validate array contracts once per array set instead of every frame."""
    cache = getattr(w, "_splash_native_checked", None)
    if cache is None:
        cache = w._splash_native_checked = {}
    ids = tuple(map(id, arrays))
    hit = cache.get(tag)
    if hit is not None and hit[0] == ids and 0 < n <= hit[1]:
        return True
    if not _valid(arrays, n):
        return False
    min_size = min(a.size for a in arrays)
    # Keep references to the validated arrays so id() values cannot be reused.
    cache[tag] = (ids, min_size, arrays)
    return True


def appearance(w, vertices, scale, grain, contact):
    """Return the same visible sizes and RGBA8 slots as the NumPy path."""
    kernels = functions()
    if kernels is None:
        return None
    n = w._sn
    inputs = (w.sx, w.sy, w.svx, w.svy, w.srest, w.sstill, w.sgd, w.shh, w.srw, w.srh)
    if not _valid_cached(w, "app", inputs, n):
        return None
    if getattr(vertices, "typecode", None) == "f":
        quads = np.frombuffer(vertices, dtype=np.float32).reshape(-1, 4, 4)
    else:
        quads = np.asarray(vertices, dtype=np.float32).reshape(-1, 4, 4)
    valid = quads[quads[:, 1, 0] > quads[:, 0, 0]]
    if not len(valid):
        return None
    points = np.ascontiguousarray(valid[:, :2, :2].reshape(-1, 2))
    palette_key = (w.sand_base, w.sand_light)
    palette_cache = getattr(w, "_splash_palette_cache", None)
    if palette_cache is not None and palette_cache[0] == palette_key:
        palette = palette_cache[1]
    else:
        palette = np.asarray((*w.sand_base, *w.sand_light), dtype=np.float64)
        if palette.shape != (6,):
            return None
        w._splash_palette_cache = (palette_key, palette)
    strength = max(0., min(1.5, grain/.35))
    center = half = coverage = 0.
    if contact is not None:
        center, half, clearance = contact
        coverage = max(0., min(1., (2.1*half-clearance)/max(1., .65*half)))
    buf = getattr(w, "_splash_app_buf", None)
    if buf is None or buf[0].size < n:
        cap = max(n, 512)
        buf = w._splash_app_buf = (np.empty(cap, dtype=np.float64),
                                   np.empty(cap, dtype=np.float64),
                                   np.empty((cap, 4), dtype=np.uint8))
        w._splash_app_ptrs = (buf[0].ctypes.data, buf[1].ctypes.data,
                              buf[2].ctypes.data)
    hw, hh, colours = buf
    hw, hh, colours = hw[:n], hh[:n], colours[:n]
    kernels[0](n, *inputs, len(points), points, palette, scale, strength,
               center, half, coverage, hw, hh, colours)
    return hw, hh, colours


def carry(w, rise, dt, heights, inv):
    try:
        from perf_native import splash_carry as _fast_carry
        if _fast_carry(w, rise, dt, heights, inv):
            return True
    except Exception:
        pass
    kernels = functions()
    if kernels is None:
        return False
    n = w._sn
    inputs = (w.sx, w.sy, w.svx, w.srest, w.shas, w.sgd, w.shw, w.shh)
    if not _valid(inputs, n) or not (w.sx.flags.writeable and w.sy.flags.writeable):
        return False
    table = np.ascontiguousarray(heights, dtype=np.float64)
    if table.ndim != 1 or not table.size:
        return False
    radius = getattr(w, "_lower_radius", w._R_inner)
    shift = min(rise - .20*radius*dt, .035*radius)
    kernels[1](n, *inputs, table.size, table, w._cx, w._lower_y_c, radius,
               w._lower_sand_bot, inv, w._taper['t_in'], rise, shift)
    return True


def advance(w, table, radius, inv, bottom, center, gravity, jet):
    """Mirror the vector contact pass before the existing stable compaction."""
    kernels = functions()
    if kernels is None or table is None:
        return None
    n = w._sn
    fields = (w.sx, w.sy, w.svx, w.svy, w.srest, w.sstill, w.shas, w.saway,
              w.sdt, w.sgd, w.shw, w.shh)
    arrays = fields + (w.srw, w.srh)
    if (not _valid_cached(w, "adv", arrays, n)
            or not all(a.flags.writeable for a in fields[:8] + (w.srw, w.srh))):
        return None
    heights = np.ascontiguousarray(table, dtype=np.float64)
    if heights.ndim != 1 or heights.size < 2:
        return None
    if jet is None:
        low = high = row_inv = margin = 0.
        left = right = np.empty(0, dtype=np.float64)
    else:
        low, high, row_inv, left, right = jet
        if not _valid_cached(w, "jet", (left, right), len(left)):
            return None
        margin = .1 * w._contact_flow_diameter()
    min_vx, damp, rest_life, still_life, gain = w._splash_limits
    buf = getattr(w, "_splash_native_buf", None)
    if buf is None or buf[0].size < n:
        cap = max(n, 512)
        buf = w._splash_native_buf = (
            np.empty(cap, dtype=np.bool_), np.empty(cap, dtype=np.uint8),
            np.empty(cap, dtype=np.float64), np.zeros(4, dtype=np.int32))
    keep, rolling, slope, stats = buf
    keep, rolling, slope = keep[:n], rolling[:n], slope[:n]
    stats.fill(0)
    # Validate before the first write. Never retry an integrated frame.
    kernels[2](n, *fields, len(heights), heights, w._cx, radius, radius**2,
               inv, bottom, center, gravity, min_vx, rest_life, still_life,
               len(left), left, right, low, high, row_inv, margin,
               keep, rolling, slope, stats)
    w.srw[:n], w.srh[:n] = w.shw[:n], w.shh[:n]
    # Use the same hypot implementation, operand order and formulas as
    # _surface_step and _vector. Both rolling groups use the same update.
    ids = np.flatnonzero(rolling) if n else np.empty(0, dtype=np.intp)
    if ids.size:
        dt = w.sdt[ids]
        if gain > 0.:
            m = slope[ids]
            direction = np.where(w.sx[ids] >= w._cx, 1., -1.)
            w.svx[ids] += direction * gravity * np.abs(m) / np.hypot(1., m) * gain * dt
        w.svx[ids] *= np.maximum(0., 1. - damp * dt)
    for key, value in zip(("glass", "settled", "reentered", "expired"), stats):
        w._splash_stats[key] += int(value)
    return keep
