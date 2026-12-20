"""Windowless regression for timer labels and the paused settings preview.

Execute the actual application methods against small UI/event stubs. This does
not start Kivy or replace the separate on-device appearance review.
"""

import ast
import json
import tempfile
from copy import deepcopy
from pathlib import Path
from types import MethodType, SimpleNamespace
import time
import threading
import unittest
import wave
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
TREE = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
CLASSES = {node.name: node for node in TREE.body if isinstance(node, ast.ClassDef)}


def method(class_name, name, globals_=None):
    node = next((node for node in CLASSES[class_name].body
                 if isinstance(node, ast.FunctionDef) and node.name == name), None)
    if node is None:
        raise AssertionError("Missing application method: %s.%s" % (class_name, name))
    namespace = {} if globals_ is None else dict(globals_)
    exec(compile(ast.Module(body=[deepcopy(node)], type_ignores=[]),
                 str(ROOT / "main.py"), "exec"), namespace)
    return namespace[name]


class UIStub:
    instances = []

    def __init__(self, **kwargs):
        self.children = []
        self.events = {}
        self.text = ""
        self.height = 0
        self.padding = [0, 0, 0, 0]
        self.spacing = 0
        self.opened = False
        self.__dict__.update(kwargs)
        self.instances.append(self)

    def add_widget(self, child):
        self.children.append(child)

    def bind(self, **events):
        for name, callback in events.items():
            self.events.setdefault(name, []).append(callback)

    def setter(self, name):
        return lambda _widget, value: setattr(self, name, value)

    def trigger(self, name, *args):
        return [callback(self, *args) for callback in self.events.get(name, [])]

    def open(self):
        self.opened = True
        self.trigger("on_open")

    def dismiss(self):
        results = self.trigger("on_dismiss")
        if any(value is True for value in results):
            raise AssertionError("Dismiss callback must not cancel closing")
        self.opened = False


class ClockStub:
    def __init__(self):
        self.pending = []

    def schedule_once(self, callback, _delay):
        self.pending.append(callback)

    def unschedule(self, callback):
        self.pending = [item for item in self.pending if item != callback]

    def flush(self):
        callbacks, self.pending = self.pending, []
        for callback in callbacks:
            callback(0)


def hourglass(running=False, elapsed=20.0):
    hg = SimpleNamespace(running=running, elapsed=elapsed, duration=50.0,
                         size=(1080, 1848), _settings_preview=False,
                         _pause_color=SimpleNamespace(a=0.55),
                         _pause_rect=SimpleNamespace(size=(1080, 1848)),
                         particles=[{"x": 1}], splashes=[{"x": 2}],
                         save_config=Mock(), set_sand_grain=Mock(return_value=True))
    for name in ("set_settings_preview", "_update_pause_overlay"):
        setattr(hg, name, MethodType(method("HourglassWidget", name), hg))
    return hg


class StartupScreenTests(unittest.TestCase):
    def test_hide_waits_for_a_complete_previous_swap_at_same_size(self):
        win = SimpleNamespace(size=(390, 844), unbind=Mock(), canvas=Mock())
        callback = method('HourglassApp', '_hide_startup_screen', dict(Window=win, dp=float))
        rect = SimpleNamespace(size=(300, 0))
        glass = SimpleNamespace(_geom_ready=False, _geom_pending=None, _geom_generation=1,
                                height=700, _sand_chords=[(None, rect)])
        app = SimpleNamespace(hourglass=glass, _startup_pending=True, _startup_frame=None)
        app._hide_startup_screen = MethodType(callback, app)
        hide = Mock()
        import sys
        with patch.dict(sys.modules, {"android": SimpleNamespace(),
                                       "android.loadingscreen": SimpleNamespace(hide_loading_screen=hide)}):
            callback(app)
            glass._geom_ready = True
            callback(app)
            hide.assert_not_called()
            rect.size = (300, 300)
            callback(app)
            hide.assert_not_called()
            win.size = (844, 390)
            callback(app)
            glass._geom_pending = object()
            callback(app)
            glass._geom_pending = None
            glass._geom_generation += 1
            callback(app)
            hide.assert_not_called()
            callback(app)
            win.unbind.assert_called_once_with(on_flip=app._hide_startup_screen)
            callback(app)
            hide.assert_called_once_with()

    def test_capture_without_android_startup_has_no_overlay(self):
        win = SimpleNamespace(unbind=Mock())
        callback = method("HourglassApp", "_hide_startup_screen", dict(Window=win))
        app = SimpleNamespace()
        app._hide_startup_screen = MethodType(callback, app)
        callback(app)
        win.unbind.assert_called_once_with(on_flip=app._hide_startup_screen)

    def test_new_settings_prefer_grid_and_saved_auto_stays_auto(self):
        pick = method('HourglassApp', '_initial_grid')
        self.assertTrue(pick({}))
        self.assertTrue(pick({"duration": 60}))
        self.assertTrue(pick({"fixed_grid": True}))
        self.assertFalse(pick({"fixed_grid": False}))
        gpu = method('HourglassApp', '_initial_gpu_grains')
        self.assertTrue(gpu({}, True))
        self.assertTrue(gpu({"duration": 60}, True))
        self.assertTrue(gpu({"fixed_grid": True}, True))
        self.assertTrue(gpu({"fixed_grid": True, "gpu_grains": True}, True))
        self.assertFalse(gpu({"fixed_grid": True, "gpu_grains": False}, True))
        self.assertFalse(gpu({"fixed_grid": False}, False))


class SettingsHoldTests(unittest.TestCase):
    """Run the real hold handler without creating a Kivy window."""

    def setUp(self):
        class Widget:
            x, y, width, height, right, top = 120, 6, 80, 50, 200, 56
            parent = None

            def collide_point(self, x, y):
                return self.x <= x <= self.right and self.y <= y <= self.top

            def on_touch_down(self, touch):
                return False

        src = (ROOT / "src/app/frame_benchmark.py").read_text(encoding="utf8")
        cls = next(node for node in ast.parse(src).body if isinstance(node, ast.ClassDef)
                   and node.name == "BenchmarkHoldArea")
        clock = Mock()
        clock.schedule_once.side_effect = lambda callback, delay: Mock()
        scope = dict(Widget=Widget, Clock=clock, dp=float)
        exec(compile(ast.Module([cls], []), "frame_benchmark.py", "exec"), scope)
        self.open = Mock()
        self.area = scope["BenchmarkHoldArea"](self.open)
        self.area._forward_tap = Mock()
        self.clock = clock

    def press(self, x, y):
        touch = SimpleNamespace(pos=(x, y), x=x, y=y, grab=Mock(), ungrab=Mock(),
                                grab_current=self.area)
        self.assertTrue(self.area.on_touch_down(touch))
        touch.grab.assert_called_once_with(self.area)
        return touch

    def test_two_second_hold_in_new_area_opens_once_without_toggling(self):
        a = self.area
        touch = self.press(90, 130)
        callback, delay = self.clock.schedule_once.call_args.args
        self.assertEqual(delay, 2.)
        self.open.assert_not_called()
        callback(delay)
        a.on_touch_up(touch)
        self.open.assert_called_once_with()
        a._forward_tap.assert_not_called()
        self.assertIsNone(a._touch)

    def test_expansion_respects_buttons_and_screen_bounds(self):
        a = self.area
        self.assertEqual(a._hit_rect(), (80, 6, 240, 156))
        left = SimpleNamespace(collide_point=lambda x, y: x <= 114 and y <= 56)
        right = SimpleNamespace(collide_point=lambda x, y: x >= 206 and y <= 56)
        a.parent = SimpleNamespace(children=[left, a, right])
        for point in ((114, 55), (206, 55), (79, 85), (241, 85), (160, 5), (160, 157)):
            self.assertFalse(a.collide_point(*point), point)
        for point in ((80, 156), (240, 156), (160, 30), (160, 130)):
            self.assertTrue(a.collide_point(*point), point)

    def test_short_tap_passes_only_from_extended_area(self):
        a = self.area
        a.on_touch_up(self.press(160, 31))
        a._forward_tap.assert_not_called()
        touch = self.press(160, 92)
        event = a._hold_event
        a.on_touch_up(touch)
        event.cancel.assert_called_once()
        a._forward_tap.assert_called_once_with(touch)
        self.open.assert_not_called()

    def test_cancelled_drag_is_not_a_short_tap(self):
        a = self.area
        touch = self.press(160, 90)
        touch.x, touch.pos = 180, (180, 90)
        a.on_touch_move(touch)
        self.assertIsNone(a._hold_event)
        a.on_touch_up(touch)
        self.open.assert_not_called()
        a._forward_tap.assert_not_called()


class UIPolishTests(unittest.TestCase):
    def test_unchanged_pause_reuses_scene_but_keeps_clock_and_warmup(self):
        app = Mock()
        tick = method("HourglassWidget", "_tick_at", {
            "App": SimpleNamespace(get_running_app=lambda: app), "FLOW_RENDERER": "b13"})
        hg = SimpleNamespace(last_frame=10., elapsed=5., duration=15., running=False,
                             _completion_triggered=False, _settings_preview=False,
                             _warm_queue=[], _warm_batches_step=Mock(), redraw=Mock(),
                             sand_base=(1., .5, 0.), sand_dark=(0.,)*3, sand_light=(1.,)*3,
                             _paused_frame=None, _geom_ready=True)
        tick(hg, 11.)
        tick(hg, 12.)
        hg.redraw.assert_called_once()
        self.assertEqual(hg.last_frame, 12.)
        self.assertEqual(hg.elapsed, 5.)
        self.assertEqual(hg._warm_batches_step.call_count, 2)
        self.assertEqual(app.update_time.call_count, 2)
        hg.sand_base = (.5, .5, 0.)
        tick(hg, 13.)
        self.assertEqual(hg.redraw.call_count, 2)
        hg._settings_preview = True
        tick(hg, 14.)
        hg._settings_preview = False
        tick(hg, 15.)
        self.assertEqual(hg.redraw.call_count, 4)
        hg.elapsed = 0.
        tick(hg, 16.)
        tick(hg, 17.)
        self.assertEqual(hg.redraw.call_count, 6)

    def state_label(self, elapsed, running=False, benchmark=False, *, requested=False, error=False):
        app = SimpleNamespace(hourglass=SimpleNamespace(
            duration=50.0, elapsed=elapsed, running=running,
            _opening_requested=requested, _opening_error=error),
            start_btn=SimpleNamespace(text="stale"), _benchmark_active=lambda: benchmark)
        method("HourglassApp", "on_run_state_changed", {"POPUP_CONFIRM": (1, 0, 0, 1)})(app)
        return app.start_btn.text

    def test_initial_button_starts(self):
        self.assertEqual(self.state_label(0), "开始")

    def test_pending_and_failed_preparation_have_distinct_actions(self):
        for elapsed in (0, 50):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(self.state_label(elapsed, requested=True), "准备中")
                self.assertEqual(self.state_label(elapsed, error=True), "重试")

    def test_running_button_pauses(self):
        self.assertEqual(self.state_label(20, running=True), "暂停")

    def test_paused_button_continues(self):
        self.assertEqual(self.state_label(20), "继续")

    def test_finished_button_restarts(self):
        for elapsed in (50, 50.1):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(self.state_label(elapsed), "重新开始")

    def test_start_taps_during_preparation_survive_until_one_launch(self):
        for elapsed in (0., 50.):
            with self.subTest(elapsed=elapsed):
                hg = SimpleNamespace(elapsed=elapsed, duration=50., running=False,
                                     _opening_seed=None if elapsed == 0 else 19,
                                     _opening_error=False, _opening_requested=False,
                                     _geom_ready=True, _opening_job=(None, None, 97, None),
                                     _prepare_next_opening=Mock(side_effect=[False, True]),
                                     _reset_run_state=Mock(), _stop_sound=Mock(),
                                     _tick_at=Mock(), toggle=Mock())
                hg._reset_run_state.side_effect = lambda: setattr(hg, "_opening_seed", None)
                env = dict(platform="android", FLOW_RENDERER="b13", time=time,
                           App=SimpleNamespace(get_running_app=Mock()))
                hg.reset = MethodType(method("HourglassWidget", "reset"), hg)
                hg._start_prepared_opening = MethodType(
                    method("HourglassWidget", "_start_prepared_opening"), hg)
                press = method("HourglassWidget", "toggle_from_button", env)
                press(hg)
                self.assertEqual(hg.elapsed, 0.)
                self.assertTrue(hg._opening_requested)
                press(hg)
                self.assertTrue(hg._opening_requested)
                hg._prepare_next_opening.assert_called_once()
                method("HourglassWidget", "tick", env)(hg, .016)
                self.assertFalse(hg._opening_requested)
                self.assertEqual(hg._opening_seed, 97)
                hg.toggle.assert_called_once()
                self.assertEqual(hg._reset_run_state.call_count, int(elapsed == 50.))

    def test_reset_while_preparing_prevents_automatic_start(self):
        hg = SimpleNamespace(elapsed=0., _opening_requested=True, running=False,
                             _geom_ready=True, _prepare_next_opening=Mock(return_value=True),
                             _opening_error=False, _start_prepared_opening=Mock(),
                             _reset_run_state=Mock(), _stop_sound=Mock(), _tick_at=Mock())
        method("HourglassWidget", "reset")(hg)
        method("HourglassWidget", "tick", dict(platform="android", FLOW_RENDERER="b13",
                                               time=time))(hg, .016)
        hg._start_prepared_opening.assert_not_called()

    def test_idle_prepares_one_window_without_starting_the_clock(self):
        stream = SimpleNamespace(parallel=True, prepare=Mock())
        hg = SimpleNamespace(elapsed=0., duration=5., _opening_requested=False,
                             running=False, _geom_ready=True, _opening_error=False,
                             _opening_job=None, _b13_mesh=stream, _lower_sand_bot=12.,
                             _tick_at=Mock())
        def ready():
            hg._opening_job = (None, None, 97, None)
            return True
        hg._prepare_next_opening = ready
        tick = method("HourglassWidget", "tick", dict(platform="android", FLOW_RENDERER="b13",
                                                        SAND_MATERIAL_COARSE=1.8, time=time))
        tick(hg, .016)
        tick(hg, .016)
        stream.prepare.assert_called_once_with(97, 5., 12., 1.)
        self.assertEqual(hg.elapsed, 0.)
        self.assertFalse(hg.running)

    def test_redraw_joins_workers_on_exception_and_keeps_serial_path(self):
        stream = SimpleNamespace(parallel=True, deferred=False)
        hg = SimpleNamespace(_geom_ready=True, _b13_mesh=stream, _finish_b13=Mock(),
                             _redraw_scene=Mock(side_effect=RuntimeError("synthetic paint error")))
        draw = method("HourglassWidget", "redraw", dict(NECK_MOUNDSHAPE_OFF=False))
        with self.assertRaisesRegex(RuntimeError, "synthetic paint error"):
            draw(hg)
        hg._finish_b13.assert_called_once_with(stream)
        stream.parallel = False
        hg._redraw_scene = Mock()
        draw(hg)
        hg._redraw_scene.assert_called_once_with(False)
        self.assertEqual(hg._finish_b13.call_count, 1)

    def test_flip_probe_uses_swap_from_the_matching_interval(self):
        path = ROOT / "src/app/frame_benchmark.py"
        runner = next(n for n in ast.parse(path.read_text(encoding="utf8")).body
                      if isinstance(n, ast.ClassDef) and n.name == "BenchmarkRunner")
        node = next(n for n in runner.body if isinstance(n, ast.FunctionDef)
                    and n.name == "_probe_gaps")
        env = {}
        exec(compile(ast.Module([node], []), str(path), "exec"), env)
        case = SimpleNamespace(_stamps={}, _prev_swap_exit=None, _last_flip=1.,
                               _flip_observed_at=1.012, _intervals=[.1, .012])
        case._stamps.update(physics_ms=(1.002, 1.003), update_draw_ms=(1.003, 1.007),
                            canvas_ms=(1.008, 1.010), previous_swap_ms=(1., 1.001))
        # The on_flip observer can precede the actual swap on Android.
        gaps = env["_probe_gaps"](case)
        self.assertAlmostEqual(gaps["gap_draw_to_flip_ms"], 2.)
        self.assertAlmostEqual(gaps["gap_between_frames_ms"], 1.)
        self.assertAlmostEqual(gaps["gap_tick_tail_ms"], 1.)
        case._stamps["previous_swap_ms"] = (1.011, 1.0115)
        case._prev_swap_exit = .999
        gaps = env["_probe_gaps"](case)
        self.assertAlmostEqual(gaps["gap_draw_to_flip_ms"], 1.)
        self.assertAlmostEqual(gaps["gap_between_frames_ms"], 2.)
        case._intervals = [.012]
        case._stamps["previous_swap_ms"] = (.6, .8)
        gaps = env["_probe_gaps"](case)
        self.assertNotIn("gap_between_frames_ms", gaps)
        self.assertAlmostEqual(gaps["gap_draw_to_flip_ms"], 2.)
        self.assertEqual(gaps["previous_swap_ms"], 0.)
        # A stationary swap after the timer has started and before the first
        # tick still belongs to this interval. Keep its measured duration.
        case._stamps["previous_swap_ms"] = (1.0002, 1.0009)
        gaps = env["_probe_gaps"](case)
        self.assertNotIn("previous_swap_ms", gaps)
        self.assertNotIn("gap_between_frames_ms", gaps)
        self.assertAlmostEqual(gaps["gap_draw_to_flip_ms"], 2.)

    def test_benchmark_waits_for_play_then_counts_the_entire_first_draw(self):
        # Execute the shipped callbacks without a GL window. Simulate a 2 s
        # preparation and a slow first submission 100 ms after motion starts.
        path = ROOT / "src/app/frame_benchmark.py"
        runner = next(n for n in ast.parse(path.read_text(encoding="utf8")).body
                      if isinstance(n, ast.ClassDef) and n.name == "BenchmarkRunner")
        methods = [n for n in runner.body if isinstance(n, ast.FunctionDef)
                   and n.name in ("_begin_case", "_on_flip")]
        clock = SimpleNamespace(perf_counter=Mock(side_effect=[10., 11., 12.01, 12.1]))
        env = {"time": clock}
        exec(compile(ast.Module(methods, type_ignores=[]), str(path), "exec"), env)
        widget = SimpleNamespace(toggle_from_button=Mock(), _opening_error=False,
                                 _opening_requested=True, _run_started_at=None,
                                 running=False, elapsed=0., pn=0, _sn=0,
                                 _neck_fill_time=0., _mound_height_px=lambda: 0.)
        case = SimpleNamespace(active=True, widget=widget, _stages={},
                               _probe_gaps=lambda: {}, _flow_rebuild_stats=lambda: {},
                               capture_slow_frames=False)
        env["_begin_case"](case, 0)
        widget.toggle_from_button.assert_called_once_with()
        env["_on_flip"](case)
        self.assertEqual(case._intervals, [])
        widget._opening_requested = False
        widget._run_started_at, widget.running = 12., True
        env["_on_flip"](case)
        self.assertEqual(case._intervals, [])
        widget.elapsed = .1
        widget._sound_request_at = 12.002
        widget._sound_returned_at = 12.082
        case._stamps = {"physics_ms": (12.09, 12.092)}
        env["_on_flip"](case)
        self.assertEqual(case._start_wait_ms, 2000.)
        self.assertAlmostEqual(case._intervals[0], .1)
        first = case._frame_details[0]
        self.assertAlmostEqual(first["frame_ms"], 100.)
        self.assertAlmostEqual(first["startup_setup_ms"], 2.)
        self.assertAlmostEqual(first["startup_sound_call_ms"], 80.)
        self.assertAlmostEqual(first["startup_to_physics_ms"], 8.)
        self.assertAlmostEqual(first["startup_physics_to_flip_ms"], 10.)

    def test_benchmark_button_still_cancels(self):
        self.assertEqual(self.state_label(20, running=True, benchmark=True), "取消")

    def test_benchmark_explains_why_countdown_has_not_moved(self):
        app = SimpleNamespace(hourglass=SimpleNamespace(_opening_requested=True),
                              time_label=SimpleNamespace(), _benchmark_active=lambda: True)
        update = method("HourglassApp", "update_time", {
            "_fmt_duration": lambda t: f"{t} 秒", "_fmt_countdown_pair": lambda r, t: f"{r} / {t}"})
        update(app, 1, 1)
        self.assertEqual(app.time_label.text, "正在准备1 秒档")
        app.hourglass._opening_requested = False
        update(app, 1, 1)
        self.assertEqual(app.time_label.text, "1 / 1")

    def test_preview_reveals_paused_sand_without_advancing_it(self):
        hg = hourglass()
        before = deepcopy((hg.running, hg.elapsed, hg.particles, hg.splashes))
        hg.set_settings_preview(True)
        self.assertEqual(hg._pause_color.a, 0)
        self.assertEqual(hg._pause_rect.size, (0, 0))
        self.assertEqual((hg.running, hg.elapsed, hg.particles, hg.splashes), before)
        hg.set_settings_preview(False)
        self.assertEqual(hg._pause_color.a, 0.55)
        self.assertEqual(hg._pause_rect.size, hg.size)
        self.assertEqual((hg.running, hg.elapsed, hg.particles, hg.splashes), before)

    def test_preview_close_does_not_dim_running_initial_or_finished_states(self):
        for elapsed, running in ((0, False), (20, True), (50, False)):
            with self.subTest(elapsed=elapsed, running=running):
                hg = hourglass(running, elapsed)
                hg.set_settings_preview(True)
                hg.set_settings_preview(False)
                self.assertEqual(hg._pause_color.a, 0)
                self.assertEqual(hg._pause_rect.size, (0, 0))

    def test_preview_stays_undimmed_on_subsequent_overlay_updates(self):
        hg = hourglass()
        hg.set_settings_preview(True)
        for size in ((1080, 1848), (1848, 1080), (1080, 1848)):
            with self.subTest(size=size):
                hg.size = size
                hg._update_pause_overlay()
                self.assertEqual(hg._pause_color.a, 0)
                self.assertEqual(hg._pause_rect.size, (0, 0))
                self.assertFalse(hg.running)
                self.assertEqual(hg.elapsed, 20)
        hg.set_settings_preview(False)
        self.assertEqual(hg._pause_color.a, 0.55)
        self.assertEqual(hg._pause_rect.size, hg.size)

    def open_settings(self, open_now=True):
        UIStub.instances = []
        clock = ClockStub()
        env = {name: UIStub for name in (
            "BoxLayout", "Label", "Slider", "_SmoothSlider", "Button", "Widget", "ScrollView", "_SandBgPopup")}
        env.update({name: (0.5, 0.4, 0.3, 1) for name in (
            "POPUP_TEXT", "POPUP_GOLD_SEL", "POPUP_UNSEL_MULT", "POPUP_CONFIRM",
            "POPUP_TEXT_WHITE", "POPUP_CANCEL_BG")})
        env.update(dp=lambda value: value, sp=lambda value: value,
                   Window=SimpleNamespace(width=1080, height=1848), Clock=clock,
                   APP_VERSION="test", time=time, resource_path=lambda value: value,
                   SAND_MATERIAL_GRAIN=0.35, SAND_GRAIN_MAX=0.70,
                   SAND_GRAIN_LEVELS=[("3", 1, 1.8)], SURFACE_ROUGH_LEVELS=[("3", 0.004)],
                   current_grain_level=lambda: "3", current_rough_level=lambda: "3",
                   _grain_level=lambda _value: (1, 1.8), _rough_level=lambda _value: 0.004)
        hg = hourglass()
        hg.fps_cap = 0
        env["FPS_CAPS"] = next((ast.literal_eval(n.value) for n in TREE.body
                                if isinstance(n, ast.Assign) and
                                getattr(n.targets[0], "id", "") == "FPS_CAPS"), ())
        env.update(Config=Mock(), FPS_OVERRIDE=None, DEFAULT_CLOCK_RESOLUTION=-1)
        clock.config = env["Config"]
        app = SimpleNamespace(_dev_popup=None, _benchmark_active=lambda: False,
                              hourglass=hg, _selected_color_name=lambda: "金沙",
                              on_benchmark=Mock())
        app._close_dev_menu = MethodType(method("HourglassApp", "_close_dev_menu"), app)
        app._open_dev_menu = MethodType(method("HourglassApp", "_open_dev_menu", env), app)
        if open_now:
            app._open_dev_menu()
        return app, hg, clock

    def test_settings_footer_is_one_row_with_benchmark_first(self):
        app, hg, _ = self.open_settings()
        footer = app._dev_popup.content.children[-1]
        self.assertEqual([w.text for w in footer.children], ["性能测试", "确定"])
        self.assertEqual(footer.orientation, "horizontal")
        footer.children[0].trigger("on_press")
        self.assertIsNone(app._dev_popup)
        app.on_benchmark.assert_called_once()
        self.assertFalse(hg._settings_preview)

    def test_frame_caps_apply_save_and_restore_without_resetting_timer(self):
        app, hg, clock = self.open_settings()
        env = app._open_dev_menu.__func__.__globals__
        hg.set_fps_cap = MethodType(method("HourglassWidget", "set_fps_cap", env), hg)
        caps = (30, 45, 60, 90, 120, 144, 165, 0)
        slider = app._dev_sliders[1]
        self.assertEqual((slider.min, slider.max, slider.step, slider.value), (0, 7, 1, 7))
        for bad in (None, "60", 55, -1, True, [], {}):
            hg.set_fps_cap(bad)
            self.assertEqual((hg.fps_cap, clock._max_fps), (0, 0))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            env.update(config_path=lambda: path, json=json, SAND_MATERIAL="grain",
                       current_clump_level=lambda: "3", SAND_GRAIN_REV=1)
            hg.use_fixed_grid, hg.sound_name = True, "test"
            hg.save_config = MethodType(method("HourglassWidget", "save_config", env), hg)
            load = method("HourglassWidget", "load_config", env)
            for index, cap in enumerate(caps):
                app._dev_sliders[1].trigger("value", index)
                self.assertEqual((hg.fps_cap, clock._max_fps), (cap, cap))
                self.assertEqual(clock.clock_resolution, 0 if cap else -1)
                clock.config.set.assert_called_with("graphics", "maxfps", str(cap))
                self.assertEqual(load(hg)["fps_cap"], cap)
                app._dev_popup.dismiss()
                hg.set_fps_cap(load(hg)["fps_cap"])
                app._open_dev_menu()
                self.assertEqual(app._dev_sliders[1].value, index)
                self.assertEqual((hg.elapsed, hg.duration, hg.running), (20, 50, False))

    def test_gpu_grains_opt_in_and_return_to_fixed_without_reset(self):
        app, hg, _ = self.open_settings()
        hg.use_fixed_grid = hg._geom_ready = True
        hg._build_dynamic_canvas = Mock()
        hg.redraw = Mock()
        hg.set_fixed_grid = MethodType(method("HourglassWidget", "set_fixed_grid"), hg)
        buttons = app._dev_level_btns["stream"]
        before = (hg.elapsed, hg.duration, hg.running)
        buttons["GPU 沙柱"].trigger("on_press")
        self.assertTrue(hg.use_gpu_grains and hg.use_fixed_grid)
        buttons["GPU 沙柱"].trigger("on_press")
        hg._build_dynamic_canvas.assert_called_once()
        buttons["固定网格"].trigger("on_press")
        self.assertFalse(hg.use_gpu_grains)
        self.assertTrue(hg.use_fixed_grid)
        self.assertEqual(hg.redraw.call_count, 2)
        self.assertEqual(hg.save_config.call_count, 2)
        self.assertEqual((hg.elapsed, hg.duration, hg.running), before)

    def test_grid_choice_rebuilds_only_on_change_and_preserves_run(self):
        app, hg, _ = self.open_settings()
        hg.use_fixed_grid = False
        hg._geom_ready = True
        hg._build_dynamic_canvas = Mock()
        hg.redraw = Mock()
        hg.set_fixed_grid = MethodType(method("HourglassWidget", "set_fixed_grid"), hg)
        buttons = app._dev_level_btns["stream"]
        before = hg.elapsed, hg.duration, hg.running, deepcopy(hg.particles), deepcopy(hg.splashes)
        buttons["自动"].trigger("on_press")
        hg.save_config.assert_not_called()
        buttons["固定网格"].trigger("on_press")
        self.assertTrue(hg.use_fixed_grid)
        hg._build_dynamic_canvas.assert_called_once()
        hg.redraw.assert_called_once()
        hg.save_config.assert_called_once_with("金沙")
        buttons["固定网格"].trigger("on_press")
        hg._build_dynamic_canvas.assert_called_once()
        buttons["自动"].trigger("on_press")
        self.assertFalse(hg.use_fixed_grid)
        self.assertEqual(hg._build_dynamic_canvas.call_count, 2)
        self.assertEqual(before, (hg.elapsed, hg.duration, hg.running, hg.particles, hg.splashes))

    def test_settings_confirm_restores_pause_preview_and_reopens_cleanly(self):
        app, hg, _clock = self.open_settings()
        self.assertTrue(app._dev_popup.opened)
        self.assertEqual(app._dev_popup.overlay_color, (0, 0, 0, 0))
        self.assertEqual(hg._pause_color.a, 0)
        confirm = next(widget for widget in UIStub.instances if widget.text == "确定")
        confirm.trigger("on_press")
        self.assertIsNone(app._dev_popup)
        self.assertEqual(hg._pause_color.a, 0.55)
        app._open_dev_menu()
        self.assertEqual(hg._pause_color.a, 0)
        app._dev_popup.dismiss()
        self.assertEqual(hg._pause_color.a, 0.55)

    def test_settings_dismiss_back_path_restores_pause_without_saving(self):
        app, hg, _clock = self.open_settings()
        app._dev_popup.dismiss()  # Android back shares the popup on_dismiss path.
        self.assertIsNone(app._dev_popup)
        self.assertFalse(hg._settings_preview)
        self.assertEqual(hg._pause_color.a, 0.55)
        hg.save_config.assert_not_called()
        self.assertEqual(hg.elapsed, 20)
        self.assertFalse(hg.running)

    def test_popup_open_failure_restores_pause_and_allows_retry(self):
        app, hg, _clock = self.open_settings(open_now=False)
        before = deepcopy((hg.running, hg.elapsed, hg.particles, hg.splashes))
        with patch.object(UIStub, "open", side_effect=RuntimeError("popup open failed")):
            with self.assertRaisesRegex(RuntimeError, "popup open failed"):
                app._open_dev_menu()
        self.assertIsNone(app._dev_popup)
        self.assertFalse(hg._settings_preview)
        self.assertEqual(hg._pause_color.a, 0.55)
        self.assertEqual(hg._pause_rect.size, hg.size)
        self.assertEqual((hg.running, hg.elapsed, hg.particles, hg.splashes), before)
        app._open_dev_menu()
        self.assertTrue(app._dev_popup.opened)
        self.assertEqual(hg._pause_color.a, 0)
        app._dev_popup.dismiss()
        self.assertEqual(hg._pause_color.a, 0.55)

    def test_renamed_texture_slider_preserves_zero_middle_and_max_mapping(self):
        app, hg, clock = self.open_settings()
        labels = [widget.text for widget in UIStub.instances]
        self.assertIn("沙纹浓淡", labels)
        self.assertNotIn("沙子浓度", labels)
        slider = app._dev_sliders[0]
        self.assertEqual((slider.min, slider.max, slider.value), (0, 100, 50))
        for value, expected in ((0, 0), (50, 0.35), (100, 0.70)):
            with self.subTest(value=value):
                slider.trigger("value", value)
                clock.flush()
                self.assertAlmostEqual(hg.set_sand_grain.call_args.args[0], expected)
                self.assertEqual(hg.set_sand_grain.call_args.kwargs, {})


class LoopPlaybackTests(unittest.TestCase):
    """Run the production AudioTrack adapter without creating a Kivy window."""

    def setUp(self):
        env = {"platform": "android", "time": time}
        node = deepcopy(CLASSES["_SoundProxy"])
        exec(compile(ast.Module([node], []), "main.py", "exec"), env)
        self.proxy = env["_SoundProxy"]
        self.proxy._init_audio_track = lambda owner, track: setattr(owner, "_audio_track", track)
        self.gate = threading.Event()
        self.entered = threading.Event()
        self.blocked = threading.Event()
        self.primary = threading.get_ident()
        self.created = []

    def make(self, loop=True):
        track = Mock()
        sound = self.proxy(track, loop=loop)
        sound._loop_frames = 24000
        self.created.append(sound)
        return sound, track

    def tearDown(self):
        self.gate.set()
        for sound in self.created:
            sound.close()
        if hasattr(self.proxy, "shutdown_loops"):
            self.proxy.shutdown_loops()

    def slow_play(self, *_):
        self.entered.set()
        if not self.gate.wait(1.5):
            self.blocked.set()

    def test_late_play_cannot_block_pause_or_outlive_close(self):
        sound, track = self.make()
        released = threading.Event()
        track.play.side_effect = self.slow_play
        track.release.side_effect = released.set
        sound.play()
        self.assertTrue(self.entered.wait(1))
        sound.play()
        sound.stop()
        sound.close()
        sound.close()
        sound.play()
        self.assertFalse(self.blocked.is_set(), "UI waited for AudioTrack.play")
        track.release.assert_not_called()
        self.gate.set()
        self.assertTrue(released.wait(1))
        self.assertIsNone(sound.last_track_start)
        self.assertIn("play_ms", sound.loop_start_info)
        self.assertEqual([m[0] for m in track.method_calls],
                         ["setPlaybackHeadPosition", "setLoopPoints", "play",
                          "pause", "flush", "stop", "release"])

    def test_cancel_before_play_skips_start_and_preserves_latest_command(self):
        sound, track = self.make()
        started = threading.Event()
        track.setPlaybackHeadPosition.side_effect = self.slow_play
        track.play.side_effect = started.set
        sound.play()
        self.assertTrue(self.entered.wait(1))
        sound.stop()
        sound.play()
        sound.stop()
        sound.play()
        self.assertFalse(self.blocked.is_set())
        self.gate.set()
        self.assertTrue(started.wait(1))
        sound.close()
        self.drain()
        track.play.assert_called_once()
        track.release.assert_called_once()
        self.assertFalse(sound._active)

    def drain(self):
        done = threading.Event()
        self.proxy._loop_queue.put(done.set)
        self.assertTrue(done.wait(1))

    def test_switch_serializes_old_release_before_new_start(self):
        old, first = self.make()
        new, second = self.make()
        events = []
        first.play.side_effect = self.slow_play
        first.release.side_effect = lambda: events.append("released")
        second.play.side_effect = lambda: events.append("new")
        old.play()
        self.assertTrue(self.entered.wait(1))
        old.stop()
        old.close()
        new.play()
        self.assertEqual(events, [])
        self.gate.set()
        self.drain()
        self.assertEqual(events, ["released", "new"])
        self.assertTrue(new._active)
        new.stop()
        new.play()
        self.drain()
        self.assertEqual(second.play.call_count, 2)
        second.reloadStaticData.assert_called_once()
        second.setLoopPoints.assert_called_with(0, 24000, -1)

    def test_start_failure_and_pause_failure_do_not_kill_worker(self):
        sound, track = self.make()
        track.play.side_effect = [RuntimeError("start"), None, None]
        sound.play()
        self.drain()
        self.assertFalse(sound._active)
        sound.play()
        self.drain()
        self.assertTrue(sound._active)
        track.pause.side_effect = RuntimeError("pause")
        sound.stop()
        sound.play()
        self.drain()
        track.stop.assert_called_once()
        self.assertEqual(track.play.call_count, 3)
        self.assertTrue(sound._active)

    def test_one_shot_and_failed_thread_start_keep_original_path(self):
        one, first = self.make(loop=False)
        seen = []
        first.play.side_effect = lambda: seen.append(threading.get_ident())
        one.play()
        first.setLoopPoints.assert_called_once_with(0, 24000, 0)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("unavailable")):
            sound, track = self.make()
            track.play.side_effect = lambda: seen.append(threading.get_ident())
            sound.play()
            sound.stop()
            track.stop.assert_called_once()
        self.assertEqual(seen, [self.primary, self.primary])


class SoundOptionTests(unittest.TestCase):
    def test_saved_loop_is_the_only_sound_prepared_on_launch(self):
        env = dict(SILENT_NAME="无声音", SOUND_EFFECTS=[("沙沙声", "sand"), ("雨声", "rain")])
        initial = method("HourglassWidget", "_prepare_initial_loop", env)
        for saved, expected in [(None, "沙沙声"), ("旧音效", "沙沙声"),
                                ("雨声", "雨声"), ("无声音", "无声音")]:
            with self.subTest(saved=saved):
                hg = SimpleNamespace(_make_sound_proxy=Mock(return_value=object()))
                initial(hg, saved)
                self.assertEqual(hg.sound_name, expected)
                if expected == "无声音":
                    hg._make_sound_proxy.assert_not_called()
                    self.assertIsNone(hg._sound)
                else:
                    hg._make_sound_proxy.assert_called_once_with(expected)
                    self.assertIsNotNone(hg._sound)

    def test_missing_saved_loop_falls_back_to_sand(self):
        env = dict(SILENT_NAME="无声音", SOUND_EFFECTS=[("沙沙声", "sand"), ("雨声", "rain")])
        initial = method("HourglassWidget", "_prepare_initial_loop", env)
        sand = object()
        hg = SimpleNamespace(_make_sound_proxy=Mock(side_effect=[None, sand]))
        initial(hg, "雨声")
        self.assertIs(hg._sound, sand)
        self.assertEqual(hg.sound_name, "沙沙声")
        self.assertEqual([v.args[0] for v in hg._make_sound_proxy.call_args_list], ["雨声", "沙沙声"])

    def sound_globals(self):
        names = {'WAV_FILENAME', 'SOUND_EFFECTS', 'SILENT_NAME', 'SOUND_OPTIONS'}
        nodes = [deepcopy(node) for node in TREE.body if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id in names for t in node.targets)]
        env = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'main.py', 'exec'), env)
        return env

    def test_rain_and_all_existing_options_are_available(self):
        env = self.sound_globals()
        self.assertEqual([name for name, _ in env['SOUND_OPTIONS']],
                         ['沙沙声', '水流声', '风声', '钟表声', '雨声', '海浪声', '无声音'])
        for name, relative in env['SOUND_EFFECTS']:
            with self.subTest(name=name), wave.open(str(ROOT / relative), 'rb') as sound:
                self.assertEqual((sound.getframerate(), sound.getsampwidth(), sound.getnchannels()),
                                 (48000, 2, 1))
                self.assertGreater(sound.getnframes(), 48000)
                self.assertEqual(sound.getcomptype(), 'NONE')

    def test_all_voice_keys_exist_without_changing_existing_prompts(self):
        env = self.sound_globals()
        keys = method('HourglassWidget', '_voice_keys_sound', env)
        for i, name in enumerate(['沙沙声', '水流声', '风声', '钟表声']):
            self.assertEqual(keys(None, name), ['pre_sound', 'e%d' % i])
        self.assertEqual(keys(None, '无声音'), ['pre_silent'])
        rain = keys(None, '雨声')
        self.assertIsNotNone(rain)
        self.assertNotIn('e4', rain, 'e4 is the old silent label, not rain')
        self.assertEqual(keys(None, '海浪声'), ['pre_sound', 'e_waves'])
        for name, _ in env['SOUND_OPTIONS']:
            for key in keys(None, name):
                with wave.open(str(ROOT / 'sounds/voice' / (key + '.wav')), 'rb') as sound:
                    self.assertEqual((sound.getframerate(), sound.getnchannels(), sound.getsampwidth()),
                                     (24000, 1, 2))

    def test_picker_exposes_every_option_and_keeps_silence(self):
        UIStub.instances = []
        env = self.sound_globals()
        env.update(BoxLayout=UIStub, Button=UIStub, Label=UIStub, _SandBgPopup=UIStub,
                   dp=lambda x:x, sp=lambda x:x, POPUP_GOLD_SEL=(1,1,0,1),
                   POPUP_UNSEL_BASE=(0,0,0,1), POPUP_TEXT=(1,1,1,1),
                   POPUP_CONFIRM=(1,0,0,1), POPUP_TEXT_WHITE=(1,1,1,1))
        app = SimpleNamespace(hourglass=SimpleNamespace(sound_name='雨声'),
                              _on_sound_picked=Mock(), _refresh_sound_diag=Mock(),
                              _close_sound_picker=Mock())
        method('HourglassApp', 'on_sound_picker', env)(app)
        for name, _ in env['SOUND_OPTIONS']:
            buttons = [w for w in UIStub.instances if w.text == name]
            self.assertEqual(len(buttons), 1, name)
            buttons[0].trigger('on_press')
            self.assertEqual(app._on_sound_picked.call_args.args[0], name)
        self.assertTrue(app._sound_popup.opened)
        app._sound_popup.dismiss()
        self.assertIsNone(app._sound_popup)

    def test_running_rain_switch_silence_and_repeat_selection(self):
        env = self.sound_globals()
        old, rain = Mock(), Mock()
        hg = SimpleNamespace(sound_name='沙沙声', _sound=old, running=True,
                             _make_sound_proxy=Mock(return_value=rain), _play_sound=Mock())
        switch = method('HourglassWidget', '_set_sound', env)
        self.assertTrue(switch(hg, '雨声'))
        self.assertIs(hg._sound, rain)
        old.stop.assert_called_once(); old.close.assert_called_once()
        hg._play_sound.assert_called_once()
        self.assertFalse(switch(hg, '雨声'))
        self.assertTrue(switch(hg, '无声音'))
        self.assertIsNone(hg._sound)
        rain.stop.assert_called_once(); rain.close.assert_called_once()

    def test_audio_start_intervals_describe_this_call_only(self):
        track = Mock()
        snd = SimpleNamespace(_audio_track=track, _active=False, _needs_reload=True,
                              _loop_frames=24000, _loop=True)
        timer = SimpleNamespace(perf_counter=Mock(side_effect=[1., 1.08, 1.09, 1.091, 1.094]))
        play = method("_SoundProxy", "_play_track", {"time": timer})
        play(snd)
        self.assertTrue(snd._active)
        self.assertAlmostEqual(snd.last_track_start["reload_ms"], 80.)
        self.assertAlmostEqual(snd.last_track_start["seek_ms"], 10.)
        self.assertAlmostEqual(snd.last_track_start["loop_ms"], 1.)
        self.assertAlmostEqual(snd.last_track_start["play_ms"], 3.)
        track.setPlaybackHeadPosition.assert_called_once_with(0)
        track.setLoopPoints.assert_called_once_with(0, 24000, -1)
        track.play.assert_called_once_with()
        play(snd)
        self.assertIsNone(snd.last_track_start)
        track.play.assert_called_once()
        snd._active = False
        timer.perf_counter.side_effect = [2., 2.001, 2.002, 2.003, 2.004]
        track.play.side_effect = RuntimeError("play failed")
        play(snd)
        self.assertFalse(snd._active)
        self.assertIsNone(snd.last_track_start)

    def test_paused_waves_selection_does_not_start_playback(self):
        env = self.sound_globals()
        old, waves = Mock(), Mock()
        hg = SimpleNamespace(sound_name='雨声', _sound=old, running=False,
                             _make_sound_proxy=Mock(return_value=waves), _play_sound=Mock())
        self.assertTrue(method('HourglassWidget', '_set_sound', env)(hg, '海浪声'))
        self.assertIs(hg._sound, waves)
        hg._play_sound.assert_not_called()

    def test_benchmark_state_fields_restore_splash_contact_history_and_guard_future_hits(self):
        from collections import deque
        import random

        path = ROOT / "src/app/frame_benchmark.py"
        runner = next(n for n in ast.parse(path.read_text(encoding="utf8")).body
                      if isinstance(n, ast.ClassDef) and n.name == "BenchmarkRunner")
        fields_node = next(n for n in runner.body if isinstance(n, ast.Assign)
                           and any(isinstance(t, ast.Name) and t.id == "_STATE_FIELDS" for t in n.targets))
        fields = ast.literal_eval(fields_node.value)
        for required in ("_contact_hits", "_bg_splash_acc", "_splash_reference_speed",
                         "_effect_random", "_splash_stats"):
            self.assertIn(required, fields)

        env = {"SPLASH_BG_PER_PARTICLE": 0, "SPLASH_BG_RATE": 760}
        spawn_bg = method("HourglassWidget", "_spawn_bg_splashes", env)
        emitted = []
        hg = SimpleNamespace(
            _contact_hits=deque([(15.0, 250.0, 300.0), (15.02, 252.0, 310.0)], maxlen=256),
            _mound_flow_clock=0.016,
            _first_impact_clock=None,
            _bg_splash_acc=0.0,
            _splash_density=1.0,
            pn=10,
            _mound_apex=lambda: 0.0,
            _splash_random=lambda: random.Random(1),
            _mound_top_at=lambda x: 10.0,
            _eject_splash=lambda *a: emitted.append(("air", a)),
            _eject_impact_churn=lambda *a: emitted.append(("churn", a)),
            _eject_slope_roller=lambda *a: emitted.append(("roll", a)),
        )
        spawn_bg(hg, 1.0 / 60.0)
        self.assertEqual(emitted, [])
        self.assertEqual(len(hg._contact_hits), 0)

    def test_sand_bg_popup_applies_light_theme_synchronously(self):
        popup_cls = CLASSES["_SandBgPopup"]
        open_fn = next(n for n in popup_cls.body if isinstance(n, ast.FunctionDef) and n.name == "open")
        init_fn = next(n for n in popup_cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
        init_calls = [n.func.attr for n in ast.walk(init_fn)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        open_calls = [n.func.attr for n in ast.walk(open_fn)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        self.assertIn("_apply_light_theme", init_calls)
        self.assertIn("_apply_light_theme", open_calls)
        self.assertNotIn("schedule_once", open_calls)


if __name__ == "__main__":
    unittest.main()
