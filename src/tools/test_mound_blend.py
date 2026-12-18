"""Continuous mound geometry must retain the original weighted volume model."""
import ast
from bisect import bisect_right
from copy import deepcopy
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import numpy as np

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src/app'))


def model():
    tree=ast.parse((ROOT/'main.py').read_text(encoding='utf-8'))
    nodes=[deepcopy(n) for n in tree.body if isinstance(n,ast.ClassDef)
           and n.name in ('_MoundArea','_MoundProfile')]
    nodes += [deepcopy(n) for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_smoothstep']
    widget=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='HourglassWidget')
    nodes += [deepcopy(n) for n in widget.body if isinstance(n,ast.FunctionDef) and n.name=='_sync_mound_frame']
    ns=dict(math=math,bisect_right=bisect_right,_np=np,MOUND_AREA_SAMPLES=128,UPPER_ROUGH_PERIOD=48.,
            FLOW_RENDERER="b13")
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'mound-model','exec'),ns)
    cls=ns['_MoundProfile'];xs=np.linspace(-180,180,65)
    a=cls(180,(-.6*np.abs(xs)+np.sin(xs/20)*1.7).tolist())
    b=cls(180,(-.6*np.abs(xs)+np.cos(xs/27)*1.2).tolist())
    w=SimpleNamespace(elapsed=0.,duration=50.,_mound_frames=[(a.shape,a),(b.shape,b)],
                      _mound_frame_k=None,_mound_shape_cache=None,_mound_curve_cache=None,
                      _mound_blend_columns=None, _taper={"t_in": 27.}, _R_inner=180., _sand_landed=.5)
    return ns,w


class MoundBlendTests(unittest.TestCase):
    def test_mound_quad_positions_match_scalar_and_keep_uvs(self):
        import mound_blend
        from array import array
        from unittest.mock import patch

        class Buffer:
            def __init__(self, n):
                self._v = array("f", range(16*n))

            def __len__(self):
                return len(self._v)//16

        carve, edge = Buffer(6), Buffer(6)
        uv = np.asarray(carve._v).reshape(6, 4, 4)[:, :, 2:].copy()
        cols = [(-2., 3., False, 0.), (1., 8.1234567, True, .035),
                (2.7, 7.987654, True, 7.), (3., 7.7, True, 5.),
                (6., 6., True, 2.), (7., 5., False, 0.)]
        for n, strength, diameter in ((6, 1., .8), (5, .37, 2.), (3, 0., 0.), (1, 1., 1.)):
            expected = np.zeros((2, 6, 4, 4), dtype=np.float32)
            expected[:, :, :, 2:] = uv
            for i, ((x, y, free, h), (u, v, other, k)) in enumerate(zip(cols[:n], cols[1:n])):
                expected[0, i, :, :2] = [(x,y), (u,v), (u,20.), (x,20.)]
                if free and other:
                    t = min(1., abs(.5*(x+u)-2.)/max(1.e-9, 2.5*diameter))
                    width = min(3., h, k)*(1.-strength*(1.-t*t*(3.-2.*t)))
                    expected[1, i, :, :2] = [(x,y), (u,v), (u,v-width), (x,y-width)]
            self.assertTrue(mound_blend.write_mound_quads(
                carve, edge, cols[:n], 2., 20., strength, diameter, 3.))
            self.assertEqual(carve._v.tobytes()+edge._v.tobytes(), expected.tobytes())

        before = carve._v.tobytes(), edge._v.tobytes()
        with patch.object(mound_blend, "np", None):
            self.assertFalse(mound_blend.write_mound_quads(carve, edge, cols, 2., 20., 1., 1., 3.))
        self.assertFalse(mound_blend.write_mound_quads(carve, edge, cols*2, 2., 20., 1., 1., 3.))
        self.assertEqual((carve._v.tobytes(), edge._v.tobytes()), before)

    def test_packed_mesh_survives_texture_change_clear_and_reuse(self):
        tree = ast.parse((ROOT/'main.py').read_text(encoding='utf8'))
        nodes = [n for n in tree.body if getattr(n, 'name', '') == '_QuadBand']
        def quad(points, texture):
            return SimpleNamespace(texture=texture,tex_coords=texture)
        env = dict(Quad=quad,BindTexture=SimpleNamespace,Mesh=SimpleNamespace)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'surface','exec'),env)
        initial = (0.,0.,1.,0.,1.,1.,0.,1.)
        a,b = [env['_QuadBand'](3,initial,packed=packed) for packed in (False,True)]
        self.assertEqual(b._v.itemsize,4)
        memory = b._v
        for op,args in [('set',(2,[i/3 for i in range(8)])),
                        ('set_texture',(initial[::-1],)),
                        ('set_uv',(1,range(8),initial)),
                        ('zero',(2,)), ('clear',()), ('set',(0,range(8)))]:
            for item in (a,b):
                getattr(item,op)(*args)
                item.flush()
            self.assertIs(b.mesh.vertices,memory)
            self.assertEqual(np.asarray(a._v,np.float32).tobytes(),b._v.tobytes())

    def test_draw_nodes_reuse_only_static_geometry(self):
        from test_lower_shoulder import Shoulder, glass
        for duration in (1, 5):
            ns, w = model()
            w._lower_shoulder = Shoulder.for_neck(glass(464,860,duration))
            w.duration = duration
            knots = tuple(sorted({180.*math.sin(i*math.pi/64) for i in range(-32,33)}
                                  | {180.*i/32 for i in range(-32,33)}))
            for landed in (.003, .55, .95, .999, 1.):
                w._sand_landed = landed
                ns['_sync_mound_frame'](w)
                profile = w._mound_profile
                apex = profile.apex_for_fraction(landed)
                for fixed in (knots, knots[::2]):
                    for cx,bottom in ((215.5,8.125),(283.375,61.)):
                        actual = w._mound_blend_columns.draw_columns(
                            profile, fixed, apex, cx, bottom)
                        expected = []
                        for x in fixed:
                            y, free, thickness = profile.column(x, apex)
                            expected.append((cx+x, bottom+y, free, thickness))
                        self.assertEqual(actual, expected)

    def test_fixed_contact_grids_are_exact_for_each_new_surface(self):
        from test_lower_shoulder import Shoulder, glass
        for duration in (1, 5, 50):
            ns,w = model()
            w._lower_shoulder = Shoulder.for_neck(glass(464,860,duration))
            w.duration = duration
            for f in (.015,.36,.81,.95,.999,1.):
                w._sand_landed = f
                ns['_sync_mound_frame'](w)
                profile = w._mound_profile
                r=profile.radius
                apex=profile.apex_for_fraction(f)
                for n in (129,257):
                    dxs=[-r+2.*r*i/(n-1) for i in range(n)]
                    vals=profile.grid_heights(n,apex)
                    np.testing.assert_array_equal(vals,[profile.contact(x,apex) for x in dxs])
                    for dx,inv in ((-r,(n-1)/(2*r)),(-r+2.,.773)):
                        table=[0.]*n
                        profile.fill_contact_table(table,dx,inv,apex)
                        self.assertEqual(table,[profile.contact(dx+i/inv,apex) for i in range(n)])

    def test_sustained_feed_preserves_landing_height_and_both_slopes(self):
        ns, w = model()
        w._sand_landed = .855
        reference = w._mound_frames[0][1]
        xs = reference.radius * np.linspace(-.85, .85, 35)
        ref_height = reference.apex_for_fraction(w._sand_landed)
        expected = reference.contact_np(xs, ref_height)
        ns['_sync_mound_frame'](w)
        actual = w._mound_profile
        height = actual.apex_for_fraction(w._sand_landed)
        # Absolute positions include the centre, not just slope differences.
        np.testing.assert_allclose(actual.contact_np(xs, height), expected,
                                   rtol=0., atol=.005 * reference.radius)

    def test_fed_pile_retains_a_free_slope_on_both_sides(self):
        ns, w = model()
        w._sand_landed = .913
        ns['_sync_mound_frame'](w)
        profile = w._mound_profile
        apex = profile.apex_for_fraction(w._sand_landed)
        for side in (-1., 1.):
            xs = side * profile.radius * np.linspace(.16, .53, 9)
            samples = [profile.column(x, apex) for x in xs]
            self.assertTrue(all(free for _, free, _ in samples))
            drops = -np.diff([y for y, _, _ in samples])
            self.assertGreater(min(drops), .012 * profile.radius)
            self.assertGreater(sum(drops), .18 * profile.radius)

    def test_nearly_full_shoulders_keep_sloping_out_to_the_glass(self):
        ns, w = model()
        for landed in (.95, .97, .985):
            w._sand_landed = landed
            ns['_sync_mound_frame'](w)
            profile = w._mound_profile
            for side in (-1., 1.):
                r = side * profile.radius
                inner_drop = profile.shape_at(.43*r) - profile.shape_at(.51*r)
                shoulder_drop = profile.shape_at(.53*r) - profile.shape_at(.61*r)
                with self.subTest(landed=landed, side=side):
                    self.assertGreater(inner_drop, 0.)
                    self.assertGreater(shoulder_drop, .30*inner_drop)
                    self.assertLess(shoulder_drop, 1.8*inner_drop)

    def test_first_deposits_have_shallow_slopes_and_keep_their_volume(self):
        ns, w = model()
        slopes = []
        for fraction in (.0001, .01, .04, .1):
            w._sand_landed = fraction
            ns['_sync_mound_frame'](w)
            profile = w._mound_profile
            slopes.append(profile.slope_l)
            apex = profile.apex_for_fraction(fraction)
            xs = np.asarray(profile.xs)
            edges = np.r_[-profile.radius, .5 * (xs[1:] + xs[:-1]), profile.radius]
            weights = .5 * np.diff(edges * abs(edges))
            floor, roof = np.asarray([profile.bounds(x) for x in xs]).T
            fill = np.asarray([profile.contact(x, apex) for x in xs]) - floor
            self.assertAlmostEqual(np.dot(weights, fill) / np.dot(weights, roof - floor), fraction, places=9)
        self.assertTrue(np.all(np.diff(slopes) > 0.))
        self.assertLess(slopes[0], .25 * slopes[-1])

    def test_phase_boundary_has_no_shape_step(self):
        ns,w=model();sync=ns['_sync_mound_frame']
        w.elapsed=23.999;sync(w);before=np.array(w._mound_shape)
        w.elapsed=24.001;sync(w);after=np.array(w._mound_shape)
        self.assertLess(float(np.max(abs(after-before))),.001)

    def test_paused_phase_reuses_identical_geometry(self):
        ns,w=model();w.elapsed=8.25;ns['_sync_mound_frame'](w);p=w._mound_profile
        ns['_sync_mound_frame'](w);self.assertIs(w._mound_profile,p)

    def test_scalar_volume_fallback_matches_vector_path(self):
        import mound_blend as blend
        ns,w=model();w.elapsed=8.25;ns['_sync_mound_frame'](w)
        expected=[w._mound_profile.apex_for_fraction(f) for f in (.0001,.01,.5,.99)]
        saved=blend.np
        try:
            blend.np=None
            w._mound_frame_k=None;w._mound_blend_columns=None
            ns['_sync_mound_frame'](w)
            actual=[w._mound_profile.apex_for_fraction(f) for f in (.0001,.01,.5,.99)]
        finally:blend.np=saved
        np.testing.assert_allclose(actual,expected,rtol=0,atol=1e-8)

    def test_blended_contact_has_exact_weighted_volume(self):
        ns,w=model();sync=ns['_sync_mound_frame']
        for time in (0.,.001,8.,23.999,24.,47.999,48.):
            w.elapsed=time;sync(w);p=w._mound_profile;r=p.radius
            for fraction in (0.,.0001642267,.0028622372,.1,.5,.95,1.):
                apex=p.apex_for_fraction(fraction);volume=capacity=0.
                for i,x in enumerate(p.xs):
                    left=(p.xs[i-1]+x)/2 if i else -r
                    right=(x+p.xs[i+1])/2 if i+1<len(p.xs) else r
                    weight=(right*abs(right)-left*abs(left))*.5
                    floor,roof=p.bounds(x)
                    volume+=weight*(p.contact(x,apex)-floor);capacity+=weight*(roof-floor)
                self.assertAlmostEqual(volume/capacity,fraction,places=9)
                self.assertTrue(np.allclose(p.contact_np(np.array(p.xs),apex),
                                            [p.contact(x,apex) for x in p.xs],rtol=0,atol=1e-10))


if __name__=='__main__':unittest.main()
