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
    """Swept-volume reference for legacy captures and shared packet motion."""
    stretch = 1.

    def __init__(self, duration, half, release_end=None):
        self.release_profile = "swept-volume-v1" if release_end is None else "swept-volume-v3"
        self.end = duration if release_end is None else release_end
        self.half = half
        self.base = B13Transit.for_glass(duration, half)
        self.tail_gravity = self.base.gravity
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
        remaining = duration - self.start
        rise = .42 / scale
        self.fall = min(.17 * remaining, .30 / scale)
        if release_end is not None:
            # The free-falling head limits the opening flux. Once it lands,
            # ease into the required flow over a fraction of that flight time.
            # Long timers can need a slowdown instead of an acceleration.
            mean = (self.total - self.at_start) / remaining
            contrast = abs(mean - self.v_start) / max(mean, self.v_start)
            rise = max(rise, self.start * contrast)
            # With a one-second glass even a single display interval can
            # consume the whole exposed tail. Start decelerating earlier.
            self.fall = min(.34 * remaining, .80 / scale)
        self.rise = min(.24 * remaining, rise)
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

    def opening_coordinate(self, t):
        return volume(self.base.depth_at(t))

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
                    c[test] = self.opening_coordinate(val)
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
            return self.opening_coordinate(t)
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
                self.coordinate(clock) - volume(floor_depth + 4.0) / (.79 * self.stretch),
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
        edge_share = self.edge_share
        edge = edge_share * previous
        span = end - start
        for i in range(count):
            b = start + span * (i + 1) / count
            current = self.mass(b)
            if current > previous:
                next_edge = edge_share * current
                yield (
                    start + span * (i + 0.5) / count
                ), current - previous, next_edge - edge
                edge = next_edge
            previous = current

    def free_depth(self, age):
        return age * (self.v_end * self.tip_scale * self.stretch + .5 * self.tail_gravity * age)

    def tail_distance(self, t):
        """Signed travel to the last slice in swept-volume coordinates.

        For remaining volume q, a linear decrease in occupied section gives
        q = x**2 / (2*tip). Match both x and its rate onto full occupancy,
        then continue ballistically after the last release.
        """
        left = self.total - self.coordinate(t)
        if getattr(t, "ndim", 0):
            if t.size and t.max() < self.end and bool((left < self.taper).all()):
                return left * self.tip_scale
            q = np.maximum(0., left - .5 * self.taper)
            x = np.where(q < .5 * self.tip, np.sqrt(2. * self.tip * q), q + .5 * self.tip)
            x = np.where(left < self.taper, left * self.tip_scale, x)
            return np.where(t >= self.end, -volume(self.free_depth(np.maximum(0., t-self.end))) / self.stretch, x)
        if t >= self.end:
            return -volume(self.free_depth(t - self.end)) / self.stretch
        if left < self.taper:
            return left * self.tip_scale
        q = left - .5 * self.taper
        return math.sqrt(2. * self.tip * q) if q < .5 * self.tip else q + .5 * self.tip

    def tip_rate(self, t):
        if t >= self.end:
            age = t - self.end
            speed = self.v_end * self.tip_scale * self.stretch + self.tail_gravity * age
            return speed * stream_core_width_ratio(self.free_depth(age))**2 / self.stretch
        distance = self.tail_distance(t)
        factor = self.tip / max(self.tip / self.tip_scale, distance)
        return self.rate(t) * max(1., factor)

    def travel(self, length, lane, jitter):
        # Mild shear, fixed at emission, with a normalized mean close to 1.
        factor = self.stretch * (1.0 - 0.14 * lane * lane) * (1.0 + 0.035 * jitter)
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


_HEAD_DEPTH = 2.15 * R
_HEAD_VOLUME = volume(_HEAD_DEPTH)
_MAX_FLIGHT = 2.28


@lru_cache(maxsize=48)
def uniform_transit(period, half):
    """Share the first flight between the optical front and contact carriers."""
    speed = 4. * R**3 / (3. * half**2 * period)
    flight = min(_MAX_FLIGHT, _HEAD_VOLUME / speed)
    gravity = 2. * (_HEAD_DEPTH - speed * flight) / flight**2
    return B13Transit(speed, gravity)


class UniformFlow(VolumeFlow):
    """Historical equal-volume control (C), kept for reproducible comparisons."""

    release_profile = "uniform-tail-c"
    edge_share = .002

    def __init__(self, period, half, clearance):
        self.half = half
        self.base = uniform_transit(period, half)
        self.slip_spread = self.base.slip_spread
        self.charge = 4. * R**3 / (3. * half**2)
        self.v_start = self.base.v0
        # A very slow timer carries less sand per unit jet length. Keep its
        # leading edge and the dense packets on the same bounded flight time.
        self.stretch = max(1., _HEAD_VOLUME / (_MAX_FLIGHT * self.v_start))
        span = min(1., .10 * period)
        flight = .06 * span
        self.start = period - span
        self.end = period - flight
        self.rise, self.fall = .20 * span, .09 * span
        self.flat_start = self.start + self.rise
        self.flat_end = self.end - self.fall
        self.v_end = .12 * self.v_start
        self.tip_scale = tip_scale(period)
        # The last packet must traverse the actual free gap, including the
        # slower outer lanes. No timer-end write to the pile is needed.
        speed = self.v_end * self.tip_scale * self.stretch
        self.tail_gravity = max(0., 2. * (1.12 * clearance - speed * flight) / flight**2)

        budget = self.v_start * span
        self.taper = min(.65 * half, 20., .016 * budget)
        self.total = self.charge + .5 * self.taper
        self.tip = self.taper * self.tip_scale**2
        self.tip_start = self.start
        # Integrate the two cubic ramps and the tapered cross-section.
        # With these bounds even the widest taper needs < 1.136 times Q.
        self.peak = (budget + .5 * self.taper
                     - .5 * (self.v_start * self.rise + self.v_end * self.fall)
                     ) / (span - flight - .5 * (self.rise + self.fall))
        self.at_start = self.v_start * self.start
        self.at_flat = self.at_start + .5 * (self.v_start + self.peak) * self.rise

    def opening_coordinate(self, t):
        return self.v_start * t

    def rate(self, t):
        if t <= self.start:
            return self.v_start
        return super().rate(t)

    def mass(self, t):
        return self.core_mass(t)

    def boundary_mass(self, t):
        return self.edge_share * self.mass(t)

    def motion(self, age, lane, jitter, outlet, scale, *, birth=None, bulk=True):
        # A slow edge on a long timer must also follow the departing tip.
        if birth is not None:
            bulk = bulk | (birth >= self.start)
        return super().motion(age, lane, jitter, outlet, scale, birth=birth, bulk=bulk)


@lru_cache(maxsize=48)
def uniform_flow(period, half, clearance):
    return UniformFlow(period, half, clearance)


def _tail_reference_time(period):
    """Keep the 3.90 last-particle flight budget independent of the opening."""
    return min(.16 * period, 1.60 * (period / 10.) ** .25, 2.28)


def _head_time(period):
    if period <= 2.:
        return period * (.135 + .005*(period-1.))
    # Connect the 5 s opening (0.8 s) to the selected 10 s opening (1 s).
    # Continue the same slope to the existing long-timer cap at 42 s.
    return min(.16 * period, .8 + .04 * (period - 5.), 2.28)


@lru_cache(maxsize=48)
def gentle_transit(period, half):
    """Use one free-flight time for the opening, rim and first collision."""
    head = _head_time(period)
    # Preserve the old launch distance as the flight time changes.
    v0 = 34.2 / head
    return B13Transit(v0, 2. * (_HEAD_DEPTH - head * v0) / head**2)


def _head_charge(z):
    k = 760. / 88.**2
    if getattr(z, 'ndim', 0):
        log, exp = np.log1p, np.expm1
    else:
        log, exp = math.log1p, math.expm1
    u = log(k * z)
    return .64**2*z + .4608*exp(.71*u)/(.71*k) + .1296*exp(.42*u)/(.42*k)


class GentleFlow(VolumeFlow):
    """Match flux and its derivative at first contact and cruise.
    Integrate the cruise rate to exactly half the charge at half time.
    Fit a single extended taper from cruise to the last release.
    """

    release_profile = "gentle-tail-v2"
    edge_share = .002

    def __init__(self, period, half, clearance):
        self.half = half
        self.period = period
        self.base = gentle_transit(period, half)
        self.slip_spread = self.base.slip_spread
        self.charge = 4. * R**3 / (3. * half**2)
        self.start = a = _head_time(period)
        # The selectable 1 s and 2 s timers use less of the clock for the free
        # front. Let the flux keep rising across contact. Preserve the flight
        # budget at the bell, even as the steady part gets longer.
        self.rise = r = 0.15 * period if period <= 2. else a
        self.flat_start = a + r
        self.flat_end = .5 * period
        flight = .08 * _tail_reference_time(period)
        self.end = period - flight
        self.recovery = a
        self.fall = d = 0.58 * a
        self.ease_end = self.end - 0.16 * a
        self.tip_start = self.ease_end - d
        self.stretch = max(1., _head_charge(_HEAD_DEPTH) / (.38 * self.charge * a / period))
        self.at_start = q = _head_charge(_HEAD_DEPTH) / self.stretch
        k = 760. / 88.**2
        width = stream_core_width_ratio(_HEAD_DEPTH)
        slope = -.36 * .29 * k * (1. + k * _HEAD_DEPTH)**(-1.29)
        v = self.base.speed_at(a)
        self.v_start = w = width**2 * v / self.stretch
        self.acc = g = (width**2 * self.base.gravity + 2. * width * slope * v*v) / self.stretch
        self.peak = (.5*self.charge - q - .5*w*r - g*r*r/12.) / (.5*period - a - .5*r)
        self.at_flat = q + .5*r*(w+self.peak) + g*r*r/12.
        self.taper = min(.65 * half, 20., .025*q)
        self.total = self.charge + .5*self.taper
        self.v_end = .105 * w
        # At 100 h a 0.17% throat alone would run for over ten minutes.
        # Keep a small part of the second half upstream until the final
        # drain. The clock depends only on duration, never on window size.
        self.drain_span = 15.
        self.reserve_length = .004 * self.charge * ramp(
            min(1., max(0., (period - 1200.) / 2400.)))
        # The two ramps transfer the mean of their endpoint rates.
        # The terminal pulse has its own budget, so the midpoint is fixed.
        budget = (.5 * (self.charge + self.taper) - self.reserve_length
                  - (self.end-self.ease_end)*self.v_end)
        self.cruise = (budget - .5*(self.peak*a + self.v_end*d)) / (
            self.ease_end-self.flat_end-.5*(a+d))
        self.at_cruise = .5*(self.charge + a*(self.peak+self.cruise))
        self.tip_scale = tip_scale(period)
        self.tip = self.taper * self.tip_scale**2
        speed = self.v_end * self.tip_scale * self.stretch
        self.tail_gravity = max(self.base.gravity, 2.*(1.32*clearance - speed*flight)/flight**2)
        self._mass_cache = {}

    def _rising(self, t):
        u = (t - self.start) / self.rise
        return self.at_start + self.rise * (
            self.v_start*u + (self.peak-self.v_start)*ramp_integral(u)
            + self.acc*self.rise*u*u*(.5 - 2.*u/3. + .25*u*u))

    def _recover(self, t):
        u = (t-self.flat_end)/self.recovery
        return .5*self.charge + self.recovery*(
            self.peak*u + (self.cruise-self.peak)*ramp_integral(u))

    def _drain_phase(self, t):
        phase = 1. - (self.tip_start-t)/self.drain_span
        if getattr(t, "ndim", 0):
            return phase.clip(0., 1.)
        return min(1., max(0., phase))

    def _released_reserve(self, t):
        # Integral of 30 u^2 (1-u)^2. Rate and acceleration vanish at
        # both joins, with no last-frame credit or post-bell write.
        u = self._drain_phase(t)
        return self.reserve_length * u**3 * (10. + u*(6.*u-15.))

    def _steady(self, t):
        length = self.at_cruise + (t-self.flat_end-self.recovery)*self.cruise
        return length + self._released_reserve(t) if self.reserve_length else length

    def _last(self, t):
        u = (self.ease_end-t)/self.fall
        u = u.clip(0.) if getattr(t, "ndim", 0) else max(0., u)
        length = (self.total - (self.end-t)*self.v_end
                  - self.fall*(self.cruise-self.v_end)*ramp_integral(u))
        return length

    def coordinate(self, t):
        if getattr(t, 'ndim', 0):
            # Most frames have every live birth inside the flat cruise span.
            if t.size and t.min() >= self.flat_start and t.max() <= self.flat_end:
                return self.at_flat + self.peak * (t - self.flat_start)
            if t.size and t.min() >= self.tip_start and t.max() < self.end:
                return self._last(t)
            if t.size and t.min() >= self.flat_end + self.recovery:
                if t.max() < self.tip_start:
                    return self._steady(t)
                if t.max() < self.end:
                    return np.where(t >= self.tip_start, self._last(t),
                                    self._steady(t))
                if t.min() >= self.tip_start:
                    if t.min() >= self.end:
                        return (self.total + volume(self.free_depth(t - self.end))
                                / self.stretch)
                    return np.where(
                        t >= self.end,
                        self.total + volume(
                            self.free_depth(np.maximum(0., t - self.end)))
                        / self.stretch,
                        self._last(t))
            c = self.at_flat + self.peak * (t - self.flat_start)
            for mask, law in [
                (t < self.start, lambda x: _head_charge(self.base.depth_at(x))/self.stretch),
                ((t >= self.start) & (t < self.flat_start), self._rising),
                ((t > self.flat_end) & (t < self.flat_end+self.recovery), self._recover),
                ((t >= self.flat_end+self.recovery) & (t < self.tip_start), self._steady),
                ((t >= self.tip_start) & (t < self.end), self._last),
                (t >= self.end, lambda x: self.total + volume(self.free_depth(x-self.end))/self.stretch),
            ]:
                if mask.any():
                    c[mask] = law(t[mask])
            return c
        if t < self.start:
            return _head_charge(self.base.depth_at(t)) / self.stretch
        if t < self.flat_start:
            return self._rising(t)
        if t <= self.flat_end:
            return self.at_flat + self.peak * (t - self.flat_start)
        if t < self.flat_end+self.recovery:
            return self._recover(t)
        if t < self.tip_start:
            return self._steady(t)
        if t < self.end:
            return self._last(t)
        return self.total + volume(self.free_depth(t-self.end))/self.stretch

    def rate(self, t):
        if t < self.start:
            return self.base.speed_at(t) * stream_core_width_ratio(self.base.depth_at(t))**2 / self.stretch
        if t <= self.flat_end:
            u = min(1., (t-self.start) / self.rise)
            return (self.v_start + (self.peak-self.v_start)*ramp(u)
                    + self.acc*self.rise*u*(1.-u)**2)
        if t >= self.end:
            return self.v_end
        if t < self.tip_start:
            u = min(1., (t-self.flat_end)/self.recovery)
            speed = self.peak + (self.cruise-self.peak)*ramp(u)
        else:
            u = max(0., (self.ease_end-t)/self.fall)
            speed = self.v_end + (self.cruise-self.v_end)*ramp(u)
        if self.reserve_length and self.tip_start-self.drain_span < t < self.tip_start:
            u = self._drain_phase(t)
            speed += 30.*self.reserve_length/self.drain_span * (u*(1.-u))**2
        return speed

    def mass(self, t):
        if t <= 0.:
            return 0.
        if t >= self.end:
            return 1.
        if (not self.reserve_length
                and self.flat_end + self.recovery <= t < self.tip_start):
            s = self.at_cruise + (t - self.flat_end - self.recovery) * self.cruise
            x = (self.total - s) / self.taper
            if x >= 1.:
                return s / self.charge
        cache = self._mass_cache
        value = cache.get(t)
        if value is not None:
            return value
        s = self.coordinate(t)
        x = (self.total-s)/self.taper
        # The release and both derivatives meet the packed portion and zero.
        if x < 1.:
            value = 1.-self.taper*ramp_integral(x)/self.charge
        else:
            value = s / self.charge
        if len(cache) >= 12:
            cache.clear()
        cache[t] = value
        return value

    def boundary_mass(self, t):
        return self.edge_share * self.mass(t)

    def motion(self, age, lane, jitter, outlet, scale, *, birth=None, bulk=True):
        if birth is not None:
            if getattr(birth, "ndim", 0):
                if birth.size and birth.max() >= self.tip_start:
                    bulk = bulk | (birth >= self.tip_start)
            elif birth >= self.tip_start:
                bulk = True
        return super().motion(age, lane, jitter, outlet, scale, birth=birth, bulk=bulk)


@lru_cache(maxsize=48)
def gentle_flow(period, half, clearance):
    return GentleFlow(period, half, clearance)
