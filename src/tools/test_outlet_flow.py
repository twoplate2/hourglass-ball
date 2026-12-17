"""Outlet discharge per active second, independent of particle speed and landing time."""

import ast
from pathlib import Path
import sys
import unittest

import numpy as np

from check_visible_sand_volume import check_outlet_flow


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/app"))


def from_curve(times, discharged):
    return np.column_stack((times, 1. - discharged, discharged))


class OutletFlowControls(unittest.TestCase):
    def test_upper_cavity_is_checked_even_with_no_flight_debit(self):
        from check_visible_sand_volume import check_opening_inventory

        # Each entry contains time, upper surface row, projected volume above
        # the lip, volume below it, and a resolved visual crossing.
        radius = 209.
        full = 4.*radius**3/3.
        rows = [(0., 14, full, 0., False), (.133, 27, full*.99731, 1., False),
                (.183, 30, full*.99639, 1., False), (.433, 43, full*.991, .009*full, True),
                (.450, 44, full*.990, .010*full, True)]
        with self.assertRaisesRegex(ValueError, "上杯露空"):
            check_opening_inventory(rows, radius, 32.)
        # If the missing upper sand actually filled the empty throat the
        # volume above the outlet is conserved, even if the upper level fell.
        rows[1:3] = [(t, y, full-dust, dust, flag) for t, y, _, dust, flag in rows[1:3]]
        check_opening_inventory(rows, radius, 32.)

    def test_flight_debit_requires_visible_outlet_crossing(self):
        from check_visible_sand_volume import check_first_crossing

        # The book alone balances even if no sand has passed the real opening.
        times = [0., 1./60., .2, .433, .45]
        frames = [dict(time=t, transfer={"flight": t/50.},
                       draw_state={"rendered_particles": int(t >= .433)}) for t in times]
        samples = [(t, 1.-t/50., (t/50. if t >= .433 else 0.)) for t in times]
        with self.assertRaisesRegex(ValueError, "0.200"):
            check_first_crossing(frames, samples, 50.)
        # A single ambiguous pixel and draw call cannot certify the start
        # of a continuous flow and suppress the following confirmed gap.
        frames[1]["draw_state"]["rendered_particles"] = 1
        samples[1] = (times[1], 1.-times[1]/50., 1e-9)
        with self.assertRaisesRegex(ValueError, "0.200"):
            check_first_crossing(frames, samples, 50.)
        for frame in frames[:3]:
            frame["transfer"]["flight"] = 0.
        check_first_crossing(frames, samples, 50.)

    def test_equal_volume_passes_with_flight_delay_and_fractional_last_second(self):
        duration = 5.4
        times = np.arange(0., 8., 1. / 30.)
        released = np.clip(times / duration, 0., 1.)
        landed = np.clip((times - .8) / duration, 0., 1.)
        flight = released - landed
        samples = np.column_stack((times, 1. - released, flight + landed))
        self.assertEqual(check_outlet_flow(samples, duration), 1.)
        self.assertEqual(check_outlet_flow(samples, duration, pixels=True), 1.)

    def test_correct_total_and_finish_do_not_hide_unequal_seconds(self):
        times = np.arange(0., 6., 1. / 30.)
        released = np.interp(times, [0., 1., 2., 3., 4., 5.], [0., .01, .02, .06, .5, 1.])
        for pixels in (False, True):
            with self.assertRaisesRegex(ValueError, "应为"):
                check_outlet_flow(from_curve(times, released), 5., pixels=pixels)

    def test_deadline_between_capture_frames_uses_only_observed_amounts(self):
        times = np.arange(0., 7., 1. / 9.)
        duration = 5.43
        samples = from_curve(times, np.minimum(times / duration, 1.))
        self.assertEqual(check_outlet_flow(samples, duration), 1.)

    def test_one_second_bursts_and_late_discharge_fail(self):
        times = np.arange(0., 2., 1. / 30.)
        for released in (np.minimum(1., np.floor(4. * times) / 4.),
                         np.clip((times - .3), 0., 1.)):
            with self.assertRaisesRegex(ValueError, "应为"):
                check_outlet_flow(from_curve(times, released), 1.)

    def test_arrival_and_release_clocks_are_not_interchangeable(self):
        from check_visible_sand_volume import swept_release, release_stop
        from volume_transport import volume_flow, arrival_end
        from neck_geometry import inner_width
        for period in (1., 5., 10., 15., 50.):
            half = .5 * inner_width(period, 2.*208.845)
            stop = arrival_end(period, half, 32.)
            meta = dict(period=period, outlet_profile="swept-volume-v3", release_end=stop,
                        frames=[dict(geometry=dict(surface_y=450., radius=208.845,
                                                   lower_radius=209., outlet_y=0.))])
            self.assertAlmostEqual(release_stop(meta), stop)
            meta["release_end"] = period
            with self.assertRaises(ValueError):
                release_stop(meta)
            flow = volume_flow(period, half, stop)
            times = np.arange(0., period+1., 1./60.)
            actual = [flow.mass(t) for t in times]
            np.testing.assert_allclose(actual, swept_release(times, period, half, stop, adaptive=True),
                                       atol=1.e-6, rtol=0.)
            samples = from_curve(times, np.array(actual))
            check_outlet_flow(samples, period, reference_half=half, release_end=stop, adaptive=True)
            # Historical v2 captures still require the original ramp, and
            # a v2 speed jump must not pass as a v3 capture.
            previous = from_curve(times, swept_release(times, period, half, stop))
            check_outlet_flow(previous, period, reference_half=half, release_end=stop)
            with self.assertRaises(ValueError):
                check_outlet_flow(previous, period, reference_half=half, release_end=stop, adaptive=True)
            with self.assertRaises(ValueError):
                check_outlet_flow(samples, period, reference_half=half, release_end=stop)
            with self.assertRaises(ValueError):
                check_outlet_flow(samples, period, reference_half=half)

    def test_uniform_tail_c_cannot_borrow_from_another_second_or_burst(self):
        from check_visible_sand_volume import release_stop, uniform_release
        times = np.arange(661) / 60.
        target = uniform_release(times, 10., 31.)
        options = dict(reference_half=31., release_end=9.94, uniform_tail=True)
        check_outlet_flow(from_curve(times, target), 10., **options)
        wrong_second = target.copy()
        wrong_second[120] += .0001
        with self.assertRaisesRegex(ValueError, "完整计时秒"):
            check_outlet_flow(from_curve(times, wrong_second), 10., **options)
        burst = target.copy()
        burst[571] += .0004
        with self.assertRaisesRegex(ValueError, "115%"):
            check_outlet_flow(from_curve(times, burst), 10., **options)
        with self.assertRaisesRegex(ValueError, "停供"):
            release_stop(dict(period=10., outlet_profile="uniform-tail-c", release_end=9.91))

    def test_gentle_curve_rejects_an_equal_volume_clock_or_early_empty_cup(self):
        from check_visible_sand_volume import gentle_release, uniform_release, release_stop
        times = np.arange(661)/60.
        target = gentle_release(times, 10., 31.)
        opts = dict(reference_half=31., release_end=9.872, gentle_profile="gentle-tail-v2")
        check_outlet_flow(from_curve(times, target), 10., **opts)
        for other in (uniform_release(times, 10., 31.),
                      np.where(times>=9., 1., target)):
            with self.assertRaises(ValueError):
                check_outlet_flow(from_curve(times, other), 10., **opts)
        with self.assertRaisesRegex(ValueError, "停供"):
            release_stop(dict(period=10., outlet_profile="gentle-tail-v1", release_end=9.94))

    def test_one_second_and_legacy_openings_are_not_interchangeable(self):
        from check_visible_sand_volume import gentle_release
        times = np.arange(661)/60.
        half = 208.845 * .15
        legacy = gentle_release(times, 10., half, profile="gentle-tail-v1")
        self.assertAlmostEqual(legacy[96], .02331111853, places=8)
        self.assertAlmostEqual(legacy[540], .9790611, places=6)
        current = gentle_release(times, 10., half, profile="gentle-tail-v2")
        self.assertAlmostEqual(current[60], .02331111853, places=8)
        self.assertAlmostEqual(current[540], .95174137138, places=8)
        for name, right, wrong in (("gentle-tail-v1", legacy, current),
                                   ("gentle-tail-v2", current, legacy)):
            opts = dict(reference_half=half, release_end=9.872, gentle_profile=name)
            check_outlet_flow(from_curve(times, right), 10., **opts)
            with self.assertRaises(ValueError):
                check_outlet_flow(from_curve(times, wrong), 10., **opts)

    def test_each_side_of_the_outlet_must_match(self):
        times = np.arange(0., 6., 1. / 30.)
        good = np.minimum(1., times / 5.)
        for above, below, name in ((1. - good, good**2, "出口以下"),
                                   (1. - good**2, good, "出口以上")):
            with self.assertRaisesRegex(ValueError, name):
                check_outlet_flow(np.column_stack((times, above, below)), 5., pixels=True)

    def test_long_timer_cannot_hide_a_missing_second_in_pixel_uncertainty(self):
        times = np.arange(0., 601., .25)
        released = np.minimum(1., times / 600.)
        samples = from_curve(times, released)
        self.assertEqual(check_outlet_flow(samples, 600., pixels=True), 60.)
        released[(times >= 300.) & (times <= 301.)] = .5
        with self.assertRaisesRegex(ValueError, "应为"):
            check_outlet_flow(from_curve(times, released), 600.)

    def test_linear_and_swept_flow_are_not_interchangeable(self):
        times = np.arange(0., 6., 1./60.)
        linear = from_curve(times, np.minimum(times / 5., 1.))
        self.assertEqual(check_outlet_flow(linear, 5.), 1.)
        with self.assertRaisesRegex(ValueError, "出口"):
            check_outlet_flow(linear, 5., reference_half=30.)

    def test_swept_curve_must_debit_the_same_amount_on_both_sides(self):
        from check_visible_sand_volume import swept_release
        times = np.arange(0., 6., 1./60.)
        reference = swept_release(times, 5., 30.)
        self.assertLess(reference[70], .024)
        self.assertEqual(reference[0], 0.)
        self.assertTrue(np.all(reference[times >= 5.] == 1.))
        correct = from_curve(times, reference)
        self.assertEqual(check_outlet_flow(correct, 5., reference_half=30.), 1.)
        for col in (1, 2):
            faulty = correct.copy()
            faulty[120:150, col] += .04
            for pixels in (True, False):
                with self.assertRaisesRegex(ValueError, "出口"):
                    check_outlet_flow(faulty, 5., reference_half=30., pixels=pixels)

    def test_missing_opening_tail_or_intermediate_frames_cannot_pass(self):
        times = np.arange(0., 6., 1. / 30.)
        samples = from_curve(times, np.minimum(1., times / 5.))
        for incomplete in (samples[10:], samples[times <= 5.], samples[::45]):
            with self.assertRaises(ValueError):
                check_outlet_flow(incomplete, 5.)


class VisibleMassRegressions(unittest.TestCase):
    """TC-06: correct ledger and final fill must not hide either visual defect."""

    def replay(self, *, shortfall_before_contact=0., shortfall_after_stop=0.):
        import json
        import tempfile
        from unittest.mock import patch
        from check_visible_sand_volume import check_capture

        frames, samples = [], []
        for i in range(391):
            t = i / 60.
            released = min(t / 5., 1.)
            landed = float(np.interp(t, [0., 1.45, 302/60, 5.35], [0., 0., .9575, 1.]))
            state = dict(upper=1. - released, neck=0., flight=released - landed,
                         landed=landed)
            frames.append(dict(time=t, geometry=dict(radius=195., half_width=28.),
                               draw_state=dict(rendered_particles=int(0. < t < 5.35)),
                               transfer=state))
            below = released
            if i == 70:
                below -= shortfall_before_contact
            if i == 302:
                below -= shortfall_after_stop
            samples.append((t, 1. - released, below))

        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            (folder / "motion.json").write_text(
                json.dumps(dict(period=5., frames=frames)), encoding="utf-8")
            with patch("check_visible_sand_volume.measure", return_value=samples), \
                 patch("check_visible_sand_volume.check_opening_inventory"):
                return check_capture(folder)

    def test_v367_opening_and_tail_are_reported_together(self):
        with self.assertRaises(ValueError) as error:
            self.replay(shortfall_before_contact=.223805, shortfall_after_stop=.044192)
        self.assertIn("首落前", str(error.exception))
        self.assertIn("1.167", str(error.exception))
        self.assertIn("停供后", str(error.exception))
        self.assertIn("5.033", str(error.exception))

    def test_v367_sparse_tail_rejected_even_with_complete_final_fill(self):
        with self.assertRaisesRegex(ValueError, "停供后.*5.033"):
            self.replay(shortfall_after_stop=.044192)

    def test_full_looking_bed_cannot_replace_the_last_airborne_sand(self):
        from check_visible_sand_volume import check_tail_transfer

        end = [dict(time=302/60, transfer=dict(flight=.0425)),
               dict(time=6.5, transfer=dict(flight=0.))]
        # Both synthetic images sum to 100%, but the first has a premature
        # deposit instead of the grains still in flight in the v3.67 ledger.
        with self.assertRaisesRegex(ValueError, "账本在途"):
            check_tail_transfer(end, [(302/60, .000259, .999741), (6.5, 0., 1.)], 5.)
        check_tail_transfer(end, [(302/60, .0425, .9575), (6.5, 0., 1.)], 5.)

    def test_tail_must_explain_later_growth_with_one_fixed_denominator(self):
        from check_visible_sand_volume import check_tail_transfer

        frames = [dict(time=5., transfer=dict(flight=.03)),
                  dict(time=6., transfer=dict(flight=0.))]
        # Both totals are within their individual tolerances, but a 3%
        # visible tail cannot explain 5.65 percentage points of growth.
        with self.assertRaisesRegex(ValueError, "增长"):
            check_tail_transfer(frames, [(5., .03, .948), (6., 0., 1.0045)], 5.)

    def test_missing_or_misaligned_tail_cannot_approve_a_capture(self):
        from check_visible_sand_volume import check_tail_transfer

        frames = [dict(time=5., transfer=dict(flight=.03)),
                  dict(time=6., transfer=dict(flight=0.))]
        for data in ([], [(6., 0., 1.)], [(5.01, .03, .97), (6., 0., 1.)]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                check_tail_transfer(frames, data, 5.)

    def test_in_flight_sand_can_balance_a_still_empty_lower_bulb(self):
        self.assertEqual(self.replay(), 391)


class ApplicationOutletFlowTests(unittest.TestCase):
    def test_selected_timer_drives_the_actual_b13_release_curve(self):
        from grain_style import B13_REFERENCE_RADIUS, hourglass_transit
        from neck_geometry import SandNeck

        # Exercise the same widget methods that select the supply clock and
        # debit the reservoir. No Kivy window or capture files are needed in CI.
        path = ROOT / "main.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        widget = next(node for node in tree.body if getattr(node, "name", "") == "HourglassWidget")
        names = {"_supply_duration", "_supply_elapsed", "_neck_fill_time", "_transfer_timing",
                 "_released_fraction_at", "_upper_sand_fraction", "_outlet_flow"}
        methods = [node for node in widget.body if getattr(node, "name", "") in names]
        self.assertEqual({node.name for node in methods}, names)
        namespace = {"FLOW_RENDERER": "b13"}
        exec(compile(ast.Module(methods, []), str(path), "exec"), namespace)
        model = type("Glass", (), {name: namespace[name] for name in names})()
        model._R_inner = radius = B13_REFERENCE_RADIUS
        model._geom_ready = True
        for duration, half in ((1., 31.), (5., 31.), (10., 31.), (20., 22.), (50., 17.), (6000., 5.)):
            with self.subTest(duration=duration):
                model.duration, model._sand_timing = duration, None
                model._sand_neck = SandNeck(radius, 99., [(half+15., 109.), (half, 80.)],
                                            hourglass_transit(duration, half), 1.)
                model._taper = {"t_in": half, "y_bot": 432.}
                model._lower_sand_top = 51.
                start, cutoff, reserve = model._transfer_timing()
                self.assertEqual(start, 0.)
                reference = min(duration*.16, 1.6*(duration/10.)**.25, 2.28)
                self.assertAlmostEqual(cutoff, duration - .08*reference)
                seconds = np.arange(int(duration)+1)
                discharge = np.array([model._released_fraction_at(t) for t in seconds])
                self.assertTrue(np.all(np.diff(discharge)>0.))
                self.assertAlmostEqual(model._released_fraction_at(duration*.5), .5)
                self.assertLess(cutoff, duration)
                self.assertEqual(model._released_fraction_at(cutoff), 1.)
                self.assertLess(model._released_fraction_at(cutoff-.01), 1.)
                neck = model._sand_neck
                bulb = 4. * radius**3 / 3.
                cap_height = neck.heights[-1] - neck.pole
                cap = cap_height**2 * (radius - cap_height/3.)
                self.assertAlmostEqual(reserve, neck.volumes[-1] / (bulb - cap + neck.volumes[-1]))
                self.assertAlmostEqual(model._upper_sand_fraction(0.) + reserve, 1.)
                times = np.arange(0., duration + 1., .125)
                values = [model._released_fraction_at(t) for t in times]
                model.elapsed = duration
                model._stream_settle_age = .5
                self.assertEqual(model._upper_sand_fraction(), 0.)
                self.assertEqual(model._supply_elapsed, duration)
                try:
                    from check_visible_sand_volume import gentle_release
                    self.assertEqual(model._outlet_flow().release_profile, "gentle-tail-v2")
                    np.testing.assert_allclose(values, gentle_release(times, duration, half),
                                               rtol=0., atol=1.e-9)
                    check_outlet_flow(from_curve(times, np.array(values)), duration,
                                      reference_half=half, release_end=cutoff, gentle_profile="gentle-tail-v2")
                except ValueError as error:
                    raise self.failureException(str(error)) from None

        # Rebuilding the glass at a different scale can change the recovered
        # aperture by one ULP. A paused frame must use the exact posted debit.
        model.duration, model.elapsed = 5., 4.600000000001046
        model._sand_timing = (0., 4.97, .012645134671904203)
        model._sand_active = True
        model._last_release_time = model.elapsed
        model._taper["t_in"] = 35.50365000000001
        model._sand_released = model._released_fraction_at(model.elapsed)
        before = model._upper_sand_fraction()
        model._taper["t_in"] = 35.50365
        self.assertEqual(model._upper_sand_fraction(), before)
        self.assertGreater(model._upper_sand_fraction(model.elapsed - .1), before)


if __name__ == "__main__":
    unittest.main()
