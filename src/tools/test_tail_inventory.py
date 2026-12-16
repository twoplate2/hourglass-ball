"""Physical limits and actual final composite, independent of the renderer."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_tail_inventory import maximum_gap, volume_margin, missing_runs, check_trace


class CapacityTests(unittest.TestCase):
    def test_hairline_in_final_layer_is_not_the_live_stream(self):
        import numpy as np
        from check_tail_inventory import has_neck_seam
        # 1px of continuous sand on an otherwise empty lip. Work on
        # a same-state image rendered without the airborne particles.
        mask = np.zeros((16,40),dtype=bool)
        geo = dict(cx=20.,half_width=10.,outlet_y=8.)
        mask[7,10:30]=True
        self.assertTrue(has_neck_seam(mask,geo))
        mask[7,15:25]=False
        self.assertFalse(has_neck_seam(mask,geo))
        mask[3,10:30]=True
        self.assertFalse(has_neck_seam(mask,geo))
        mask[7,10:30:2]=True
        self.assertFalse(has_neck_seam(mask,geo))

    def test_spherical_cap_and_mass_units(self):
        r, g = 194.98868421, 27.81960049
        self.assertAlmostEqual(maximum_gap(r, g, 1.), g)
        self.assertAlmostEqual(maximum_gap(r, g, .5), g+r)
        self.assertAlmostEqual(maximum_gap(r, g, .9986792845), 36.0603, places=3)
        self.assertIsNone(maximum_gap(r, g, .9986792845 * 1.0042529))
        for invalid in (-1., math.inf, math.nan):
            with self.assertRaises(ValueError):
                maximum_gap(r, g, invalid)

    def test_two_adjacent_samples_exclude_even_a_wider_jet(self):
        for target in (59.0796, 60.3435):
            self.assertLess(volume_margin(194.99, 27.82, target-4, 1.5*28.2734, 1.), 0.)
        self.assertGreater(volume_margin(194.99, 27.82, 32., 28.2734, 1.), 0.)
        self.assertGreater(volume_margin(194.99, 27.82, 56., 28.2734, .96), 0.)

    def test_disappearance_requires_airborne_mass_and_identical_images(self):
        self.assertEqual(missing_runs([(10, .001, True), (11, .001, True),
                                      (12, .001, False), (13, .001, True),
                                      (14, 0., True)]), [(10, 11), (13, 13)])
        self.assertEqual(missing_runs([(6, .01, False), (7, 0., True)]), [])


    def test_mass_without_a_matching_anchor_is_detected(self):
        def row(i, live, grains, hits):
            air = sum(x[2] for x in live)
            return dict(time=i/60., index=i, transfer=dict(flight=air, landed=1.-air),
                        live=live, pending=0., grains=grains, impacts=hits, radius=208.845)
        packet = [.98, 2, .01, 1., 9., 2., 36.]
        grain = [(980000*2+1)*16384, 1., 9., .8]
        first = row(60, [packet], [grain], [])
        last = row(61, [], [], [[.98, 2, .01]])
        self.assertEqual(check_trace([first,last],1.)["missing_anchor_frames"], [])
        for wrong in ([], [[11,1.,9.,.8]], [[grain[0],1.,15.,.8]]):
            first["grains"] = wrong
            self.assertEqual(check_trace([first,last],1.)["missing_anchor_frames"], [60])
        with self.assertRaises(ValueError):
            check_trace([first, row(61,[],[],[])],1.)
        with self.assertRaises(ValueError):
            check_trace([first,last,last],1.)

if __name__ == "__main__":
    unittest.main()
