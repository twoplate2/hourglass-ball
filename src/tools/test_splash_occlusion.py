"""Actual drawing paths must not paint buried splash grains through the pile."""
import ast
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import numpy as np
from test_splash_colours import FakeColor, FakeRect, FakeGroup

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src/app'))


def draw_method():
    tree=ast.parse((ROOT/'main.py').read_text(encoding='utf-8'))
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='HourglassWidget')
    method=next((n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_draw_splashes'),None)
    if method is None:
        redraw=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='redraw')
        i=next(i for i,n in enumerate(redraw.body) if isinstance(n,ast.Assign)
               and any(isinstance(t,ast.Name) and t.id=='_batch' for t in n.targets))
        method=ast.parse('def _draw_splashes(self): pass').body[0]
        method.body=redraw.body[i:i+2]
    module=ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[]))
    ns=dict(Color=FakeColor,Rectangle=FakeRect,SAND_MATERIAL_GRAIN=.35)
    exec(compile(module,'main.py:splash_drawing','exec'),ns)
    return ns['_draw_splashes']


def carve(x0,y0,x1,y1):
    return [x0,y0,0,0,x1,y1,1,0,x1,100,1,1,x0,100,0,1]


def render(batch,xs,ys,hws,hhs,curve):
    captured=[]
    def submit(n,x,y,hw,hh):captured.append((n,np.array(x),np.array(y),np.array(hw),np.array(hh)))
    def tinted(n,x,y,hw,hh,rgba):submit(n,x,y,hw,hh)
    w=SimpleNamespace(_sn=len(xs),sx=np.array(xs,float),sy=np.array(ys,float),
        srw=np.array(hws,float),srh=np.array(hhs,float),_mound_carve=SimpleNamespace(_v=curve),
        _lower_sand_bot=0,_R_inner=209.,_splash_group=FakeGroup(),_splash_rects=[],
        svy=np.full(len(xs),-20.),srest=np.zeros(len(xs)),sstill=np.zeros(len(xs)),
        sgd=np.full(len(xs),.81),shh=np.array(hhs,float),
        sand_base=(.8,.6,.3),sand_light=(.95,.8,.5),_splash_color=SimpleNamespace(rgba=(1,1,1,1)),
        _splash_batch=SimpleNamespace(update_arrays=submit,update_tinted_arrays=tinted) if batch else None)
    w._sync_rects_arrays=lambda group,rects,*args:submit(*args)
    original=[v.copy() for v in (w.sx,w.sy,w.srw,w.srh)]
    draw_method()(w)
    if not batch:
        submit(w._sn,w.sx,w.sy,[r.size[0]/2 for r in w._splash_rects[:w._sn]],
               [r.size[1]/2 for r in w._splash_rects[:w._sn]])
    for a,b in zip(original,(w.sx,w.sy,w.srw,w.srh)):np.testing.assert_array_equal(a,b)
    return captured[-1]


class SplashOcclusionTests(unittest.TestCase):
    def test_native_splash_geometry_and_colour_match_the_reference(self):
        import ctypes
        import os
        import shutil
        import subprocess
        import tempfile
        from copy import deepcopy
        import splash_motion
        import splash_native
        from short_grain_stream import visible_splash_sizes, splash_colours

        folder = ROOT / "src/build/recipes/b13raster"
        compiler = shutil.which("cl" if os.name == "nt" else "cc")
        if not compiler:
            self.skipTest("A C compiler is required for native splash checks")
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / ("splash.dll" if os.name == "nt" else "splash.so")
            cmd = ([compiler, "/nologo", "/O2", "/LD", str(folder / "splash.c"),
                    "/link", "/OUT:" + str(lib)] if os.name == "nt" else
                   [compiler, "-O3", "-std=c99", "-ffp-contract=off", "-shared", "-fPIC",
                    str(folder / "splash.c"), "-o", str(lib), "-pthread", "-lm"])
            subprocess.run(cmd, cwd=tmp, check=True)
            library = ctypes.CDLL(str(lib))
            try:
                with patch.object(splash_native, "_library", return_value=library):
                    splash_native.functions.cache_clear()
                    funcs = splash_native.functions()
                    self.assertIsNotNone(funcs)
                    self._check_motion(splash_native)
                    rng = np.random.default_rng(3191)
                    profile = carve(-80, 43, 0, 80) + carve(0, 79, 3, 78) + carve(3, 78, 80, 42)
                    for n in (1, 63, 64, 65, 511, 512, 513, 1025, 2231):
                        w = SimpleNamespace(_sn=n, _R_inner=90., _lower_radius=90.25, _cx=0.,
                                            _lower_sand_bot=10., _lower_y_c=100.25,
                                            _taper={'t_in':14.}, sand_base=(.8,.6,.3),
                                            sand_light=(.95,.84,.56))
                        w.sx = rng.uniform(-92., 92., n)
                        w.sx[:min(4,n)] = [0., -80., 80., 3.][:n]
                        w.sy = rng.uniform(36., 83., n)
                        w.svx, w.svy = rng.uniform(-58., 58., (2,n))
                        w.srw, w.srh, w.shh, w.shw = rng.uniform(.45, 3., (4,n))
                        w.sgd = rng.uniform(.8, 1.2, n)
                        w.srest, w.sstill = rng.integers(0,2,(2,n)).astype(float)
                        w.shas = w.sstill.copy()
                        for contact in (None, (0., 14., 12.)):
                            h, v, surface = visible_splash_sizes(
                                n, w.sx, w.sy, w.srw, w.srh, profile, 10., draw_scale=.93,
                                return_surface=True)
                            rgb = splash_colours(n,w.sx,w.sy,w.svy,w.srest,w.sstill,w.sgd,w.shh,
                                                  profile,10.,w.sand_base,w.sand_light,.35,
                                                  contact=contact,svxs=w.svx,surface=surface)
                            result = splash_native.appearance(w, profile, .93, .35, contact)
                            for actual, expected in zip(result, (h, v, rgb)):
                                np.testing.assert_array_equal(actual, expected)
                        table = rng.uniform(26., 70., 129)
                        ref = deepcopy(w)
                        with patch.object(splash_native, "functions", return_value=None):
                            splash_motion.follow_rising_impact(ref, 6., .008, table, .71)
                        self.assertTrue(splash_native.carry(w, 6., .008, table, .71))
                        for key in ('sx','sy','svx','svy','srest','sstill','shas'):
                            np.testing.assert_array_equal(getattr(w,key),getattr(ref,key))
                    w.sx = w.sx[:-1]
                    self.assertIsNone(splash_native.appearance(w, profile, .93, .35, None))
                    self.assertFalse(splash_native.carry(w, 6., .008, table, .71))
            finally:
                splash_native.functions.cache_clear()
                if os.name == "nt":
                    import _ctypes
                    _ctypes.FreeLibrary(library._handle)

    def _check_motion(self, native):
        from copy import deepcopy
        import splash_motion
        rng = np.random.default_rng(372)
        cx, radius, center, inv = 101., 90., 98., .7
        for n in (1, 32, 127, 128, 129, 513, 2194):
            fields = ("sx","sy","svx","svy","sgd","shw","shh","srest","sstill",
                      "shas","sdt","saway","srw","srh")
            for case in range(8):
                w = SimpleNamespace(_sn=n, _cx=cx, _contact_flow_diameter=lambda: 17.,
                                    _splash_limits=(5., 3., .42, .22, .86 if case%2 else 0.),
                                    _splash_stats=dict(glass=0, expired=0, reentered=0, settled=0))
                w.sx = rng.uniform(8., 194., n)
                w.sy = rng.uniform(32., 103., n)
                w.svx, w.svy = rng.uniform(-120., 120., (2,n))
                w.shw, w.shh, w.sgd, w.srw, w.srh = rng.uniform(.5, 2., (5,n))
                w.srest = rng.choice([0., .41, .42, .43], n)
                w.sstill = rng.choice([0., .21, .22], n)
                w.shas, w.saway = rng.integers(0, 2, (2,n)).astype(float)
                w.sdt = rng.choice([.0, .01, .05, 1./165], n)
                table = rng.uniform(35., 65., 129)
                jet = (49., 97., 2./3., np.full(32, 96.), np.full(32, 104.))
                # Include a trajectory through the jet whose two ends are clear.
                if n >= 32:
                    w.shas[:10] = 0.
                    w.sx[0], w.sy[0], w.svx[0], w.svy[0] = 90., 91., 440., 1.
                    w.sdt[0], w.saway[0], w.srest[0] = .05, 1., 0.
                    w.svx[1:4] = [np.nextafter(5., 0.), 5., np.nextafter(5., 10.)]
                    w.srest[1:4], w.sx[1:4], w.sy[1:4], w.sdt[1:4] = .41, 11.5, 58., .01
                    table[:3] = [50., 52., 54.]
                    w.sdt[4:8] = 0.
                baseline = deepcopy(w)
                for _ in range(4):
                    args = (table, radius, inv, 8., center, 430., jet)
                    keep = splash_motion._vector(baseline, *args)
                    result = native.advance(w, *args)
                    self.assertIsNotNone(result)
                    np.testing.assert_array_equal(result, keep)
                    self.assertEqual(w._splash_stats, baseline._splash_stats)
                    for key in fields:
                        np.testing.assert_array_equal(getattr(w,key), getattr(baseline,key), err_msg=key)
                    table += rng.uniform(-1., 1., len(table))

    def test_reuse_centre_samples_without_changing_corner_occlusion_or_tint(self):
        from short_grain_stream import visible_splash_sizes, splash_colours, mound_surface_at
        curve = carve(-20, 102, 20, 98)
        rng = np.random.default_rng(419)
        n = 1500
        x, y = rng.uniform(-22., 22., n), rng.uniform(90., 111., n)
        hw, hh = rng.uniform(.5, 2., (2,n))
        sizes = (n,x,y,hw,hh,curve,1.)
        a,b = visible_splash_sizes(*sizes,draw_scale=.91)
        u,v,centres = visible_splash_sizes(*sizes,draw_scale=.91,return_surface=True)
        np.testing.assert_array_equal(a,u)
        np.testing.assert_array_equal(b,v)
        np.testing.assert_array_equal(centres,mound_surface_at(x,curve,1.))
        args = (n,x,y,rng.normal(size=n),rng.integers(0,2,n),np.zeros(n),
                rng.random(n),hh,curve,1.,(.81,.61,.32),(.95,.8,.5),.35)
        opts = dict(svxs=rng.uniform(-50.,50.,n),contact=(0.,18.,22.))
        expected = splash_colours(*args,**opts)
        with patch('short_grain_stream.mound_surface_at', side_effect=AssertionError):
            result = splash_colours(*args, surface=centres, **opts)
        np.testing.assert_array_equal(result,expected)

    def test_buried_grains_have_no_visible_quad_in_either_path(self):
        for batch in (False,True):
            n,x,y,hw,hh=render(batch,[5,10,15],[1,10,15],[1]*3,[1]*3,carve(0,10,20,10))
            self.assertEqual(n,3)
            np.testing.assert_array_equal(hw,[0,1,1])
            np.testing.assert_array_equal(hh,[0,1,1])

    def test_visible_downhill_corner_is_retained(self):
        for batch in (False,True):
            result=render(batch,[0],[100],[1.5],[.5],carve(-2,103,2,99))
            self.assertEqual(result[3][0],1.5)

    def test_empty_frame_still_clears_both_paths(self):
        for batch in (False,True):
            result=render(batch,[],[],[],[],carve(0,10,20,10))
            self.assertEqual(result[0],0)

    def test_scalar_without_numpy_has_the_same_occlusion(self):
        from short_grain_stream import visible_splash_sizes
        with patch.dict(sys.modules,{'numpy':None}):
            hw,hh=visible_splash_sizes(3,[5,10,15],[1,10,15],[1]*3,[1]*3,carve(0,10,20,10),0)
        self.assertEqual(hw,[0,1,1]);self.assertEqual(hh,[0,1,1])


if __name__=='__main__':unittest.main()
