"""Estimate battery discharge for the whole device during each timed run."""
from collections import deque
import math
from pathlib import Path
import threading
import time


SUPPLIES = Path("/sys/class/power_supply")
_BATTERIES = ("battery", "bms", "BAT0")


def watts(current_ua, voltage_mv, plugged, status):
    """Convert a normalized negative discharge current in µA and voltage in mV."""
    if plugged > 0 or status == 2:
        return "外接电源"
    if (plugged != 0 or not 2000 <= voltage_mv <= 10000
            or not -30000000 <= current_ua <= -10000):
        return None
    return -current_ua * voltage_mv / 1e9


def power_text(row):
    w = row.get("power_w")
    if isinstance(w, (float, int)) and math.isfinite(w) and w > 0:
        return f"{w:.2f}"
    return row.get("power_status", "不可用")


def estimate(samples, start, end):
    """Weight by elapsed time. Never bridge a charging or unknown supply state."""
    series = [(t, p) for t, p in samples if start <= t <= end]
    info = {"power_samples": len(series)}
    for status in ("外接电源", "状态未知"):
        if any(p == status for _, p in series):
            return dict(info, power_status=status)
    good = [(t, p) for t, p in series if isinstance(p, (int, float)) and p > 0 and math.isfinite(p)]
    if not good:
        reason = next((p for _, p in reversed(series) if isinstance(p, str)), "不可用")
        return dict(info, power_status=reason)
    times, values = zip(*good)
    gaps = [b-a for a, b in zip(times, times[1:])]
    # A missing sensor read can be bracketed by valid neighbors in longer runs.
    # Never extrapolate across a long gap, or count repeated cached values alone.
    if (len(times) < 3 or len(good) < len(series) * .9 or len(set(values)) < 2
            or times[0] - start > .4 or end - times[-1] > .4
            or any(gap <= 0 or gap > .5 for gap in gaps)):
        return dict(info, power_status="采样不足")
    area = (times[0]-start)*values[0] + (end-times[-1])*values[-1]
    area += sum(gap * (a+b) / 2 for gap, a, b in zip(gaps, values, values[1:]))
    return dict(info, power_w=area/(end-start))


def _battery_file(name):
    # Only battery-side readings qualify. USB and other input rails measure
    # power supplied by a charger and cannot represent total device discharge.
    for battery in _BATTERIES:
        try:
            raw = int((SUPPLIES / battery / name).read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            continue
        if name == "voltage_now" and 2000000 <= raw <= 10000000:
            return raw // 1000
        if name == "current_now" and 10000 <= abs(raw) <= 30000000:
            return raw
    return None


class _AndroidReader:
    """Keep JNI proxies on the sampling thread and retry failed sources."""
    def __init__(self):
        from jnius import autoclass
        self.activity = autoclass("org.kivy.android.PythonActivity").mActivity
        self.service = autoclass("android.content.Context").BATTERY_SERVICE
        self.event = autoclass("android.content.IntentFilter")("android.intent.action.BATTERY_CHANGED")
        self.manager = None
        self.preferred = "CURRENT_NOW"
        self.source = ""

    def _property(self, prop):
        try:
            if self.manager is None:
                # The string overload works on both Java bridges. Cast only
                # when the bridge returns a plain Object instead of the service.
                manager = self.activity.getSystemService(self.service)
                if manager is None:
                    return None
                if not hasattr(manager, "getIntProperty"):
                    from jnius import cast
                    manager = cast("android.os.BatteryManager", manager)
                self.manager = manager
            return int(self.manager.getIntProperty(prop))
        except Exception:
            self.manager = None
            return None

    def _current(self):
        # Android property IDs 2 and 3 are CURRENT_NOW and CURRENT_AVERAGE.
        # Prefer instant readings, including a readable battery node, before
        # a hardware average whose interval may exceed the selected period.
        for name in dict.fromkeys((self.preferred, "CURRENT_NOW", "battery/current_now", "CURRENT_AVERAGE")):
            if name == "battery/current_now":
                raw = _battery_file("current_now")
            else:
                raw = self._property(2 if name == "CURRENT_NOW" else 3)
            if raw is None or not 100 <= abs(raw) <= 30000000:
                continue
            self.preferred = name
            # Like DanZhu, support vendor readings in mA. Keep a conservative
            # upper bound to avoid amplifying valid low µA readings 1000 times.
            milliamps = abs(raw) < 10000
            self.source = name + (" (mA 推断)" if milliamps else " (µA)")
            # Only reached after the broadcast confirms that power is unplugged.
            return -abs(raw) * (1000 if milliamps else 1)
        self.preferred = "CURRENT_NOW"
        return None

    def __call__(self):
        self.source = ""
        state = self.activity.registerReceiver(None, self.event)
        if state is None:
            return "状态未知"
        plugged = state.getIntExtra("plugged", -1)
        status = state.getIntExtra("status", -1)
        if plugged > 0 or status == 2:
            return "外接电源"
        if plugged != 0 or not state.getBooleanExtra("present", True):
            return "状态未知"
        mv = state.getIntExtra("voltage", -1)
        if not 2000 <= mv <= 10000:
            mv = _battery_file("voltage_now")
            if mv is None:
                return "无电压"
        current = self._current()
        if current is None:
            return "无电流"
        return watts(current, mv, plugged, status)


def android_reader():
    return _AndroidReader()


class PowerSampler:
    """One short-lived worker per run. No Android calls in the frame loop."""
    def __init__(self):
        self.samples = deque(maxlen=512)
        self.stop = threading.Event()
        self.start_error = None

    def start(self):
        try:
            threading.Thread(target=self._collect, name="BenchmarkPower", daemon=True).start()
        except RuntimeError as exc:
            self.start_error = type(exc).__name__

    def _collect(self):
        read = None
        while not self.stop.is_set():
            before = time.perf_counter()
            error = source = ""
            try:
                if read is None:
                    read = android_reader()
                value = read()
                source = getattr(read, "source", "")
            except Exception as exc:
                # A transient binder failure must not disable all later cases.
                error = type(exc).__name__
                read = None
                value = "状态未知"
            now = time.perf_counter()
            if now-before >= .2 and value not in ("外接电源", "状态未知"):
                value = "读取超时"
            self.samples.append((now, value, source, error))
            self.stop.wait(max(.01, .20 - (now-before)))

    def result(self, start, end):
        window = [s for s in list(self.samples) if start <= s[0] <= end]
        result = estimate([(t, value) for t, value, _, _ in window], start, end)
        sources = sorted({s for _, _, s, _ in window if s})
        if sources:
            result["power_source"] = ", ".join(sources)
        if len(sources) > 1 and "power_w" in result:
            # No blending different sensor windows or incompatible unit guesses.
            del result["power_w"]
            result["power_status"] = "采样不足"
        error = next((e for _, _, _, e in reversed(window) if e), self.start_error)
        if error:
            result["power_error"] = error
        return result

    def close(self):
        self.stop.set()
