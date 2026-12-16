"""Direct regression checks for unified zero-wait sand stream physics & geometry."""
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/app"))
from b13_stream import _ribbon_profile, sample_grains
from grain_style import B13_REFERENCE_RADIUS as R, hourglass_transit, stream_core_width_ratio, time_scale_for_duration
from neck_geometry import inner_width


def glass(period):
    half = inner_width(period, 2.0 * R) / 2.0
    return half, hourglass_transit(period, half)


class RecordedFlowTests(unittest.TestCase):
    def test_filled_outlet_starts_flowing_on_the_first_tick_without_wait(self):
        half, _ = glass(50.0)
        floor = 2.0 * R
        initial = sample_grains(0.0, 50.0, half, floor, floor_depth=floor, opening_seed=97)
        first = sample_grains(1.0 / 60.0, 50.0, half, floor, floor_depth=floor, opening_seed=97)
        self.assertEqual(len(initial.serial), 0)
        self.assertGreater(np.count_nonzero(first.depth > 0.0), 0)
        self.assertLess(first.depth.max(), 8.0)

    def test_opening_front_is_rounded_and_never_flat_brick(self):
        for period in (1.0, 5.0, 15.0, 50.0):
            with self.subTest(period=period):
                half, flow = glass(period)
                floor = 2.0 * R
                t = 0.55 * flow.age_at(floor)
                g = sample_grains(t, period, half, floor, floor_depth=floor, opening_seed=97)
                self.assertGreater(len(g.serial), 200)
                center = np.abs(g.x) <= 0.25 * half
                outer = np.abs(g.x) >= 0.72 * half
                self.assertTrue(np.any(center) and np.any(outer))
                # Central stream front leads the outer wall lanes (no flat horizontal brick).
                self.assertGreater(np.percentile(g.depth[center], 98), np.percentile(g.depth[outer], 98) + 1.5)

    def test_grains_accelerate_monotonically_and_never_move_backwards(self):
        floor = 2.0 * R
        for period in (1.0, 5.0, 15.0, 50.0, 600.0):
            with self.subTest(period=period):
                half, flow = glass(period)
                dt = 1.0 / 120.0
                for t in (0.3 * flow.age_at(floor), 1.4 * flow.age_at(floor)):
                    if t >= period:
                        continue
                    a = sample_grains(t, period, half, floor, floor_depth=floor, opening_seed=42)
                    b = sample_grains(t + dt, period, half, floor, floor_depth=floor, opening_seed=42)
                    ids, ia, ib = np.intersect1d(a.serial, b.serial, return_indices=True)
                    self.assertGreater(len(ids), 50)
                    speeds = (b.depth[ib] - a.depth[ia]) / dt
                    self.assertTrue(np.all(speeds > 0.0))

    def test_stream_narrows_with_gravity_and_keeps_soft_peripheral_grains(self):
        floor = 2.0 * R
        for period in (1.0, 5.0, 15.0, 50.0):
            with self.subTest(period=period):
                half, flow = glass(period)
                t = min(period * 0.6, flow.age_at(floor) * 1.8)
                g = sample_grains(t, period, half, 320.0, floor_depth=floor, opening_seed=97)
                near = (g.depth >= 4.0) & (g.depth <= 28.0)
                lower = (g.depth >= 180.0) & (g.depth <= 280.0)
                self.assertGreater(near.sum(), 30)
                self.assertGreater(lower.sum(), 30)
                # Core quartile width narrows downstream under gravity acceleration.
                q_near = np.percentile(np.abs(g.x[near]), 60)
                q_lower = np.percentile(np.abs(g.x[lower]), 60)
                self.assertLess(q_lower, q_near)
                # Peripheral loose grains exist outside the narrowed core on ALL periods.
                core_r = half * stream_core_width_ratio(230.0)
                fringe = np.abs(g.x[lower]) > 0.85 * core_r
                self.assertGreater(fringe.sum(), 5)

    def test_live_grain_budget_fits_single_4096_batch_across_timers(self):
        floor = 2.0 * R
        for period in (1.0, 5.0, 15.0, 50.0, 3600.0):
            half, flow = glass(period)
            t = min(period * 0.5, flow.age_at(floor) * 1.5)
            g = sample_grains(t, period, half, floor, floor_depth=floor, opening_seed=19)
            self.assertGreater(len(g.serial), 250)
            self.assertLessEqual(len(g.serial), 4096)

    def test_uniform_opening_budget_and_cached_arrivals(self):
        from b13_stream import first_visible_floor_contact
        from volume_transport import uniform_transit
        floor = 2. * R
        for period in (1., 2., 3., 4., 5., 6., 9., 10., 11., 15., 50., 600., 360000.):
            half = inner_width(period, floor) / 2.
            law = uniform_transit(period, half)
            for seed in (19, 97, 181):
                with self.subTest(period=period, seed=seed):
                    args = dict(floor_depth=floor, opening_seed=seed, transit=law)
                    time = 1.5 * law.age_at(floor)
                    grains = sample_grains(time, period, half, floor, **args)
                    self.assertGreater(len(grains.serial), 250)
                    self.assertLessEqual(len(grains.serial), 4096)
                    cached = sample_grains(time, period, half, floor, cached=True, **args)
                    np.testing.assert_array_equal(cached.serial, grains.serial)
                    np.testing.assert_array_equal(cached.depth, grains.depth)
                    hit = first_visible_floor_contact(period, half, floor, 1., seed, transit=law)
                    for offset, reached in ((-.0001, False), (.0001, True)):
                        front = sample_grains(hit+offset, period, half, floor, 1., floor+100., **args)
                        self.assertEqual(np.count_nonzero(front.depth >= floor) >= 3, reached)

    def test_gentle_opening_budget_and_cached_arrivals(self):
        from b13_stream import first_visible_floor_contact
        from volume_transport import gentle_transit
        floor = 2. * R
        for period in (1., 2., 3., 4., 5., 6., 9., 10., 11., 15., 50., 600., 360000.):
            half = inner_width(period, floor) / 2.
            law = gentle_transit(period, half)
            for seed in (19, 97, 181):
                with self.subTest(period=period, seed=seed):
                    args = dict(floor_depth=floor, opening_seed=seed, transit=law)
                    time = 1.5 * law.age_at(floor)
                    grains = sample_grains(time, period, half, floor, **args)
                    self.assertGreater(len(grains.serial), 250)
                    self.assertLessEqual(len(grains.serial), 4096)
                    cached = sample_grains(time, period, half, floor, cached=True, **args)
                    np.testing.assert_array_equal(cached.serial, grains.serial)
                    np.testing.assert_array_equal(cached.depth, grains.depth)
                    hit = first_visible_floor_contact(period, half, floor, 1., seed, transit=law)
                    for offset, reached in ((-.0001, False), (.0001, True)):
                        front = sample_grains(hit+offset, period, half, floor, 1., floor+100., **args)
                        self.assertEqual(np.count_nonzero(front.depth >= floor) >= 3, reached)

    def test_core_ribbon_feathers_at_opening_nose_and_draining_tail(self):
        half, flow = glass(15.0)
        floor = 2.0 * R
        mid_open = 0.5 * flow.age_at(floor)
        rib_open = _ribbon_profile(mid_open, 15.0, half, floor, 1.0, floor, 0.0, 97)
        self.assertIsNotNone(rib_open)
        self.assertAlmostEqual(float(rib_open[3][-1]), 0.0, places=5)
        self.assertGreater(float(rib_open[3][0]), 0.8)

        rib_tail = _ribbon_profile(15.25, 15.0, half, 260.0, 1.0, 260.0, 0.0, 97)
        self.assertIsNotNone(rib_tail)
        self.assertAlmostEqual(float(rib_tail[3][0]), 0.0, places=5)

    def test_separated_tail_exposes_grains_above_a_nearly_full_cup(self):
        half, gap, grain = 24., 32., 1.
        for period in (5., 50.):
            with self.subTest(period=period):
                time = period + hourglass_transit(period, half).age_at(10.)
                z, _, radius, coverage, _, _ = _ribbon_profile(
                    time, period, half, gap, grain, gap + 10., 0., 97)
                above_pile = (z >= 14.) & (z <= gap)
                self.assertLess(np.max((radius * coverage)[above_pile]), 3. * grain)
                grains = sample_grains(time, period, half, gap, grain, floor_depth=2. * R)
                self.assertTrue(np.any((grains.depth >= 14.) & (grains.depth <= gap)))

    def test_multi_seed_stability_and_tail_exhaustion(self):
        half, flow = glass(5.0)
        floor = 2.0 * R
        for seed in (1, 17, 97, 2026):
            g = sample_grains(2.5, 5.0, half, 250.0, floor_depth=floor, opening_seed=seed)
            self.assertTrue(np.all(np.isfinite(g.x)))
            self.assertTrue(np.all(np.isfinite(g.depth)))
        done = sample_grains(5.0 + 2.0 * flow.age_at(floor), 5.0, half, 250.0, floor_depth=floor, opening_seed=97)
        self.assertEqual(len(done.serial), 0)

    def test_last_bulk_crosses_short_headroom_ahead_of_loose_grains(self):
        # 3.64 left dozens of equal-mass carriers aloft at 50.40 s.
        # Check transport independently of the bed geometry and renderer.
        for period in (5., 50.):
            with self.subTest(period=period):
                half, flow = glass(period)
                jitter = np.linspace(-1., 1., 101)
                lane = np.linspace(-.8, .8, 101)
                age = .4 / time_scale_for_duration(period)
                heights, _ = flow.motion(age, lane, jitter, 32., 1., birth=period)
                self.assertLess(np.mean(heights > 0.), .18)
                self.assertGreater(np.max(heights), 0.)
                for i in (0, 50, 100):
                    y, _ = flow.motion(age, lane[i], jitter[i], 32., 1., birth=period)
                    self.assertAlmostEqual(y, heights[i])


if __name__ == "__main__":
    unittest.main()
