"""Period-to-aperture geometry, measured inside the glass wall."""
import math
from bisect import bisect_right

# Keep short openings within the full-height grain budget at normal density.
MAX_RATIO = 0.180
FIVE_SECOND_RATIO = 0.170
TEN_SECOND_RATIO = 0.150
FIFTY_SECOND_RATIO = 0.098
MIN_RATIO = 0.026
WIDE_PERIOD = 5.0
TEN_SECONDS = 10.0
MID_PERIOD = 50.0
NARROW_PERIOD = 36000.0


def body_metrics(width, height, min_radius=10.0):
    wall = max(2.0, width * 6.0 / 380.0)
    radius = max(min_radius, min(width * 0.44, (height - height * 0.055 - 2.0 * height * 0.002) / 4.0))
    return radius, wall


def inner_width(period, diameter):
    if not math.isfinite(diameter) or diameter <= 0:
        raise ValueError("A positive finite body diameter is required")
    if not math.isfinite(period) or period <= 0:
        raise ValueError("A positive finite duration is required")
    if period <= 1.0:
        return diameter * MAX_RATIO
    if period < WIDE_PERIOD:
        u = math.log(period) / math.log(WIDE_PERIOD)
        return diameter * MAX_RATIO * (FIVE_SECOND_RATIO / MAX_RATIO) ** u
    if period < TEN_SECONDS:
        u = math.log(period / WIDE_PERIOD) / math.log(TEN_SECONDS / WIDE_PERIOD)
        return diameter * FIVE_SECOND_RATIO * (TEN_SECOND_RATIO / FIVE_SECOND_RATIO) ** u
    if period < MID_PERIOD:
        u = math.log(period / TEN_SECONDS) / math.log(MID_PERIOD / TEN_SECONDS)
        return diameter * TEN_SECOND_RATIO * (FIFTY_SECOND_RATIO / TEN_SECOND_RATIO) ** u
    u = min(1.0, math.log(period / MID_PERIOD) / math.log(NARROW_PERIOD / MID_PERIOD))
    return diameter * FIFTY_SECOND_RATIO * (MIN_RATIO / FIFTY_SECOND_RATIO) ** u


def outer_half(period, diameter, wall):
    return inner_width(period, diameter) * 0.5 + wall


def half_limits(diameter, wall):
    return diameter * MIN_RATIO * 0.5 + wall, diameter * MAX_RATIO * 0.5 + wall


class SandNeck:
    """Account for the spherical cap and the charge that fills the open neck."""

    def __init__(self, radius, pole, taper, transit, scale):
        self.radius = radius
        self.pole = pole
        self.outlet = taper[-1][1]
        self.heights = tuple(y for _, y in reversed(taper))
        self.radii = tuple(x for x, _ in reversed(taper))
        self.volumes = [0.0]
        for a, b, h, k in zip(self.radii, self.radii[1:], self.heights, self.heights[1:]):
            self.volumes.append(self.volumes[-1] + (k - h) * (a * a + a * b + b * b) / 3.0)
        self.capacity = 4.0 * radius ** 3 / 3.0
        cap_height = self.heights[-1] - pole
        self.cap_fraction = cap_height ** 2 * (radius - cap_height / 3.0) / self.capacity
        self.full_fraction = self.volumes[-1] / self.capacity
        self.charged_volume_ratio = 1.0 - self.cap_fraction + self.full_fraction
        # Preserve the whole initial charge, including the filled throat.
        # Distribute its extra volume over a sphere, never a raised central cap.
        self.receiving_radius = radius * self.charged_volume_ratio ** (1. / 3.)
        self.gap = max(0.0, pole - self.outlet)
        self.transit = transit
        self.scale = scale
        self.lane = transit.lane_factor(0.0, 1.0)
        self.open_depth = max(2.0 * self.gap, self.sag(self.radii[0]), 1.0)
        self.open_time = transit.age_at(self.open_depth / scale) / self.lane
        lo, hi = 0.0, self.gap
        for _ in range(32):
            travel = (lo + hi) * 0.5
            if travel < self._lift_at(travel):
                lo = travel
            else:
                hi = travel
        self.first_exit_lift = hi
        self.first_exit_time = transit.age_at(hi / scale) / self.lane
        self.full = (self.full_fraction, None, 0.0)
        self._last_time = None
        self._last_state = None

    def sag(self, x):
        return x * x / (self.radius + math.sqrt(max(0.0, self.radius ** 2 - x * x)))

    def _lift_at(self, travel):
        u = min(1.0, travel / self.open_depth)
        return self.gap * (1.0 - u * u * (3.0 - 2.0 * u))

    def opening(self, elapsed):
        """Return the packed volume, neck outline and launch offset at this time."""
        if elapsed >= self.open_time:
            return self.full
        if elapsed <= 0.0:
            return self.cap_fraction, (), self.gap
        if elapsed == self._last_time:
            return self._last_state
        travel = self.scale * self.transit.depth_at(elapsed * self.lane)
        lift = self._lift_at(travel)
        tip = self.outlet + lift - travel
        bottom = max(tip, self.outlet)
        levels = {bottom, self.heights[-1]}
        levels.update(y for y in self.heights if y > bottom)
        for i in range(1, 17):
            y = tip + self.sag(self.radii[-1] * i / 16.0)
            if bottom < y < self.heights[-1]:
                levels.add(y)
        rows = []
        for y in sorted(levels, reverse=True):
            i = max(0, min(len(self.radii) - 2, bisect_right(self.heights, y) - 1))
            ratio = (y - self.heights[i]) / max(1e-9, self.heights[i + 1] - self.heights[i])
            wall = self.radii[i] + ratio * (self.radii[i + 1] - self.radii[i])
            h = max(0.0, y - tip)
            rows.append((min(wall, math.sqrt(max(0.0, h * (2.0 * self.radius - h)))), y))
        volume = sum((h - k) * (a * a + a * b + b * b) / 3.0 for (a, h), (b, k) in zip(rows, rows[1:]))
        self._last_time = elapsed
        self._last_state = (volume / self.capacity, rows, lift)
        return self._last_state

    def draining_layer(self, remaining):
        """Contract the last shallow layer into a rounded loose tail.

        Resample the actual profile, gradually release its edges and solve
        its height from the frustum volumes. No rectangular slab at the lip.
        """
        layer = self.upper_layer(remaining)
        a = self.radii[0]
        q = remaining * self.capacity
        fraction = q / (a**3)
        if fraction >= 2.4 or q <= 0.:
            return layer
        # Round the upper rim before a full-width flat cap can form.
        # Work relative to each wall sample, never expand the mouth. Solve
        # height below from the unchanged volume, including the loose edge.
        blend = (1. - fraction / 2.4)**1.30
        width = min(1., fraction**.27)
        top = layer[0][1] - self.outlet
        rows = []
        room = []
        j = 0
        levels = {math.cos(i * math.pi / 24.) for i in range(12)}
        levels.update((y - self.outlet) / top for _, y in layer)
        for u in sorted(levels, reverse=True):
            y = self.outlet + top * u
            while j + 2 < len(layer) and y < layer[j+1][1]:
                j += 1
            x0, y0 = layer[j]
            x1, y1 = layer[j+1]
            wall = x0 + (x1-x0) * (y0-y) / max(1.e-12, y0-y1)
            radius = wall * width * math.sqrt(max(0., 1. - u*u))
            inset = (wall - radius) * blend
            rows.append((wall - inset, u))
            # Bound the return by the original wall, even before stretching
            # the height. The middle can expand but both ends stay fixed.
            room.append(inset * (4. * u * (1. - u))**2)
        integral = math.fsum((u-v) * (x*x + x*y + y*y) / 3.
                             for (x,u), (y,v) in zip(rows, rows[1:]))
        height = q / integral
        # Release the upper corners only after a pocket has opened beside the
        # draining layer. The rim itself tends to zero, so it needs no timed
        # fade (fading the correction can widen the last few grains again).
        if fraction < 1.9:
            phase = min(1., (1.9 - fraction) / .90)
            cut = .60 * rows[0][0] * phase**2 * (3. - 2. * phase)
            rows = self._round_rim(rows, room, cut, integral)
        return [(x, self.outlet + height*u) for x,u in rows]

    @staticmethod
    def _round_rim(rows, room, cut, integral):
        """Round the top without changing the outlet, height or frustum sum."""
        # u**14 confines most of the change to the top fifth. Both the
        # cut and the compensating side profile vanish at the outlet.
        trimmed = [(x - cut * u**14, u) for x, u in rows]
        # Adding t * room to the new radii gives volume A*t*t + B*t + C.
        # Use the positive root in its cancellation-free form. No air gap
        # means no safe way to round this contour at the same height.
        a = b = c = 0.
        for i, ((x, u), (y, v)) in enumerate(zip(trimmed, trimmed[1:])):
            p, q = room[i], room[i+1]
            h = (u - v) / 3.
            a += h * (p*p + p*q + q*q)
            b += h * ((2*x + y)*p + (x + 2*y)*q)
            c += h * (x*x + x*y + y*y)
        loss = integral - c
        if loss <= 0. or loss > a + b:
            return rows
        t = 2. * loss / (b + math.sqrt(b*b + 4. * a * loss))
        return [(x + t*p, u) for (x, u), p in zip(trimmed, room)]

    def upper_layer(self, remaining):
        """Drain the last packed sand across the actual width at each height."""
        volume = remaining * self.capacity
        i = max(0, min(bisect_right(self.volumes, volume) - 1, len(self.radii) - 2))
        a, b = self.radii[i:i + 2]
        h = self.heights[i + 1] - self.heights[i]
        # Invert the partial frustum exactly. Its radius cubed is linear in
        # volume. Recover height via the area sum to avoid subtracting two
        # almost equal radii in nearly vertical sections.
        v = max(0., volume - self.volumes[i]) / h if h > 0. else 0.
        r = (a**3 + 3. * (b - a) * v)**(1. / 3.)
        u = min(1., 3. * v / (a*a + a*r + r*r))
        return [(a + (b - a) * u, self.heights[i] + h * u)] + [
            (self.radii[j], self.heights[j]) for j in range(i, -1, -1)
        ]
