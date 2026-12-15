"""Offline motion checks on lossless steady-flow sequences from capture_stream_motion."""
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


def displacement(strip, row, lag, limit=12):
    """Best downward translation in pixels plus normalised correlation."""
    if lag < 1 or lag >= len(strip) or row < 3 or row + limit + 2 > strip.shape[1]:
        raise ValueError("Incomplete matching window")
    initial = strip[:-lag, row-1:row+2]
    energy = np.sum(initial * initial)
    scores = []
    for offset in range(-2, limit+1):
        later = strip[lag:, row-1+offset:row+2+offset]
        norm = np.sqrt(energy * np.sum(later * later))
        scores.append(float(np.sum(initial * later) / norm) if norm > 0 else 0.)
    best = int(np.argmax(scores))
    if not 0 < best < len(scores)-1 or scores[best] <= 0.:
        raise ValueError("Static or untrackable texture")
    left, peak, right = scores[best-1:best+2]
    return best - 2 + .5 * (left-right) / (left + right - 2*peak), peak


def load_strip(folder, start=None, end=None):
    meta = json.loads((folder/"motion.json").read_text(encoding="utf8"))
    if not meta["completed"] or len(meta["frames"]) != meta["expected_frames"]:
        raise ValueError("Incomplete capture")
    samples, times = [], []
    for f in meta["frames"]:
        if start is not None and f["time"] < start or end is not None and f["time"] > end:
            continue
        g = f["geometry"]
        x, y = round(g["cx"]), round(g["outlet_y"])
        half = int(.60 * g["half_width"])
        above = min(y, max(16, round(.40*g["radius"])))
        path = folder/f["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != f["sha256"]:
            raise ValueError("Frame hash mismatch")
        with Image.open(path) as im:
            if half < 2 or x-half < 0 or x+half > im.width or y+40 > im.height:
                raise ValueError("Capture misses the outlet")
            samples.append(np.asarray(im.crop((x-half, y-above, x+half, y+40)).convert("L")))
        times.append(f["time"])
    if len(samples) < 30 or not np.allclose(np.diff(times), 1./meta["sample_rate"]):
        raise ValueError("Missing or irregular frames")
    strip = np.asarray(samples, dtype=np.float32)
    return strip - strip.mean(axis=0), above, g, meta["sample_rate"]


def gold_bars(rgb, half):
    """Screen gold frames for paired horizontal edges. Hits need visual review."""
    image = np.asarray(rgb, dtype=np.int16)
    gold = (image[..., 0] - image[..., 2] > 45) & (image[..., 0] - image[..., 1] > 14)
    width = max(6, round(half))
    if gold.shape[1] < width:
        raise ValueError("Missing glass around the stream")
    diff = np.diff(gold.astype(np.int8), axis=0)
    # Use a common column span on both rows, not the sum of scattered grains.
    net = np.pad(diff.cumsum(axis=1), ((0, 0), (1, 0)))
    net = net[:, width:] - net[:, :-width]
    starts = np.flatnonzero((net >= .8 * width).any(axis=1))
    hits = []
    for y in starts:
        ends = net[y+1:y+1+width//2, net[y] >= .8 * width]
        matches = np.flatnonzero((ends <= -.8 * width).any(axis=1))
        if len(matches):
            hits.append((int(y)+1, int(matches[0])+1))
    return hits


def scan_bars(folder):
    meta = json.loads((folder/"motion.json").read_text(encoding="utf8"))
    if (not meta["completed"] or meta["color"] != 0 or meta.get("crop_box")
            or len(meta["frames"]) != meta["expected_frames"]):
        raise ValueError("Need a complete, uncropped gold capture")
    hits = []
    for i, frame in enumerate(meta["frames"]):
        path = folder/frame["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != frame["sha256"]:
            raise ValueError("Frame hash mismatch")
        with Image.open(path) as im:
            bars = gold_bars(im.convert("RGB"), frame["geometry"]["half_width"])
        if bars:
            hits.append(dict(frame=i, seconds=frame["time"], file=frame["file"],
                             rows_and_heights=bars))
    return hits


def sample_speeds(strip, lip, radius, fps):
    """Use both sides of the original two-pixel overlap, never average over it."""
    if fps < 60:
        raise ValueError("Use at least 60 samples per second")
    lags = sorted({round(fps * dt / 120.) for dt in (2, 3, 4)})
    result = []
    for row in (lip - max(6, round(.035 * radius)), lip + 3):
        values = []
        for lag in lags:
            shift, match = displacement(strip, row, lag, limit=22)
            if match < .50 or shift <= 0:
                raise ValueError(f"Unreliable match at row {row}, lag {lag}: {match:.3f}")
            values.append(shift * fps / lag)
        result.append(values)
    return np.array(result)


def check_capture(folder, start=None, end=None):
    strip, lip, geo, fps = load_strip(folder, start, end)
    samples = sample_speeds(strip, lip, geo["radius"], fps)
    upper, jet = np.median(samples, axis=1)
    mismatch = upper / jet - 1.
    print(f"Neck / jet (px/s): {samples.round(2).tolist()}, median mismatch {mismatch:+.2%}")
    if abs(mismatch) > .20:
        raise ValueError("Steady neck and jet speeds differ by more than 20%")
    return upper, jet


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--start", type=float)
    parser.add_argument("--end", type=float)
    parser.add_argument("--bars", action="store_true",
                        help="Report horizontal gold rectangles for manual review separately")
    args = parser.parse_args()
    if args.bars:
        print(json.dumps(scan_bars(args.folder), ensure_ascii=False))
    else:
        check_capture(args.folder, args.start, args.end)
