"""Unified zero-wait sand stream physics and high-FPS hybrid grain renderer."""
import logging
import math
import os
import sys
from functools import lru_cache
from typing import NamedTuple

import numpy as np
try:
    import perf_native as _perf_native
except Exception:
    _perf_native = None
from grain_style import (
    B13_REFERENCE_RADIUS as REFERENCE_RADIUS,
    STREAM_RELEASE_SPEED,
    hourglass_transit,
    stream_core_width_ratio,
    time_scale_for_duration,
)

# Reference geometry constants (417.69 px inner diameter reference glass).
REFERENCE_HALF = 0.145 * REFERENCE_RADIUS
BLOCK = 16384
HEAD_ID_START = -(1 << 46)
RIBBON_ROWS = 52


class Grains(NamedTuple):
    serial: np.ndarray
    x: np.ndarray
    depth: np.ndarray
    radius: np.ndarray
    tone: np.ndarray
    stretch: np.ndarray | None = None


@lru_cache(maxsize=1)
def _birth_material():
    """Immutable per-slot grain attributes cached once per process."""
    rng = np.random.default_rng(31907)
    offsets = rng.random(BLOCK, dtype=np.float64)

    # Single continuous cross-section distribution (no artificial bimodal gap!).
    lanes = 2.0 * rng.beta(1.24, 1.24, BLOCK) - 1.0

    jitter = rng.uniform(-1.0, 1.0, BLOCK)
    tone = rng.triangular(-1.0, 0.04, 1.0, BLOCK)
    radius = rng.uniform(0.66, 1.12, BLOCK)
    radius += 0.10 * np.maximum(0.0, 1.0 - (lanes / 0.75) ** 2)

    # Equal-share mouth mapping so the stream fills the lip right at z = 0.
    order = np.argsort(lanes)
    packed_lanes = np.empty_like(lanes)
    packed_lanes[order] = (np.arange(BLOCK) + 0.5) * (2.0 / BLOCK) - 1.0
    lip_shift = packed_lanes - lanes

    # Continuous power-law edge scatter starting from 0 (no detached gap!):
    # dense halo of edge grains hugging the core with a softer outer tail.
    u_out = np.clip((np.abs(lanes) - 0.48) / 0.52, 0.0, 1.0)
    fringe_amp = np.sign(lanes) * (u_out ** 1.28) * (rng.random(BLOCK) ** 1.65)
    fringe_wobble = rng.uniform(-1.0, 1.0, BLOCK)
    arch_u = rng.random(BLOCK)

    # Smooth low-frequency cohort contour signals (periodic over 512 knots).
    knot_rng = np.random.default_rng(80813)
    raw_l = knot_rng.uniform(-1.0, 1.0, 512)
    raw_r = knot_rng.uniform(-1.0, 1.0, 512)
    kernel = np.array([0.15, 0.25, 0.20, 0.25, 0.15], dtype=np.float64)
    smooth_l = np.convolve(np.r_[raw_l[-2:], raw_l, raw_l[:2]], kernel, mode="valid")
    smooth_r = np.convolve(np.r_[raw_r[-2:], raw_r, raw_r[:2]], kernel, mode="valid")
    wave_width = 0.5 * (smooth_l + smooth_r)
    wave_sway = 0.5 * (smooth_r - smooth_l)

    return (
        offsets,
        lanes,
        jitter,
        tone,
        radius,
        lip_shift,
        fringe_amp,
        fringe_wobble,
        arch_u,
        wave_width,
        wave_sway,
    )


def _cohort_waves(phase_knots, wave_width, wave_sway):
    """Evaluate smooth periodic width and axis fluctuations carried with falling cohorts."""
    idx = np.floor(phase_knots).astype(np.int64)
    frac = phase_knots - idx
    frac = frac * frac * (3.0 - 2.0 * frac)
    i0 = idx & 511
    i1 = (idx + 1) & 511
    w = wave_width[i0] + (wave_width[i1] - wave_width[i0]) * frac
    s = wave_sway[i0] + (wave_sway[i1] - wave_sway[i0]) * frac
    # Keep the width signal, but damp its left/right imbalance for both the
    # visible grains and the core. Passing packets can still thicken one side.
    return w, .58 * s


# Both renderers track the same left/right packets by their time at the lip.
EDGE_KNOTS_PER_SECOND = 7.5
EDGE_WIDTH_VARIATION = 0.52


def _last_packet_width(remaining, minimum=.18):
    # A taper persists across several neighbouring birth cohorts, instead of
    # all the last grains retaining most of the mouth width until cutoff.
    return minimum + (1. - minimum) * remaining * remaining * (3. - 2. * remaining)


@lru_cache(maxsize=64)
def _arch_span(end, transit):
    # The optical nose and the first collision must use the same birth delay.
    return min(.12 * transit.age_at(2.15 * REFERENCE_RADIUS), .125 / time_scale_for_duration(end))


@lru_cache(maxsize=64)
def _target_grain_rate(end, half, floor_depth, grain_scale, transit=None):
    """Choose a steady grain rate utilizing the single 4096-quad batch richly."""
    transit = transit or hourglass_transit(end, half)
    full_flight = max(.025, transit.age_at(floor_depth))
    width_factor = max(0.22, half / REFERENCE_HALF) ** 0.70
    target_live = 3300.0 * width_factor / (max(0.55, grain_scale) ** 1.25)
    target_live = min(3920.0, max(1600.0, target_live))
    return target_live / full_flight


def _birth_samples(serial, rate, seed_shift, arch_span):
    offsets, lanes, _, _, _, _, _, _, arch_u, _, _ = _birth_material()
    block, slot = np.divmod(serial, BLOCK)
    ids = (slot + block * 5381 + seed_shift) & (BLOCK - 1)
    radial = np.abs(lanes[ids])
    delay = arch_span * (0.72 * radial * radial + 0.28 * arch_u[ids] * radial)
    return ids, radial, (serial + offsets[ids]) / rate + delay


@lru_cache(maxsize=32)
def _opening_arrivals(end, half, floor_depth, grain_scale, opening_seed, stride, transit):
    """Sample the leading optical trajectories once for the empty cup."""
    transit = transit or hourglass_transit(end, half)
    rate = _target_grain_rate(end, half, max(20., floor_depth), grain_scale, transit)
    flight = transit.age_at(floor_depth)
    fastest = flight / transit.lane_factor(0., 1.)
    arch_span = _arch_span(end, transit)
    seed_shift = int(opening_seed or 0) * 6364136223846793005 & (BLOCK - 1)
    lanes, jitter = _birth_material()[1:3]
    ranks = (2, 3, 5, 8, 17, 35)
    count = 64
    while True:
        serial = np.arange(0, count * stride, stride, dtype=np.int64)
        ids, _, birth = _birth_samples(serial, rate, seed_shift, arch_span)
        arrivals = birth + flight / transit.lane_factor(lanes[ids], jitter[ids])
        order = np.argsort(arrivals)[:ranks[-1] + 1]
        contact = float(arrivals[order[-1]])
        # Even the fastest unsampled grain cannot reach the floor before this group.
        if count * stride / rate + fastest >= contact:
            return tuple((float(arrivals[i]), float(birth[i]), float(lanes[ids[i]]),
                          float(jitter[ids[i]])) for i in order[list(ranks)])
        count *= 2


def first_visible_floor_contact(end, half, floor_depth, grain_scale, opening_seed, stride=1, transit=None):
    return _opening_arrivals(end, half, floor_depth, grain_scale, opening_seed, stride, transit)[0][0]


@lru_cache(maxsize=32)
def opening_contact_shares(end, half, floor_depth, grain_scale, opening_seed, stride, transit=None):
    """Split one carrier across the pioneer grains and the denser following flow."""
    arrivals = _opening_arrivals(end, half, floor_depth, grain_scale, opening_seed, stride, transit)
    return tuple((birth, lane, jitter, weight) for (_, birth, lane, jitter), weight in
                 zip(arrivals, (.002, .012, .026, .08, .22, .66)))


class _BirthWindow:
    """Keep a bounded window of immutable optical birth data, never live positions."""

    CAPACITY = 8192
    CHUNK = 512
    _FIELD_DTYPES = (np.int64, np.int64, np.float64, np.float64, np.float64,
                     np.float64, np.bool_, np.float64, np.float64)

    def __init__(self, end, transit, rate, seed_shift, first_exit):
        self.end, self.rate = end, rate
        self.seed_shift, self.first_exit = seed_shift, first_exit
        self.transit = transit
        self.scale = time_scale_for_duration(end)
        self.arch = _arch_span(end, transit)
        self.pinch = min(.14 * end, .34 / self.scale)
        self.start = self.stop = 0
        self.fields = None

    def _generate_py(self, start, stop):
        _, lanes, jitter, _, _, _, _, _, arch_u, widths, sways = _birth_material()
        serial = np.arange(start, stop, dtype=np.int64)
        ids, radial, birth = _birth_samples(serial, self.rate, self.seed_shift, self.arch)
        birth = self.first_exit + birth
        lane = lanes[ids]
        grain_jitter = jitter[ids]
        factor = self.transit.lane_factor(lane, grain_jitter)
        drift = self.transit.packed_drift(birth, grain_jitter)
        cutoff = self.end - self.pinch * (.72 * radial * radial + 1.45 * arch_u[ids])
        remaining = np.clip((self.end - birth) / max(1.e-6, self.pinch), 0., 1.)
        narrow = _last_packet_width(remaining, minimum=.59)
        phase = birth * self.scale * EDGE_KNOTS_PER_SECOND + (self.seed_shift & 63)
        width, sway = _cohort_waves(phase, widths, sways)
        return serial, ids, birth, lane, factor, drift, birth <= cutoff, narrow, width + np.sign(lane) * sway

    def _generate_into(self, start, stop, dests):
        if _perf_native is not None:
            gen = getattr(_perf_native, "birth_generate_into", None)
            if gen is not None and gen(self, start, stop, dests):
                return
        chunk = self._generate_py(start, stop)
        for dst, values in zip(dests, chunk):
            dst[...] = values

    def _generate(self, start, stop):
        n = max(0, stop - start)
        outs = tuple(np.empty(n, dtype=dt) for dt in self._FIELD_DTYPES)
        if n:
            self._generate_into(start, stop, outs)
        return outs

    def _ensure_fields(self):
        if self.fields is None:
            self.fields = tuple(np.empty(self.CAPACITY, dtype=dt)
                                for dt in self._FIELD_DTYPES)
        return self.fields

    def store(self, start, stop, table=None):
        """Generate [start, stop) into the sliding cache and return the views."""
        fields = self._ensure_fields()
        n = stop - start
        if n <= 0:
            return tuple(x[:0] for x in fields)
        if n > self.CAPACITY:
            start = stop - self.CAPACITY
            n = self.CAPACITY
        if start == self.stop and self.stop > self.start:
            off = self.stop - self.start
            if off + n > self.CAPACITY:
                drop = off + n - self.CAPACITY
                keep = off - drop
                if keep > 0:
                    for values in fields:
                        values[:keep] = values[drop:off]
                self.start += drop
                off = keep
        else:
            self.start = start
            off = 0
        dests = tuple(values[off:off+n] for values in fields)
        self._generate_into(start, stop, dests)
        if table is not None:
            filled = False
            if _perf_native is not None:
                fillfn = getattr(_perf_native, "birth_table_fill", None)
                if fillfn is not None:
                    filled = fillfn(self, start, stop, dests, table)
            if not filled:
                serial, ids, birth, lane, factor, _, allowed, narrow, waves = dests
                _, _, _, tones, radii, shift, fringe, wobble, *_ = _birth_material()
                table[:, 0] = np.where(allowed, birth - serial / self.rate, 1.e6)
                table[:, 1], table[:, 2] = lane, factor
                table[:, 3], table[:, 4] = narrow, waves
                for col, values in enumerate((shift, fringe, wobble, radii, tones), 5):
                    table[:, col] = values[ids]
        self.stop = stop
        return tuple(values[off:off+n] for values in fields)

    def read(self, first, last):
        if self.fields is None and self.start == self.stop:
            self.start = self.stop = first
        elif first < self.start or first > self.stop:
            self.start = self.stop = first
        if last > self.stop:
            if (self.fields is not None and self.stop > self.start
                    and last - self.start > self.CAPACITY):
                left, right = first - self.start, self.stop - self.start
                for values in self.fields:
                    values[:right-left] = values[left:right]
                self.start = first
            stop = min(self.start + self.CAPACITY, max(last, self.stop + self.CHUNK))
            fields = self._ensure_fields()
            off = self.stop - self.start
            n = stop - self.stop
            if n > 0:
                dests = tuple(values[off:off+n] for values in fields)
                self._generate_into(self.stop, stop, dests)
                self.stop = stop
        return (x[first-self.start:last-self.start] for x in self.fields)


@lru_cache(maxsize=2)
def _birth_window(end, transit, rate, seed_shift, first_exit):
    return _BirthWindow(end, transit, rate, seed_shift, first_exit)


def sample_grains(
    time,
    end,
    half,
    gap,
    grain_scale=1.0,
    max_depth=None,
    stride=1,
    inlet_lift=0.0,
    *,
    opening_seed=0,
    floor_depth=None,
    first_exit=0.0,
    first_exit_lift=0.0,
    neck=None,
    landed=None,
    cached=False,
    transit=None,
):
    """Sample persistent airborne grains in <0.45 ms with exact first-contact sync."""
    (
        _,
        lanes,
        jitter,
        tones,
        radii,
        lip_shift,
        fringe_amp,
        fringe_wobble,
        arch_u,
        wave_width,
        wave_sway,
    ) = _birth_material()

    floor_depth = 2.0 * REFERENCE_RADIUS if floor_depth is None else max(20.0, float(floor_depth))
    limit = max(0.0, gap if max_depth is None else max_depth) + inlet_lift + 2.0 * grain_scale
    if time <= first_exit or half <= 0.0 or limit <= 0.0:
        empty = np.empty(0, dtype=np.float64)
        return Grains(np.empty(0, dtype=np.int64), empty, empty, empty, empty, empty)

    transit = transit or hourglass_transit(end, half)
    t_scale = time_scale_for_duration(end)
    rate = _target_grain_rate(end, half, floor_depth, grain_scale, transit)

    arch_span = _arch_span(end, transit)
    tail_pinch = min(0.14 * end, 0.34 / t_scale)
    min_factor = transit.lane_factor(1.0, -1.0)
    max_flight = transit.age_at(limit + 8.0 * grain_scale) / max(0.25, min_factor) + arch_span + 0.03

    emit_end = min(float(time), float(end))
    nom_min = max(0.0, float(time) - first_exit - max_flight)
    nom_max = max(0.0, emit_end - first_exit)
    if nom_max <= 0.0 or nom_min >= nom_max + arch_span:
        empty = np.empty(0, dtype=np.float64)
        return Grains(np.empty(0, dtype=np.int64), empty, empty, empty, empty, empty)

    first = max(0, math.floor(nom_min * rate) - 2)
    first += (-first) % max(1, stride)
    last = max(first, math.ceil(nom_max * rate) + 2)
    if first >= last:
        empty = np.empty(0, dtype=np.float64)
        return Grains(np.empty(0, dtype=np.int64), empty, empty, empty, empty, empty)

    seed_shift = int(opening_seed or 0) * 6364136223846793005 & (BLOCK - 1)
    cached = cached and stride == 1 and last - first <= _BirthWindow.CAPACITY
    if cached:
        window = _birth_window(end, transit, rate, seed_shift, first_exit)
        if _perf_native is not None:
            got = _perf_native.sample_grains_cached(
                time, half, grain_scale, limit, inlet_lift, t_scale,
                transit.v0, transit.gravity, transit.packing_start,
                window, first, last)
            if got is not None:
                return Grains(*got)
        serial, ids, birth, lane, factor, packed, allowed, narrow, waves = window.read(first, last)
        live_birth = (birth <= time) & allowed
    else:
        serial = np.arange(first, last, max(1, stride), dtype=np.int64)
        ids, radial, birth = _birth_samples(serial, rate, seed_shift, arch_span)
        lane = lanes[ids]
        birth = first_exit + birth
        # Radius alone would leave a dense plug at the end of the stream.
        cutoff = float(end) - tail_pinch * (0.72 * radial * radial + 1.45 * arch_u[ids])
        live_birth = (birth <= time) & (birth <= cutoff)
        if not np.any(live_birth):
            empty = np.empty(0, dtype=np.float64)
            return Grains(np.empty(0, dtype=np.int64), empty, empty, empty, empty, empty)
        serial = serial[live_birth]
        ids = ids[live_birth]
        birth = birth[live_birth]
        lane = lane[live_birth]
        grain_jitter = jitter[ids]
        factor = transit.lane_factor(lane, grain_jitter)

    age = time - birth
    eff_age = age * factor
    depth = transit.depth_at(eff_age) - inlet_lift
    drift = None
    if time > transit.packing_start:
        drift = packed if cached else transit.packed_drift(birth, grain_jitter)
        depth += age * drift

    keep = (depth > -1.8 * grain_scale) & (depth <= limit)
    if cached:
        keep &= live_birth
    if not np.any(keep):
        empty = np.empty(0, dtype=np.float64)
        return Grains(np.empty(0, dtype=np.int64), empty, empty, empty, empty, empty)

    serial = serial[keep]
    ids = ids[keep]
    birth = birth[keep]
    lane = lane[keep]
    eff_age = eff_age[keep]
    depth = depth[keep]

    released = np.maximum(depth, 0.0)
    w_core = stream_core_width_ratio(released)

    # Lip packing transition: fill the full mouth at z=0 and relax downstream.
    lip_blend = np.exp(-released / max(12.0, 2.6 * half))
    eff_lane = lane + lip_shift[ids] * lip_blend

    rel_env = 1.0 - np.exp(-released / max(8.0, 1.4 * half))
    if cached:
        tail_narrow = narrow[keep]
        side_wave = waves[keep]
    else:
        tail_rem = np.clip((float(end) - birth) / max(1e-6, tail_pinch), 0.0, 1.0)
        tail_narrow = _last_packet_width(tail_rem, minimum=.59)
        knots = birth * t_scale * EDGE_KNOTS_PER_SECOND + (seed_shift & 63)
        w_fluct, sway_fluct = _cohort_waves(knots, wave_width, wave_sway)
        side_wave = w_fluct + np.sign(lane) * sway_fluct

    usable_half = max(0.65 * grain_scale, half - 0.32 * grain_scale)
    core_half = usable_half * w_core * tail_narrow
    # The loose fringe follows less than the shoulder: in a dense packet
    # the core catches up with its surrounding grains, then opens out again.
    shoulder = np.abs(eff_lane) * (1.0 - 0.60 * np.abs(eff_lane) ** 2)
    # Move grains from the middle lanes into a dense shoulder as its core
    # expands. Keep the axis and the outermost lane anchored.
    eff_lane = eff_lane + .92 * rel_env * eff_lane * (1. - np.abs(eff_lane)) * side_wave
    x = eff_lane * core_half * (1.0 + EDGE_WIDTH_VARIATION * rel_env * shoulder * side_wave)

    # Continuous shear-layer dispersion on outer grains (connected seamlessly to core).
    spread_grow = 1.0 - np.exp(-released / (2.0 * half + 26.0))
    spread_span = (0.088 * half + 1.65 * grain_scale) * spread_grow * tail_narrow * (1.0 - 0.90 * side_wave)
    x += fringe_amp[ids] * spread_span + fringe_wobble[ids] * (0.42 * grain_scale * spread_grow * tail_narrow)

    inst_speed = transit.speed_at(eff_age) / t_scale
    if drift is not None:
        inst_speed += drift[keep] / t_scale
    stretch = np.clip(1.0 + 0.00065 * (inst_speed - STREAM_RELEASE_SPEED), 1.0, 1.32)
    size = radii[ids] * grain_scale
    return Grains(serial, x, depth, size, tones[ids], stretch)


def _tail_packet_grains(w, base, time, flow, scale, grain_scale, seed):
    """Draw the surviving packets, including the slow skin and the dense core.

    Only the first sample per packet is its point of contact. Satellites cover
    its projected volume. The simulation already owns all their mass.
    """
    left = flow.tail_distance(time)
    if left >= 3. * flow.tip:
        return base
    n = w.pn
    if not n:
        return Grains(np.empty(0, dtype=np.int64), *(np.empty(0) for _ in range(5)))
    if _perf_native is not None:
        got = _perf_native.tail_packet(w, base, left, flow, scale, grain_scale, seed)
        if got is not None:
            return Grains(*got)

    half = flow.half
    birth = w.pbt[:n]
    material = flow.tail_distance(birth)
    core = w.pquiet[:n] == 2.
    outlet = 2. * w._neck_y - w._taper["y_bot"]
    depth = (outlet - w.py[:n]) / scale
    lateral = (w.px[:n] - w._cx) / scale
    # Reference coordinates. Divide the volume by a typical chord and the
    # projected grain footprint. The population stays fixed for a given birth.
    volume = w.pmass[:n] * (4. * REFERENCE_RADIUS**3 / 3.)
    area = np.clip(material / flow.tip, 0., 1.)
    pitch = (1. + .90 * (1. - area)) * half * grain_scale**2
    count = np.maximum(1, np.ceil(volume / pitch).astype(np.int64))
    parent = np.repeat(np.arange(n), count)
    rank = np.arange(len(parent)) - np.repeat(np.cumsum(count) - count, count)
    primary = rank == 0
    # Identity does not depend on the live array index or the current frame.
    key = np.rint(birth * 1.e6).astype(np.int64) * 2 + core
    serial = key[parent] * 16384 + rank
    ids = ((serial & (BLOCK-1))*5381 + (key[parent] & (BLOCK-1))*1367
           + (int(seed) & (BLOCK-1))) & (BLOCK-1)
    mat = _birth_material()
    occupied = area[parent]
    # Do not fill an arbitrary rectangle or put an entire row at the lip.
    thickness = volume[parent] / (half**2 * np.maximum(.08, occupied))
    span = np.minimum(.8 * material[parent], np.minimum(8., .75 * thickness + .6))
    dy = (2. * mat[0][ids] - 1.) * span
    z = depth[parent] + np.where(primary, 0., np.maximum(-.85 * depth[parent], dy))
    width = half * stream_core_width_ratio(z) * np.sqrt(.18 + .82 * occupied)
    x = np.where(primary, lateral[parent], width * mat[1][ids] + .10 * lateral[parent])
    radius = mat[4][ids] * grain_scale
    tone = mat[3][ids]
    if left > flow.tip and base is not None and len(base.x):
        # Exchange the densely overlapped interior while the ribbon still
        # covers the mouth. Surviving representatives keep their own motion.
        mix = (left / flow.tip - 1.) * .5
        keep = mat[8][ids] >= mix
        stay = mat[0][base.serial & (BLOCK-1)] < mix
        def combine(previous, new):
            return np.concatenate((previous[stay], new[keep]))
        return Grains(combine(base.serial, serial), combine(base.x, x),
                      combine(base.depth, z), combine(base.radius, radius),
                      combine(base.tone, tone), combine(base.stretch, np.ones(len(z))))
    return Grains(serial, x, z, radius, tone, np.ones_like(z))


def _ribbon_profile(time, end, half, gap, grain_scale, deepest, first_exit, opening_seed, flow=None):
    """Compute the seamless lip-joined granular core backing ribbon."""
    if flow is not None and _perf_native is not None:
        got = _perf_native.ribbon_profile(
            time, end, half, grain_scale, deepest, first_exit, opening_seed, flow)
        if got is not None:
            return got
    if time <= first_exit or half <= 2.2 * grain_scale:
        return None
    transit = flow.base if flow is not None else hourglass_transit(end, half)
    t_scale = time_scale_for_duration(end)
    arch_span = _arch_span(end, transit)

    dt_open = max(0.0, time - first_exit)
    # Center median grain depth (fastest +jitter pioneer grains run naturally ahead
    # by ~5-7%, so the ribbon never protrudes beyond the discrete grain front).
    ribbon_nose = transit.depth_at(dt_open)
    if ribbon_nose <= 1.0 * grain_scale:
        return None

    from volume_transport import volume, volume_flow
    if flow is None:
        flow = volume_flow(end, half)
    end = flow.end
    tail_depth = flow.free_depth(max(0., time - end))

    # Start slightly inside the packed lip (-1.8) so there is zero gap at the neck seam.
    z_top = -1.8 * grain_scale if time <= end else max(0.0, tail_depth)
    z_bot = min(float(deepest) + 1.5 * grain_scale, ribbon_nose)
    if z_bot - z_top <= 1.0 * grain_scale:
        return None

    zs = np.linspace(z_top, z_bot, RIBBON_ROWS, dtype=np.float64)
    pos_z = np.maximum(0.0, zs)
    w_core = stream_core_width_ratio(pos_z)

    flight_ages = transit.age_at(pos_z)
    seed_shift = int(opening_seed or 0) * 6364136223846793005 & (BLOCK - 1)
    wave_width, wave_sway = _birth_material()[9:11]
    rel_env = 1.0 - np.exp(-pos_z / max(8.0, 1.4 * half))
    # The overlapping edge grains travel a little slower than the centre.
    # Trace their typical lane back to the lip to keep the density change with them.
    edge_births = time - flight_ages / transit.lane_factor(0.8, 0.)
    w_fluct, sway_fluct = _cohort_waves(edge_births * t_scale * EDGE_KNOTS_PER_SECOND + (seed_shift & 63), wave_width, wave_sway)

    # Exact physical arrival envelope r_env(z, t) matching sample_grains() arch_delay
    # and lane_factor(r) = 1 - 0.14*r^2: guarantees the ribbon NEVER extends wider
    # than the actual arrived outer discrete grains (zero bald sausage tip!).
    lag_budget = np.maximum(1e-6, 0.72 * arch_span + 0.1628 * flight_ages)
    r_env = np.sqrt(np.clip((dt_open - flight_ages) / lag_budget, 0.0, 1.0))

    # Integrate the trailing section in the same swept volume as the core.
    remaining = flow.tail_distance(time) + volume(pos_z)
    tail_rem = np.clip(remaining / flow.tip, 0., 1.)
    r_tail = np.sqrt(tail_rem)
    lip_t = np.clip(pos_z / max(10.0, 2.0 * half), 0.0, 1.0)
    base_half = half * (1.0 - lip_t) + max(0.65 * grain_scale, half - 0.32 * grain_scale) * lip_t
    packet_half = base_half * w_core * r_tail
    variation = EDGE_WIDTH_VARIATION * rel_env * r_env * r_tail
    radii = packet_half * (1.0 + variation * w_fluct)
    centers = packet_half * variation * sway_fluct

    # Taper ribbon strictly inside the arrived discrete-grain envelope and dissolve
    # grain-by-grain near the pointed spearhead tip where discrete grains take over.
    fade = np.ones_like(zs)
    if ribbon_nose < deepest + 2.2 * half + 64.0:
        radii = radii * (0.12 + 0.88 * r_env)
        u_tip = np.clip((r_env - 0.12) / 0.50, 0.0, 1.0)
        fade *= u_tip * u_tip * (3.0 - 2.0 * u_tip)
    # Break the packing from the trailing edge, leaving individual grains.
    dense = np.clip((remaining / flow.tip - .15) / .92, 0., 1.)
    fade *= dense*dense*(3.-2.*dense)
    if time > end:
        travel = min(1., tail_depth / max(4.*grain_scale, .36*half))
        ahead = np.clip((pos_z-tail_depth) / (2.5*half), 0., 1.)
        radii *= 1. - travel*travel*(3.-2.*travel)*(1.-ahead**2)
    thin_fade = min(1.0, max(0.0, (half / max(0.5, grain_scale) - 2.0) / 3.0))
    fade *= thin_fade

    # Carry the core mottling down with the grains. Retain part of the spatial
    # pitch so deep cells do not stretch into long streaks.
    cell_pitch = 3.2 * max(0.65, grain_scale)
    t_eff = max(0.0, float(time)) * t_scale
    ramp = 0.40
    steady_v = 108.0
    scroll_z = steady_v * t_eff - (steady_v - STREAM_RELEASE_SPEED) * ramp * (1.0 - math.exp(-t_eff / ramp))
    material_depth = .40 * pos_z + .60 * steady_v * t_scale * flight_ages
    tex_v = (material_depth - scroll_z) / cell_pitch
    lip_u = np.clip(pos_z / max(14.0, 2.4 * half), 0.0, 1.0)
    return zs, centers, radii, fade, tex_v, lip_u


RIBBON_VERTEX_SHADER = """
#ifdef GL_ES
precision highp float;
#endif
attribute vec4 vPosition;   // x, y, local_u (-1..1), tex_v
attribute vec3 vTexCoords0; // fade, lip_u (0 at lip -> 1 downstream), surface_y
varying vec4 frag_color;
varying vec2 tex_coord0;
uniform mat4 modelview_mat;
uniform mat4 projection_mat;
varying vec2 v_uv;
varying vec3 v_meta;
varying float v_py;
void main(void) {
    frag_color = vec4(1.0);
    tex_coord0 = vec2(0.0);
    v_uv = vPosition.zw;
    v_meta = vTexCoords0;
    v_py = vPosition.y;
    gl_Position = projection_mat * modelview_mat * vec4(vPosition.xy, 0.0, 1.0);
}
"""

RIBBON_FRAGMENT_SHADER = """
$HEADER$
uniform vec3 pigment;
uniform float seed_offset;
uniform float half_cells;
varying vec2 v_uv;
varying vec3 v_meta;
varying float v_py;

float hash21(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

void main(void) {
    if (v_py < v_meta.z) discard;
    float u = abs(v_uv.x);
    if (u >= 1.0 || v_meta.x <= 0.002) discard;

    // Crisp cellular sand-grain mottle (matches discrete grain palette & scale,
    // never looks like a blurry dark yarn core!).
    vec2 cell_p = vec2(v_uv.x * half_cells + seed_offset, v_uv.y);
    vec2 cell_id = floor(cell_p);
    vec2 cell_f = fract(cell_p) - 0.5;
    float h1 = hash21(cell_id);
    float h2 = hash21(cell_id + vec2(19.7, 47.3));

    // Right at the lip (lip_u == 0) fill up to u = 0.99 with full opacity so
    // there is ZERO horizontal seam below the packed neck; downstream add
    // cellular grain-edge roughness so the core merges seamlessly into outer grains.
    float inner_edge = mix(0.88, 0.46, v_meta.y);
    float outer_edge = mix(0.99, 0.90, v_meta.y);
    float u_edge = u + (h1 - 0.5) * 0.18 * v_meta.y;
    float radial_alpha = 1.0 - smoothstep(inner_edge, outer_edge, u_edge);
    // Grain-by-grain dissolve at the opening nose & draining tail (no blurry fog tip).
    float cell_fade = v_meta.x >= 0.995
        ? 1.0
        : smoothstep(0.0, 1.0, (v_meta.x * 1.24 - 0.36 * h1) / 0.82);
    float alpha = radial_alpha * cell_fade;
    if (alpha <= 0.004) discard;

    float tone = (h1 + h2 - 1.0) * 0.95;
    float relief = 0.10 * clamp(dot(cell_f, vec2(-0.5, 0.7)), -0.6, 0.6);
    vec3 rgb = clamp(pigment + (tone + relief) * vec3(18.0, 20.0, 16.5) / 255.0, 0.0, 1.0);
    gl_FragColor = vec4(rgb, alpha);
}
"""


GRAIN_VERTEX_SHADER = """
#ifdef GL_ES
precision highp float;
#endif
attribute vec4 vPosition;   // x, y, local_dx (-1..1), local_dy (-1..1)
attribute vec3 vTexCoords0; // tone (-1..1), surface_y, depth_ref
varying vec4 frag_color;
varying vec2 tex_coord0;
uniform mat4 modelview_mat;
uniform mat4 projection_mat;
varying vec2 v_local;
varying vec3 v_grain;
varying float v_py;
void main(void) {
    frag_color = vec4(1.0);
    tex_coord0 = vec2(0.0);
    v_local = vPosition.zw;
    v_grain = vTexCoords0;
    v_py = vPosition.y;
    gl_Position = projection_mat * modelview_mat * vec4(vPosition.xy, 0.0, 1.0);
}
"""

GRAIN_FRAGMENT_SHADER = """
$HEADER$
uniform vec3 pigment;
varying vec2 v_local;
varying vec3 v_grain;
varying float v_py;
void main(void) {
    if (v_py < v_grain.y) discard;
    float r = length(v_local);
    if (r >= 1.0) discard;
    float alpha = 1.0 - smoothstep(0.38, 1.0, r);
    float facet = 0.15 * clamp(dot(v_local, vec2(-0.45, 0.65)), -1.0, 1.0);
    float tone = clamp(v_grain.x + facet, -1.12, 1.12);
    vec3 rgb = clamp(pigment + tone * vec3(20.0, 22.0, 18.0) / 255.0, 0.0, 1.0);
    gl_FragColor = vec4(rgb, alpha * 0.96);
}
"""


class StreamArea:
    def __init__(self, widget):
        scale = widget._R_inner / REFERENCE_RADIUS
        outlet = 2.0 * widget._neck_y - widget._taper["y_bot"]
        mouth = widget._taper["t_in"]
        extent = mouth * 1.85 + 14.0 * scale
        left = math.floor(widget._cx - extent)
        bottom = math.floor(widget._lower_sand_bot - 2.0 * scale)
        size = (
            max(16, math.ceil(widget._cx + extent) - left),
            max(16, math.ceil(outlet + 8.0 * scale) - bottom),
        )
        self.surface_x = np.arange(left, left + size[0] + 1, dtype=np.float64)
        dx = self.surface_x - widget._cx
        radius = getattr(widget, "_lower_radius", widget._R_inner)
        self.bowl = widget._lower_y_c - np.sqrt(np.maximum(0.0, radius**2 - dx**2))
        self.origin = (left, bottom)
        self.size = size
        self.jet = (widget._cx, outlet, scale, mouth / scale)


def _native_splashes_available():
    """Bind optional CPU kernels before first impact, independently of GL."""
    try:
        import splash_native
        return splash_native.functions() is not None
    except (ImportError, OSError, AttributeError, TypeError, ValueError):
        return False


class HybridStream(StreamArea):
    """Single-pass hybrid renderer: 1 seamless granular core ribbon + 1 persistent grain batch."""

    chunk = 4096

    def __init__(self, widget):
        from kivy.graphics import Color, InstructionGroup, Mesh, RenderContext

        super().__init__(widget)
        self.native_splashes = _native_splashes_available()
        self.context = InstructionGroup()

        self.ribbon_ctx = RenderContext(use_parent_projection=True, use_parent_modelview=True)
        self.ribbon_ctx.shader.vs = RIBBON_VERTEX_SHADER
        self.ribbon_ctx.shader.fs = RIBBON_FRAGMENT_SHADER
        if not self.ribbon_ctx.shader.success:
            raise RuntimeError("B13 core ribbon shader could not compile")

        self.ribbon_buf = np.zeros((RIBBON_ROWS, 2, 7), dtype=np.float32)
        self.ribbon_mv = memoryview(self.ribbon_buf.ravel())
        r_idx = []
        for r in range(RIBBON_ROWS - 1):
            b = 2 * r
            r_idx.extend((b, b + 1, b + 3, b, b + 3, b + 2))
        self.ribbon_indices = np.array(r_idx, dtype=np.uint16)
        with self.ribbon_ctx:
            Color(1.0, 1.0, 1.0, 1.0)
            self.ribbon_mesh = Mesh(
                vertices=self.ribbon_mv,
                indices=[],
                mode="triangles",
                fmt=[(b"vPosition", 4, "float"), (b"vTexCoords0", 3, "float")],
            )
        self.ribbon_active = False

        self.grain_ctx = RenderContext(use_parent_projection=True, use_parent_modelview=True)
        self.grain_ctx.shader.vs = GRAIN_VERTEX_SHADER
        self.grain_ctx.shader.fs = GRAIN_FRAGMENT_SHADER
        if not self.grain_ctx.shader.success:
            raise RuntimeError("B13 grain sprite shader could not compile")

        self.indices = (
            4 * np.arange(self.chunk, dtype=np.uint16)[:, None]
            + np.array([0, 1, 2, 0, 2, 3], dtype=np.uint16)
        ).ravel()
        self.batches = []
        self._add_batch()

        self.context.add(self.ribbon_ctx)
        self.context.add(self.grain_ctx)

    def _add_batch(self):
        from kivy.graphics import Color, Mesh

        buf = np.zeros((self.chunk, 4, 7), dtype=np.float32)
        mv = memoryview(buf.ravel())
        with self.grain_ctx:
            Color(1.0, 1.0, 1.0, 1.0)
            mesh = Mesh(
                vertices=mv,
                indices=[],
                mode="triangles",
                fmt=[(b"vPosition", 4, "float"), (b"vTexCoords0", 3, "float")],
            )
        self.batches.append((mesh, buf, mv))

    def update(self, grains, surface_y, pigment, gap, ribbon_data=None, seed_offset=0.0, grain_scale=1.0):
        cx, outlet, scale, mouth_half = self.jet
        self.ribbon_ctx["pigment"] = pigment
        self.ribbon_ctx["seed_offset"] = float(seed_offset)
        self.ribbon_ctx["half_cells"] = float(max(3.0, mouth_half / (1.85 * max(0.6, grain_scale))))
        self.grain_ctx["pigment"] = pigment

        if ribbon_data is not None:
            zs, centers, radii, fade, tex_v, lip_u = ribbon_data
            py = (outlet - scale * zs).astype(np.float32)
            lx = (cx + scale * (centers - radii)).astype(np.float32)
            rx = (cx + scale * (centers + radii)).astype(np.float32)
            sl = np.interp(lx, self.surface_x, surface_y).astype(np.float32)
            sr = np.interp(rx, self.surface_x, surface_y).astype(np.float32)
            rb = self.ribbon_buf
            rb[:, 0, 0] = lx
            rb[:, 0, 1] = py
            rb[:, 0, 2] = -1.0
            rb[:, 0, 3] = tex_v
            rb[:, 0, 4] = fade
            rb[:, 0, 5] = lip_u
            rb[:, 0, 6] = sl

            rb[:, 1, 0] = rx
            rb[:, 1, 1] = py
            rb[:, 1, 2] = 1.0
            rb[:, 1, 3] = tex_v
            rb[:, 1, 4] = fade
            rb[:, 1, 5] = lip_u
            rb[:, 1, 6] = sr

            self.ribbon_mesh.vertices = self.ribbon_mv
            if not self.ribbon_active:
                self.ribbon_mesh.indices = self.ribbon_indices
                self.ribbon_active = True
        elif self.ribbon_active:
            self.ribbon_mesh.indices = []
            self.ribbon_active = False

        count = len(grains.x)
        while count > self.chunk * len(self.batches):
            self._add_batch()

        for i, (mesh, buf, mv) in enumerate(self.batches):
            first = self.chunk * i
            n = min(self.chunk, max(0, count - first))
            if n == 0:
                if len(mesh.indices):
                    mesh.indices = []
                continue
            block = slice(first, first + n)
            v = buf[:n]
            rx_half = np.maximum(1.05, scale * (grains.radius[block] + 0.45)).astype(np.float32)
            st = 1.0 if grains.stretch is None else grains.stretch[block]
            ry_half = (rx_half * st).astype(np.float32)
            px = (cx + scale * grains.x[block]).astype(np.float32)
            py = (outlet - scale * grains.depth[block]).astype(np.float32)
            surf = np.interp(px, self.surface_x, surface_y).astype(np.float32)

            left = px - rx_half
            right = px + rx_half
            bottom = py - ry_half
            top = py + ry_half

            v[:, 0, 0] = left
            v[:, 0, 1] = bottom
            v[:, 0, 2] = -1.0
            v[:, 0, 3] = -1.0

            v[:, 1, 0] = right
            v[:, 1, 1] = bottom
            v[:, 1, 2] = 1.0
            v[:, 1, 3] = -1.0

            v[:, 2, 0] = right
            v[:, 2, 1] = top
            v[:, 2, 2] = 1.0
            v[:, 2, 3] = 1.0

            v[:, 3, 0] = left
            v[:, 3, 1] = top
            v[:, 3, 2] = -1.0
            v[:, 3, 3] = 1.0

            v[:, :, 4] = grains.tone[block, None]
            v[:, :, 5] = surf[:, None]
            v[:, :, 6] = grains.depth[block, None]

            mesh.vertices = mv[:n * 4 * 7]
            if len(mesh.indices) != n * 6:
                mesh.indices = self.indices[: n * 6]

    def clear(self):
        if self.ribbon_active:
            self.ribbon_mesh.indices = []
            self.ribbon_active = False
        for mesh, _, _ in self.batches:
            if len(mesh.indices):
                mesh.indices = []


def grid_geometry(slots, ribbon):
    if slots <= 0 or slots > 4096 or (ribbon and slots % 2):
        raise ValueError('invalid fixed grid capacity')
    corners = 1 if ribbon else 4
    vertices = np.zeros((slots, corners, 4), np.float32)
    vertices[:, :, 2] = np.arange(slots)[:, None]
    if ribbon:
        offsets, step = (0, 1, 3, 0, 3, 2), 2
    else:
        vertices[:, :, 3] = [0, 1, 2, 3]
        offsets, step = (0, 1, 2, 0, 2, 3), 4
    indices = (np.arange(0, slots*corners - (2 if ribbon else 0), step,
                         dtype=np.uint16)[:, None] + np.array(offsets, np.uint16))
    return vertices.ravel(), indices.ravel()


_GRID_COMMON = """
$HEADER$
uniform sampler2D packet;
uniform float row_step;
uniform float live_count;
varying float v_py;

float read_word(vec2 uv, float offset) {
    vec4 b = floor(texture2D(packet, uv + vec2(offset / 1024.0, 0.0)) * 255.0 + 0.5);
    float exponent = mod(b.a, 128.0) * 2.0 + floor(b.b / 128.0);
    if (exponent == 0.0) return 0.0;
    float fraction = b.r + b.g * 256.0 + mod(b.b, 128.0) * 65536.0;
    float direction = b.a >= 128.0 ? -1.0 : 1.0;
    return direction * (1.0 + fraction / 8388608.0) * exp2(exponent - 127.0);
}
"""
_GRID_BEGIN = """
void main(void) {
    frag_color = vec4(1.0);
    tex_coord0 = vec2(0.0);
    float slot = vTexCoords0.x;
    if (slot >= live_count) {
        gl_Position = vec4(-2.0, -2.0, 0.0, 1.0);
        return;
    }
    vec2 uv = vec2((mod(slot,128.0) * 8.0 + 0.5) / 1024.0,
                   (floor(slot/128.0) + 0.5) * row_step);
"""
_GRID_END = """
    v_py = xy.y;
    gl_Position = projection_mat * modelview_mat * vec4(xy + vPosition, 0.0, 1.0);
}
"""
_GRID_GRAIN = _GRID_COMMON + """
varying vec2 v_local;
varying vec3 v_grain;
""" + _GRID_BEGIN + """
    float sel = vTexCoords0.y;
    float right = (sel == 1.0 || sel == 2.0) ? 2.0 : 0.0;
    float top = sel >= 2.0 ? 2.0 : 0.0;
    vec2 xy = vec2(read_word(uv, right), read_word(uv, top + 1.0));
    v_local = vec2(right - 1.0, top - 1.0);
    v_grain = vec3(read_word(uv,4.0), read_word(uv,5.0), read_word(uv,6.0));
""" + _GRID_END
_GRID_RIBBON = _GRID_COMMON + """
varying vec2 v_uv;
varying vec3 v_meta;
""" + _GRID_BEGIN + """
    vec2 xy = vec2(read_word(uv,0.0), read_word(uv,1.0));
    v_uv = vec2(read_word(uv,2.0), read_word(uv,3.0));
    v_meta = vec3(read_word(uv,4.0), read_word(uv,5.0), read_word(uv,6.0));
""" + _GRID_END


# Keep the fixed mesh and RGBA8 float encoding. Vertex samplers use separate
# texture units for the original fallback packet, surface and birth records.
def _grid_reader(name, sampler):
    decoder = _GRID_COMMON[_GRID_COMMON.index("float read_word"):]
    return decoder.replace("read_word", name).replace("texture2D(packet", "texture2D(" + sampler)


_GPU_GRAIN = _GRID_COMMON + """
uniform sampler2D bed;
uniform vec2 basis;
uniform sampler2D births;
uniform vec4 flight;
uniform vec4 glass;
uniform vec4 movement;
uniform float origin;
varying vec2 v_local;
varying vec3 v_grain;
""" + _grid_reader("bed_word", "bed") + _grid_reader("born_word", "births") + """
float bed_at(float px) {
    float k = clamp(px-basis.x,0.,basis.y);
    float a = min(floor(k),basis.y-1.);
    vec2 uv0 = vec2((a+.5)/1024.,.5);
    float l = bed_word(uv0,0.);
    return l+(bed_word(uv0,1.)-l)*(k-a);
}
""" + _GRID_BEGIN + """
    if (origin >= 0.) {
        float order = mod(slot+origin,8192.);
        vec2 q = vec2((mod(order,64.)*16.+.5)/1024., (floor(order/64.)+.5)/128.);
        float born = born_word(q,0.);
        float age = flight.x - slot*flight.y - born;
        float ta = age*born_word(q,2.);
        float z = ta*(flight.z+0.5*flight.w*ta);
        if (age<0. || z>movement.x) {
            gl_Position=vec4(-2.,-2.,0.,1.);
            return;
        }
        float h = glass.w;
        float gs = movement.y;
        float narrow = born_word(q,3.);
        float wave = born_word(q,4.);
        float lane = born_word(q,1.) + born_word(q,5.)*exp(-z/max(12.,2.6*h));
        float env = 1. - exp(-z/max(8.,1.4*h));
        float shoulder = abs(lane)*(1.-.60*lane*lane);
        float core=.64+.36*pow(88./sqrt(7744.+760.*z),.58);
        float halfw=max(.65*gs,h-.32*gs)*core*narrow;
        lane += .92*env*lane*(1.-abs(lane))*wave;
        float x=lane*halfw*(1.+.52*env*shoulder*wave);
        float spread=1.-exp(-z/(2.*h+26.));
        float span=(.088*h+1.65*gs)*spread*narrow*(1.-.9*wave);
        x+=born_word(q,6.)*span+born_word(q,7.)*(.42*gs*spread*narrow);
        float stretch=clamp(1.+.00065*((flight.z+flight.w*ta)/movement.z-15.),1.,1.32);
        float rx=max(1.05,glass.z*(born_word(q,8.)*gs+.45));
        float px=glass.x+glass.z*x;
        float py=glass.y-glass.z*z;
        float corner=vTexCoords0.y;
        v_local=vec2((corner==1.||corner==2.)?1.:-1.,corner>=2.?1.:-1.);
        vec2 pos=vec2(px,py)+v_local*vec2(rx,rx*stretch);
        v_py=pos.y;
        v_grain=vec3(born_word(q,9.),bed_at(px),z);
        gl_Position=projection_mat*modelview_mat*vec4(pos+vPosition,0.,1.);
        return;
    }
    // During the tail, use precisely the CPU packet layout of the fixed grid.
    float sel = vTexCoords0.y;
    float right = (sel == 1.0 || sel == 2.0) ? 2.0 : 0.0;
    float top = sel >= 2.0 ? 2.0 : 0.0;
    vec2 xy = vec2(read_word(uv, right), read_word(uv, top + 1.0));
    v_local = vec2(right - 1.0, top - 1.0);
    v_grain = vec3(read_word(uv,4.0), read_word(uv,5.0), read_word(uv,6.0));
""" + _GRID_END


class _BirthRange(NamedTuple):
    first: int
    last: int
    time: float
    rate: float
    v0: float
    gravity: float
    limit: float
    scale: float
    speed: float


class _GpuPackets:
    """Keep birth data in serial order across frames, including ring wrap."""

    capacity = 8192
    row_size = 64

    def __init__(self, surface_x):
        from kivy.graphics.texture import Texture

        self.n = len(surface_x)
        if not 2 <= self.n <= 1024:
            raise ValueError("Unsupported surface width")
        self.basis = (float(surface_x[0]), float(self.n - 1))
        self.row = np.zeros(1024, dtype='<f4')
        self.table = np.zeros((self.capacity, 16), dtype='<f4')
        self.row_bytes = self.row.view(np.uint8).ravel()
        self._height_bytes = self.row_bytes[:self.n * 4]
        self.table_bytes = self.table.view(np.uint8).ravel()
        self.height = Texture.create(size=(1024, 1), colorfmt='rgba')
        self.birth = Texture.create(size=(1024, self.capacity // self.row_size), colorfmt='rgba')
        for texture in (self.height, self.birth):
            texture.mag_filter = texture.min_filter = 'nearest'
            texture.add_reload_observer(self.reload)
            self.reload(texture)
        self.key = None
        self.start = self.stop = 0
        self._rate_key = None
        self._arch_key = None
        self._key_end = None
        self._key_tr = None
        self._key_rate = None
        self._key_shift = None
        self._prep_st = None

    def reload(self, texture):
        data = self.row_bytes if texture is self.height else self.table_bytes
        texture.blit_buffer(data, colorfmt='rgba', bufferfmt='ubyte')

    def bind(self, ctx):
        from kivy.graphics import BindTexture

        ctx['bed'] = 2
        ctx['basis'] = self.basis
        ctx['births'] = 3
        ctx['origin'] = -1.
        ctx['flight'] = ctx['glass'] = (0., 0., 0., 0.)
        ctx['movement'] = (0., 0., 1., 0.)
        with ctx:
            BindTexture(texture=self.height, index=2)
            BindTexture(texture=self.birth, index=3)

    def prepare(self, t, end, half, scale, deep, floor, seed, flow):
        # Packing and the final handoff follow the original CPU path.
        tr = flow.base
        if t <= 0. or t >= min(flow.tip_start, tr.packing_start):
            return None
        st = self._prep_st
        if (st is None or st[0] != end or st[1] is not tr or st[2] != scale
                or st[3] != half or st[4] != floor or st[5] != seed):
            floor_key = max(20., float(floor))
            rate_key = (end, half, floor_key, scale)
            if (self._rate_key is None or self._rate_key != rate_key
                    or self._rate_tr is not tr):
                self._rate_key = rate_key
                self._rate_tr = tr
                self._rate = _target_grain_rate(end, half, floor_key, scale, tr)
            if self._arch_key != end or self._arch_tr is not tr:
                self._arch_key = end
                self._arch_tr = tr
                self._arch = _arch_span(end, tr)
            lane_f = getattr(self, "_lane_factor_base", None)
            if lane_f is None or getattr(self, "_lane_tr", None) is not tr:
                lane_f = self._lane_factor_base = max(.25, tr.lane_factor(1., -1.))
                self._lane_tr = tr
            ts = getattr(self, "_time_scale_end", None)
            if ts is None or ts[0] != end:
                ts = self._time_scale_end = (end, float(time_scale_for_duration(end)))
            shift = int(seed)*6364136223846793005 & (BLOCK-1)
            st = self._prep_st = (end, tr, scale, half, floor, seed, self._rate,
                                  self._arch, lane_f, ts[1], shift,
                                  float(tr.v0), float(tr.gravity))
        rate, arch, lane_f, tscale = st[6], st[7], st[8], st[9]
        shift, v0, gravity = st[10], st[11], st[12]
        limit = max(0., deep) + 2.*scale
        span = tr.age_at(limit + 8.*scale) / lane_f + arch + .03
        low = t - span
        if low < 0.:
            low = 0.
        first = math.floor(low*rate) - 2
        if first < 0:
            first = 0
        last = math.ceil(t*rate) + 2
        rs = self.row_size
        begin = first // rs * rs
        stop = (last + rs - 1) // rs * rs
        if stop - begin > self.capacity or first >= last:
            return None
        if (end != self._key_end or tr is not self._key_tr
                or rate != self._key_rate or shift != self._key_shift
                or begin < self.start or begin > self.stop):
            self._key_end = end
            self._key_tr = tr
            self._key_rate = rate
            self._key_shift = shift
            self.stop = begin
        self.start = begin
        if self.stop < stop:
            # Prefetch whole rows without overwriting the oldest live record.
            new_stop = begin + self.capacity
            cand = self.stop + 256
            if stop > cand:
                cand = stop
            if new_stop > cand:
                new_stop = cand
            self._fill(_birth_window(end, tr, rate, shift, 0.), new_stop)
        return _BirthRange(first, last, t, rate, v0, gravity, float(limit),
                           float(scale), tscale)

    def _fill(self, window, stop):
        while self.stop < stop:
            offset = self.stop % self.capacity
            count = min(self.capacity-offset, stop-self.stop)
            data = self.table[offset:offset+count]
            window.store(self.stop, self.stop+count, data)
            self.birth.blit_buffer(data.view(np.uint8).ravel(), colorfmt='rgba', bufferfmt='ubyte',
                                   size=(1024, count//self.row_size), pos=(0, offset//self.row_size))
            self.stop += count

    def emit(self, stream, packet, surface_y, pigment):
        nrow = self.n
        self.row[:nrow] = surface_y
        self.height.blit_buffer(self._height_bytes, size=(nrow, 1),
                                colorfmt='rgba', bufferfmt='ubyte')
        batches = stream.batches
        chunk = stream.chunk
        need = packet.last - packet.first
        while need > len(batches) * chunk:
            stream._add_batch()
            batches = stream.batches
        inv_rate = float(1. / packet.rate)
        ptime = float(packet.time)
        v0 = packet.v0
        gravity = packet.gravity
        glass = getattr(stream, "_b13_glass", None)
        if glass is None:
            glass = stream._b13_glass = tuple(float(v) for v in stream.jet)
        movement = (packet.limit, packet.scale, packet.speed, 0.)
        first = packet.first
        last = packet.last
        cap = self.capacity
        for i, batch in enumerate(batches):
            base = first + i * chunk
            n = last - base
            if n > chunk:
                n = chunk
            elif n < 0:
                n = 0
            if n:
                origin = float(base % cap)
                flight0 = (float(ptime - base / packet.rate), inv_rate, v0, gravity)
                ctx = batch.ctx
                if batch._em_origin != origin:
                    ctx['origin'] = origin
                    batch._em_origin = origin
                if batch._em_flight != flight0:
                    ctx['flight'] = flight0
                    batch._em_flight = flight0
                if batch._em_glass != glass:
                    ctx['glass'] = glass
                    batch._em_glass = glass
                if batch._em_movement != movement:
                    ctx['movement'] = movement
                    batch._em_movement = movement
                if batch._em_pigment != pigment:
                    ctx['pigment'] = pigment
                    batch._em_pigment = pigment
                ctx.flag_update()
            if batch.count != n:
                batch.ctx['live_count'] = float(n)
                batch.count = n


class _FixedBatch:
    def __init__(self, slots, ribbon=False, gpu=None):
        from kivy.graphics import BindTexture, Mesh, RenderContext
        from kivy.graphics.texture import Texture

        self.count = 0
        self._emit_cache = {}
        self._publish_pigment = None
        self._em_origin = None
        self._em_flight = None
        self._em_glass = None
        self._em_movement = None
        self._em_pigment = None
        height = (slots + 127) // 128
        self.data = np.zeros((height * 128, 8), dtype='<f4')
        self.raw = self.data.view(np.uint8).ravel()
        self.texture = Texture.create(size=(1024, height), colorfmt='rgba')
        self.texture.mag_filter = self.texture.min_filter = 'nearest'
        self.texture.add_reload_observer(self.reload)
        self.reload(self.texture)
        self.ctx = ctx = RenderContext(use_parent_projection=True, use_parent_modelview=True)
        ctx.shader.vs = _GPU_GRAIN if gpu else (_GRID_RIBBON if ribbon else _GRID_GRAIN)
        ctx.shader.fs = (RIBBON_FRAGMENT_SHADER if ribbon else GRAIN_FRAGMENT_SHADER)
        if not ctx.shader.success:
            raise RuntimeError('Fixed grid shader unavailable')
        ctx['packet'] = 1
        ctx['row_step'] = 1.0 / height
        ctx['live_count'] = 0.
        ctx['pigment'] = (0., 0., 0.)
        if ribbon:
            ctx['seed_offset'] = 0.
            ctx['half_cells'] = 3.
        if gpu:
            gpu.bind(ctx)
        self.vertices, self.indices = grid_geometry(slots, ribbon)
        with ctx:
            BindTexture(texture=self.texture, index=1)
            self.mesh = Mesh(vertices=self.vertices, indices=self.indices, mode='triangles')

    def reload(self, texture):
        texture.blit_buffer(self.raw, colorfmt='rgba', bufferfmt='ubyte')

    def publish(self, n, pigment):
        if n:
            raw = self.raw
            if n <= 128:
                self.texture.blit_buffer(raw[:n * 32], size=(n * 8, 1),
                                         colorfmt='rgba', bufferfmt='ubyte')
            else:
                rows = (n + 127) // 128
                self.texture.blit_buffer(raw[:rows * 4096], size=(1024, rows),
                                         colorfmt='rgba', bufferfmt='ubyte')
            ctx = self.ctx
            if self._publish_pigment != pigment:
                ctx['pigment'] = pigment
                self._publish_pigment = pigment
            if self.count != n:
                ctx['live_count'] = float(n)
                self.count = n
            ctx.flag_update()
        elif self.count != n:
            self.ctx['live_count'] = float(n)
            self.count = n


class FixedGpuStream(HybridStream):
    """Static Kivy meshes with per-frame RGBA8 parameter textures."""

    chunk = 4096

    def __init__(self, widget):
        from kivy.graphics import InstructionGroup
        # Bypass HybridStream: no custom 4+3 vertex attributes on this path.
        StreamArea.__init__(self, widget)
        self.native_splashes = _native_splashes_available()
        self.context = InstructionGroup()
        self.gpu = _GpuPackets(self.surface_x) if isinstance(self, GpuGrainStream) else None
        self.ribbon = _FixedBatch(2 * RIBBON_ROWS, ribbon=True)
        self.grain_ctx = InstructionGroup()
        self.batches = []
        self._add_batch()
        if self.gpu is not None:
            # A short timer's birth window can span two 4096-slot batches.
            # Build both at stream setup so a mid-run batch never stalls a frame.
            self._add_batch()
        self.context.add(self.ribbon.ctx)
        self.context.add(self.grain_ctx)
        if _perf_native is not None:
            warm = getattr(_perf_native, "warm_stream_native", None)
            if warm is not None:
                try:
                    warm()
                except Exception:
                    pass

    def _add_batch(self):
        batch = _FixedBatch(self.chunk, gpu=self.gpu)
        self.batches.append(batch)
        self.grain_ctx.add(batch.ctx)

    def update(self, grains, surface_y, pigment, gap, ribbon_data=None,
               seed_offset=0., grain_scale=1.):
        cx, outlet, scale, mouth_half = self.jet
        if ribbon_data is None:
            self.ribbon.publish(0, pigment)
        else:
            z, centers, radii, fade, tex_v, lip = ribbon_data
            rkey = (seed_offset, float(max(3., mouth_half / (1.85 * max(.6, grain_scale)))))
            if getattr(self, "_ribbon_ctx_key", None) != rkey:
                self.ribbon.ctx['seed_offset'] = float(seed_offset)
                self.ribbon.ctx['half_cells'] = rkey[1]
                self._ribbon_ctx_key = rkey
            packed = False
            if _perf_native is not None:
                packed = _perf_native.ribbon_pack(
                    self, ribbon_data, cx, outlet, scale, surface_y)
            if not packed:
                r = self.ribbon.data[:2*len(z)].reshape(-1,2,8)
                r[:,:,1] = (outlet - scale*z)[:,None]
                r[:,:,3] = tex_v[:,None]
                r[:,:,4] = fade[:,None]
                r[:,:,5] = lip[:,None]
                for index, side in enumerate((-1.,1.)):
                    x = (cx + scale * (centers + side*radii)).astype(np.float32)
                    r[:,index,0] = x
                    r[:,index,2] = side
                    r[:,index,6] = np.interp(x, self.surface_x, surface_y)
            self.ribbon.publish(2*len(z), pigment)
        if isinstance(grains, _BirthRange):
            return self.gpu.emit(self, grains, surface_y, pigment)
        if self.gpu:
            for batch in self.batches:
                if batch._em_origin != -1.:
                    batch.ctx['origin'] = -1.
                    batch._em_origin = -1.
        count = len(grains.x)
        while count > len(self.batches)*self.chunk:
            self._add_batch()
        for i, batch in enumerate(self.batches):
            first = i*self.chunk
            n = max(0, min(self.chunk, count-first))
            if n:
                packed = False
                if _perf_native is not None:
                    packed = _perf_native.pack_grains(
                        batch, grains, first, n, cx, outlet, scale,
                        self.surface_x, surface_y)
                if not packed:
                    block = slice(first, first+n)
                    rx = np.maximum(1.05, scale*(grains.radius[block]+.45)).astype(np.float32)
                    st = 1. if grains.stretch is None else grains.stretch[block]
                    ry = (rx*st).astype(np.float32)
                    px = (cx + scale*grains.x[block]).astype(np.float32)
                    py = (outlet - scale*grains.depth[block]).astype(np.float32)
                    data = batch.data[:n]
                    data[:,0], data[:,1] = px-rx, py-ry
                    data[:,2], data[:,3] = px+rx, py+ry
                    data[:,4] = grains.tone[block]
                    data[:,5] = np.interp(px, self.surface_x, surface_y)
                    data[:,6] = grains.depth[block]
                batch.publish(n, pigment)
            elif batch.count:
                batch.publish(0, pigment)

    def clear(self):
        self.ribbon.publish(0, None)
        for batch in self.batches:
            batch.publish(0, None)


class GpuGrainStream(FixedGpuStream):
    """Opt-in vertex shader for free-falling grains on the fixed grid."""


class TextureStream(StreamArea):
    """Render the optical grain image via b13_raster for Adreno 840 safety."""

    def __init__(self, widget):
        from kivy.graphics import Color, InstructionGroup, PopState, PushState, Rectangle
        from kivy.graphics.texture import Texture
        from b13_raster import GrainImage

        super().__init__(widget)
        self.image = GrainImage(self.origin, self.size, self.jet)
        self.native_splashes = _native_splashes_available()
        self.source_count = 0
        self.has_image = False
        self.texture = Texture.create(size=self.size, colorfmt="rgba")
        self.deferred = self.pending = False
        self.texture.add_reload_observer(self.upload)
        self.upload(self.texture)
        self.context = InstructionGroup()
        self.context.add(PushState("color"))
        self.context.add(Color(1.0, 1.0, 1.0, 1.0))
        self.context.add(Rectangle(pos=self.origin, size=self.size, texture=self.texture))
        self.context.add(PopState("color"))
        self.parallel = self.image.enable_parallel()

    def prepare(self, seed, duration, floor, grain_scale):
        if self.parallel:
            from volume_transport import gentle_transit
            _, outlet, scale, half = self.jet
            transit = gentle_transit(duration, half)
            rate = _target_grain_rate(duration, half, max(20., (outlet-floor)/scale), grain_scale, transit)
            shift = int(seed) * 6364136223846793005 & (BLOCK - 1)
            _birth_window(duration, transit, rate, shift, 0.).read(0, 1)

    def close(self):
        self.image.close()
        self.parallel = self.deferred = self.pending = False

    def finish(self):
        self.deferred = False
        if self.pending:
            self.upload(self.texture)
            self.context.flag_update()

    def upload(self, texture):
        # Reload observers and the main canvas both use this barrier.
        if self.pending:
            self.image.finish()
            self.pending = False
        texture.blit_buffer(self.image.rgba.ravel(), colorfmt="rgba", bufferfmt="ubyte")

    def update(self, grains, surface_y, pigment, gap, ribbon_data=None, seed_offset=0.0, grain_scale=1.0):
        if not len(grains.x) and ribbon_data is None:
            self.clear()
            return
        if not self.parallel:
            # Keep the v3.71 synchronous sequence on the tablet. Upload the
            # current frame before returning, with no queue or deferred work.
            self.image.paint(grains, surface_y, pigment, gap)
            if ribbon_data is not None:
                self.image.add_core_behind_grains(ribbon_data, surface_y, pigment, seed_offset, grain_scale)
            self.upload(self.texture)
            self.source_count = len(grains.x)
            self.has_image = True
            self.context.flag_update()
            return
        args = grains, surface_y, pigment, gap, ribbon_data, seed_offset, grain_scale
        try:
            workers = self.image.render(*args)
        except Exception:
            # Complete this very frame synchronously if submission failed.
            logging.getLogger(__name__).exception("B13 worker failure, reverting to serial")
            self.close()
            workers = self.image.render(*args)
        self.source_count = len(grains.x)
        self.has_image = True
        self.pending = bool(workers)
        if not (self.pending and self.deferred):
            self.upload(self.texture)
            self.context.flag_update()

    def clear(self):
        if self.has_image:
            self.image.finish()
            self.image.rgba.fill(0)
            self.upload(self.texture)
            self.source_count = 0
            self.has_image = False
            self.context.flag_update()


StreamMesh = HybridStream


def stream_for_renderer(renderer=None):
    if isinstance(renderer, bytes):
        renderer = renderer.decode("ascii", "replace")
    name = "".join((renderer or "").lower().split()).replace("(tm)", "")
    return TextureStream if name == "adreno840" else HybridStream


def _fixed_grid_supported():
    from kivy.graphics.opengl import (
        GL_MAX_TEXTURE_SIZE, GL_MAX_VERTEX_TEXTURE_IMAGE_UNITS, glGetIntegerv,
    )
    return (glGetIntegerv(GL_MAX_VERTEX_TEXTURE_IMAGE_UNITS)[0] >= 1
            and glGetIntegerv(GL_MAX_TEXTURE_SIZE)[0] >= 1024)


def _gpu_grains_supported():
    from kivy.graphics.opengl import GL_MAX_VERTEX_TEXTURE_IMAGE_UNITS, glGetIntegerv
    return glGetIntegerv(GL_MAX_VERTEX_TEXTURE_IMAGE_UNITS)[0] >= 3


def _make_stream(widget, renderer):
    if getattr(widget, "use_fixed_grid", False):
        try:
            if not _fixed_grid_supported():
                raise RuntimeError("Fixed grid requires vertex texture sampling")
            if getattr(widget, "use_gpu_grains", False):
                try:
                    if not _gpu_grains_supported():
                        raise RuntimeError("GPU grains require three vertex samplers")
                    return GpuGrainStream(widget)
                except Exception:
                    widget.use_gpu_grains = False
                    widget.gpu_grains_unavailable = True
                    logging.getLogger(__name__).warning(
                        "GPU grains unavailable; using fixed grid", exc_info=True)
            return FixedGpuStream(widget)
        except Exception:
            # A failed grid setup must not force the custom mesh on Adreno 840.
            widget.use_gpu_grains = False
            widget.use_fixed_grid = False
            widget.grid_unavailable = True
            logging.getLogger(__name__).warning("Fixed mesh unavailable; using auto", exc_info=True)
    return stream_for_renderer(renderer)(widget)


class LineStream(StreamArea):
    """Emergency Kivy Line fallback if custom GLSL compilation fails."""

    stride = 2

    def __init__(self, widget):
        super().__init__(widget)
        self.pools = widget._stream_pools
        self.counts = widget._stream_counts

    def clear(self):
        for key, count in self.counts.items():
            for line in self.pools[key][2][:count]:
                line.points = []
            self.counts[key] = 0

    def update(self, grains, surface_y, pigment, gap, ribbon_data=None, seed_offset=0.0, grain_scale=1.0):
        from kivy.graphics import Line

        cx, lip, scale, _ = self.jet
        x = cx + scale * grains.x
        y = lip - scale * grains.depth
        floor = np.interp(x, self.surface_x, surface_y)
        width = np.maximum(1.0, scale * grains.radius)
        length = self.stride * np.pi * (scale * grains.radius) ** 2 / (2.0 * width)
        top = np.minimum(lip, y + 0.5 * length)
        bottom = np.maximum(floor, y - 0.5 * length)
        shades = np.clip(np.rint(5.0 + 2.0 * grains.tone).astype(int), 3, 7)
        for shade in range(3, 8):
            key = (shade, 1)
            group, _, pool = self.pools[key]
            ids = np.flatnonzero((shades == shade) & (top > bottom))
            for i, j in enumerate(ids):
                coords = (float(x[j]), float(bottom[j]), float(x[j]), float(top[j]))
                if i == len(pool):
                    line = Line(points=coords, width=float(width[j]), cap="none")
                    group.add(line)
                    pool.append(line)
                else:
                    pool[i].width = float(width[j])
                    pool[i].points = coords
            for line in pool[len(ids) : self.counts[key]]:
                line.points = []
            self.counts[key] = len(ids)


def install(widget_class):
    from short_grain_stream import mound_surface_at

    old_build, old_draw = widget_class._build_dynamic_canvas, widget_class._draw_stream

    def close_stream(w):
        stream = getattr(w, "_b13_mesh", None)
        if isinstance(stream, TextureStream):
            stream.close()

    def finish_stream(w, stream):
        try:
            stream.finish()
        except Exception:
            logging.getLogger(__name__).exception("B13 deferred upload failed")
            w._b13_draw_failed = True
            use_lines(w)
            old_draw(w)

    def _ensure_stream_pools(w):
        pools = getattr(w, "_stream_pools", None)
        if pools is None or pools:
            return
        from kivy.graphics import Color, InstructionGroup
        anchor = (getattr(w, "_flare_context", None)
                  or getattr(w, "_flare_group", None))
        pos = None
        if anchor is not None:
            try:
                pos = w.canvas.children.index(anchor)
            except ValueError:
                pos = None
        for index in list(range(len(w._color_table))) + [-1]:
            for size in (1, 2):
                group = InstructionGroup()
                color = Color(*(w._hilite_color if index < 0
                                else w._flow_table[index]))
                group.add(color)
                if pos is None:
                    w.canvas.add(group)
                else:
                    w.canvas.insert(pos, group)
                    pos += 1
                w._stream_pools[index, size] = (group, color, [])
        w._stream_buckets = {key: [] for key in w._stream_pools}
        w._stream_np = {}
        w._stream_np_only = False
        w._stream_counts = {key: 0 for key in w._stream_pools}

    def use_lines(w):
        if getattr(w, "use_fixed_grid", False):
            w.use_gpu_grains = False
            w.use_fixed_grid = False
            w.grid_unavailable = True
        close_stream(w)
        if w._b13_mesh is not None:
            w.canvas.remove(w._b13_mesh.context)
        w._b13_mesh = w._short_flow_context = None
        w._short_material_mode = None
        w._short_flow_state = {}
        _ensure_stream_pools(w)
        w._reserve_stream_lines()
        w.flow_renderer = "line_pool"

    def build(w):
        close_stream(w)
        w._b13_lines = None
        w._b13_lines_failed = False
        w._stream_batched = True
        w._stream_gpu_build = True
        try:
            old_build(w)
        finally:
            w._stream_batched = False
            w._stream_gpu_build = False
        w._b13_mesh = w._short_flow_context = None
        w._short_material_mode = None
        if getattr(w, "_b13_draw_failed", False):
            use_lines(w)
            return
        try:
            if os.environ.get("HG_FLOW_FORCE_FAIL"):
                raise RuntimeError("forced B13 fallback")
            from kivy.graphics.opengl import GL_RENDERER, glGetString

            stream = _make_stream(w, glGetString(GL_RENDERER))
            _birth_material()
            front = w._sand_flow_contexts[1] if w._sand_flow_contexts else w._splash_group
            w.canvas.insert(w.canvas.children.index(front), stream.context)
        except Exception as exc:
            use_lines(w)
            print("B13 unavailable, using Line: %s" % exc)
            return
        w._b13_mesh = stream
        w._short_flow_context = stream.context
        w._short_material_mode = "b13"
        w.flow_renderer = "b13_grains"

    def draw_grains(w, stream):
        radius = w._R_inner
        scale = radius / REFERENCE_RADIUS
        half = w._taper["t_in"] / scale
        outlet = 2.0 * w._neck_y - w._taper["y_bot"]
        gap = None
        time = w.elapsed + w._stream_settle_age
        end = w.duration
        grain_scale = getattr(w, "_b13_grain_scale", None)
        if grain_scale is None:
            game = sys.modules[widget_class.__module__]
            grain_scale = (game.SAND_MATERIAL_COARSE / 1.8) ** 0.5
            w._b13_grain_scale = grain_scale
        opened = w._sand_active and time > 0.0
        if not opened or (time >= end and not w.pn and time - end > 2.5):
            stream.clear()
            w._short_flow_state = dict(
                active=False,
                particles=w.pn,
                rendered_particles=0,
                material_mode="b13",
                pitch=scale * grain_scale,
                position_style="b13_hybrid",
            )
            return

        surface_x = stream.surface_x
        surface_y = None
        if _perf_native is not None:
            surface_y = _perf_native.surface_from_carve(
                stream, w._mound_carve._v, w._lower_sand_bot)
        if surface_y is None:
            surface_y = np.maximum(
                stream.bowl, mound_surface_at(surface_x, w._mound_carve._v, w._lower_sand_bot)
            )
            stream._native_surface_min = None
            _smin = None
        else:
            _smin = getattr(stream, "_native_surface_min", None)
        deepest = (outlet - (_smin if _smin is not None else surface_y.min())) / scale
        floor_depth = (outlet - w._lower_sand_bot) / scale
        seed = w._opening_seed or 0

        # Launch right from t=0 at the filled lip so visible first impact and
        # _fall_delay / mass-carrier impact are synchronized to the millisecond.
        if hasattr(w, "_outlet_flow"):
            flow = w._outlet_flow()
        else:
            from volume_transport import volume_flow
            flow = volume_flow(end, half)
        grains = None
        tail_active = (time >= flow.tip_start
                       and getattr(getattr(w, "pmass", None), "ndim", 0))
        tail_left = flow.tail_distance(time) if tail_active else None
        need_base = not (tail_active and tail_left < flow.tip)
        if need_base:
            gpu = getattr(stream, "gpu", None)
            if gpu is not None:
                grains = gpu.prepare(time, end, half, grain_scale, deepest,
                                     floor_depth, seed, flow)
            if grains is None:
                if gap is None:
                    gap = (outlet - w.get_mound_top_y()) / scale
                grains = sample_grains(
                    time,
                    end,
                    half,
                    gap,
                    grain_scale,
                    deepest,
                    getattr(stream, "stride", 1),
                    0.0,
                    opening_seed=seed,
                    first_exit=0.0,
                    floor_depth=floor_depth,
                    transit=flow.base,
                    cached=isinstance(stream, HybridStream) or getattr(stream, "parallel", False),
                )
        if tail_active:
            grains = _tail_packet_grains(w, grains, time, flow, scale, grain_scale, seed)
        ribbon = _ribbon_profile(
            time, end, half, 0.0 if gap is None else gap,
            grain_scale, deepest, 0.0, seed, flow
        )
        if time >= flow.end and not w.pn:
            ribbon = None
        gpu_range = isinstance(grains, _BirthRange)
        if not gpu_range and not len(grains.x) and ribbon is None:
            if hasattr(stream, "clear"):
                stream.clear()
            else:
                if gap is None:
                    gap = (outlet - w.get_mound_top_y()) / scale
                stream.update(grains, surface_y, (0.0, 0.0, 0.0), gap)
            w._short_flow_state = dict(
                active=False,
                particles=w.pn,
                rendered_particles=0,
                material_mode="b13",
                pitch=scale * grain_scale,
                position_style="b13_hybrid",
            )
            return

        pigment_cache = getattr(w, "_b13_pigment_cache", None)
        if pigment_cache is None or pigment_cache[0] != w.sand_base:
            pigment = (
                max(0.0, w.sand_base[0] - 1.0 / 255.0),
                max(0.0, w.sand_base[1] - 1.0 / 255.0),
                w.sand_base[2],
            )
            w._b13_pigment_cache = (w.sand_base, pigment)
        else:
            pigment = pigment_cache[1]
        seed_cache = getattr(w, "_b13_seed_offset", None)
        if seed_cache is None or seed_cache[0] != seed:
            seed_offset = float((int(seed) & 255) * 0.173)
            w._b13_seed_offset = (seed, seed_offset)
        else:
            seed_offset = seed_cache[1]
        if gap is None:
            if isinstance(stream, FixedGpuStream):
                gap = 0.0
            else:
                gap = (outlet - w.get_mound_top_y()) / scale
        stream.update(grains, surface_y, pigment, gap, ribbon,
                      seed_offset, grain_scale)
        state = getattr(w, "_short_flow_state_obj", None)
        if state is None:
            state = w._short_flow_state_obj = {}
        state["active"] = True
        state["particles"] = w.pn
        # The GPU clips inactive candidates. Do not count them as visible grains.
        state["rendered_particles"] = None if gpu_range else len(grains.x)
        state["material_mode"] = "b13"
        state["pitch"] = scale * grain_scale
        state["position_style"] = "gpu_grains" if gpu_range else "b13_hybrid"
        if gpu_range:
            state["candidate_slots"] = grains.last - grains.first
        else:
            state.pop("candidate_slots", None)
        w._short_flow_state = state

    def draw(w):
        if w._b13_mesh is not None:
            try:
                return draw_grains(w, w._b13_mesh)
            except Exception:
                logging.getLogger(__name__).exception("B13 draw failed at %.3f s", w.elapsed)
                w._b13_draw_failed = True
                use_lines(w)
        return old_draw(w)

    def draw_lines(w):
        if w._b13_lines is None:
            w._b13_lines = LineStream(w)
        return draw_grains(w, w._b13_lines)

    widget_class._build_dynamic_canvas = build
    widget_class._draw_stream = draw
    widget_class._close_b13 = close_stream
    widget_class._finish_b13 = finish_stream
    widget_class._draw_b13_lines = draw_lines
