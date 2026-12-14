"""Near-full acceptance at equal deposited mass, independently of the clock."""
from pathlib import Path
import math
import sys
import unittest
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from test_mound_blend import model


class ShoulderGeometryTests(unittest.TestCase):
    def setUp(self):
        self.ns, self.w = model()

    def snapshot(self, fraction):
        w = self.w
        w._sand_landed = fraction
        self.ns["_sync_mound_frame"](w)
        p = w._mound_profile
        top = p.apex_for_fraction(fraction)
        x = np.array(p.xs)
        z = p.contact_np(x, top)
        floor, roof = np.array([p.bounds(t) for t in x]).T
        edges = np.r_[-p.radius, (x[:-1] + x[1:]) / 2, p.radius]
        areas = .5 * np.diff(edges * np.abs(edges))
        self.assertAlmostEqual((z-floor) @ areas / ((roof-floor) @ areas), fraction, places=9)
        self.assertTrue(np.all((floor <= z) & (z <= roof)))
        return x/p.radius, (2*p.radius-z)/p.radius, (roof-z)/p.radius

    def test_free_flank_not_an_offset_glass_arc(self):
        for mass, drop, bend, gap in [(.95, 31., 1.25, 11.), (.975, 28., 1.85, 7.)]:
            x, depth, clearance = self.snapshot(mass)
            for side in (-1, 1):
                with self.subTest(mass=mass, side=side):
                    pos = side * np.array([32., 64., 96.])/195.
                    a,b,c = 195. * np.interp(pos, x, depth)
                    self.assertGreater(c-a, drop)
                    self.assertLess(abs(b-.5*(a+c)), bend)
                    self.assertGreater(clearance[64]*195., gap)
                    self.assertGreater(np.min(np.interp(pos, x, clearance)), 0.)
                    # Sharp kinks in the outer flank can fool the three-point test.
                    slope = np.diff(depth[64::side])*64.
                    free = clearance[64::side] > 1.e-7
                    inside = free[2:] & free[1:-1] & free[:-2]
                    turns = np.abs(np.diff(np.arctan(slope)))[inside]
                    self.assertLess(np.max(turns), math.radians(7.))

    def test_no_frozen_crest_or_last_frame_refill(self):
        previous = None
        for mass in np.r_[np.linspace(.86,.99,131),1.-np.geomspace(.0099,1.e-7,101),1.]:
            x, depth, clearance = self.snapshot(mass)
            if mass < 1.:
                self.assertGreater(clearance[64],0.)
            else:
                self.assertLess(max(clearance), 1.e-10)
            if previous is not None:
                self.assertLessEqual(np.max(depth-previous),1.e-7)
            previous=depth

    def test_fixed_capacity_on_short_timer(self):
        from mound_blend import Shoulder
        from test_lower_shoulder import glass
        self.w.duration = 1.
        self.w._lower_shoulder = Shoulder.for_neck(glass(464,860,1))
        capacity=[]
        for mass in (.01,.3,.69,.78,.95,.9999,1.):
            self.snapshot(mass)
            capacity.append(self.w._mound_profile.heap.capacity)
        self.assertLess(np.ptp(capacity),1e-6)

    def test_cached_height_tracks_mass_after_timer_stops(self):
        self.w.elapsed = self.w.duration
        for fraction in (.95, .975, .991, .996, .998, .9999, 1.):
            _, before, _ = self.snapshot(fraction)
            self.w.elapsed += .01
            _, after, _ = self.snapshot(fraction)
            np.testing.assert_array_equal(after, before)

    def test_short_flare_midpoint_does_not_leave_a_last_grain_step(self):
        from mound_blend import Shoulder
        from test_lower_shoulder import glass
        neck = glass(464, 860, 1)
        p = self.ns["_MoundProfile"]
        self.w._R_inner = radius = neck.radius
        self.w.duration = 1.
        self.w._lower_shoulder = Shoulder.for_neck(neck)
        profile = p(radius, (-.60 * np.abs(np.linspace(-radius, radius, 65))).tolist())
        self.w._mound_frames = [(profile.shape,profile)]
        _, _, gap = self.snapshot(.99961)
        self.assertLess(max(gap) * radius, 1.)

    def test_free_surface_has_no_step_when_flare_is_available(self):
        from mound_blend import Shoulder
        from test_lower_shoulder import glass
        self.w.duration = 1.
        self.w._lower_shoulder = Shoulder.for_neck(glass(464,860,1))
        for mass in (.95,.975):
            _, depth, clearance = self.snapshot(mass)
            for side in (-1,1):
                gradient = 64. * np.diff(depth[64::side])
                free = clearance[64::side] > 1.e-7
                turns = np.abs(np.diff(np.arctan(gradient)))
                self.assertLess(max(turns[free[:-2] & free[1:-1] & free[2:]]), math.radians(7.))


class FinalPacketTests(unittest.TestCase):
    def test_tracked_samples_persist_until_their_own_contact(self):
        import b13_stream as renderer
        from volume_transport import volume_flow
        flow=volume_flow(50.,20.)
        w=SimpleNamespace(pn=2, _cx=232., _neck_y=430., _taper={"y_bot":430.},
                          pbt=np.array([49.982,49.988]),pquiet=np.array([2.,2.]),
                          pmass=np.array([.00001,.000002]),px=np.array([232.,235.]),
                          py=np.array([410.,412.]))
        def sample():
            return renderer._tail_packet_grains(w,None,50.35,flow,1.,1.,97)
        first=sample()
        self.assertGreaterEqual(len(first.serial),2)
        self.assertEqual(len(set(first.serial)),len(first.serial))
        for name in ("pbt","pquiet","pmass","px","py"):
            setattr(w,name,getattr(w,name)[1:])
        w.pn=1
        second=sample()
        self.assertTrue(set(second.serial)<set(first.serial))
        self.assertEqual((second.x[0],second.depth[0]),(3.,18.))
        w.pn=0
        self.assertEqual(len(sample().serial),0)

    def test_sparse_tail_cannot_hide_behind_a_solid_impact_cap(self):
        import ast
        source = Path(__file__).resolve().parents[2] / "main.py"
        tree = ast.parse(source.read_text(encoding="utf8"))
        widget = next(n for n in tree.body if getattr(n, "name", "") == "HourglassWidget")
        draw = next(n for n in widget.body if getattr(n, "name", "") == "_draw_contact_grains")
        methods = {"FLOW_SHRINK_MIN": .87}
        exec(compile(ast.Module([draw], []), "contact", "exec"), methods)
        segments = {1: None}
        band = SimpleNamespace(clear=segments.clear, set=segments.__setitem__, flush=lambda: None)
        w = SimpleNamespace(pn=4, _sand_neck=object(), _sand_released=1., _sand_landed=.999997,
                            _mound_profile=SimpleNamespace(column=lambda x, a: (90., True, 70.)),
                            _last_impact_clock=1., _mound_flow_clock=1., _contact_grains=band,
                            _taper={"t_in":28., "y_bot":400.}, _R_inner=195., _neck_y=430.,
                            _mound_apex=lambda:90., _cx=0., _lower_sand_bot=0.,
                            _mound_draw_top=lambda:390., _contact_grain_color=SimpleNamespace(),
                            _sand_material=None, sand_base=(1.,.5,.2))
        methods[draw.name](w)
        self.assertFalse(segments)
        w._sand_landed=.99
        methods[draw.name](w)
        self.assertGreater(segments[4][7], 91.)


if __name__ == "__main__":
    unittest.main()
