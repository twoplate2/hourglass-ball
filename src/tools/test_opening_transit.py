"""Verify closed-form B13Transit kinematics, continuity, and clean tail drain."""

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from b13_stream import sample_grains
from grain_style import B13_REFERENCE_RADIUS, B13Transit, hourglass_transit
from neck_geometry import inner_width


def transit_for(duration):
    half = inner_width(duration, 2 * B13_REFERENCE_RADIUS) / 2
    return hourglass_transit(duration, half)


class OpeningTests(unittest.TestCase):
    def test_leading_edge_accelerates_smoothly_across_reference_glass(self):
        floor = 2.0 * B13_REFERENCE_RADIUS
        for duration in (10.0, 15.0, 30.0, 50.0, 6000.0):
            with self.subTest(duration=duration):
                transit = transit_for(duration)
                ages = np.linspace(0.0, 2.0, 25)
                depths = transit.depth_at(ages)
                self.assertEqual(depths[0], 0.0)
                self.assertTrue(np.all(np.diff(depths) > 0.0))
                self.assertTrue(np.all(np.diff(np.diff(depths)) > 0.0))
                arrival = transit.age_at(floor)
                self.assertTrue(2.05 < arrival < 2.35)

    def test_first_contact_and_carrier_speed_share_the_same_motion(self):
        transit = transit_for(6000.0)
        ages = np.linspace(0.001, 2.1, 113)
        lanes = np.linspace(-1.0, 1.0, len(ages))
        jitter = np.cos(ages)
        for scale in (0.6, 1.0, 2.4):
            y, vy = transit.motion(ages, lanes, jitter, 480.0, scale)
            depth = (480.0 - y) / scale
            np.testing.assert_allclose(
                transit.age_at(depth) / transit.lane_factor(lanes, jitter), ages, atol=2e-5
            )
            self.assertTrue(np.all(vy < 0.0))
            for i in (0, 17, 65, 98, 112):
                scalar = transit.motion(
                    float(ages[i]), float(lanes[i]), float(jitter[i]), 480.0, scale
                )
                np.testing.assert_allclose(scalar, (y[i], vy[i]), atol=1e-8)
        parcels = list(transit.cohorts(0.0, 4.0, 4.0, 440.0, 6000.0, 600))
        self.assertAlmostEqual(sum(mass for _, mass in parcels), 4.0 / 6000.0)

    def test_short_timers_use_their_actual_opening_capacity(self):
        for duration in (1.0, 2.0, 5.0):
            half = inner_width(duration, 2 * B13_REFERENCE_RADIUS) / 2
            previous = B13Transit.for_glass(duration, half)
            for depth in (2.0, 15.0, 216.0, 435.0):
                self.assertEqual(transit_for(duration).age_at(depth), previous.age_at(depth))

    def test_short_glass_spreads_the_first_arrivals_and_recovers_steady_flow(self):
        for duration in (1.0, 2.0, 5.0, 15.0):
            half = inner_width(duration, 2 * B13_REFERENCE_RADIUS) / 2
            bulk = hourglass_transit(duration, half)
            clear = bulk.age_at(2.0 * B13_REFERENCE_RADIUS)
            age = 0.75 * clear
            lanes = np.array([0.0, -0.35, 0.50])
            jitter = np.array([1.0, -0.70, 0.25])
            expected, _ = bulk.motion(age, lanes, jitter, 500.0, 1.0)
            early, _ = bulk.motion(age, lanes, jitter, 500.0, 1.0, birth=0.0)
            steady, _ = bulk.motion(age, lanes, jitter, 500.0, 1.0, birth=clear)
            np.testing.assert_array_equal(steady, expected)
            self.assertEqual(early[0], expected[0])
            if duration < 5.0:
                self.assertTrue(np.all(early[1:] > expected[1:]))
            else:
                np.testing.assert_array_equal(early, expected)
            births = np.array([0.0, 0.5 * clear, clear])
            batch = bulk.motion(age, lanes, jitter, 500.0, 1.0, birth=births)
            single = [
                bulk.motion(age, x, j, 500.0, 1.0, birth=b)
                for x, j, b in zip(lanes, jitter, births)
            ]
            np.testing.assert_allclose(batch, np.transpose(single), rtol=0.0, atol=1e-9)

    def test_user_selected_intermediate_periods_join_both_ends_continuously(self):
        periods = (5.0, 5.000001, 6.0, 10.0, 15.0, 20.0, 29.999999, 30.0, 50.0)
        for depth in (2.0, 130.0, 435.0):
            times = [transit_for(period).age_at(depth) for period in periods]
            self.assertTrue(np.all(np.diff(times) >= -1e-9), times)
            self.assertLess(times[1] - times[0], 1e-5)
            self.assertLess(times[-2] - times[-3], 1e-5)
            self.assertEqual(times[-2], times[-1])

    def test_flowing_tail_clears_the_lip_instead_of_replaying_the_opening(self):
        gap = 35.0
        for duration in (20.0, 50.0, 6000.0):
            half = inner_width(duration, 2 * B13_REFERENCE_RADIUS) / 2
            flow = hourglass_transit(duration, half)
            travel = flow.age_at(gap + 4.0) / flow.lane_factor(1.0, -1.0)
            before = sample_grains(duration, duration, half, gap)
            after = sample_grains(duration + 0.4 * travel, duration, half, gap)
            last = sample_grains(duration + travel + 0.15, duration, half, gap)
            with self.subTest(duration=duration):
                self.assertGreater(len(before.serial), 0)
                self.assertGreater(len(after.serial), 0)
                ids, first, second = np.intersect1d(
                    before.serial, after.serial, return_indices=True
                )
                np.testing.assert_array_equal(ids, after.serial)
                self.assertTrue(np.all(after.depth[second] > before.depth[first]))
                self.assertEqual(len(last.serial), 0)

    def test_material_stays_in_order_as_the_flow_establishes_itself(self):
        for duration in (6.0, 10.0, 20.0, 6000.0):
            half = inner_width(duration, 2 * B13_REFERENCE_RADIUS) / 2
            for birth in (2.3, 5.4, 6.4, 8.2):
                if birth > duration:
                    continue
                previous = 0.0
                for age in np.linspace(0.0, 1.2, 81):
                    flow = hourglass_transit(duration, half, clock=birth + float(age))
                    y, vy = flow.motion(float(age), 0.8, -0.3, 0.0, 1.0)
                    depth = -y
                    self.assertGreaterEqual(depth, previous - 1e-8)
                    self.assertLess(vy, 0.0)
                    self.assertAlmostEqual(
                        flow.age_at(depth) / flow.lane_factor(0.8, -0.3), age, delta=0.0002
                    )
                    previous = depth


if __name__ == "__main__":
    unittest.main()
