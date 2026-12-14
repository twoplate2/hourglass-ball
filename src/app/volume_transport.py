"""Finite-volume coordinates for a tapered stream.

A length in material coordinates is a volume divided by outlet area.
The dense core and the ballistic surface share one emitted mass budget.
Both are counted at the outlet and credited at their own contacts. No frame readback, texture noise or random seed enters
the supply clock.
"""

from functools import lru_cache
from bisect import bisect_right
import math

import numpy as np

from grain_style import (
    B13_REFERENCE_RADIUS as R,
    B13Transit,
    stream_core_width_ratio,
    time_scale_for_duration,
)

# The table extends well past every real landing surface. Values outside
# the table are continued linearly, never folded back into the visible jet.
_DEPTH = np.linspace(0.0, 4.0 * R, 4097)
_AREA = stream_core_width_ratio(_DEPTH) ** 2
_LENGTH = np.r_[0.0, np.cumsum((_AREA[1:] + _AREA[:-1]) * 0.5 * _DEPTH[1])]
_DISTANCE = tuple(_DEPTH.tolist())
_VOLUME = tuple(_LENGTH.tolist())


def interp_scalar(value, src, dst):
    i = min(len(src) - 2, max(0, bisect_right(src, value) - 1))
    return dst[i] + (dst[i + 1] - dst[i]) * ((value - src[i]) / (src[i + 1] - src[i]))


def volume(depth):
    if getattr(depth, "ndim", 0):
        return np.interp(depth, _DEPTH, _LENGTH) + np.maximum(0.0, depth - _DEPTH[-1]) * _AREA[-1]
    if depth > _DISTANCE[-1]:
        return _VOLUME[-1] + (depth - _DISTANCE[-1]) * float(_AREA[-1])
    return interp_scalar(max(0.0, depth), _DISTANCE, _VOLUME)


def position(length):
    if getattr(length, "ndim", 0):
        return (
            np.interp(length, _LENGTH, _DEPTH) + np.maximum(0.0, length - _LENGTH[-1]) / _AREA[-1]
        )
    if length > _VOLUME[-1]:
        return _DISTANCE[-1] + (length - _VOLUME[-1]) / float(_AREA[-1])
    return interp_scalar(max(0.0, length), _VOLUME, _DISTANCE)


def ramp_integral(x):
    return x**3 * (1.0 - 0.5 * x)


def ramp(x):
    return x * x * (3.0 - 2.0 * x)


def tip_scale(period):
    """Stretch the remaining volume into a longer, narrower loose stream."""
    return 1.45 + 1.25 * min(1., max(0., (period - 1.) / 10.))


def arrival_end(period, half, clearance):
    """Release time of the last slice, in the glass's reference coordinates."""
    base = B13Transit.for_glass(period, half)
    # Allow for the slower outer lanes of the narrowing jet.
    gap = max(0., clearance) * 1.05
    speed = base.v0 * tip_scale(period)
    flight = 2. * gap / (speed + math.sqrt(speed**2 + 2. * base.gravity * gap))
    return period - min(.20 * period, flight)


class VolumeFlow:
    def __init__(self, duration, half, release_end=None):
        self.end = duration if release_end is None else release_end
        self.half = half
        self.base = B13Transit.for_glass(duration, half)
        # Reference-sphere volume divided by lip area. The glass controller
        # accounts for the initially filled neck in its reservoir balance.
        self.charge = (4.0 * R**3 / 3.0) / (half * half)
        self.taper = min(0.65 * half, 20.0)
        self.total = self.charge + 0.5 * self.taper
        scale = time_scale_for_duration(duration)
        # Keep the opening and gravity on the selected timer. Only the
        # cruise and its transitions have to fit the shorter release window.
        self.start = min(0.48 * duration, self.base.age_at(2.15 * R))
        self.tip_scale = tip_scale(duration) if release_end is not None else 1.
        duration = self.end
        length = self.base.depth_at(self.start)
        self.at_start = volume(length)
        self.v_start = self.base.speed_at(self.start) * stream_core_width_ratio(length) ** 2
        self.rise = min(0.24 * (duration - self.start), 0.42 / scale)
        self.fall = min(0.17 * (duration - self.start), 0.30 / scale)
        if release_end is not None:
            # With a one-second glass even a single display interval can
            # consume the whole exposed tail. Start decelerating earlier.
            self.fall = min(.34 * (duration - self.start), .80 / scale)
        self.flat_start = self.start + self.rise
        self.flat_end = duration - self.fall
        self.v_end = self.base.v0
        # The integral of each smooth speed transition equals its width
        # times the mean endpoint speed. Solve the cruise rate once.
        self.peak = (
            self.total - self.at_start - 0.5 * (self.v_start * self.rise + self.v_end * self.fall)
        ) / (duration - self.start - 0.5 * (self.rise + self.fall))
        self.at_flat = self.at_start + 0.5 * (self.v_start + self.peak) * self.rise
        if self.peak <= 0.0:
            raise ValueError("Impossible charge for duration")
        # Bound the shell by the swept area of a thin layer of grains at
        # the original outlet speed. It must never receive the bulk's flux.
        self.edge_span = min(0.14 * duration, 0.34 / scale)
        self.edge_rate = min(0.16, 2.0 / half) * min(self.v_end, self.peak) / self.charge
        self.edge_share = self.edge_rate * (duration - 0.5 * self.edge_span)
        self.slip_spread = self.base.slip_spread
        self.tip = self.taper * self.tip_scale**2
        self.tip_start = self.flat_end - 3. * self.tip / self.peak

    def age_at(self, depth):
        return self.base.age_at(depth)

    def depth_at(self, age):
        return self.base.depth_at(age)

    def coordinate(self, t):
        if getattr(t, "ndim", 0):
            # Avoid evaluating huge, unused powers on hour-long timers.
            c = self.at_flat + self.peak * (t - self.flat_start)
            for cutoff, test in [
                (self.start, t < self.start),
                (self.flat_start, (t >= self.start) & (t < self.flat_start)),
                (self.end, (t > self.flat_end) & (t < self.end)),
            ]:
                if not test.any():
                    continue
                val = t[test]
                if cutoff == self.start:
                    c[test] = volume(self.base.depth_at(val))
                elif cutoff == self.flat_start:
                    u = (val - self.start) / self.rise
                    c[test] = self.at_start + self.rise * (
                        self.v_start * u + (self.peak - self.v_start) * ramp_integral(u)
                    )
                else:
                    u = (self.end - val) / self.fall
                    c[test] = self.total - self.fall * (
                        self.v_end * u + (self.peak - self.v_end) * ramp_integral(u)
                    )
            settled = t >= self.end
            if settled.any():
                c[settled] = self.total + volume(self.base.depth_at(t[settled] - self.end))
            return c
        if t <= self.start:
            return volume(self.base.depth_at(t))
        if t < self.flat_start:
            u = (t - self.start) / self.rise
            return self.at_start + self.rise * (
                self.v_start * u + (self.peak - self.v_start) * ramp_integral(u)
            )
        if t <= self.flat_end:
            return self.at_flat + self.peak * (t - self.flat_start)
        if t < self.end:
            u = (self.end - t) / self.fall
            return self.total - self.fall * (
                self.v_end * u + (self.peak - self.v_end) * ramp_integral(u)
            )
        return self.total + volume(self.base.depth_at(t - self.end))

    def rate(self, t):
        if t <= self.start or t >= self.end:
            age = t if t <= self.start else t - self.end
            return self.base.speed_at(age) * stream_core_width_ratio(self.base.depth_at(age)) ** 2
        if t < self.flat_start:
            return self.v_start + (self.peak - self.v_start) * ramp((t - self.start) / self.rise)
        if t > self.flat_end:
            return self.v_end + (self.peak - self.v_end) * ramp((self.end - t) / self.fall)
        return self.peak

    def boundary_mass(self, t):
        t = min(self.end, max(0.0, t))
        tail = max(0.0, t - (self.end - self.edge_span))
        return self.edge_rate * (t - 0.5 * tail * tail / self.edge_span)

    def mass(self, t):
        if t <= 0.0:
            return 0.0
        if t >= self.end:
            return 1.0
        return self.core_mass(t) * (1.0 - self.edge_share) + self.boundary_mass(t)

    def core_mass(self, t):
        if t <= 0.0:
            return 0.0
        if t >= self.end:
            return 1.0
        length = self.coordinate(t)
        left = self.total - length
        if left < self.taper:
            return 1.0 - left * left / (2.0 * self.taper * self.charge)
        return length / self.charge

    def cohorts(self, start, end, clock, floor_depth, duration, rate):
        start, end = max(0.0, start), min(self.end, end)
        if end <= start:
            return
        if end - start > 0.25:
            # Coalesce historical samples only when every lane has already
            # travelled beyond the floor (large clock jumps).
            # Ballistic edge samples need their own travel bound too.
            cutoff = min(
                self.coordinate(clock) - volume(floor_depth + 4.0) / 0.79,
                self.coordinate(max(0.0, clock - self.age_at(floor_depth + 4.0) / 0.70)),
            )
            if cutoff > self.coordinate(start):
                lo, hi = start, end
                for _ in range(40):
                    mid = (lo + hi) * 0.5
                    if self.coordinate(mid) < cutoff:
                        lo = mid
                    else:
                        hi = mid
                if lo > start:
                    yield (
                        0.5 * (start + lo),
                        self.mass(lo) - self.mass(start),
                        self.boundary_mass(lo) - self.boundary_mass(start),
                    )
                    start = lo
        count = max(1, math.ceil(rate * (end - start)))
        if self.tip_scale > 1. and end > self.tip_start and self.tail_distance(end) < 70.:
            # Subdivide only the last exposed portion. Large catch-up steps
            # must not turn into one huge final packet or erase old contacts.
            if end - start > .005 and self.mass(end) - self.mass(start) > .5 / self.charge:
                mid = .5 * (start + end)
                yield from self.cohorts(start, mid, clock, floor_depth, duration, rate)
                yield from self.cohorts(mid, end, clock, floor_depth, duration, rate)
                return
            amount = (self.mass(end) - self.mass(start)) * self.charge
            count = min(64, max(1, math.ceil(amount / .30)))
        previous = self.mass(start)
        edge = self.boundary_mass(start)
        for i in range(count):
            b = start + (end - start) * (i + 1) / count
            current = self.mass(b)
            if current > previous:
                next_edge = self.boundary_mass(b)
                yield (
                    start + (end - start) * (i + 0.5) / count
                ), current - previous, next_edge - edge
                edge = next_edge
            previous = current

    def free_depth(self, age):
        return age * (self.v_end * self.tip_scale + .5 * self.base.gravity * age)

    def tail_distance(self, t):
        """Signed travel to the last slice in swept-volume coordinates.

        For remaining volume q, a linear decrease in occupied section gives
        q = x**2 / (2*tip). Match both x and its rate onto full occupancy,
        then continue ballistically after the last release.
        """
        left = self.total - self.coordinate(t)
        if getattr(t, "ndim", 0):
            q = np.maximum(0., left - .5 * self.taper)
            x = np.where(q < .5 * self.tip, np.sqrt(2. * self.tip * q), q + .5 * self.tip)
            x = np.where(left < self.taper, left * self.tip_scale, x)
            return np.where(t >= self.end, -volume(self.free_depth(np.maximum(0., t-self.end))), x)
        if t >= self.end:
            return -volume(self.free_depth(t - self.end))
        if left < self.taper:
            return left * self.tip_scale
        q = left - .5 * self.taper
        return math.sqrt(2. * self.tip * q) if q < .5 * self.tip else q + .5 * self.tip

    def tip_rate(self, t):
        if t >= self.end:
            age = t - self.end
            speed = self.v_end * self.tip_scale + self.base.gravity * age
            return speed * stream_core_width_ratio(self.free_depth(age))**2
        distance = self.tail_distance(t)
        factor = self.tip / max(self.tip / self.tip_scale, distance)
        return self.rate(t) * max(1., factor)

    def travel(self, length, lane, jitter):
        # Mild shear, fixed at emission, with a normalized mean close to 1.
        factor = (1.0 - 0.14 * lane * lane) * (1.0 + 0.035 * jitter)
        return position(length * factor), factor

    def motion(self, age, lane, jitter, outlet, scale, *, birth=None, bulk=True):
        if birth is not None and self.tip_scale > 1.:
            # The core and skin converge into individual loose grains.
            # Impact effects do not select a different vertical trajectory.
            if getattr(birth, "ndim", 0):
                if birth.size and birth.max() >= self.tip_start:
                    bulk = bulk | (self.tail_distance(birth) < 2. * self.tip)
                    lane, jitter = np.broadcast_arrays(lane, jitter, birth)[:2]
            elif birth >= self.tip_start and self.tail_distance(birth) < 2. * self.tip:
                bulk = True
        if getattr(bulk, "ndim", 0):
            y, v = self.base.motion(age, lane, jitter, outlet, scale, birth=birth)
            if bulk.any():
                y[bulk], v[bulk] = self.core_motion(
                    age[bulk], lane[bulk], jitter[bulk], outlet, scale, birth=birth[bulk]
                )
            return y, v
        if not bulk:
            return self.base.motion(age, lane, jitter, outlet, scale, birth=birth)
        return self.core_motion(age, lane, jitter, outlet, scale, birth=birth)

    def core_motion(self, age, lane, jitter, outlet, scale, *, birth=None):
        if birth is None:
            return self.base.motion(age, lane, jitter, outlet, scale)
        now = age + birth
        if getattr(now, "ndim", 0):
            if not now.size:
                return now, now
            first = float(now.flat[0])
            if np.all(np.abs(now - first) < 1.e-10):
                now = first
        if not getattr(now, "ndim", 0) and now < self.tip_start:
            distance = self.coordinate(now) - self.coordinate(birth)
            speed_now = self.rate(now)
            depth, factor = self.travel(distance, lane, jitter)
        else:
            # A fixed velocity spread separates loose grains after release.
            # Its strength is frozen at birth, independent of display rate.
            remaining = self.tail_distance(birth)
            distance = remaining - self.tail_distance(now)
            speed_now = (np.fromiter((self.tip_rate(t) for t in now.flat), dtype=float).reshape(now.shape)
                         if getattr(now, "ndim", 0) else self.tip_rate(now))
            loose = (np.clip(1. - remaining / self.tip, 0., 1.) if getattr(birth, "ndim", 0)
                     else max(0., 1. - remaining / self.tip))
            spread = 1. + .14 * loose * jitter**2 if self.tip_scale > 1. else 1.
            depth, factor = self.travel(distance * spread, lane, jitter)
            factor = factor * spread
        speed = speed_now * factor / (stream_core_width_ratio(depth) ** 2)
        return outlet - scale * depth, -scale * speed


@lru_cache(maxsize=48)
def volume_flow(duration, half, release_end=None):
    return VolumeFlow(duration, half, release_end)
