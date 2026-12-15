"""Check the moving sand at both ends of the filled neck.

Use a steady, full-neck interval from capture_stream_motion.py. Reference:
green, 50 seconds, 5.1 to 7.1 seconds at 60 Hz, 950 x 1248, grain 3.
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image


def measure(rows):
    """Find a stationary step. Average over time before differencing rows."""
    data = np.asarray(rows, dtype=np.float64)
    if data.ndim != 2 or data.shape[0] < 60 or data.shape[1] != 8:
        raise ValueError("Need at least 60 frames with four rows on each side")
    if not np.isfinite(data).all() or np.max(np.ptp(data, axis=0)) < 0.5:
        raise ValueError("Missing or static sand samples")
    delta = np.diff(data.mean(axis=0))
    # Include both neighbours of the geometric crossing for subpixel rounding.
    return float(np.max(np.abs(delta[2:5])))


def outlet_continuity(strip):
    """Compare adjacent moving rows at the lip with the two just above it."""
    strip = np.asarray(strip, dtype=np.float64)
    if strip.ndim != 3 or strip.shape[0] < 60 or strip.shape[1] != 8:
        raise ValueError("Need a moving 8-row outlet strip")

    def correlation(i):
        # Remove fixed lateral shading to measure texture motion over time.
        a, b = strip[:, i-1], strip[:, i]
        a = a - a.mean(axis=0)
        b = b - b.mean(axis=0)
        norm = np.sqrt((a*a).sum() * (b*b).sum())
        if not np.isfinite(norm) or norm == 0.:
            raise ValueError("No moving grain detail at the outlet")
        return float((a*b).sum() / norm)

    return measure(strip.mean(axis=2)), correlation(3), correlation(4)


def check_capture(folder):
    info = json.loads((folder / "motion.json").read_text(encoding="utf8"))
    frames = info["frames"]
    if not info.get("completed") or len(frames) != info["expected_frames"]:
        raise ValueError("Incomplete capture")
    rows, outlet = [], []
    for frame in frames:
        g = frame["geometry"]
        y = math.floor(g["crown_y"] + 2. * g["radius"] + .5)
        half = math.floor(.8 * g["half_width"])
        x = round(g["cx"])
        lip = math.floor(g["outlet_y"] + .5)
        with Image.open(folder / frame["file"]) as image:
            if (half < 4 or not 0 <= x-half < x+half <= image.width
                    or not 4 <= y < lip-4 or lip+4 > image.height):
                raise ValueError("Missing upper bowl to neck transition")
            pixels = np.asarray(image.crop((x-half, y-4, x+half, y+4)).convert("RGB"))
            rows.append(pixels.mean(axis=1) @ np.array([.299, .587, .114]))
            pixels = image.crop((x-half, lip-4, x+half, lip+4)).convert("RGB")
            outlet.append(np.asarray(pixels) @ np.array([.299, .587, .114]))
    delta = measure(rows)
    edge, previous, crossing = outlet_continuity(outlet)
    print(f"Jet: max step {edge:.3f} / 255, adjacent correlations {previous:.3f}, {crossing:.3f}")
    print(f"Upper bowl / neck: {len(rows)} frames, max step {delta:.3f} / 255")
    if delta > 1.0:
        raise ValueError("Persistent horizontal lighting step at the upper bowl")
    if edge > 1.0 or previous <= 0 or crossing < .5*previous:
        raise ValueError("Persistent colour or texture break at the jet")
    return delta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    check_capture(parser.parse_args().capture)
