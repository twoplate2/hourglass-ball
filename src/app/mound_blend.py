"""Continuous mound profiles with the existing ring-volume quadrature.

Static column geometry is shared across phases. Only 65 offsets are blended;
the two precomputed inverses seed a small exact volume correction. No full
capacity table is sorted or rebuilt in the animation loop.
"""
from bisect import bisect_right
import math

try:
    import numpy as np
except ImportError:
    np=None
try:
    import perf_native as _perf_native
except Exception:
    _perf_native = None


def write_mound_quads(carve, band, cols, cx, top, strength, diameter, max_width):
    """Write positions into the two packed QuadBand buffers, preserving UVs."""
    if (np is None or not cols or len(carve) != len(band)
            or len(cols) > len(carve) + 1
            or getattr(carve._v, "typecode", None) != "f"
            or getattr(band._v, "typecode", None) != "f"):
        return False

    # Each quad has four (x, y, u, v) vertices. The buffer belongs to Kivy's
    # mesh and is never resized or retained by these local views.
    mask = np.frombuffer(carve._v, dtype=np.float32).reshape(-1, 4, 4)
    edge = np.frombuffer(band._v, dtype=np.float32).reshape(-1, 4, 4)
    x, y, free, thick = np.asarray(cols, dtype=np.float64).T
    n = len(cols) - 1
    mask[n:, :, :2] = 0.
    edge[n:, :, :2] = 0.
    mask = mask[:n]
    edge = edge[:n]
    mask[:, 0, 0] = mask[:, 3, 0] = x[:-1]
    mask[:, 1, 0] = mask[:, 2, 0] = x[1:]
    mask[:, 0, 1] = y[:-1]
    mask[:, 1, 1] = y[1:]
    mask[:, 2:, 1] = top

    # Same smoothstep as the scalar loop. Compute the lower edge in float64
    # from the original columns, never from the already rounded mask.
    width = np.minimum(max_width, np.minimum(thick[:-1], thick[1:]))
    midpoint = np.abs(.5 * (x[:-1] + x[1:]) - cx)
    t = np.minimum(1., midpoint / max(1e-9, 2.5 * diameter))
    width *= 1. - strength * (1. - t*t*(3. - 2.*t))
    edge[:, :, :2] = mask[:, :, :2]
    edge[:, 2, 1] = y[1:] - width
    edge[:, 3, 1] = y[:-1] - width
    edge[(free[:-1] == 0.) | (free[1:] == 0.), :, :2] = 0.
    return True


class VolumeColumns:
    def __init__(self,radius,xs,shoulder=None):
        self.shoulder = shoulder
        bottom=[];top=[];weights=[]
        for i,x in enumerate(xs):
            left=(xs[i-1]+x)*.5 if i else -radius
            right=(x+xs[i+1])*.5 if i+1<len(xs) else radius
            half=math.sqrt(max(0.,radius*radius-x*x))
            bottom.append(radius-half);top.append(radius+half)
            weights.append((right*abs(right)-left*abs(left))*.5)
        # Follow the slope away from the impact patch. Integrating a smooth
        # change in gradient avoids a corner between the crest and the flank.
        # Prepare the unit profile once; no exponentials per particle.
        width = .047 * radius
        reach = .144 * radius
        offset = math.log1p(math.exp(-reach / width))
        self.bank = tuple(-width * (math.log1p(math.exp((abs(x)-reach) / width)) - offset)
                          for x in xs[::2])
        self.lip = None
        # Under the very last grains only the inner patch remains exposed.
        # Continue the glass tangentially there, without moving the wall.
        limit = .40 * radius
        chord = math.sqrt(radius**2 - limit**2)
        self.inner = tuple(-.989 * max(0., (y if abs(x)<=limit else
                           radius - chord + (abs(x)-limit)*limit/chord) - radius*.0003)
                           for x,y in zip(xs[::2],bottom[::2]))
        if shoulder:
            self.extra = [shoulder.at(x) for x in xs]
            self.extra_capacity = math.fsum(w * y for w,y in zip(weights,self.extra))
            # Spread the influence of the neck flare over the contact patch.
            # The hard wall and volume still use the exact, unsmoothed ordinates.
            taps = range(-3, 4)
            weights_blur = [1. + math.cos(math.pi*j/4.) for j in taps]
            values = [0.]*3 + self.extra[::2] + [0.]*3
            self.lip = tuple(math.fsum(a*b for a,b in zip(weights_blur, values[i:i+7])) / 8.
                             for i in range(len(xs[::2])))
            # The flare rises no faster than .72 times the local sag.
            # A shallow inner arc remains tangent at the centre.
            self.inner = tuple(min(shoulder.height + .25*a, h + a + .0015*radius)
                               for a,h in zip(self.inner,self.extra[::2]))
            # A linear chord can miss the high point of the curved flare
            # between control nodes. Account for that deficit at both ends
            # before integrating. Physical contact still clips to exact glass.
            residual = [max(0., self.extra[2*i+1] - bottom[2*i+1] - .5*(a+b))
                        for i,(a,b) in enumerate(zip(self.inner,self.inner[1:]))]
            self.inner = tuple(h + max(l,r) for h,l,r in
                               zip(self.inner, [0.]+residual, residual+[0.]))
            if np is not None:
                self.extra = np.asarray(self.extra)
        self._blend_lift = (1., shoulder.at) if shoulder else None
        self.bottom=bottom;self.top=top;self.weights=weights
        if np is not None:
            self.bottom=np.asarray(bottom);self.top=np.asarray(top);self.weights=np.asarray(weights)
        self._contact_axes = {}
        self._draw_axes = None

    @staticmethod
    def _sample_axes(profile, dx):
        r = profile.radius
        end = len(profile.shape) - 1
        floor, roof = zip(*(profile.bounds(x) for x in dx))
        z = np.array([(x+r)/(2.*r)*end for x in dx])
        left = np.clip(z.astype(np.intp), 0, end)
        right = np.minimum(left + 1, end)
        t = np.where((z > 0.) & (z < end), z-left, 0.)
        return left, right, t, np.asarray(floor), np.asarray(roof)

    @staticmethod
    def _sample_surface(shape, apex, axes):
        left, right, t, floor, roof = axes
        shape = np.asarray(shape)
        lo = shape[left]
        raw = apex + (lo + (shape[right]-lo)*t)
        return raw, np.minimum(roof, np.maximum(floor, raw))

    def draw_columns(self, profile, fixed, apex, cx, bottom):
        """Only fixed knots share interpolation weights. Re-evaluate every height."""
        cache = self._draw_axes
        if cache is None or cache[0] is not fixed or cache[1] != cx:
            axes = self._sample_axes(profile, fixed)
            cache = self._draw_axes = (fixed, cx, [cx+x for x in fixed], axes)
        axes = cache[3]
        floor, roof = axes[-2:]
        raw, y = self._sample_surface(profile.shape, apex, axes)
        free = (raw > floor) & (raw < roof)
        return list(zip(cache[2], (bottom+y).tolist(), free.tolist(), (y-floor).tolist()))


    def sample_heights(self, profile, n, apex, start=None, inv=None, out=None, base=None):
        """Reuse interpolation indices and glass limits across blended surfaces.

        The particle curve and splash table use different floating point
        expressions for x. Keep both to reproduce the scalar contact exactly.
        """
        key = (n, start, inv)
        axes = self._contact_axes.get(key)
        if axes is None:
            r = profile.radius
            if start is None:
                dx = [-r + 2.*r*i/(n-1) for i in range(n)]
            else:
                dx = [start+i/inv for i in range(n)]
            axes = self._sample_axes(profile, dx)
            # A resizing widget constructs fresh columns. Bound diagnostic
            # grids too, so arbitrary sample requests cannot grow the cache.
            if len(self._contact_axes) >= 4:
                self._contact_axes.clear()
            self._contact_axes[key] = axes
        if _perf_native is not None:
            if out is not None:
                shape = getattr(profile, "_shape_np", None)
                bn = base is None
                st = getattr(self, "_sample_last_state", None)
                if (st is not None and st[0] is axes and st[1] is out
                        and st[2] is shape and st[3] == bn and st[4] == n):
                    dd = st[5]
                    dd[1] = apex
                    if st[6](st[7], st[8]):
                        return st[9]
                    return None
                states = getattr(self, "_sample_fast", None)
                if states is not None:
                    for st in states:
                        if (st[0] is axes and st[1] is out and st[2] is shape
                                and st[3] == bn and st[4] == n):
                            self._sample_last_state = st
                            dd = st[5]
                            dd[1] = apex
                            if st[6](st[7], st[8]):
                                return st[9]
                            return None
            got = _perf_native.sample_heights(profile, n, apex, axes, out, base, self)
            if got is not None:
                return got
        surface = self._sample_surface(profile.shape, apex, axes)[1]
        if base is not None:
            surface = base + surface
        if out is not None:
            out[:] = surface
            return out
        return surface


class BlendedArea:
    def __init__(self,low,high,weight,shape,columns,lift=None):
        self.low,self.high,self.weight=low.heap,high.heap,weight
        self.capacity=low.heap.capacity
        self.columns = columns if np is not None else None
        self.weights=columns.weights
        if np is not None:
            shp=np.asarray(shape,dtype=np.float64)
            offsets=np.empty(2*len(shp)-1,dtype=np.float64)
            offsets[0::2]=shp
            if len(shp)>1:
                offsets[1::2]=(shp[:-1]+shp[1:])*.5
            self.starts=columns.bottom-offsets
            self.ends=columns.top-offsets
            self.minimum=float(self.starts.min())
            self.maximum=float(self.ends.max())
            self.lift=lift
            if lift:
                self.capacity += lift[0] * columns.extra_capacity
                self.ends += lift[0] * columns.extra
                self.maximum=float(self.ends.max())
        else:
            offsets=[]
            for i,value in enumerate(shape):
                offsets.append(value)
                if i+1<len(shape):offsets.append((value+shape[i+1])*.5)
            self.starts=[a-b for a,b in zip(columns.bottom,offsets)]
            self.ends=[a-b for a,b in zip(columns.top,offsets)]
            self.minimum=float(min(self.starts));self.maximum=float(max(self.ends))
            self.lift=lift
            if lift:
                self.capacity += lift[0] * columns.extra_capacity
                self.ends = [a+lift[0]*b for a,b in zip(self.ends,columns.extra)]
                self.maximum=float(max(self.ends))
        self.iterations=0

    def _value(self,height):
        if np is not None:
            depth=np.minimum(height,self.ends)
            depth-=self.starts
            np.maximum(depth,0.,out=depth)
            return float(np.dot(self.weights,depth))
        value=0.
        for start,end,weight in zip(self.starts,self.ends,self.weights):
            value+=weight*max(0.,min(height,end)-start)
        return value

    def _slope(self,height):
        if np is not None:
            active=(height>self.starts)&(height<self.ends)
            return float(self.weights[active].sum())
        slope=0.
        for start,end,weight in zip(self.starts,self.ends,self.weights):
            if start<height<end:slope+=weight
        return slope

    def _value_slope(self,height):
        return self._value(height),self._slope(height)

    def area_at(self,height):
        return max(0.,min(self.capacity,self._value(height)))

    def height_at(self,area):
        if area<=0.:return self.minimum
        if area>=self.capacity:return self.maximum
        if np is not None and _perf_native is not None:
            got=_perf_native.blend_apex(self,area)
            if got is not None:
                self.iterations=got[1]
                return got[0]
        a=self.low.height_at(area);b=self.high.height_at(area)
        height=a+(b-a)*self.weight
        lo,hi=self.minimum,self.maximum
        tolerance=max(1e-12,self.capacity*1e-11)
        if np is not None and _perf_native is not None:
            got=_perf_native.blend_height_area(self,area,height,lo,hi,tolerance)
            if got is not None:
                self.iterations=got[1]
                return got[0]
        for iteration in range(48):
            value=self._value(height)
            self.iterations=iteration+1
            error=value-area
            if abs(error)<=tolerance:return height
            slope=self._slope(height)
            if error>0.:hi=height
            else:lo=height
            candidate=height-error/slope if slope>0. else (lo+hi)*.5
            height=candidate if lo<candidate<hi else (lo+hi)*.5
        raise ArithmeticError('Continuous mound volume inverse did not converge')


def blend_profile_reuse(low,high,weight,columns,inclination=1.,closing=0.,landed=0.):
    """Specialized blend_profile(..., reuse=True) path for _sync_mound_frame."""
    if np is not None and _perf_native is not None:
        lift = getattr(columns, "_blend_lift", None)
        if lift is None and columns.shoulder:
            lift = (1., columns.shoulder.at)
        got = _perf_native.blend_profile_fast(low, high, weight, inclination,
                                              columns, lift, closing, landed,
                                              reuse=True)
        if got is not None:
            cached = getattr(columns, "_reuse_blend", None)
            if cached is not None:
                result, heap = cached
                shape_arr, starts, ends, capacity, minimum, maximum = got
                result._geom_cache.clear()
                shape = tuple(shape_arr.tolist())
                result.shape = shape
                if result._shape_np is not shape_arr:
                    result._shape_np = shape_arr
                    result._shape_ptr = shape_arr.ctypes.data
                radius = result.radius
                result.slope_l = abs(shape[0]) / radius
                result.slope_r = abs(shape[-1]) / radius
                heap.low = low.heap
                heap.high = high.heap
                heap.weight = weight
                heap.capacity = capacity
                heap.starts = starts
                heap.ends = ends
                heap.minimum = minimum
                heap.maximum = maximum
                heap.iterations = 0
                result._ctab_axes = None
                result._c0 = None
                return result
    return blend_profile(low, high, weight, columns, inclination, closing,
                         landed, reuse=True)


def blend_profile(low,high,weight,columns,inclination=1.,closing=0.,landed=0.,reuse=False):
    if inclination == 1. and not closing and not columns.shoulder:
        if weight<=0.:return low
        if weight>=1.:return high
    # The usable flare is part of the glass. Its capacity does not depend
    # on how much has landed or the shape of this frame's free surface.
    lift = getattr(columns, "_blend_lift", None)
    if lift is None and columns.shoulder:
        lift = (1., columns.shoulder.at)
    if np is not None and _perf_native is not None:
        got = _perf_native.blend_profile_fast(low, high, weight, inclination,
                                              columns, lift, closing, landed,
                                              reuse=reuse)
        if got is not None:
            shape_arr, starts, ends, capacity, minimum, maximum = got
            if reuse:
                cached = getattr(columns, "_reuse_blend", None)
            else:
                cached = None
            if cached is not None:
                result, heap = cached
                result._geom_cache.clear()
                shape = tuple(shape_arr.tolist())
                result.shape = shape
                if result._shape_np is not shape_arr:
                    result._shape_np = shape_arr
                    result._shape_ptr = shape_arr.ctypes.data
                radius = result.radius
                result.slope_l = abs(shape[0]) / radius
                result.slope_r = abs(shape[-1]) / radius
                heap.low = low.heap
                heap.high = high.heap
                heap.weight = weight
                heap.capacity = capacity
                heap.starts = starts
                heap.ends = ends
                heap.minimum = minimum
                heap.maximum = maximum
                heap.iterations = 0
                result._ctab_axes = None
                result._c0 = None
                return result
            result = object.__new__(type(low))
            result.radius = low.radius
            heap = object.__new__(BlendedArea)
            result._geom_cache = {}
            result._shape_np = shape_arr
            result._shape_ptr = shape_arr.ctypes.data
            result.xs = low.xs
            result.flat = low.flat
            result._lift_last = None
            result.heap = heap
            heap.columns = columns
            heap.weights = columns.weights
            heap.lift = lift
            if reuse:
                columns._reuse_blend = (result, heap)
            shape = tuple(shape_arr.tolist())
            result.shape = shape
            result.slope_l = abs(shape[0]) / result.radius
            result.slope_r = abs(shape[-1]) / result.radius
            heap.low = low.heap
            heap.high = high.heap
            heap.weight = weight
            heap.capacity = capacity
            heap.starts = starts
            heap.ends = ends
            heap.minimum = minimum
            heap.maximum = maximum
            heap.iterations = 0
            result._ctab_axes = None
            result._c0 = None
            result._c0_fr = None
            return result
    result=object.__new__(type(low))
    result.radius=low.radius
    result._c0=None
    result._c0_fr=None
    if np is not None:
        lo=np.asarray(low.shape,dtype=np.float64)
        hi=np.asarray(high.shape,dtype=np.float64)
        shp=lo+(hi-lo)*weight
        if inclination != 1.:
            shp *= inclination
        result.shape=tuple(shp.tolist())
    else:
        result.shape=tuple(a+(b-a)*weight for a,b in zip(low.shape,high.shape))
        if inclination != 1.:
            result.shape = tuple(value * inclination for value in result.shape)
    if closing:
        # A dimensionless equilibrium slope. As the available air runs out
        # the contact patch spreads, leaving progressively shorter flanks.
        # This is a shape law, not a mass source or a time-dependent scale.
        room = max(0., 1.-landed)
        last = .009 if columns.lip is not None else .004
        slope = min(.60, .90 * max(room, last) ** (1./6.))
        bank = columns.bank
        if columns.lip is not None:
            target = (slope*d+h for d,h in zip(bank, columns.lip))
        else:
            target = (slope*d for d in bank)
        if room < last:
            target = tuple(b + (a-b)*(room/last) for a,b in zip(target,columns.inner))
        if closing == 1.:
            result.shape = tuple(target)
        else:
            result.shape = tuple(a + closing*(b-a) for a,b in zip(result.shape, target))
    result.xs=low.xs;result.flat=low.flat
    result._lift_last=None
    result.slope_l=abs(result.shape[0])/result.radius
    result.slope_r=abs(result.shape[-1])/result.radius
    if np is not None:
        result._shape_np=np.asarray(result.shape,dtype=np.float64)
        result._shape_ptr=result._shape_np.ctypes.data
    result.heap=BlendedArea(low,high,weight,result.shape,columns,lift)
    result._ctab_axes=None;result._geom_cache={}
    return result


class Shoulder:
    """Capacity inside the existing lower flare above the round bulb.

    The gap is measured down from the waist. Leave the stream room to detach:
    the refilling surface never takes more than a fifth of the centre gap.
    At the sides the mirrored inner taper is the hard limit.
    """
    # Match the relative headspace of the reference five-second glass.
    FREE_VOLUME = 0.0043

    @classmethod
    def for_neck(cls, neck):
        excess = neck.charged_volume_ratio - 1.0 - cls.FREE_VOLUME
        if excess <= 0.0 or neck.gap <= 0.0 or not 0. < neck.radii[-1] < neck.radius:
            return None
        return cls(neck, excess)

    def __init__(self, neck, excess):
        radius = neck.radius
        self.width = neck.radii[-1]
        self.xs = sorted(set(neck.radii).union(self.width*i/128 for i in range(129)))
        max_step = self.width / 128
        curvature = radius**2 / (radius**2 - self.width**2)**1.5
        margin = max_step**2 * curvature / 8
        # Same frustum breakpoints as the primed upper reservoir.
        sags, limits = [], []
        for x in self.xs:
            j = bisect_right(neck.radii, x)
            wall = 0.
            if j >= len(neck.radii):
                wall = neck.heights[-1] - neck.outlet
            elif j:
                a, b = neck.radii[j-1:j+1]
                f = (x-a)/(b-a)
                wall = neck.heights[j-1] + f*(neck.heights[j]-neck.heights[j-1]) - neck.outlet
            sag = neck.sag(x)
            sags.append(sag)
            limits.append(.97 * max(0., neck.gap + sag - wall - margin))
        limits[-1] = 0.

        def shape(height):
            # A smooth minimum keeps the free surface sloping at the junction.
            lift = []
            for sag, limit in zip(sags, limits):
                desired = height + .72 * sag
                lift.append(limit * desired / (limit**8 + desired**8)**.125)
            return lift

        def volume(lift):
            return sum((b-a)*(a*h0+b*h1) for a,b,h0,h1 in
                       zip(self.xs, self.xs[1:], lift, lift[1:]))

        low, high = 0., .20 * neck.gap
        target = excess * neck.capacity
        for _ in range(16):
            mid = (low+high)*.5
            if volume(shape(mid)) < target:
                low = mid
            else:
                high = mid
        lift = shape(high)
        fraction = min(1., target / max(1e-12, volume(lift)))
        self.values = tuple(h*fraction for h in lift)
        self.height = self.values[0]

    def at(self, x):
        x = abs(x)
        if x >= self.width:
            return 0.
        i = bisect_right(self.xs, x) - 1
        fraction = (x-self.xs[i]) / (self.xs[i+1]-self.xs[i])
        a, b = self.values[i], self.values[i+1]
        return a + (b-a)*fraction
