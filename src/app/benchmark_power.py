"""Benchmark only. Estimate whole-device battery discharge, never GPU or app watts."""
from collections import deque
import math
import threading
import time


def watts(current_ua, voltage_mv, plugged, status):
    # BatteryManager reports negative µA on discharge. Never abs() a charging
    # current or accept unsupported properties (0 / Integer.MIN_VALUE).
    if plugged > 0 or status == 2:
        return "外接电源"
    if (plugged != 0 or status != 3 or not 2000 <= voltage_mv <= 10000
            or not -30000000 <= current_ua <= -10000):
        return None
    return -current_ua * voltage_mv / 1e9


def power_text(row):
    w = row.get("power_w")
    if isinstance(w, (float, int)) and math.isfinite(w) and w > 0:
        return f"{w:.2f}"
    return row.get("power_status", "不可用")


def estimate(samples, start, end):
    """Time-weighted mean. Only observations inside this FPS measurement count."""
    series = [(t, p) for t, p in samples if start <= t <= end]
    info = {"power_samples": len(series)}
    if any(p == "外接电源" for _, p in series):
        return dict(info, power_status="外接电源")
    if not series or all(p is None for _, p in series):
        return dict(info, power_status="不可用")
    times, values = zip(*series)
    gaps = [b-a for a, b in zip(times, times[1:])]
    # Some fuel gauges return a cached value for longer than the 1s case.
    if (len(times) < 3 or None in values or len(set(values)) < 2
            or times[0] - start > .4 or end - times[-1] > .4
            or any(gap <= 0 or gap > .5 for gap in gaps)):
        return dict(info, power_status="采样不足")
    area = (times[0]-start)*values[0] + (end-times[-1])*values[-1]
    area += sum(gap * (a+b) / 2 for gap, a, b in zip(gaps, values, values[1:]))
    return dict(info, power_w=area/(end-start))


def android_reader():
    from jnius import autoclass, cast
    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    context = activity.getApplicationContext()
    service = autoclass("android.content.Context").BATTERY_SERVICE
    manager = cast("android.os.BatteryManager", context.getSystemService(service))
    prop = autoclass("android.os.BatteryManager").BATTERY_PROPERTY_CURRENT_NOW
    event = autoclass("android.content.IntentFilter")("android.intent.action.BATTERY_CHANGED")

    def read():
        # Null receiver reads the sticky intent without registering a listener.
        state = context.registerReceiver(None, event)
        if state is None or not state.getBooleanExtra("present", True):
            return None
        return watts(manager.getIntProperty(prop), state.getIntExtra("voltage", -1),
                     state.getIntExtra("plugged", -1), state.getIntExtra("status", -1))
    return read


class PowerSampler:
    """One short-lived worker per run. No Android calls in the frame loop."""
    def __init__(self):
        self.samples = deque(maxlen=512)
        self.stop = threading.Event()

    def start(self):
        try:
            threading.Thread(target=self._collect, name="BenchmarkPower", daemon=True).start()
        except RuntimeError as exc:
            print("Power sampler unavailable:", exc)

    def _collect(self):
        try:
            read = android_reader()
            while not self.stop.is_set():
                before = time.perf_counter()
                value = read()
                now = time.perf_counter()
                self.samples.append((now, value if now-before < .2 else None))
                self.stop.wait(.20)
        except Exception as exc:
            # Vendor APIs can fail. Missing coverage must never fail a run.
            print("Power measurement unavailable:", exc)

    def result(self, start, end):
        return estimate(list(self.samples), start, end)

    def close(self):
        self.stop.set()
