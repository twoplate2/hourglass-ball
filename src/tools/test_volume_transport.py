"""Independent checks of nonuniform discharge and bulk transport."""

import math
import sys
from pathlib import Path
import unittest
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/app"))
from volume_transport import volume_flow
from grain_style import B13_REFERENCE_RADIUS as R
from neck_geometry import inner_width


class TransportChecks(unittest.TestCase):
    @staticmethod
    def flow(t):
        half = inner_width(t, 2 * R) / 2
        return half, volume_flow(t, half)

    def test_nothing_can_leave_before_the_column_can_hold_it(self):
        for t in (1.0, 5.0, 15.0, 50.0, 300.0):
            half, flow = self.flow(t)
            # A completely full cylinder at mouth width is an upper bound,
            # generous even if no contraction occurs after launch.
            at = min(0.6, 0.4 * flow.age_at(2 * R))
            occupied = math.fsum(w for b, w, _ in flow.cohorts(0.0, at, at, 2.15 * R, t, 240))
            limit = half**2 * flow.depth_at(1.05 * at) / (4 * R**3 / 3)
            with self.subTest(duration=t):
                self.assertGreater(occupied, 0.0)
                self.assertLessEqual(occupied, limit)

    def test_last_release_must_fit_the_free_gap(self):
        half, flow = self.flow(5.0)
        t = 5.0 + 2 / 60
        released = list(flow.cohorts(4.5, 5.0, t, 2.15 * R, 5.0, 240))
        in_air = 0.0
        for b, w, edge in released:
            y, _ = flow.motion(t - b, 0.0, 0.0, 42.0, 1.0, birth=b)
            if y > 0.0:
                in_air += w - edge
            sy, _ = flow.motion(t - b, 0.0, 0.0, 42.0, 1.0, birth=b, bulk=False)
            if sy > 0.0:
                in_air += edge
        self.assertLessEqual(in_air, 42.0 * half**2 / (4 * R**3 / 3) + 1.0e-5)

    def test_coordinate_scalar_and_vector_agree_across_stop(self):
        for duration in (1.0, 5.0, 50.0, 300.0):
            _, flow = self.flow(duration)
            times = np.array(
                [
                    0.0,
                    0.05,
                    flow.start,
                    flow.flat_start,
                    flow.flat_end,
                    duration - 0.001,
                    duration,
                    duration + 0.1,
                    duration + 0.65,
                ]
            )
            np.testing.assert_allclose(
                flow.coordinate(times),
                [flow.coordinate(float(t)) for t in times],
                rtol=0.0,
                atol=1.0e-8,
            )

    def test_final_flight_is_included_in_duration(self):
        from volume_transport import arrival_end
        for t in (1., 2., 3., 4., 5., 15., 50., 600., 60000., 360000.):
            half, original = self.flow(t)
            for gap in (25., 34., 43.):
                stop = arrival_end(t, half, gap)
                self.assertLess(original.start, stop)
                self.assertLess(stop, t)
                flow = volume_flow(t, half, stop)
                self.assertEqual(flow.start, original.start)
                self.assertEqual(flow.depth_at(flow.start), original.depth_at(flow.start))
                # The centre grain can only finish by travelling the gap.
                y = lambda at: flow.motion(at-stop, 0., 0., gap, 1., birth=stop)[0]
                self.assertGreater(y(t-.030), 0.)
                self.assertLessEqual(y(t), .01)
                self.assertEqual(flow.mass(stop), 1.)
                self.assertLess(flow.mass(stop-.01), 1.)
                start = stop-.081
                for hz in (30, 60, 165):
                    ticks = np.r_[np.arange(start, stop, 1./hz), t+.08]
                    packets = [p for a, b in zip(ticks, ticks[1:])
                               for p in flow.cohorts(a, b, b, 2.15*R, t, 240)]
                    self.assertAlmostEqual(math.fsum(m for _, m, _ in packets),
                                           1.-flow.mass(start), places=10)
                    self.assertTrue(all(start <= b <= stop and 0. <= e <= m
                                        for b, m, e in packets))
                    if t <= 5.:
                        # No single packet can remove the entire last cluster.
                        tail = [m for b, m, _ in packets if flow.tail_distance(b) < 25.]
                        self.assertGreater(len(tail), 3)
                        self.assertLess(max(tail)*flow.charge, 1.)

    def test_loose_grains_have_the_same_motion_on_mixed_ticks(self):
        from volume_transport import arrival_end
        for period in (1., 5., 15., 50., 600., 60000.):
            half, _ = self.flow(period)
            stop = arrival_end(period, half, 32.)
            flow = volume_flow(period, half, stop)
            births = stop - np.array([.27, .06, .02, .001])
            ages = np.array([.25, .065, .023, .01])
            jitter = np.array([.7, -.2, .9, -.8])
            bulk = np.array([True, False, True, False])
            y, speed = flow.motion(ages, .13, jitter, 100., 1., birth=births, bulk=bulk)
            for i, b in enumerate(births):
                scalar = flow.motion(ages[i], .13, jitter[i], 100., 1., birth=b, bulk=bulk[i])
                np.testing.assert_allclose(scalar, (y[i], speed[i]), atol=1.e-7, rtol=0.)

    def test_bell_no_extra_and_no_missing_mass(self):
        for duration in (1.0, 2.0, 5.0, 15.0, 50.0, 300.0, 6000.0, 60000.0):
            _, flow = self.flow(duration)
            for n in (7, 131, 283):
                times = np.linspace(0.0, duration, n + 1)
                pieces = [
                    p
                    for a, b in zip(times, times[1:])
                    for p in flow.cohorts(a, b, b, 2.15 * R, duration, 240)
                ]
                self.assertAlmostEqual(math.fsum(w for _, w, _ in pieces), 1.0, places=10)
                self.assertTrue(all(w >= e >= 0 for _, w, e in pieces))
                self.assertEqual(
                    list(flow.cohorts(duration, duration, duration, 2.15 * R, duration, 240)), []
                )

    def test_birth_order_and_two_motion_paths_agree(self):
        for duration in (1.0, 5.0, 15.0, 50.0, 300.0):
            _, flow = self.flow(duration)
            for t in (0.1, 0.5 * duration, duration, duration + 0.1):
                bt = np.linspace(max(0.0, t - 1), min(t, duration), 130)
                y, vy = flow.motion(t - bt, 0.4, -0.2, 430.0, 0.92, birth=bt)
                self.assertTrue((np.diff(y) >= -1.0e-7).all())
                self.assertTrue((vy <= 0.0).all())
                for i in (0, 29, 129):
                    yi, vi = flow.motion(t - bt[i], 0.4, -0.2, 430.0, 0.92, birth=bt[i])
                    self.assertAlmostEqual(yi, y[i], places=6)
                    self.assertAlmostEqual(vi, vy[i], places=6)

    def test_independent_integration_of_nonuniform_release(self):
        # Independent numerical integration in reference pixels; no use of
        # VolumeFlow.mass(), rate() or table values to construct the oracle.
        for T in (1.0, 5.0, 15.0, 50.0, 300.0):
            with self.subTest(period=T):
                half, flow = self.flow(T)
                a = min(1.0, max(0.0, (10.0 - T) / 9.0))
                scale = 1.0 + 1.72 * a * a + 3.35 * a**8
                v, g = 15.0 * scale, 160.0 * scale**2

                def section(z):
                    return (0.64 + 0.36 * (1.0 + 2 * 380 * z / (88.0 * 88.0)) ** -0.29) ** 2

                start = min(0.48 * T, (math.sqrt(v * v + 4.3 * g * R) - v) / g)
                head = v * start + g * start * start * 0.5
                edges = (np.arange(32768) + 0.5) * head / 32768
                leading = np.mean(section(edges)) * head
                A = 4.0 * R**3 / (3.0 * half**2)
                taper = min(0.65 * half, 20.0)
                rise = min(0.24 * (T - start), 0.42 / scale)
                fall = min(0.17 * (T - start), 0.30 / scale)
                v1 = (v + g * start) * section(head)
                speed = (A + taper / 2 - leading - 0.5 * (v1 * rise + v * fall)) / (
                    T - start - 0.5 * (rise + fall)
                )
                # Resolve the short last partial slice; at 2,400/s the
                # quadrature error for a 1 s pulse can exceed one ppm.
                n = math.ceil(T * (24000 if T <= 15 else 2400))
                h = T / n
                t = (np.arange(n) + 0.5) * h
                z = t * v + 0.5 * g * t * t
                rates = (v + g * t) * section(z)

                def blend(x):
                    return (x * x) * (3 - 2 * x)

                phase = np.clip((t - start) / rise, 0.0, 1.0)
                end = np.clip((T - t) / fall, 0.0, 1.0)
                rates = np.where(t >= start, v1 + (speed - v1) * blend(phase), rates)
                rates = np.where(t >= T - fall, v + (speed - v) * blend(end), rates)
                path = h * (np.cumsum(rates) - 0.5 * rates)
                core = rates * np.clip((A + taper * 0.5 - path) / taper, 0.0, 1.0) / A
                edge_span = min(0.14 * T, 0.34 / scale)
                edge_rate = min(0.16, 2.0 / half) * min(v, speed) / A
                edge = edge_rate * np.clip((T - t) / edge_span, 0.0, 1.0)
                increments = core * (1.0 - edge_rate * (T - 0.5 * edge_span)) + edge
                self.assertTrue(np.min(increments) >= 0.0)
                target = np.r_[0.0, h * np.cumsum(increments)]
                ticks = np.linspace(0.0, T, 1001)
                actual = [flow.mass(q) for q in ticks]
                np.testing.assert_allclose(
                    actual, np.interp(ticks, np.arange(n + 1) * h, target), rtol=0.0, atol=1e-6
                )
                self.assertLessEqual(
                    max(
                        abs(
                            np.diff(actual)
                            - np.diff(np.interp(ticks, np.arange(n + 1) * h, target))
                        )
                    ),
                    1e-6,
                )

    def test_large_cross_bell_step_has_no_duplicate_volume(self):
        for duration in (1.0, 5.0, 15.0, 50.0, 300.0):
            half, flow = self.flow(duration)
            before = duration - 0.011
            packets = list(
                flow.cohorts(before, duration + 0.04, duration + 0.04, 2.15 * R, duration, 240)
            )
            self.assertAlmostEqual(
                math.fsum(x[1] for x in packets), 1.0 - flow.mass(before), places=12
            )
            self.assertTrue(all(before <= b <= duration and 0 <= s <= m for b, m, s in packets))
            self.assertEqual(
                list(
                    flow.cohorts(duration, duration + 0.1, duration + 0.1, 2.15 * R, duration, 240)
                ),
                [],
            )


if __name__ == "__main__":
    unittest.main()
