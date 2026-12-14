"""The lower flare may accept deposited sand only inside the existing glass."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'app'))
from neck_geometry import SandNeck, body_metrics, inner_width
from grain_style import B13_REFERENCE_RADIUS, hourglass_transit
from mound_blend import Shoulder


def glass(width, height, period):
    outer, wall = body_metrics(width, height)
    r = outer - wall
    a = inner_width(period, 2*r)/2
    b = min(.45*outer, max(a+wall+2, 2.2*(a+wall), 1.06*math.sqrt(outer**2-r**2)))-wall
    gap = math.sqrt(outer**2-(a+wall)**2) + .055*height/2 - r
    top = gap + r - math.sqrt(r*r-b*b)
    knee = top - (b-a)*b/math.sqrt(r*r-b*b)
    pts = [(a+(b-a)*u*u,top*u*u+2*knee*u*(1-u)) for u in [i/24 for i in range(24,-1,-1)]]
    scale = r/B13_REFERENCE_RADIUS
    return SandNeck(r,gap,pts,hourglass_transit(period,a/scale),scale)


class CapacityTests(unittest.TestCase):
    def test_existing_room_and_short_oversupply(self):
        for w,h,t in [(464,860,1),(464,860,2),(360,820,4),(400,875,5),(320,800,7)]:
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
        for t in (5,10,15,50,600,360000):
            self.assertIsNone(Shoulder.for_neck(glass(464,860,t)))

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
