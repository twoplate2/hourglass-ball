"""Rendering contract: finite short grains, actual front/tail, no phantom sand."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from short_grain_stream import grain_pitch, flow_phase, stream_limits, motion_parameters


class ShortGrainTests(unittest.TestCase):
    def test_speed_is_not_controlled_by_grain_size(self):
        fine = motion_parameters(12, 1, 400, 1)
        coarse = motion_parameters(12, 3, 400, 1)
        self.assertEqual(fine[:2], coarse[:2])

    def test_speed_is_screen_relative_and_accelerates(self):
        v, g, rate = motion_parameters(12, 2, 400, 1)
        big = motion_parameters(24, 4, 800, 1)
        self.assertGreaterEqual(v, 3 * 24)
        self.assertGreater(g, 0)
        self.assertAlmostEqual(big[0], 2*v)
        self.assertAlmostEqual(big[1], 2*g)
        self.assertAlmostEqual(big[2], rate)

    def test_empty_has_no_stream(self):
        self.assertIsNone(stream_limits([], 100, 0, 2, False))

    def test_front_does_not_instantly_reach_mound(self):
        top, bottom = stream_limits([96, 90], 100, 0, 2, False)
        self.assertLessEqual(top, 100)
        self.assertGreaterEqual(bottom, 88)

    def test_contact_ends_inside_actual_surface(self):
        top, bottom = stream_limits([96, 32], 100, 30, 2, True)
        self.assertLess(bottom, 30)
        self.assertGreater(bottom, 27)

    def test_tail_does_not_reconnect_to_empty_neck(self):
        top, bottom = stream_limits([43, 40], 100, 0, 2, False)
        self.assertLess(top, 50)
        self.assertLess(bottom, top)

    def test_grain_scales_with_canvas(self):
        self.assertAlmostEqual(grain_pitch(400, 1.8) / grain_pitch(150, 1.8), 400 / 150)

    def test_settings_remain_distinct(self):
        sizes = [grain_pitch(180, c) for c in (1, 1.4, 1.8, 2.2, 2.6, 3)]
        self.assertTrue(all(a < b for a, b in zip(sizes, sizes[1:])))

    def test_phase_is_bounded_and_pause_is_exact(self):
        for t in (0, 1, 25, 360000):
            self.assertTrue(0 <= flow_phase(t) < 4096)
            self.assertEqual(flow_phase(t), flow_phase(t))

    def test_phase_wrap_matches_hash_period(self):
        self.assertAlmostEqual(flow_phase(1), flow_phase(1 + 4096 / 12), places=9)
        for rate in (70.3, 121.7, 250.2):
            boundary = 4096 / rate
            before = flow_phase(boundary - .001, rate)
            after = flow_phase(boundary + .001, rate)
            self.assertAlmostEqual((after-before) % 4096, .002*rate, places=8)


class B13StreamTests(unittest.TestCase):
    def test_steady_core_stays_near_the_centre_through_passing_packets(self):
        import numpy as np
        from b13_stream import _ribbon_profile

        for seed in (13, 97, 191):
            offsets, radii = [], []
            for time in np.linspace(10., 13., 91):
                depths, centre, radius, *_ = _ribbon_profile(time, 50., 17., 240., 1., 245., 0., seed)
                offsets.append(np.interp(90., depths, centre))
                radii.append(np.interp(90., depths, radius))
            self.assertLess(np.ptp(offsets), .23 * np.mean(radii))

    def test_opening_carrier_keeps_its_mass_and_starts_with_a_grain_sized_share(self):
        from b13_stream import opening_contact_shares

        samples = opening_contact_shares(50., 20.46, 449., 1., 97, 1)
        self.assertAlmostEqual(sum(weight for _, _, _, weight in samples), 1.)
        self.assertLess(samples[0][-1], .01)
        self.assertTrue(all(weight > 0. for _, _, _, weight in samples))

    def test_detached_core_tapers_and_steady_mottle_accelerates_downstream(self):
        import numpy as np
        from b13_stream import _ribbon_profile

        for half in (17., 25.):
            z, _, radius, *_ = _ribbon_profile(50.35, 50., half, 25., 1., 40., 0., 97)
            self.assertLess(np.interp(z[0] + 6., z, radius), .3 * half)
        first = _ribbon_profile(10., 50., 17., 300., 1., 310., 0., 97)
        later = _ribbon_profile(10.02, 50., 17., 300., 1., 310., 0., 97)
        def displacement(depth):
            phase = np.interp(depth, first[0], first[4])
            return np.interp(phase, later[4], later[0]) - depth
        self.assertGreater(displacement(150.), 1.3 * displacement(30.))

    def test_empty_cup_waits_for_visible_grains_at_the_floor(self):
        from b13_stream import first_visible_floor_contact, sample_grains
        import numpy as np

        for period, scale, seed in ((50., 1., 97), (5., .7, 13), (60000., 1.5, 29)):
            half, floor = 20.46681, 449.0098
            t = first_visible_floor_contact(period, half, floor, scale, seed)
            def crossing_count(clock):
                grains = sample_grains(clock, period, half, floor, scale, floor + 100.,
                                       floor_depth=floor, opening_seed=seed)
                return np.count_nonzero(grains.depth >= floor)
            self.assertLess(crossing_count(t - .0001), 3)
            self.assertGreaterEqual(crossing_count(t + .0001), 3)

    def test_airborne_edges_vary_independently_while_the_lip_stays_full(self):
        import numpy as np
        from b13_stream import _ribbon_profile
        from grain_style import hourglass_transit

        edges = []
        downstream = []
        transit = hourglass_transit(50., 17.)
        delay = (transit.age_at(140.) - transit.age_at(70.)) / transit.lane_factor(.8, 0.)
        for t in np.linspace(10., 13., 91):
            z, center, radius, *_ = _ribbon_profile(t, 50., 17., 240., 1., 245., 0., 97)
            self.assertAlmostEqual(radius[0], 17.)
            self.assertAlmostEqual(center[0], 0.)
            edges.append([np.interp(70., z, radius - center),
                          np.interp(70., z, radius + center)])
            z, center, radius, *_ = _ribbon_profile(t + delay, 50., 17., 240., 1., 245., 0., 97)
            downstream.append([np.interp(140., z, radius - center),
                               np.interp(140., z, radius + center)])
        sides = np.asarray(edges)
        # At normal size each side must change by more than a grain diameter.
        self.assertTrue((np.ptp(sides, axis=0) > 2.).all(), np.ptp(sides, axis=0))
        self.assertLess(abs(np.corrcoef(sides.T)[0, 1]), .8)
        for upstream, later in zip(sides.T, np.asarray(downstream).T):
            self.assertGreater(np.corrcoef(upstream, later)[0, 1], .95)

    def test_original_flight_curve_still_bounds_dilute_transit(self):
        from grain_style import b13_depth, b13_flight

        # This curve still sets the empty-cup flight limit for a dilute jet.
        for depth, limits in ((0., (16., 24.)), (4.5, (18., 29.)),
                              (18., (32., 49.)), (216., (160., 212.)),
                              (427., (190., 232.))):
            age = b13_flight(depth, 20.)
            speed = (b13_depth(age + .001, 20.) - b13_depth(age, 20.)) / .001
            self.assertTrue(limits[0] < speed < limits[1], (depth, speed))

    def test_widget_cuts_off_at_the_bell_and_drains_only_the_free_gap(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import numpy as np
        from b13_stream import install, REFERENCE_HALF, REFERENCE_RADIUS

        class Widget:
            def _build_dynamic_canvas(self):
                pass
            def _draw_stream(self):
                raise AssertionError('unexpected fallback')

        install(Widget)
        def positions(duration, at):
            w = Widget()
            w._cx, w._R_inner, w._neck_y, w._lower_sand_bot = 200., REFERENCE_RADIUS, 450., 10.
            w._taper = {'t_in': REFERENCE_HALF, 'y_bot': 460.}
            w._sand_neck = SimpleNamespace(opening=lambda t: (0., None, 0.), first_exit_lift=0.)
            w.get_mound_top_y = lambda: 10.
            w.duration = duration
            w._opening_seed = 17
            w.elapsed, w._stream_settle_age = min(at, duration), max(0., at - duration)
            w._sand_active, w.pn, w.sand_base = True, 50, (.84, .64, .38)
            w._mound_carve = SimpleNamespace(_v=[])
            w._b13_mesh = SimpleNamespace(surface_x=np.arange(10.), bowl=np.full(10, 10.), update=Mock())
            w._draw_stream()
            return w._b13_mesh.update.call_args.args[0]

        with patch.object(sys.modules[__name__], 'SAND_MATERIAL_COARSE', 1.8, create=True):
            self.assertGreater(len(positions(1., .55).serial), 300)
            trailing = positions(1., 1.03)
            self.assertGreater(len(trailing.serial), 0)
            self.assertGreater(trailing.depth.min(), 4.)
            self.assertEqual(len(positions(1., 1.45).serial), 0)
            self.assertGreater(len(positions(20., 1.45).serial), 300)

    def test_visible_grains_accelerate_in_wide_and_narrow_streams(self):
        import numpy as np
        from b13_stream import REFERENCE_RADIUS, sample_grains
        from neck_geometry import inner_width

        profiles = {}
        for duration in (1., 2., 5., 20., 50., 6000., 360000.):
            with self.subTest(duration=duration):
                half = inner_width(duration, 2.*REFERENCE_RADIUS) / 2.
                t = min(3., .75 * duration)
                a = sample_grains(t, duration, half, 433.)
                dt = 1. / 120.
                b = sample_grains(t + dt, duration, half, 433.)
                _, i, j = np.intersect1d(a.serial, b.serial, return_indices=True)
                speeds = (b.depth[j] - a.depth[i]) / dt
                self.assertTrue(np.all(speeds > 0.))
                profile = []
                for z in (3, 100, 390):
                    band = abs(a.depth[i]-z) < 5
                    self.assertGreater(band.sum(), 10)
                    profile.append(np.median(speeds[band]))
                self.assertTrue(np.all(np.diff(profile) > 0.), profile)
                profiles[duration] = np.array(profile)
        # Shorter timers move the same charged volume through a wider mouth.
        # A single fixed launch speed across unrelated apertures would ignore
        # that capacity. The 50 s first-contact targets are checked separately.
        for faster, slower in ((1., 2.), (2., 5.), (5., 20.)):
            np.testing.assert_array_less(profiles[slower], profiles[faster])

    def test_line_fallback_keeps_grain_identity_and_short_strokes(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import numpy as np
        from b13_stream import LineStream, REFERENCE_HALF, REFERENCE_RADIUS, sample_grains

        pools = {(shade, 1): (SimpleNamespace(add=lambda line: None), None, []) for shade in range(3, 8)}
        w = SimpleNamespace(_R_inner=REFERENCE_RADIUS, _cx=250., _neck_y=450.,
                            _taper={"t_in": REFERENCE_HALF, "y_bot": 460.},
                            _lower_y_c=210., _lower_sand_bot=1.,
                            _stream_pools=pools, _stream_counts=dict.fromkeys(pools, 0))
        lines = LineStream(w)
        grains = sample_grains(.05, 1., REFERENCE_HALF, 400.)
        subset = sample_grains(.05, 1., REFERENCE_HALF, 400., stride=lines.stride)
        np.testing.assert_array_equal(subset.serial, grains.serial[grains.serial % lines.stride == 0])
        with patch.dict(sys.modules, {"kivy.graphics": SimpleNamespace(Line=SimpleNamespace)}):
            lines.update(subset, np.full_like(lines.surface_x, 40.), (1., .7, .4), 400.)
        strokes = [line.points for key, count in lines.counts.items() for line in pools[key][2][:count]]
        self.assertGreater(len(strokes), 100)
        for x, bottom, other_x, top in strokes:
            self.assertEqual(x, other_x)
            self.assertTrue(40. <= bottom < top <= 440.)
            self.assertLess(top - bottom, REFERENCE_HALF * .6)
        lines.clear()
        self.assertFalse(any(lines.counts.values()))

    def test_parallel_rows_are_pixel_exact_and_reusable(self):
        import ctypes
        import gc
        import os
        import shutil
        import subprocess
        import tempfile
        import numpy as np
        from unittest.mock import patch
        from b13_raster import GrainImage, _configure_accumulator
        from b13_stream import REFERENCE_HALF, _ribbon_profile, sample_grains

        source = Path(__file__).resolve().parents[1] / "build/b13_desktop.c"
        compiler = shutil.which("cl" if os.name == "nt" else "cc")
        if not compiler:
            self.skipTest("Native comparison requires a host C compiler")
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / ("pool.dll" if os.name == "nt" else "pool.so")
            cmd = ([compiler, "/nologo", "/O2", "/LD", str(source), "/link", "/OUT:" + str(lib)]
                   if os.name == "nt" else
                   [compiler, "-O3", "-std=c99", "-ffp-contract=off", "-shared", "-fPIC",
                    str(source), "-o", str(lib), "-pthread", "-lm"])
            subprocess.run(cmd, cwd=tmp, check=True, capture_output=True)
            library = ctypes.CDLL(str(lib))
            with patch("b13_raster._load_accumulator", return_value=_configure_accumulator(library)):
                size = (313, 1037)
                jet = (160., 1011.3, 2.25, REFERENCE_HALF)
                ref = GrainImage((0, 0), size, jet)
                image = GrainImage((0, 0), size, jet)
                small = GrainImage((0, 0), (146, 425), jet)
            self.assertFalse(small.enable_parallel())
            # Even a stale desktop-capable library must stay serial on Android.
            with patch("b13_raster._android_runtime", return_value=True):
                self.assertFalse(image.enable_parallel())
                self.assertIsNone(image.queue)
            surface = 54. + .21 * np.arange(size[0]+1)
            pigment = (.72, .25, .34)
            counts = set()
            try:
                for rep in range(3):
                    self.assertTrue(image.enable_parallel())
                    for step, t in enumerate((.005, .38, 1.1, 1.29, 1.46, 1.7, 2.6, 3.8, 4.94, 6.)):
                        gap = (410., 236., 57.)[rep]
                        grains = sample_grains(t, 5., REFERENCE_HALF, gap, opening_seed=step)
                        ribbon = _ribbon_profile(t, 5., REFERENCE_HALF, gap, 1., gap+10., 0., 97)
                        ref.paint(grains, surface, pigment, gap)
                        if ribbon is not None:
                            ref.add_core_behind_grains(ribbon, surface, pigment, 16.781, 1.)
                        workers = image.render(grains, surface, pigment, gap, ribbon, 16.781, 1.)
                        counts.add(workers)
                        if workers and step == 4:
                            gc.collect()
                        image.finish()
                        image.finish()
                        np.testing.assert_array_equal(ref.rgba, image.rgba)
                    grains = sample_grains(2., 5., REFERENCE_HALF, 400.)
                    self.assertGreater(image.render(grains, surface, pigment, 400., None, 0., 1.), 0)
                    image.close()  # Closing mid-frame must wait for all borrowed buffers.
                    image.close()
                self.assertEqual(counts, {0, 1, 2, 3})
            finally:
                image.close()
                if os.name == "nt":
                    import _ctypes
                    _ctypes.FreeLibrary(library._handle)

    def test_cached_births_match_direct_sampling_across_pages(self):
        import numpy as np
        from b13_stream import sample_grains, _target_grain_rate
        for period, half in ((1., 36.), (5., 30.), (50., 20.), (60000., 5.)):
            rate = _target_grain_rate(period, half, 446., 1.)
            for t in (.12, 4096./rate, 8193./rate, period-.09, period+.1):
                if t > period+.11:
                    continue
                args = dict(floor_depth=446., opening_seed=91)
                a = sample_grains(t, period, half, 396., **args)
                b = sample_grains(t, period, half, 396., cached=True, **args)
                for left, right in zip(a, b):
                    np.testing.assert_array_equal(left, right)

    def test_native_disc_coverage_matches_numpy_at_native_size(self):
        import ctypes
        import os
        import shutil
        import subprocess
        import tempfile
        import numpy as np
        from unittest.mock import patch
        from b13_raster import GrainImage, _configure_accumulator
        from b13_stream import REFERENCE_HALF, _ribbon_profile, sample_grains

        source = Path(__file__).resolve().parents[1] / "build/recipes/b13raster/raster.c"
        compiler = shutil.which("cl" if os.name == "nt" else "cc")
        if compiler is None:
            self.skipTest("A host C compiler is needed for the native comparison")
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / ("raster.dll" if os.name == "nt" else "raster.so")
            command = ([compiler, "/nologo", "/O2", "/LD", str(source), "/link", "/OUT:" + str(lib)]
                       if os.name == "nt" else
                       [compiler, "-O3", "-shared", "-fPIC", str(source), "-o", str(lib), "-lm"])
            subprocess.run(command, check=True, cwd=tmp, capture_output=True)
            library = ctypes.CDLL(str(lib))
            native = _configure_accumulator(library)
            # This is the actual source compiled by the Android recipe. A
            # desktop worker library here would silently re-enable threads.
            if hasattr(library, "b13_submit") or hasattr(library, "b13_create"):
                if os.name == "nt":
                    import _ctypes
                    _ctypes.FreeLibrary(library._handle)
                self.fail("Android raster library must not start a worker queue")
            origin, size, jet = (7., 14.), (176, 1021), (94., 1002.3, 2.35, REFERENCE_HALF)
            with patch("b13_raster._load_accumulator", return_value=None):
                reference = GrainImage(origin, size, jet)
            with patch("b13_raster._load_accumulator", return_value=native):
                actual = GrainImage(origin, size, jet)
            surface = 220. + .21 * np.arange(size[0]+1)
            self.assertIsNotNone(actual.paint_core)
            for t, pitch in ((.02, .6), (2., 1.), (4.95, 2.), (5.12, 1.), (10., 1.)):
                grains = sample_grains(t, 5., REFERENCE_HALF, 350., pitch)
                ribbon = _ribbon_profile(t, 5., REFERENCE_HALF, 350., pitch, 430., 0., 97)
                for image in (reference, actual):
                    image.paint(grains, surface, (.72,.25,.34), 326.)
                self.assertLessEqual(np.abs(actual.rgba.astype(int)-reference.rgba).max(), 1)
                if ribbon is not None:
                    for image in (reference, actual):
                        image.add_core_behind_grains(ribbon, surface, (.72,.25,.34), 16.781, pitch)
                    self.assertLessEqual(np.abs(actual.rgba.astype(int)-reference.rgba).max(), 1)
            if os.name == "nt":
                import _ctypes
                _ctypes.FreeLibrary(library._handle)

    def test_native_splashes_depend_on_kernels_not_gpu_name(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        import b13_stream as b13
        import splash_native

        widget = SimpleNamespace(_cx=100., _neck_y=140., _R_inner=b13.REFERENCE_RADIUS,
                                 _lower_y_c=220., _lower_sand_bot=10.,
                                 _taper={'t_in': b13.REFERENCE_HALF, 'y_bot': 150.})
        modules = {'kivy.graphics': MagicMock(), 'kivy.graphics.texture': MagicMock()}
        with patch.dict(sys.modules, modules), patch.object(splash_native, 'functions') as probe:
            for name, cls in ((b'Adreno (TM) 740', b13.HybridStream),
                              (b'Mali', b13.HybridStream), (b'Adreno (TM) 840', b13.TextureStream)):
                with self.subTest(renderer=name):
                    self.assertIs(b13.stream_for_renderer(name), cls)
                    probe.side_effect = [object(), None, OSError('missing library')]
                    self.assertTrue(cls(widget).native_splashes)
                    self.assertFalse(cls(widget).native_splashes)
                    self.assertFalse(cls(widget).native_splashes)

    def test_y700_first_batch_uses_only_an_image_on_the_main_canvas(self):
        from unittest.mock import Mock, patch
        from types import SimpleNamespace
        import numpy as np
        import b13_stream as b13

        widget = SimpleNamespace(_cx=100., _neck_y=140., _R_inner=b13.REFERENCE_RADIUS,
                                 _lower_y_c=220., _lower_sand_bot=10.,
                                 _taper={'t_in': b13.REFERENCE_HALF, 'y_bot': 150.})
        seen = []
        class Texture:
            def add_reload_observer(self, reload):
                self.reload = reload
            def blit_buffer(self, pixels, **kwargs):
                seen.append(np.frombuffer(pixels, dtype=np.uint8).copy())

        graphics = Mock()
        graphics.InstructionGroup.return_value = Mock()
        texture = Texture()
        factory = Mock()
        factory.Texture.create.return_value = texture
        graphics.Fbo.side_effect = graphics.Mesh.side_effect = AssertionError('particle GPU draw')
        modules = {'kivy.graphics': graphics, 'kivy.graphics.texture': factory}
        with patch.dict(sys.modules, modules):
            stream_class = b13.stream_for_renderer(b'Adreno (TM) 840')
            self.assertEqual(stream_class.__name__, 'TextureStream')
            self.assertIs(b13.stream_for_renderer(b'Adreno(TM)840'), stream_class)
            self.assertIs(b13.stream_for_renderer(b'Adreno (TM) 740'), b13.StreamMesh)
            stream = stream_class(widget)
            self.assertFalse(np.any(seen[-1]))
            grains = b13.Grains(*(v[:1240] if v is not None else None for v in b13.sample_grains(1.2, 50., b13.REFERENCE_HALF, 180.)))
            surface = np.full_like(stream.surface_x, 25.)
            stream.update(grains, surface, (.84, .64, .38), 105.)
            self.assertEqual(stream.source_count, 1240)
            active = seen[-1].copy()
            self.assertGreater(np.count_nonzero(active[3::4]), 0)
            texture.reload(texture)
            np.testing.assert_array_equal(seen[-1], active)
            stream.clear()
            self.assertEqual(stream.source_count, 0)
            self.assertFalse(np.any(seen[-1]))
            texture.reload(texture)
            self.assertFalse(np.any(seen[-1]))
            # Even a frame without discrete grains must render the supplied core.
            empty = b13.Grains(*(np.array([]) for _ in range(5)))
            ribbon = b13._ribbon_profile(10., 50., b13.REFERENCE_HALF, 105., 1., 140., 0., 97)
            stream.update(empty, surface, (.84, .64, .38), 105., ribbon_data=ribbon)
            alpha = seen[-1].reshape(stream.size[1], stream.size[0], 4)[:, :, 3]
            col = int(widget._cx - stream.origin[0])
            row = int(75. - stream.origin[1])
            self.assertEqual(alpha[row, col], 255)
            self.assertEqual(alpha[row, 0], 0)
            self.assertFalse(alpha[stream.image.y < 25.].any())
            for time in (2., 10.):
                grains = b13.sample_grains(time, 50., b13.REFERENCE_HALF, 105.)
                ribbon = b13._ribbon_profile(time, 50., b13.REFERENCE_HALF, 105., 1., 140., 0., 0)
                stream.update(grains, surface, (.84, .64, .38), 105., ribbon_data=ribbon)
                rgba = seen[-1].reshape(stream.size[1], stream.size[0], 4)
                self.assertTrue((rgba[row:row + 20, col - 2:col + 3, 3] == 255).all())
                self.assertFalse(rgba[stream.image.y < 25., :, 3].any())
            stream.clear()
            self.assertFalse(np.any(seen[-1]))
            graphics.Rectangle.assert_called_once()
            graphics.Fbo.assert_not_called()
            graphics.Mesh.assert_not_called()
            graphics.RenderContext.assert_not_called()

    def test_b13_image_overlaps_coloured_discs_and_clips_at_lip_and_pile(self):
        import numpy as np
        from b13_raster import GrainImage
        from b13_stream import Grains

        image = GrainImage((0, 0), (15, 18), (7.5, 15.5, 1., 4.))
        pigment = (.8, .6, .4)
        floor = np.full(16, 4.)
        def draw(x, depth, radius, tones):
            data = Grains(np.arange(len(x)), *(np.array(v) for v in (x, depth, radius, tones)))
            image.paint(data, floor, pigment, 12.)

        draw([0., 0.], [8., 8.], [.5, .5], [1., -1.])
        t = (8. - 4.) / 39.
        extinction = 1.65 * (2. - t**2 * (3. - 2. * t))
        expected_alpha = round(255. * (1. - np.exp(-extinction * 2. * .86)))
        np.testing.assert_array_equal(image.rgba[7, 7], (204, 153, 102, expected_alpha))
        self.assertEqual(np.count_nonzero(image.rgba[:, :, 3]), 1)
        draw([5., 0., 1.], [-1., 13., 6.], [.5, .5, .5], [-1., 0., 1.])
        self.assertEqual(image.rgba[16, 12, 3], 0)  # outside the neck, above the outlet
        self.assertEqual(image.rgba[2, 7, 3], 0)    # below the mound
        self.assertEqual(image.rgba[7, 7, 3], 0)    # no trail from the previous frame
        np.testing.assert_array_equal(image.rgba[9, 8, :3], (222, 173, 119))
        self.assertGreater(image.rgba[9, 8, 3], 0)

    def test_first_upload_never_advertises_indices_without_vertices(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import patch
        from b13_stream import StreamMesh, Grains, sample_grains, REFERENCE_HALF

        stream = object.__new__(StreamMesh)
        stream.chunk = 4096
        data = np.zeros((stream.chunk, 4, 7), dtype=np.float32)
        mv = memoryview(data.ravel())
        mesh = SimpleNamespace(indices=[], vertices=[])
        stream.indices = (np.arange(stream.chunk, dtype=np.uint16)[:, None] * 4
                          + [0, 1, 2, 0, 2, 3]).astype(np.uint16).ravel()
        stream.batches = [(mesh, data, mv)]
        stream.ribbon_ctx = {}
        stream.grain_ctx = {}
        stream.ribbon_active = False
        source = sample_grains(2., 20., REFERENCE_HALF, 430.)
        grains = Grains(*(col[:1240] if col is not None else None for col in source))
        self.assertEqual(len(grains.serial), 1240)
        xs, ys = np.array([0., 240.]), np.array([0., 0.])
        stream.jet, stream.surface_x, stream.context = (120., 400., 1., REFERENCE_HALF), xs, {}
        with patch('b13_stream.np.interp', side_effect=MemoryError('first vertex upload')):
            with self.assertRaises(MemoryError):
                stream.update(grains, ys, (.84, .64, .38), 400.)
        self.assertEqual(len(mesh.indices), 0)
        stream.update(grains, ys, (.84, .64, .38), 400.)
        self.assertEqual(len(mesh.indices), 6 * len(grains.x))
        self.assertLess(max(mesh.indices), (len(data.ravel()) // 7))
        second = SimpleNamespace(indices=[], vertices=[])
        data2 = np.zeros_like(data)
        stream.batches.append((second, data2, memoryview(data2.ravel())))
        # Repeat grains to exceed one 4096-chunk batch and verify partial upload safety.
        tiled = [np.tile(col, 3)[:5600] if col is not None else None for col in source]
        more = Grains(*tiled)
        self.assertEqual(len(more.serial), 5600)
        interpolate = np.interp
        def fail_next_batch(x, xp, fp):
            if x.shape[0] < stream.chunk:
                raise MemoryError('second vertex upload')
            return interpolate(x, xp, fp)
        with patch('b13_stream.np.interp', side_effect=fail_next_batch):
            with self.assertRaises(MemoryError):
                stream.update(more, ys, (.84, .64, .38), 400.)
        self.assertEqual(len(mesh.indices), 6 * stream.chunk)
        self.assertEqual(len(second.indices), 0)
        stream.update(more, ys, (.84, .64, .38), 400.)
        self.assertEqual(len(second.indices), 6 * (len(more.x) - stream.chunk))
        # Both growth and shrinkage must use the exact active vertex span.
        for count in (4097, 4096, 121, 1, 0, 5600, 37, 37):
            subset = Grains(*(col[:count] if col is not None else None for col in more))
            stream.update(subset, ys, (.84, .64, .38), 400.)
            for i, (target, buf, _) in enumerate(stream.batches):
                live = max(0, min(stream.chunk, count - i * stream.chunk))
                self.assertEqual(len(target.indices), 6 * live)
                if live:
                    self.assertEqual(len(target.vertices), 4 * 7 * live)
                    self.assertLess(max(target.indices), len(target.vertices) // 7)
                    np.testing.assert_array_equal(np.asarray(target.vertices), buf[:live].ravel())

    def test_draw_failure_keeps_the_timer_and_detaches_the_b13_pass(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from b13_stream import install, REFERENCE_RADIUS

        class Widget:
            def _build_dynamic_canvas(self):
                pass

            def _draw_stream(self):
                self.drawn_with_lines.append(self.elapsed)

        for successful_frames in (0, 3):
            with self.subTest(successful_frames=successful_frames):
                class TestWidget(Widget):
                    pass
                widget = TestWidget()
                install(TestWidget)
                widget._cx, widget._R_inner, widget._neck_y = 200., REFERENCE_RADIUS, 450.
                widget._taper = {'t_in': 30., 'y_bot': 460.}
                widget._sand_neck = SimpleNamespace(opening=lambda t: (0., None, 0.), first_exit_lift=0.)
                widget._lower_sand_bot = 10.
                widget.get_mound_top_y = lambda: 10.
                widget._particle_motion_scale, widget._neck_fill_time = 1., .25
                widget.elapsed, widget.duration, widget._stream_settle_age = .6, 20., 0.
                widget._transfer_timing = lambda: (.25, 20. - 1./60., .02)
                widget.pn, widget._sand_active, widget._opening_seed = 987, True, 17
                widget.sand_base = (.84, .64, .38)
                widget._mound_carve = SimpleNamespace(_v=[])
                widget._reserve_stream_lines, widget.drawn_with_lines = Mock(), []
                context = {}
                import numpy as np
                stream = SimpleNamespace(context=context, surface_x=np.arange(10.),
                    bowl=np.ones(10), update=Mock(side_effect=[None] * successful_frames
                                                  + [RuntimeError('mesh upload failed')]))
                widget._b13_mesh, widget._short_flow_context = stream, context
                widget.canvas = [context]
                with patch.object(sys.modules[__name__], 'SAND_MATERIAL_COARSE', 1.8, create=True):
                    for remaining in range(successful_frames, 0, -1):
                        widget.elapsed = .6 - remaining * .1
                        widget._draw_stream()
                        self.assertGreater(widget._short_flow_state['rendered_particles'], 0)
                    widget.elapsed = .6
                    with self.assertLogs('b13_stream', level='ERROR') as diagnostic:
                        widget._draw_stream()
                    self.assertIn('0.600', diagnostic.output[0])
                    self.assertIn('mesh upload failed', diagnostic.output[0])
                    widget.elapsed += .1
                    widget._draw_stream()
                self.assertEqual(widget.drawn_with_lines, [.6, .7])
                self.assertEqual(widget.pn, 987)
                self.assertEqual(widget.flow_renderer, 'line_pool')
                self.assertNotIn(context, widget.canvas)
                self.assertIsNone(widget._b13_mesh)
                widget._reserve_stream_lines.assert_called_once()
                self.assertEqual(stream.update.call_count, successful_frames + 1)

    def test_same_grains_fall_across_a_birth_block_and_a_long_timer(self):
        import numpy as np
        from b13_stream import BLOCK, REFERENCE_HALF, REFERENCE_RADIUS, _target_grain_rate, sample_grains
        rate = _target_grain_rate(50., REFERENCE_HALF, 2. * REFERENCE_RADIUS, 1.)
        block_time = (BLOCK + .5) / rate
        for half, duration, time in ((REFERENCE_HALF, 50., block_time),
                                     (5., 360005., 360000.)):
            a = sample_grains(time - .001, duration, half, 400.)
            b = sample_grains(time + .001, duration, half, 400.)
            ids, i, j = np.intersect1d(a.serial, b.serial, return_indices=True)
            self.assertGreater(len(ids), .95 * len(a.serial))
            self.assertTrue(np.all(b.depth[j] > a.depth[i]))
            self.assertTrue(np.array_equal(a.radius[i], b.radius[j]))
            self.assertTrue(np.array_equal(a.tone[i], b.tone[j]))
            paused = sample_grains(time + .001, duration, half, 400.)
            self.assertTrue(np.array_equal(paused.x, b.x))

    def test_short_glass_front_shares_its_transport_clock_with_the_tail(self):
        import numpy as np
        from b13_stream import REFERENCE_HALF, sample_grains
        from grain_style import hourglass_transit
        duration, half = 5., REFERENCE_HALF
        flow = hourglass_transit(duration, half)
        short_gap = flow.age_at(15.) / flow.lane_factor(1., -1.)
        before = sample_grains(5. - .2 * short_gap, 5., REFERENCE_HALF, 15.)
        after = sample_grains(5. + .35 * short_gap, 5., REFERENCE_HALF, 15.)
        self.assertGreater(np.ptp(before.x[before.depth < 2.]), REFERENCE_HALF * .35)
        self.assertGreater(after.depth.min(), 1.)
        settled = sample_grains(5. + 2.5 * short_gap, 5., REFERENCE_HALF, 15.)
        self.assertEqual(len(settled.serial), 0)

    def test_projected_supply_at_the_mouth_scales_with_aperture(self):
        import numpy as np
        from b13_stream import REFERENCE_HALF, sample_grains

        areas = []
        for duration, half in ((50., REFERENCE_HALF), (6000., REFERENCE_HALF / 5.)):
            before, after = (sample_grains(tm, duration, half, 300.) for tm in (3., 3.10))
            first = after.serial > before.serial.max()
            self.assertGreater(first.sum(), 10)
            areas.append(np.sum(before.radius[before.depth < 12.]**2))
        self.assertLess(areas[1], areas[0] * .65)


class GridTests(unittest.TestCase):
    def test_15_first_then_grow_shrink_and_reload(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        import b13_stream as stream
        from b13_stream import FixedGpuStream
        gfx = MagicMock()
        tex = MagicMock()
        tex.Texture.create.side_effect = lambda **kw: MagicMock()
        meshes = []

        def make(**kwargs):
            self.assertNotIn('fmt', kwargs)
            mesh = SimpleNamespace(**kwargs)
            meshes.append((mesh, mesh.vertices.copy(), mesh.indices.copy()))
            return mesh

        gfx.Mesh.side_effect = make
        w = SimpleNamespace(_R_inner=stream.REFERENCE_RADIUS, _cx=220.,
            _lower_y_c=211., _lower_sand_bot=2., _neck_y=460.,
            _taper={'y_bot': 485., 't_in': 24.})
        with patch.dict(sys.modules, {'kivy.graphics': gfx, 'kivy.graphics.texture': tex}):
            r = FixedGpuStream(w)
            surface = np.linspace(2., 9., len(r.surface_x))
            pigment = (.8, .65, .4)
            for n in (15, 1, 4095, 4096, 4097, 8193, 12, 0, 15):
                particles = stream.Grains(np.arange(n), np.linspace(-4., 5., n),
                    np.linspace(2., 48., n), np.full(n, .8), np.linspace(-1., 1., n))
                r.update(particles, surface, pigment, 400.)
                self.assertEqual(sum(b.count for b in r.batches), n)
                self.assertEqual(r.ribbon.count, 0)
                if n:
                    first = r.batches[0].data[0]
                    np.testing.assert_array_equal(first[:4],
                        np.array([214.75,431.75,217.25,434.25], dtype='f'))
                    self.assertEqual(first[4], -1)
                    self.assertAlmostEqual(first[5], np.interp(216., r.surface_x, surface), places=5)
                    b = r.batches[0]
                    b.reload(b.texture)
                    self.assertEqual(b.texture.blit_buffer.call_args.args[0].nbytes, b.data.nbytes)
            for mesh, vertices, indices in meshes:
                self.assertEqual(len(vertices) % 4, 0)
                self.assertLess(max(indices), len(vertices)//4)
                self.assertEqual(indices.dtype, np.uint16)
                self.assertEqual(vertices.dtype, np.float32)
                np.testing.assert_array_equal(mesh.vertices, vertices)
                np.testing.assert_array_equal(mesh.indices, indices)
            r.clear()
            self.assertEqual(sum(b.count for b in r.batches), 0)

    def test_grain_mesh_layout_is_immutable_and_standard(self):
        import numpy as np
        import b13_stream as stream
        from b13_stream import grid_geometry
        v, inds = grid_geometry(4096, False)
        np.testing.assert_array_equal(inds[:6], [0, 1, 2, 0, 2, 3])
        np.testing.assert_array_equal(v.reshape(-1,4)[:4,3], [0,1,2,3])
        self.assertEqual(max(inds), 16383)
        v, inds = grid_geometry(2*stream.RIBBON_ROWS, True)
        self.assertEqual(len(inds), (stream.RIBBON_ROWS-1)*6)
        self.assertEqual(max(inds), 2*stream.RIBBON_ROWS-1)

    def test_failed_gpu_grains_return_to_fixed_grid(self):
        import b13_stream as stream
        from types import SimpleNamespace
        from unittest.mock import patch
        for supported in (True, False):
            w = SimpleNamespace(use_fixed_grid=True, use_gpu_grains=True)
            with patch.object(stream, '_fixed_grid_supported', return_value=True), \
                    patch.object(stream, '_gpu_grains_supported', return_value=supported), \
                    patch.object(stream, 'GpuGrainStream', side_effect=RuntimeError('shader')) as gpu, \
                    patch.object(stream, 'FixedGpuStream', return_value='fixed'), \
                    self.assertLogs('b13_stream', level='WARNING'):
                self.assertEqual(stream._make_stream(w, b'Adreno (TM) 840'), 'fixed')
                self.assertEqual(gpu.call_count, int(supported))
                self.assertTrue(w.use_fixed_grid and w.gpu_grains_unavailable)
                self.assertFalse(w.use_gpu_grains)

    def test_auto_and_opt_in_binding(self):
        import b13_stream as stream
        from types import SimpleNamespace
        from unittest.mock import patch
        w = SimpleNamespace()
        with patch.object(stream, '_fixed_grid_supported', return_value=True) as supported, \
                patch.object(stream, 'TextureStream', return_value='texture'), \
                patch.object(stream, 'HybridStream', return_value='legacy'), \
                patch.object(stream, 'FixedGpuStream', return_value='grid') as fixed:
            self.assertEqual(stream._make_stream(w, b'Adreno (TM) 840'), 'texture')
            self.assertEqual(stream._make_stream(w, b'Adreno (TM) 740'), 'legacy')
            self.assertFalse(fixed.called)
            w.use_fixed_grid = True
            self.assertEqual(stream._make_stream(w, b'Adreno (TM) 840'), 'grid')
            fixed.side_effect = RuntimeError('shader not supported')
            with self.assertLogs('b13_stream', level='WARNING'):
                self.assertEqual(stream._make_stream(w, b'Adreno (TM) 840'), 'texture')
            self.assertFalse(w.use_fixed_grid)
            self.assertTrue(w.grid_unavailable)
            w.use_fixed_grid = True
            supported.return_value = False
            fixed.reset_mock()
            with self.assertLogs('b13_stream', level='WARNING'):
                self.assertEqual(stream._make_stream(w, b'Adreno (TM) 840'), 'texture')
            fixed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
