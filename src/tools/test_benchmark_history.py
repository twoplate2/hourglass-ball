"""Run with python -B src/tools/test_benchmark_history.py (no GL or Android)."""
from pathlib import Path
import sys
import tempfile
import unittest
import ast
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from app.benchmark_history import History, make_record, frame_rate_curve
from app.benchmark_power import estimate, watts, power_text


def readings(values):
    return [(i * .2 + .1, v) for i, v in enumerate(values)]


class PowerTest(unittest.TestCase):
    def test_discharge_and_precision(self):
        self.assertAlmostEqual(watts(-1356250, 4000, 0, 3), 5.425)
        self.assertEqual(power_text({"power_w": 5.401}), "5.40")
        self.assertEqual(power_text({"power_w": 5.418}), "5.42")

    def test_unsafe_or_absent_reading(self):
        for current in (0, 200000, -(2**31), -1):
            self.assertIsNone(watts(current, 3900, 0, 3))
        self.assertIsNone(watts(-1000000, -1, 0, 3))
        self.assertIsNone(watts(-1000000, 4100, -1, -1))
        self.assertEqual(watts(-1000000, 4100, 1, 3), "外接电源")
        self.assertEqual(watts(1000000, 4100, 0, 2), "外接电源")

    def test_windows_and_weighting(self):
        samples = [(-.1, 54.), (.1, 1.), (.3, 2.), (.7, 3.), (.9, 4.), (1.01, 99.)]
        self.assertAlmostEqual(estimate(samples, 0, 1)["power_w"], 2.5)
        samples[1] = (.1, 5.)
        self.assertAlmostEqual(estimate(samples, 0, 1)["power_w"], 3.3)
        self.assertNotIn("power_w", estimate(samples, 1, 6))

    def test_no_made_up_numbers(self):
        for values in ([1., 2.], [1.] * 5, [1., 2., None, 3., 4.], [None] * 5,
                       [1., 2., "外接电源", 3., 4.]):
            r = estimate(readings(values), 0, 1)
            self.assertNotIn("power_w", r)
            self.assertNotEqual(power_text(r), "0.00")
        self.assertEqual(power_text(estimate(readings([1., 2., "外接电源", 3., 4.]), 0, 1)), "外接电源")
        self.assertNotIn("power_w", estimate([(0., 1.), (.2, 2.), (.95, 3.)], 0, 1))

    def test_longest_case_keeps_first_and_last_power_samples(self):
        from app.benchmark_power import PowerSampler
        sampler = PowerSampler()
        for i in range(720):
            # 54 s of preparation and prior cases, then 90 s at 5 Hz.
            value = 50 if i < 270 else (4 if i < 495 else 6)
            sampler.samples.append((.1 + i / 5, value, "CURRENT_NOW", ""))
        report = sampler.result(54., 144.)
        self.assertEqual(report["power_samples"], 450)
        self.assertAlmostEqual(report["power_w"], 5.)

    def test_three_periods_independent(self):
        samples = []
        for start, duration in [(0, 10), (12, 40), (54, 90)]:
            samples.extend((start + .1 + i / 5, duration + i % 2) for i in range(duration * 5))
            samples.append((start + duration + .05, "外接电源"))
        for start, duration in [(0, 10), (12, 40), (54, 90)]:
            r = estimate(samples, start, start + duration)
            self.assertAlmostEqual(r["power_w"], duration + (duration * 5 // 2) / (5 * duration))


class NavigationTest(unittest.TestCase):
    def test_detail_title_keeps_the_year_and_shrinks_only_if_needed(self):
        path = ROOT / "src/app/benchmark_view.py"
        nodes = ast.parse(path.read_text(encoding="utf8")).body
        fit = next(n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == "fit_font")
        cls = next(n for n in nodes
                   if isinstance(n, ast.ClassDef) and n.name == "BenchmarkView")
        title = next(n for n in cls.body if getattr(n, "name", "") == "_title")
        ns = dict(CoreLabel=Mock(), sp=float, dp=float)
        ns["CoreLabel"].side_effect = lambda font_size, **kwargs: SimpleNamespace(
            get_extents=lambda text: (15 * font_size, font_size))
        exec(compile(ast.Module([fit, title], []), str(path), "exec"), ns)
        view = SimpleNamespace(popup=SimpleNamespace(width=440), heading="测试详情",
                               current={"id": "20261214_160704_120000", "time": "12/14 16:07:04"})
        ns["_title"](view)
        self.assertEqual(view.popup.title, "2026/12/14 16:07:04的测试详情")
        self.assertEqual(view.popup.title_size, 24)
        view.popup.width = 310
        ns["_title"](view)
        self.assertEqual(view.popup.title, "2026/12/14 16:07:04的测试详情")
        self.assertLess(view.popup.title_size, 24)
        self.assertLessEqual(view.popup.title_size * 15, view.popup.width - 46)
        view.popup.width = 440
        view.current, view.heading = None, "对当前设备的性能测试"
        ns["_title"](view)
        self.assertEqual(view.popup.title, view.heading)
        self.assertEqual(view.popup.title_size, 24)

    def test_back_on_confirm_does_not_assume_detail_or_clear_history(self):
        path = ROOT / "main.py"
        cls = next(n for n in ast.parse(path.read_text(encoding="utf8")).body
                   if isinstance(n, ast.ClassDef) and n.name == "_BenchmarkPopup")

        class Popup:
            def _handle_keyboard(self, window, key, *args):
                self.dismissed = True
                return True

        ns = {"_SandBgPopup": Popup}
        exec(compile(ast.Module([cls], []), str(path), "exec"), ns)
        popup = ns["_BenchmarkPopup"]()
        popup.content = SimpleNamespace()  # Confirmation contains a plain BoxLayout.
        self.assertTrue(popup._handle_keyboard(None, 27))
        self.assertTrue(popup.dismissed)
        popup.dismissed = False
        popup.content = Mock(current={"rows": []})
        self.assertTrue(popup._handle_keyboard(None, 27))
        popup.content.overview.assert_called_once()
        self.assertFalse(popup.dismissed)


class AndroidPowerTest(unittest.TestCase):
    def test_android_adapter_reads_battery_now_and_plugged_state(self):
        from app.benchmark_power import android_reader
        state = Mock()
        extra = {"voltage": 4000, "status": 3, "plugged": 0}
        state.getIntExtra.side_effect = extra.get
        app = Mock()
        app.registerReceiver.return_value = state
        app.getSystemService.return_value.getIntProperty.return_value = -1350000
        activity = app  # Match the Activity-based battery calls used by DanZhu.
        classes = {
            "org.kivy.android.PythonActivity": SimpleNamespace(mActivity=activity),
            "android.os.BatteryManager": SimpleNamespace(BATTERY_PROPERTY_CURRENT_NOW=2),
            "android.content.Context": SimpleNamespace(BATTERY_SERVICE="batterymanager"),
            "android.content.IntentFilter": str,
        }
        bridge = SimpleNamespace(autoclass=classes.__getitem__, cast=lambda name, obj: obj)
        with patch.dict(sys.modules, {"jnius": bridge}):
            read = android_reader()
            self.assertAlmostEqual(read(), 5.4)
            app.registerReceiver.assert_called_once_with(None, "android.intent.action.BATTERY_CHANGED")
            extra["plugged"] = 2
            self.assertEqual(read(), "外接电源")


class PhonePowerRegression(unittest.TestCase):
    """Different Android battery implementations, without hardware or live files."""
    def setUp(self):
        self.extra = {"plugged": 0, "status": 3, "voltage": 4000}
        self.state = Mock()
        self.state.getIntExtra.side_effect = self.extra.get
        self.context = Mock()
        self.context.registerReceiver.return_value = self.state
        self.manager = self.context.getSystemService.return_value
        self.activity = self.context
        classes = {
            "org.kivy.android.PythonActivity": SimpleNamespace(mActivity=self.activity),
            "android.os.BatteryManager": SimpleNamespace(BATTERY_PROPERTY_CURRENT_NOW=2,
                                                         BATTERY_PROPERTY_CURRENT_AVERAGE=3),
            "android.content.Context": SimpleNamespace(BATTERY_SERVICE="batterymanager"),
            "android.content.IntentFilter": str,
        }
        bridge = SimpleNamespace(autoclass=classes.__getitem__, cast=lambda name, obj: obj)
        mocking = patch.dict(sys.modules, {"jnius": bridge})
        mocking.start()
        self.addCleanup(mocking.stop)

    def test_vendor_units_and_polarity_when_unplugged(self):
        from app.benchmark_power import android_reader
        for raw in (1350000, -1350000, 1350, -1350):
            with self.subTest(raw=raw):
                self.manager.getIntProperty.return_value = raw
                self.assertEqual(android_reader()(), 5.4)

    def test_external_input_wins_even_when_current_fails(self):
        from app.benchmark_power import android_reader
        self.manager.getIntProperty.side_effect = OSError("unreadable")
        self.extra["plugged"] = 2
        self.assertEqual(android_reader()(), "外接电源")
        self.manager.getIntProperty.assert_not_called()

    def test_disconnected_with_missing_optional_status(self):
        from app.benchmark_power import android_reader
        del self.extra["status"]
        self.manager.getIntProperty.return_value = -1200000
        self.assertEqual(android_reader()(), 4.8)
        del self.extra["plugged"]
        self.assertEqual(android_reader()(), "状态未知")

    def test_fallback_and_transient_errors(self):
        from app.benchmark_power import android_reader
        def get(prop):
            if prop == 2:
                raise OSError("not supported")
            return -1250000
        self.manager.getIntProperty.side_effect = get
        read = android_reader()
        self.assertEqual(read(), 5.0)
        self.assertIn("CURRENT_AVERAGE", read.source)
        self.manager.getIntProperty.side_effect = lambda prop: -(2**31) if prop == 3 else 1500000
        self.assertEqual(read(), 6.0)
        self.assertIn("CURRENT_NOW", read.source)

    def test_sensor_fallback_is_battery_only(self):
        from app.benchmark_power import android_reader
        self.manager.getIntProperty.return_value = -(2**31)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("usb", "battery"):
                (root/name).mkdir()
            (root/"usb/current_now").write_text("1500000")
            with patch("app.benchmark_power.SUPPLIES", root):
                read = android_reader()
                self.assertEqual(read(), "无电流")
                (root/"battery/current_now").write_text("1350000")
                self.assertEqual(read(), 5.4)
                self.extra["voltage"] = -1
                self.assertEqual(read(), "无电压")
                (root/"battery/voltage_now").write_text("4000000")
                self.assertEqual(read(), 5.4)

    def test_unknown_battery_cannot_turn_into_watts(self):
        from app.benchmark_power import android_reader
        self.manager.getIntProperty.return_value = 1500
        self.extra["status"] = 2
        self.assertEqual(android_reader()(), "外接电源")
        self.context.registerReceiver.return_value = None
        self.assertEqual(android_reader()(), "状态未知")

    def test_retry_after_service_error_and_no_cross_period_failure(self):
        from app.benchmark_power import PowerSampler
        sampler = PowerSampler()
        # A Binder error in preparation must not poison the timed interval.
        reader = Mock(side_effect=[5.0, 5.1, 5.2])
        reader.source = "CURRENT_NOW"
        clock = [0.]

        def step(_delay):
            clock[0] += .2
            if clock[0] >= .8:
                sampler.close()

        with patch("app.benchmark_power.android_reader", side_effect=[OSError(), reader]), \
                patch("app.benchmark_power.time.perf_counter", side_effect=lambda: clock[0]), \
                patch.object(sampler.stop, "wait", side_effect=step):
            sampler._collect()
        self.assertEqual(sampler.result(0, .1)["power_error"], "OSError")
        self.assertEqual(power_text(sampler.result(.1, .7)), "5.10")
        self.assertNotIn("power_error", sampler.result(.1, .7))

    def test_do_not_mix_sensor_averages_or_assumed_units(self):
        from app.benchmark_power import PowerSampler
        sampler = PowerSampler()
        for i in range(5):
            source = "CURRENT_NOW" if i < 3 else "CURRENT_AVERAGE"
            sampler.samples.append((.1 + i*.2, 1. + i, source, ""))
        self.assertEqual(power_text(sampler.result(0, 1)), "采样不足")

    def test_intermittent_read_error_and_distinct_failure_labels(self):
        self.assertEqual(power_text(estimate(readings(["无电压"]*5), 0, 1)), "无电压")
        values = [4. + i%2 for i in range(25)]
        values[9] = "无电流"
        self.assertAlmostEqual(estimate(readings(values), 0, 5)["power_w"], 4.44)
        for fail in ("外接电源", "状态未知"):
            values[9] = fail
            self.assertEqual(power_text(estimate(readings(values), 0, 5)), fail)


class FrameRateCurveTest(unittest.TestCase):
    def test_slowest_frame_in_each_tenth_not_an_average(self):
        trace = [dict(elapsed_s=i / 100, frame_ms=4. if i % 2 else 16.)
                 for i in range(1, 101)]
        curve = frame_rate_curve(trace, 1)
        self.assertEqual([1000 / f["frame_ms"] for f in curve], [62.5] * 10)
        self.assertEqual(curve[0], dict(elapsed_s=.02, frame_ms=16.))
        self.assertEqual(trace[0], dict(elapsed_s=.01, frame_ms=4.))

    def test_slow_frame_affects_only_one_interval_including_its_right_edge(self):
        trace = [dict(elapsed_s=i / 100, frame_ms=10.) for i in range(1, 51)]
        trace.append(dict(elapsed_s=.6, frame_ms=100.))
        trace.extend(dict(elapsed_s=i / 100, frame_ms=10.) for i in range(61, 111))
        curve = frame_rate_curve(trace, 1.1)
        self.assertEqual([f["frame_ms"] for f in curve], [10.] * 5 + [100.] + [10.] * 5)
        self.assertEqual(curve[5]["elapsed_s"], .6)

    def test_empty_and_stalled_windows(self):
        self.assertEqual(frame_rate_curve([], 10), [])
        a, b = dict(elapsed_s=.1, frame_ms=100.), dict(elapsed_s=.8, frame_ms=700.)
        self.assertEqual(frame_rate_curve([a, b], .8), [a] + [None] * 6 + [b])

    def test_pan_clamps_to_ten_seconds_and_tap_uses_visible_interval(self):
        path = ROOT / "src/app/frame_benchmark.py"
        cls = next(n for n in ast.parse(path.read_text(encoding="utf8")).body
                   if isinstance(n, ast.ClassDef) and n.name == "BenchmarkFrameChart")
        ns = dict(Widget=object, dp=float)
        exec(compile(ast.Module([cls], []), str(path), "exec"), ns)
        chart = object.__new__(ns["BenchmarkFrameChart"])
        chart.x, chart.width, chart._draw = 0, 1044, Mock()
        self.assertEqual(chart.VISIBLE, 100)
        for seconds in (10, 40, 90):
            chart.curve = [None] * (seconds * 10)
            chart.first = 0
            chart.pan_from(0, -10000)
            self.assertEqual(chart.first, seconds * 10 - 100)
            chart.select_at(32 + 285)
            self.assertEqual(chart.selected, chart.first + 28)
            chart.select_at(1032)
            self.assertEqual(chart.selected, len(chart.curve) - 1)
            chart.pan_from(chart.first, 10000)
            self.assertEqual(chart.first, 0)
            chart.select_at(32)
            self.assertEqual(chart.selected, 0)

    def test_first_and_last_intervals_of_each_duration(self):
        for period in (10, 40, 90):
            trace = [dict(elapsed_s=0., frame_ms=9.), dict(elapsed_s=.1, frame_ms=10.),
                     dict(elapsed_s=.10001, frame_ms=20.), dict(elapsed_s=period, frame_ms=7.)]
            curve = frame_rate_curve(trace, period)
            self.assertEqual(len(curve), period * 10)
            self.assertEqual(curve[:2], trace[1:3])
            self.assertEqual(curve[-1], trace[-1])


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "records"
        self.store = History(self.folder)
        self.rows = [dict(period=p, average_fps=150., one_percent_low_fps=105.,
                          power_w=p/10, frame_trace=[dict(elapsed_s=.01, frame_ms=10.)])
                     for p in (10, 40, 90)]

    def add(self, title):
        rec = make_record(self.rows, title)
        self.store.append(rec)
        return rec

    def test_history_marks_the_actual_gpu_path(self):
        for renderer, mode in (("GpuGrainStream", "GPU 沙柱"),
                               ("FixedGpuStream", "固定网格"), ("TextureStream", "自动")):
            self.rows[0]["environment"] = {"stream_renderer": renderer}
            self.assertEqual(make_record(self.rows, "trial")["mode"], mode)

    def test_two_records_in_one_clock_tick_keep_both_reports(self):
        from datetime import datetime
        stamp = datetime(2026, 12, 16, 12, 0, 1, 999999)
        with patch("app.benchmark_history.datetime") as clock:
            clock.now.return_value = stamp
            a = self.add("first")
            b = self.add("second")
        self.assertGreater(b["id"], a["id"])
        self.assertEqual(b["time"], a["time"])
        self.assertEqual(self.store.read(a)["report"], a["report"])
        self.assertEqual(self.store.read(b)["report"], b["report"])
        with self.assertRaises(FileExistsError):
            self.store.append(a)

    def test_roundtrip_and_selected_only(self):
        a = self.add("第一轮")
        b = self.add("第二轮")
        recs = History(self.folder).entries()
        self.assertEqual([r["id"] for r in recs], [b["id"], a["id"]])
        self.assertNotIn("report", recs[0])
        restored = self.store.read(recs[1])
        self.assertEqual(restored["report"], a["report"])
        self.assertNotIn("第二轮", restored["report"])
        self.assertEqual(restored["rows"][2]["frame_trace"], self.rows[2]["frame_trace"])
        for row in restored["rows"]:
            curve = frame_rate_curve(row["frame_trace"], row["period"])
            self.assertEqual(len(curve), row["period"] * 10)
            self.assertEqual(curve[0], row["frame_trace"][0])
            self.assertIsNone(curve[-1])
        self.assertEqual(self.store.read(recs[1]), restored)
        self.assertEqual(power_text(restored["rows"][0]), "1.00")

    def test_reject_wrong_period_set(self):
        for periods in [(5, 20, 60), (10, 40, 40), (10, 90, 40)]:
            with self.subTest(periods=periods), self.assertRaises(ValueError):
                make_record([dict(r, period=p) for r, p in zip(self.rows, periods)], "")

    def test_invalid_or_incomplete(self):
        for invalid in ([], self.rows[:-1], self.rows[::-1], self.rows * 2):
            with self.assertRaises(ValueError):
                make_record(invalid, "")
        self.assertFalse(self.folder.exists())

    def test_clear_protects_new_and_exported_records(self):
        self.add("a")
        old = self.store.entries()
        export = self.folder / "benchmark_export.txt"
        export.write_text("keep")
        self.add("b")
        with self.assertRaises(ValueError):
            self.store.clear(old)
        self.assertEqual(len(self.store.entries()), 2)
        self.store.clear(self.store.entries())
        self.assertEqual(History(self.folder).entries(), [])
        self.assertEqual(export.read_text(), "keep")

    def test_corruption_does_not_hide_other_runs(self):
        self.add("a")
        b = self.add("b")
        self.store.path(b).write_bytes(b"corrupt")
        self.assertEqual(len(self.store.entries()), 1)
        with self.assertRaises(ValueError):
            self.store.path({"id": "../unrelated"})

if __name__ == "__main__":
    unittest.main()
