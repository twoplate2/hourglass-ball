"""Shared geometry, grain-motion and appearance calculations for the hourglass."""

import math
from functools import lru_cache
from typing import NamedTuple

try:
    import numpy as _np
except ImportError:
    _np = None

B13_REFERENCE_RADIUS = 208.845
B13_LIP_SPEED = 21.0
B13_SPEED_SCATTER = 3.0
B13_SPEED_GAIN = 200.0
B13_RAMP_SECONDS = 3.0
# Reference outlet speed in the 417.69 px inner-diameter glass (reserved for
# upper-reservoir texture normalization; do not couple to free-jet release speed).
B13_TEXTURE_SPEED = 80.0
# Gentle slow-start release & comfortable gravity (~2.12s full fall for >=10s).
STREAM_RELEASE_SPEED = 15.0
STREAM_GRAVITY = 160.0
B13_BASE_GRAVITY = STREAM_GRAVITY
# Spatial vena-contracta contraction scale (decoupled from slow release speed
# so the jet narrows gracefully over 50-180 px instead of pinching at the lip).
STREAM_CONTRACT_SPEED = 88.0
STREAM_CONTRACT_GRAVITY = 380.0


def _unit_interval(x):
    return x.clip(0.0, 1.0) if hasattr(x, "clip") else max(0.0, min(1.0, x))


def time_scale_for_duration(duration):
    """Unified gravity pace: 1.0 for all >=10s timers (~2.12s fall), C1-smooth fallback for <10s."""
    d = max(0.5, float(duration))
    if d >= 10.0:
        return 1.0
    u = (10.0 - d) / 9.0
    return 1.0 + 1.72 * (u ** 2) + 3.35 * (u ** 8)


def neck_texture_ratio(duration, radius):
    """Match packed detail to the first exposed grain row, in canvas pixels.

    The covered strip ends two pixels below the lip. Sample just beyond it.
    Only slow the reservoir, never accelerate it for a short preset.
    """
    depth = 3. * B13_REFERENCE_RADIUS / radius
    speed = time_scale_for_duration(duration) * math.sqrt(
        STREAM_RELEASE_SPEED**2 + 2. * STREAM_GRAVITY * depth)
    ratio = min(1., speed / B13_TEXTURE_SPEED)
    # At small velocity differences the visible front and the discrete
    # centre grain may trade places. Fade out the correction in that range.
    close = _unit_interval((ratio - .72) / .18)
    return ratio + (1. - ratio) * close * close * (3. - 2. * close)


def stream_core_width_ratio(depth):
    """Gravity-accelerated vena-contracta width ratio w_core(z) in (0.64, 1.0]."""
    if _np is not None and getattr(depth, "ndim", 0):
        z = _np.maximum(0.0, depth)
        v_ratio = STREAM_CONTRACT_SPEED / _np.sqrt(
            STREAM_CONTRACT_SPEED ** 2 + 2.0 * STREAM_CONTRACT_GRAVITY * z
        )
        return 0.64 + 0.36 * (v_ratio ** 0.58)
    z = max(0.0, float(depth))
    v_ratio = STREAM_CONTRACT_SPEED / math.sqrt(
        STREAM_CONTRACT_SPEED ** 2 + 2.0 * STREAM_CONTRACT_GRAVITY * z
    )
    return 0.64 + 0.36 * (v_ratio ** 0.58)


def b13_depth(age, launch_speed):
    """Original B13 fall retained for splash reference speed scaling."""
    u = _unit_interval(age / B13_RAMP_SECONDS)
    ramp_distance = B13_RAMP_SECONDS * u ** 3 * (1.0 - 0.5 * u)
    coast_time = age - B13_RAMP_SECONDS * u
    return launch_speed * age + B13_SPEED_GAIN * (ramp_distance + coast_time)


def b13_flight(distance, launch_speed):
    if distance <= 0.0:
        return 0.0
    lo, hi = 0.0, distance / launch_speed
    for _ in range(26):
        age = 0.5 * (lo + hi)
        if b13_depth(age, launch_speed) < distance:
            lo = age
        else:
            hi = age
    return hi


@lru_cache(maxsize=32)
def b13_first_flight(distance, radius):
    return b13_flight(distance * B13_REFERENCE_RADIUS / radius, B13_LIP_SPEED + B13_SPEED_SCATTER)


class B13Transit(NamedTuple):
    """Closed-form gravity-accelerated transport shared by visible stream and mass carriers."""

    v0: float
    gravity: float
    slip_spread: float = 0.0
    packing_start: float = math.inf
    packing_span: float = 1.0
    packed_speed: float = 0.0

    @classmethod
    @lru_cache(maxsize=32)
    def for_glass(cls, duration, half):
        scale = time_scale_for_duration(duration)
        v0 = STREAM_RELEASE_SPEED * scale
        gravity = STREAM_GRAVITY * scale * scale
        short = _unit_interval((5.0 - duration) / 4.0)
        # At the end, a full stream crosses a short space above the bed.
        # Its bulk exit speed follows volumetric discharge / aperture area.
        discharge_speed = 4. * B13_REFERENCE_RADIUS**3 / (3. * duration * half**2)
        # Preserve a longer packing ramp on very short timers. At normal
        # speed, an early boost shortens the exposed stream above the bed.
        span = min(.35 * duration, (1.2 + .8 * short) / scale)
        return cls(v0, gravity, 0.12 * short * short, duration - span, span,
                   max(0., min(8. * v0, discharge_speed - v0)))

    def packed_drift(self, birth, jitter):
        u = _unit_interval((birth - self.packing_start) / self.packing_span)
        # Loose grains retain their individual slower paths after the bulk
        # packet hits. Choose by persistent material, never by frame time.
        packed = _unit_interval((jitter + .95) / .32)
        share = .65 * packed + .35 * _unit_interval((1. + jitter) * .5)
        return self.packed_speed * u * u * (3. - 2. * u) * share

    def at_clock(self, clock):
        return self

    def lane_factor(self, lane, jitter, *, birth=None):
        factor = (1.0 - 0.14 * lane * lane) * (1.0 + 0.035 * jitter)
        if self.slip_spread and birth is not None:
            first_batch = _unit_interval(1.0 - birth / max(1e-6, self.age_at(2.0 * B13_REFERENCE_RADIUS)))
            factor = factor - self.slip_spread * first_batch * first_batch * (0.5 - 0.5 * jitter)
        return factor

    def age_at(self, depth):
        if _np is not None and getattr(depth, "ndim", 0):
            z = _np.maximum(0.0, depth)
            return 2.0 * z / (self.v0 + _np.sqrt(self.v0 * self.v0 + 2.0 * self.gravity * z))
        z = max(0.0, float(depth))
        return 2.0 * z / (self.v0 + math.sqrt(self.v0 * self.v0 + 2.0 * self.gravity * z))

    def depth_at(self, age):
        if _np is not None and getattr(age, "ndim", 0):
            t = _np.maximum(0.0, age)
            return t * (self.v0 + 0.5 * self.gravity * t)
        t = max(0.0, float(age))
        return t * (self.v0 + 0.5 * self.gravity * t)

    def speed_at(self, age):
        if _np is not None and getattr(age, "ndim", 0):
            t = _np.maximum(0.0, age)
            return self.v0 + self.gravity * t
        t = max(0.0, float(age))
        return self.v0 + self.gravity * t

    @staticmethod
    def relative_area(depth):
        w = stream_core_width_ratio(depth)
        return w * w

    def motion(self, age, lane, jitter, outlet, scale, *, birth=None):
        factor = self.lane_factor(lane, jitter, birth=birth)
        eff_age = age * factor
        depth = self.depth_at(eff_age)
        speed = factor * self.speed_at(eff_age)
        latest_birth = birth.max(initial=0.) if hasattr(birth, "ndim") else birth
        if latest_birth is not None and latest_birth > self.packing_start:
            drift = self.packed_drift(birth, jitter)
            depth += drift * age
            speed += drift
        return outlet - scale * depth, -scale * speed

    def cohorts(self, start, end, clock, floor_depth, duration, rate):
        """Group the volume released in [start, end] into lightweight dated collision samples."""
        oldest_live = clock - self.age_at(floor_depth + 2.0) / self.lane_factor(1.0, -1.0, birth=0.0)
        if end - start > 0.25 and oldest_live > start:
            stop = min(oldest_live, end)
            yield 0.5 * (start + stop), (stop - start) / duration
            start = stop
        if start < end:
            count = max(1, math.ceil(rate * (end - start)))
            step = (end - start) / count
            for i in range(count):
                yield start + (i + 0.5) * step, step / duration


def hourglass_transit(duration, half, clock=0.0):
    """Unified closed-form transit profile for screen rendering and contact physics."""
    return B13Transit.for_glass(duration, half)


def first_pile_height(height, age, mouth):
    """Ease the shared visible and contact surface after the first real impact."""
    if height <= 0 or age >= 0.45:
        return height
    phase = max(0.0, age) / 0.45
    blend = phase * phase * (3.0 - 2.0 * phase)
    early = mouth * (0.22 + 7.0 * max(0.0, age))
    return height - max(0.0, height - early) * (1.0 - blend)


def coarse_width_parameters(half, pitch, original_floor, original_ramp):
    """Jet contraction length, minimum width, and smooth lip transition."""
    mouth = max(1.0, 2.0 * half)
    floor = min(original_floor, max(0.38, 3.3 * pitch / max(1.0, half)))
    return 2.25 * mouth, floor, min(original_ramp, 0.55 * mouth)


def neck_release_motion(half, stem_height):
    """Length, exit speed and transit time for the last part of the filled neck."""
    length = max(0.0, min(stem_height, 1.35 * half))
    inlet = 47.5
    if length == 0.0:
        return 0.0, inlet, 0.0
    k = math.sqrt(450.0 / length)
    return length, math.hypot(inlet, k * length), math.asinh(k * length / inlet) / k


def tail_duration(clearance, motion_scale, transfer_duration):
    """Give the last cohorts time to separate before crossing the final free gap."""
    gap = max(1.0, clearance)
    flight = 2.0 * gap / (47.5 + math.sqrt(47.5 ** 2 + 900.0 * gap)) / motion_scale
    return min(0.20 * transfer_duration, 1.24 * flight)


def tail_emission_time(remaining, span):
    """Integral of a steady particle rate that falls quadratically to zero."""
    if remaining >= span:
        return remaining - 2.0 * span / 3.0
    return max(0.0, remaining) ** 3 / (3.0 * span * span)


def tail_remaining_time(budget, span):
    """Recover the exact remaining time at a grain's birth from that integral."""
    if budget >= span / 3.0:
        return budget + 2.0 * span / 3.0
    return (max(0.0, budget) * 3.0 * span * span) ** (1.0 / 3.0)


def drained_stream_y(xs, ys, *, center, outlet, half, pitch, supplied):
    """Round only the exposed rear edge of an already exhausted stream."""
    import numpy as np
    y = np.asarray(ys)
    if len(y) == 0 or supplied < 1.0 - 1e-12:
        return y
    top = float(np.max(y))
    gap = max(0.0, outlet - top)
    amplitude = min(0.60 * half, 2.5 * gap)
    if amplitude <= 0.0:
        return y
    depth = np.clip((top - y) / (2.5 * amplitude), 0.0, 1.0)
    cap = 1.0 - depth * depth * (3.0 - 2.0 * depth)
    radial = np.minimum(1.0, np.abs(np.asarray(xs) - center) / max(1.0, half))
    return y - amplitude * cap * (0.15 + 0.85 * radial * radial)


def stream_texture_phase(elapsed, motion_scale, diameter):
    """One repeating texture period, advanced by the application's elapsed time."""
    return (400.0 * max(0.25, motion_scale) * elapsed / max(2.0, diameter)) % 1.0


def contact_surface_profile(offset, diameter, thickness, slope):
    """Return the local surface depth and bounded outward texture displacement."""
    diameter = max(2.0, diameter)
    u = abs(offset) / (2.0 * diameter)
    if thickness <= 0.0 or u >= 1.0:
        return 0.0, 0.0, 0.0
    weight = 1.0 - u * u * (3.0 - 2.0 * u)
    depth = min(thickness, 0.16 * diameter * weight)
    direction = max(-1.0, min(1.0, offset / (0.3 * diameter)))
    direction = direction * (1.5 - 0.5 * direction * direction)
    distance = 0.28 * diameter * weight
    dx = direction * distance / math.sqrt(1.0 + slope * slope)
    return depth, dx, slope * dx


def receiving_surface_profile(offset, diameter, thickness, slope, clearance):
    """A confined surface still receives sand, with very small local motion."""
    depth, dx, dy = contact_surface_profile(offset, diameter, thickness, slope)
    t = max(0.0, min(1.0, clearance / max(1e-6, 0.35 * diameter)))
    t = t * t * (3.0 - 2.0 * t)
    depth *= 0.5 + 0.5 * t
    dx *= 0.5 + 0.5 * t
    dy *= 0.5 + 0.5 * t
    return depth, dx, dy
