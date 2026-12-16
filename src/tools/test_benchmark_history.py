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
from app.benchmark_history import History, make_record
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

    def test_three_periods_independent(self):
        samples = []
        for start, duration in [(0, 1), (3, 5), (10, 15)]:
            samples.extend((start + .1 + i / 5, duration + i % 2) for i in range(duration * 5))
            samples.append((start + duration + .05, "外接电源"))
        for start, duration in [(0, 1), (3, 5), (10, 15)]:
            r = estimate(samples, start, start + duration)
            self.assertAlmostEqual(r["power_w"], duration + (duration * 5 // 2) / (5 * duration))


class NavigationTest(unittest.TestCase):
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
        activity = Mock()
        activity.getApplicationContext.return_value = app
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


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "records"
        self.store = History(self.folder)
        self.rows = [dict(period=p, average_fps=150., one_percent_low_fps=105.,
                          power_w=p/10, frame_trace=[dict(elapsed_s=.01, frame_ms=10.)])
                     for p in (1, 5, 15)]

    def add(self, title):
        rec = make_record(self.rows, title)
        self.store.append(rec)
        return rec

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
        self.assertEqual(power_text(restored["rows"][0]), "0.10")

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
