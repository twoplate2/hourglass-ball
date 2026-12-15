"""Native-pixel B13 disc coverage for a regular RGBA texture. No GL calls."""
import math
import ctypes
import os
import sys
from functools import lru_cache

import numpy as np


def _android_runtime():
    # python-for-android can expose sys.platform as linux. Avoid importing
    # Kivy here: the rasterizer is also used by windowless tests.
    return (sys.platform == "android" or hasattr(sys, "getandroidapilevel")
            or "ANDROID_ARGUMENT" in os.environ
            or getattr(sys.modules.get("kivy.utils"), "platform", None) == "android")


def _configure_accumulator(library):
    vector = np.ctypeslib.ndpointer(dtype=np.float32, ndim=1, flags="C_CONTIGUOUS")
    plane = np.ctypeslib.ndpointer(dtype=np.float32, ndim=2, flags=("C_CONTIGUOUS", "WRITEABLE"))
    accumulate = library.b13_accumulate
    accumulate.argtypes = [ctypes.c_int, vector, vector, vector, vector, ctypes.c_float,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int, plane, plane]
    accumulate.restype = None
    compose = library.b13_composite
    lip = np.ctypeslib.ndpointer(dtype=np.bool_, ndim=1, flags="C_CONTIGUOUS")
    surface = np.ctypeslib.ndpointer(dtype=np.float64, ndim=1, flags="C_CONTIGUOUS")
    image = np.ctypeslib.ndpointer(dtype=np.uint8, ndim=3, flags=("C_CONTIGUOUS", "WRITEABLE"))
    compose.argtypes = [ctypes.c_int, ctypes.c_int, plane, plane, vector, vector, vector,
                        vector, lip, ctypes.c_int, surface, ctypes.c_float, ctypes.c_float,
                        ctypes.c_float, image]
    compose.restype = None
    ribbon = getattr(library, "b13_core", None)
    if ribbon is not None:
        floats = np.ctypeslib.ndpointer(dtype=np.float32, flags="C_CONTIGUOUS")
        ribbon.argtypes = [ctypes.c_int] * 8 + [floats] * 4 + [surface] + [ctypes.c_float] * 5 + [image]
        ribbon.restype = None
    if ribbon is not None and hasattr(library, "b13_submit"):
        ptr = ctypes.c_void_p
        library.b13_create.restype = ptr
        library.b13_create.argtypes = []
        library.b13_destroy.argtypes = library.b13_wait.argtypes = [ptr]
        library.b13_destroy.restype = library.b13_wait.restype = None
        # The two asynchronous calls use the same checked array types as
        # the serial kernels. Width and pigment are supplied only once.
        library.b13_ribbon.argtypes = [ptr, *ribbon.argtypes[1:15], image]
        library.b13_ribbon.restype = None
        library.b13_submit.argtypes = [ptr, *accumulate.argtypes, *compose.argtypes[4:]]
        library.b13_submit.restype = ctypes.c_int
        accumulate.pool_library = library
    if hasattr(library, "splash_advance"):
        accumulate.splash_library = library
    return accumulate, compose, ribbon


@lru_cache(maxsize=1)
def _load_accumulator():
    try:
        return _configure_accumulator(ctypes.CDLL("libb13raster.so"))
    except (OSError, AttributeError):
        return None


def _cell_hash(x, y):
    """Vectorized hash21 used by the B13 ribbon fragment shader."""
    a = x * np.float32(.1031)
    b = y * np.float32(.1031)
    a -= np.floor(a)
    b -= np.floor(b)
    offset = a * (b + 33.33) + b * (a + 33.33) + a * (a + 33.33)
    value = (a + offset + (b + offset)) * (a + offset)
    return value - np.floor(value)


def _smooth_unit(t):
    t = np.clip(t, 0., 1.)
    return t * t * (3. - 2. * t)


class _RasterQueue:
    """One outstanding frame. Keep every borrowed NumPy buffer alive until join."""

    def __init__(self, library):
        self.lib = library
        self.buffers = None
        self.handle = library.b13_create()
        if not self.handle:
            raise RuntimeError("B13 worker creation failed")

    def start(self, discs, shading, ribbon):
        self.buffers = discs, shading, ribbon
        try:
            if ribbon is not None:
                self.lib.b13_ribbon(self.handle, *ribbon[1:15], ribbon[-1])
            return self.lib.b13_submit(self.handle, *discs, *shading[4:])
        except BaseException:
            self.finish()
            raise

    def finish(self):
        if self.buffers is not None:
            self.lib.b13_wait(self.handle)
            self.buffers = None

    def close(self):
        if getattr(self, "handle", None):
            self.lib.b13_destroy(self.handle)
            self.handle = self.buffers = None

    __del__ = close


class GrainImage:
    def __init__(self, origin, size, jet):
        self.queue = None
        self.left, self.bottom = origin
        self.width, height = size
        self.cx, self.outlet, self.scale, half = jet
        self.rgba = np.zeros((height, self.width, 4), dtype=np.uint8)
        self.accumulate, self.compose, self.paint_core = _load_accumulator() or (None, None, None)
        if self.paint_core is not None:
            self.core_rows = np.empty((height, 5), dtype=np.float32)
        self.coverage = np.empty((height, self.width), dtype=np.float32)
        self.dye = np.empty_like(self.coverage)
        # Texture rows and Kivy coordinates both run from bottom to top.
        self.y = self.bottom + np.arange(height, dtype=np.float32) + .5
        self.depth = (self.outlet - self.y) / self.scale
        x = (self.left + np.arange(self.width, dtype=np.float32) + .5 - self.cx) / self.scale
        self.x = x
        self.mouth_half = half
        self.inside_lip = np.abs(x) <= half
        self.core = .48 * np.maximum(0., 1. - (x / (.75 * half)) ** 2) ** 2
        t = np.clip((self.depth - 4.) / 39., 0., 1.)
        self.extinction = 1.65 * (2. - t * t * (3. - 2. * t))
        self.above_outlet = int(np.searchsorted(self.y, self.outlet, side="right"))
        self.body_depth = np.clip((self.depth - 38.) / 150., 0., 1.)

    def enable_parallel(self):
        # At low resolutions waking workers costs more than the saved work.
        lib = getattr(self.accumulate, "pool_library", None)
        if _android_runtime() or lib is None or self.width * len(self.y) < 120000 or len(self.y) < 640:
            return False
        if self.queue is None:
            try:
                self.queue = _RasterQueue(lib)
            except (OSError, RuntimeError, MemoryError):
                return False
        return True

    def finish(self):
        if self.queue is not None:
            self.queue.finish()

    def close(self):
        if self.queue is not None:
            self.queue.close()
            self.queue = None

    def render(self, grains, surface_y, pigment, gap, profile, seed_offset, grain_scale):
        self.finish()
        # A bare ribbon (no visible discs) can use the ordinary serial path.
        batch = [] if self.queue is not None and len(grains.x) else None
        self.paint(grains, surface_y, pigment, gap, batch=batch)
        if profile is not None:
            self.add_core_behind_grains(profile, surface_y, pigment, seed_offset,
                                        grain_scale, batch=batch if batch else None)
        if not batch:
            return 0
        return self.queue.start(batch[0], batch[1], batch[2] if len(batch) == 3 else None)

    def paint(self, grains, surface_y, pigment, gap, *, batch=None):
        self.rgba.fill(0)
        if not len(grains.x):
            return
        count = len(grains.x)
        if (surface_y.shape != (self.width + 1,) or
                any(field.shape != (count,) for field in (grains.x, grains.depth, grains.radius, grains.tone))):
            raise ValueError("B13 grain attributes or surface do not match the raster dimensions")
        scale = self.scale
        x = (self.cx - self.left + scale * grains.x).astype(np.float32)
        y = (self.outlet - self.bottom - scale * grains.depth).astype(np.float32)
        support = (grains.radius + .48).astype(np.float32)
        reach = math.ceil(float(support.max()) * scale)
        low = max(0, math.floor(float(y.min())) - reach)
        high = min(len(self.y), math.floor(float(y.max())) + reach + 1)
        if high <= low:
            return
        total, dye = self.coverage[low:high], self.dye[low:high]
        total.fill(0.)
        dye.fill(0.)
        if self.accumulate is not None:
            args = (len(x), x, y, support, np.ascontiguousarray(grains.tone, dtype=np.float32),
                    scale, self.width, low, high, total, dye)
            if batch is None:
                self.accumulate(*args)
            else:
                batch.append(args)
        else:
            self._accumulate_numpy(x, y, support, grains.tone, low, high, reach, total, dye)

        rows = slice(low, high)
        depth = self.depth[rows]
        surface = .5 * (surface_y[:-1] + surface_y[1:])
        body = self.body_depth[rows] * np.clip((gap - depth - 11.) / 27., 0., 1.)
        image = self.rgba[rows]
        if self.compose is not None:
            args = (self.width, high - low, total, dye, self.y[rows], self.extinction[rows],
                    body, self.core, self.inside_lip, self.above_outlet - low,
                    np.ascontiguousarray(surface, dtype=np.float64),
                    255.*pigment[0], 255.*pigment[1], 255.*pigment[2], image)
            if batch is None:
                self.compose(*args)
            else:
                batch.append(args)
            return
        tone = np.divide(dye, total, out=dye, where=total > 0.)
        alpha = -np.expm1(-self.extinction[rows, None] * total)
        alpha += (1. - alpha) * alpha * body[:, None] * self.core
        alpha *= (self.y[rows, None] >= surface) & ((depth[:, None] >= 0.) | self.inside_lip)
        image[:, :, 3] = np.rint(255. * alpha)
        for channel, shade in enumerate((18., 20., 17.)):
            image[:, :, channel] = np.clip(np.rint(255. * pigment[channel] + shade * tone), 0., 255.)

    def add_core_behind_grains(self, profile, surface_y, pigment, seed_offset, grain_scale, *, batch=None):
        """Rasterize the same moving ribbon into the single Adreno-safe texture."""
        zs, centers, radii, fade, tex_v, lip = profile
        low, high = np.searchsorted(self.y, self.outlet - self.scale * zs[[-1, 0]])
        left, right = np.searchsorted(self.x, [(centers - radii).min(), (centers + radii).max()])
        if low >= high or left >= right:
            return

        rows, cols = slice(low, high), slice(left, right)
        half_cells = max(3., self.mouth_half / (1.85 * max(.6, grain_scale)))
        if self.paint_core is not None:
            params = self.core_rows[:high-low]
            for i, values in enumerate((centers, radii, fade, tex_v, lip)):
                params[:, i] = np.interp(self.depth[rows], zs, values)
            # Only visible cells can contribute. Share their two hashes across all pixels.
            x0 = math.floor(seed_offset - half_cells) - 1
            y0 = math.floor(params[:, 3].min())
            xs = np.arange(x0, math.ceil(seed_offset + half_cells) + 2, dtype=np.float32)
            ys = np.arange(y0, math.floor(params[:, 3].max()) + 1, dtype=np.float32)[:, None]
            hashes = np.stack((_cell_hash(xs, ys), _cell_hash(xs + 19.7, ys + 47.3)), axis=-1)
            surface = .5 * (surface_y[left:right] + surface_y[left+1:right+1])
            args = (self.width, low, high, left, right, x0, y0, len(xs),
                    self.x, self.y, params, hashes, np.ascontiguousarray(surface, dtype=np.float64),
                    half_cells, seed_offset, *(255. * c for c in pigment), self.rgba)
            if batch is None:
                self.paint_core(*args)
            else:
                batch.append(args)
            return
        def interpolate(values):
            return np.interp(self.depth[rows], zs, values).astype(np.float32)[:, None]

        u = (self.x[cols] - interpolate(centers)) / np.maximum(interpolate(radii), 1e-6)
        v = interpolate(tex_v)
        cell_x = u * half_cells + seed_offset
        ix, iy = np.floor(cell_x), np.floor(v)
        h1 = _cell_hash(ix, iy)
        h2 = _cell_hash(ix + 19.7, iy + 47.3)
        lip_u = interpolate(lip)
        edge = np.abs(u) + (h1 - .5) * .18 * lip_u
        inner, outer = .88 - .42 * lip_u, .99 - .09 * lip_u
        opacity = 1. - _smooth_unit((edge - inner) / (outer - inner))
        visibility = interpolate(fade)
        opacity *= np.where(visibility >= .995, 1., _smooth_unit((visibility * 1.24 - .36 * h1) / .82))
        floor = .5 * (surface_y[left:right] + surface_y[left + 1:right + 1])
        opacity *= ((np.abs(u) < 1.) & (visibility > .002) & (opacity > .004)
                    & (self.y[rows, None] >= floor))

        # Compose behind the foreground discs. Kivy expects straight RGBA bytes.
        image = self.rgba[rows, cols]
        foreground = image[:, :, 3].astype(np.float32) / 255.
        behind = opacity * (1. - foreground)
        alpha = foreground + behind
        weight = behind / np.maximum(alpha, 1e-8)
        relief = np.clip(-.5 * (cell_x - ix - .5) + .7 * (v - iy - .5), -.6, .6)
        tone = .95 * (h1 + h2 - 1.) + .10 * relief
        for channel, shade in enumerate((18., 20., 16.5)):
            bg = np.clip(255. * pigment[channel] + tone * shade, 0., 255.)
            fg = image[:, :, channel]
            fg[:] = np.rint(fg + weight * (bg - fg))
        image[:, :, 3] = np.rint(255. * alpha)

    def _accumulate_numpy(self, x, y, support, tones, low, high, reach, total, dye):
        scale = self.scale
        offsets = np.arange(-reach, reach + 1, dtype=np.int32)
        # Bound the temporary footprint even at large native sizes and coarse grain settings.
        batch = max(1, 180000 // (len(offsets) ** 2))
        for start in range(0, len(x), batch):
            part = slice(start, start + batch)
            gx, gy = x[part, None], y[part, None]
            px = np.floor(gx).astype(np.int32) + offsets
            py = np.floor(gy).astype(np.int32) + offsets
            dx2 = ((px.astype(np.float32) + .5 - gx) / scale) ** 2
            dy2 = ((py.astype(np.float32) + .5 - gy) / scale) ** 2
            ink = np.sqrt(dy2[:, :, None] + dx2[:, None, :])
            np.subtract(support[part, None, None], ink, out=ink)
            np.clip(ink, 0., .86, out=ink)
            ink *= ((px >= 0) & (px < self.width))[:, None, :]
            ink *= ((py >= low) & (py < high))[:, :, None]
            np.clip(px, 0, self.width - 1, out=px)
            np.clip(py, low, high - 1, out=py)
            row = int(py.min())
            stop = int(py.max()) + 1
            cells = ((py - row)[:, :, None] * self.width + px[:, None, :]).ravel()
            rows = slice(row - low, stop - low)
            shape = (stop - row, self.width)
            length = shape[0] * shape[1]
            total[rows] += np.bincount(cells, ink.ravel(), minlength=length).reshape(shape)
            ink *= tones[part, None, None].astype(np.float32)
            dye[rows] += np.bincount(cells, ink.ravel(), minlength=length).reshape(shape)
