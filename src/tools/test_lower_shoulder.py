"""The lower flare may accept deposited sand only inside the existing glass."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'app'))
from neck_geometry import SandNeck, body_metrics, inner_width
from grain_style import B13_REFERENCE_RADIUS, hourglass_transit
from mound_blend import Shoulder


def glass(width, height, period, *, aperture_ratio=None):
    outer, wall = body_metrics(width, height)
    r = outer - wall
    a = inner_width(period, 2*r)/2 if aperture_ratio is None else aperture_ratio*r
    b = min(.45*outer, max(a+wall+2, 2.2*(a+wall), 1.06*math.sqrt(outer**2-r**2)))-wall
    gap = math.sqrt(outer**2-(a+wall)**2) + .055*height/2 - r
    top = gap + r - math.sqrt(r*r-b*b)
    knee = top - (b-a)*b/math.sqrt(r*r-b*b)
    pts = [(a+(b-a)*u*u,top*u*u+2*knee*u*(1-u)) for u in [i/24 for i in range(24,-1,-1)]]
    scale = r/B13_REFERENCE_RADIUS
    return SandNeck(r,gap,pts,hourglass_transit(period,a/scale),scale)


class CapacityTests(unittest.TestCase):
    def test_round_receiving_bulb_holds_the_whole_charge(self):
        for width, height in [(464, 860), (1602, 2100), (360, 820), (1904, 2496)]:
            for seconds in (1, 2, 3, 4, 5, 15, 50, 600, 360000):
                neck = glass(width, height, seconds)
                r = neck.receiving_radius
                self.assertAlmostEqual((r/neck.radius)**3, neck.charged_volume_ratio, places=12)
                self.assertLess(r, body_metrics(width, height)[0])
                self.assertLess(r-neck.radius, neck.gap)

    def test_contracting_layer_never_rises_or_crosses_the_wall(self):
        import numpy as np
        for size in ((464, 860), (1602, 2100), (360, 820)):
            for seconds in (1, 5, 50, 600, 60000):
                neck = glass(*size, seconds)
                top = math.inf
                for depth in np.r_[np.linspace(2.5, 1., 151), np.linspace(.999, .001, 100)]:
                    fraction = depth * neck.radii[0]**3 / neck.capacity
                    layer = neck.draining_layer(fraction)
                    self.assertLess(layer[0][1], top)
                    top = layer[0][1]
                    self.assertEqual(layer[-1][1], neck.outlet)
                    self.assertTrue(all(x <= np.interp(y, neck.heights, neck.radii) + 1.e-8
                                        for x, y in layer))
                    volume = math.fsum((u-v)*(a*a+a*b+b*b)/3.
                                       for (a,u), (b,v) in zip(layer, layer[1:]))
                    self.assertAlmostEqual(volume / neck.capacity, fraction, places=12)

    def test_tail_is_already_rounding_before_the_last_layer_is_exposed(self):
        for period in (5, 15, 50):
            neck = glass(464, 860, period)
            a = neck.radii[0]
            for depth in (.85, .70, .55):
                side = neck.draining_layer(depth * a**3 / neck.capacity)
                # A flat top as wide as the exit reads as a horizontal bar.
                self.assertLess(side[0][0], .72 * side[-1][0], (period, depth))

    def test_loose_rim_does_not_leave_a_wide_flat_top(self):
        # 15 s, 14.317 s at 60 Hz: the old upper face occupied 85% of
        # the outlet diameter, despite a large air gap beside both edges.
        for size in ((464, 860), (1602, 2100)):
            for period in (5, 15, 50):
                neck = glass(*size, period)
                a = neck.radii[0]
                for depth in (1.23, .98, .75):
                    side = neck.draining_layer(depth * a**3 / neck.capacity)
                    self.assertLess(side[0][0], .65 * a, (size, period, depth))

    def test_exposed_top_never_widens_again_as_the_last_grains_leave(self):
        for period in (1, 5, 15, 50, 600, 360000):
            neck = glass(464, 860, period)
            a = neck.radii[0]
            last = math.inf
            for step in range(190, 0, -1):
                side = neck.draining_layer(step * .01 * a**3 / neck.capacity)
                self.assertLessEqual(side[0][0], last, (period, step))
                last = side[0][0]

    def test_flat_span_uses_the_contour_not_the_number_of_gold_pixels(self):
        import numpy as np
        from check_neck_motion import flat_span
        y, x = np.indices((48, 80))
        flat = (abs(x-40) <= 25) & (y >= 16)
        rounded = flat & ((x-40)**2 + np.minimum(y-41, 0)**2 <= 25**2)
        self.assertEqual(flat_span(flat, 1), 51)
        self.assertLess(flat_span(rounded, 1), 20)
        for mask in (flat, rounded):
            mask[16:25, 40] = False
            mask[3, 23] = True
        self.assertEqual(flat_span(flat, 1), 51)
        self.assertLess(flat_span(rounded, 1), 20)
        self.assertIsNone(flat_span(np.zeros_like(flat), 1))

    def test_no_clearance_means_no_redistribution(self):
        straight = [(3., 1.), (3., .5), (3., 0.)]
        self.assertEqual(SandNeck._round_rim(straight, [0., 0., 0.], 1., 9.), straight)

    def test_existing_room_and_short_oversupply(self):
        for w,h,t in [(464,860,1),(464,860,2),(360,820,4),(400,875,5),(320,800,7),
                      (464,860,5),(464,860,10)]:
            with self.subTest(size=(w,h),period=t):
                neck = glass(w,h,t)
                lift = Shoulder.for_neck(neck)
                self.assertIsNotNone(lift)
                self.assertLessEqual(lift.height, .2*neck.gap)
                self.assertEqual(lift.at(lift.width+1),0.)
                xs = [i * lift.width / 1000 for i in range(1001)]
                extra = sum(2*x*lift.at(x) for x in xs)*lift.width/1000
                self.assertGreater((1+extra/neck.capacity)/neck.charged_volume_ratio,.995)
                self.assertLessEqual(1+extra/neck.capacity,neck.charged_volume_ratio)
                for i,(r,y) in enumerate(zip(neck.radii,neck.heights)):
                    self.assertLessEqual(lift.at(r), neck.gap + neck.sag(r)-y+1e-7)
        for t in (15,50,600,360000):
            self.assertIsNone(Shoulder.for_neck(glass(464,860,t)))

    def test_original_five_and_ten_second_apertures_need_no_shoulder(self):
        # Reproduce the original narrow geometry even after the timer mapping changes.
        for t in (5, 10):
            ratio = .145 * (.098/.145) ** (math.log(t/5.) / math.log(10.))
            neck = glass(464, 860, t, aperture_ratio=ratio)
            self.assertLessEqual(neck.charged_volume_ratio - 1., Shoulder.FREE_VOLUME)
            self.assertIsNone(Shoulder.for_neck(neck))

    def test_contact_curve_and_capacity_share_the_same_flare(self):
        from test_mound_blend import model
        ns, w = model()
        w._lower_shoulder = Shoulder.for_neck(glass(464,860,1))
        w.duration = 1.
        for fraction in (.7,.84,.92,.99,.999,1.):
            w._sand_landed = fraction
            ns["_sync_mound_frame"](w)
            profile = w._mound_profile
            apex = profile.apex_for_fraction(fraction)
            height = [profile.contact(x,apex) for x in profile.xs]
            floor, roof = zip(*(profile.bounds(x) for x in profile.xs))
            weights = profile.heap.weights
            total = sum(a*(b-c) for a,b,c in zip(weights,roof,floor))
            filled = sum(a*(b-c) for a,b,c in zip(weights,height,floor))
            self.assertAlmostEqual(filled/total, fraction, places=9)
            self.assertAlmostEqual(total, profile.heap.capacity, places=6)
            import numpy as np
            np.testing.assert_allclose(profile.contact_np(np.array(profile.xs),apex),
                                       height, rtol=0., atol=1e-10)

if __name__ == '__main__':
    unittest.main()
