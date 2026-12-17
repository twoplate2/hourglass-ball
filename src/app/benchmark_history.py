"""One atomic, self-contained archive per completed run in private app storage."""
from datetime import datetime, timedelta
from collections import deque
import json
import math
import os
from pathlib import Path
import re
import tempfile
from threading import Lock
import zipfile


PERIODS = (10, 40, 90)
_KEY = re.compile(r"[0-9]{8}_[0-9]{6}_[0-9]{6}")
_FIELDS = ("period", "average_fps", "one_percent_low_fps", "power_w", "power_status")
_id_lock = Lock()
_last_id_time = None


def _record_id(now):
    """Keep archive keys ordered even when the wall clock repeats a tick."""
    global _last_id_time
    with _id_lock:
        if _last_id_time is not None and now <= _last_id_time:
            now = _last_id_time + timedelta(microseconds=1)
        _last_id_time = now
    return now.strftime("%Y%m%d_%H%M%S_%f")


def validate(rows):
    if not isinstance(rows, list) or len(rows) != len(PERIODS) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("incomplete benchmark")
    if tuple(r.get("period") for r in rows) != PERIODS:
        raise ValueError("unexpected periods")
    for row in rows:
        for key in ("average_fps", "one_percent_low_fps"):
            if not math.isfinite(row[key]) or row[key] <= 0:
                raise ValueError("invalid frame data")


def make_record(results, report):
    validate(results)
    now = datetime.now()
    env = results[0].get("environment", {})
    rows = []
    for item in results:
        row = {key: item[key] for key in _FIELDS if key in item}
        row["frame_trace"] = [{"elapsed_s": float(f["elapsed_s"]), "frame_ms": float(f["frame_ms"])}
                              for f in item["frame_trace"] if f["frame_ms"] > 0]
        rows.append(row)
    return {"id": _record_id(now), "time": now.strftime("%m/%d %H:%M:%S"),
            "mode": "固定网格" if env.get("stream_renderer") == "FixedGpuStream" else "自动",
            "refresh": env.get("refresh_hz"), "rows": rows,
            "report": report.rstrip() + "\n\n测试完成时间 " + now.isoformat(timespec="seconds") + "\n"}


def frame_rate_curve(trace, period):
    """仅供绘图。每 100 毫秒取最近五段的总帧数 / 总秒数，保留原始逐帧记录。"""
    if not trace:
        return []
    curve = []
    window = deque(maxlen=5)
    index = 0
    for tick in range(1, round(period * 10) + 1):
        # 按整数刻度生成时间，避免逐次加 0.1 造成边界漂移。
        end = tick / 10
        count = 0
        total_ms = 0.
        while index < len(trace) and trace[index]["elapsed_s"] <= end:
            ms = trace[index]["frame_ms"]
            index += 1
            if math.isfinite(ms) and ms > 0:
                count += 1
                total_ms += ms
        window.append((count, total_ms))
        elapsed_ms = sum(ms for _, ms in window)
        fps = 1000 * sum(n for n, _ in window) / elapsed_ms if elapsed_ms else 0.
        curve.append((end, fps))
    return curve


class History:
    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, record):
        key = record["id"]
        if not _KEY.fullmatch(key):
            raise ValueError("bad record id")
        return self.directory / (key + ".zip")

    def append(self, record):
        dest = self.path(record)
        self.directory.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            raise FileExistsError(dest)
        summary = {k: v for k, v in record.items() if k not in ("rows", "report")}
        summary["rows"] = [{k: r[k] for k in _FIELDS if k in r} for r in record["rows"]]
        curves = [[[f["elapsed_s"], f["frame_ms"]] for f in r["frame_trace"]]
                  for r in record["rows"]]
        # Readers never observe half a run, even if Android kills the app.
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as tmp:
            path = Path(tmp.name)
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                archive.writestr("summary.json", json.dumps(summary, allow_nan=False))
                archive.writestr("curves.json", json.dumps(curves, allow_nan=False))
                archive.writestr("report.txt", record["report"])
            os.replace(path, dest)
        finally:
            path.unlink(missing_ok=True)

    def _summary(self, archive, path):
        record = json.loads(archive.read("summary.json"))
        if self.path(record) != path or not isinstance(record["time"], str) or not isinstance(record["mode"], str):
            raise ValueError("bad summary")
        validate(record["rows"])
        return record

    def entries(self):
        # The list never loads raw traces or diagnostic reports.
        records = []
        for path in sorted(self.directory.glob("*.zip"), reverse=True):
            if not _KEY.fullmatch(path.stem) or path.is_symlink():
                continue
            try:
                with zipfile.ZipFile(path) as archive:
                    records.append(self._summary(archive, path))
            except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
                print("Unreadable benchmark:", path.name, exc)
        return records

    def read(self, entry):
        path = self.path(entry)
        with zipfile.ZipFile(path) as archive:
            record = self._summary(archive, path)
            curves = json.loads(archive.read("curves.json"))
            if len(curves) != len(record["rows"]):
                raise ValueError("missing curves")
            for row, trace in zip(record["rows"], curves):
                row["frame_trace"] = [dict(elapsed_s=t, frame_ms=dt) for t, dt in trace
                                      if math.isfinite(t) and math.isfinite(dt) and dt > 0]
            record["report"] = archive.read("report.txt").decode("utf8")
        return record

    def clear(self, confirmed):
        # Only delete records in the exact list that the user confirmed.
        if [r["id"] for r in confirmed] != [r["id"] for r in self.entries()]:
            raise ValueError("history changed")
        for record in confirmed:
            self.path(record).unlink()
