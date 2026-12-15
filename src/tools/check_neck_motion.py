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


def flat_span(mask, tolerance):
    """Report the widest near-level part of the top crossing the central band.

    Use a three-column median to reject isolated grains and one-column holes.
    A far-side grain at the highest row is not the height of the whole rim.
    """
    height, width = mask.shape
    if width < 7 or tolerance < 0:
        raise ValueError("Invalid rim window")
    missing = height + tolerance + 1
    top = np.where(mask.any(axis=0), mask.argmax(axis=0), missing)
    rim = np.median([top[:-2], top[1:-1], top[2:]], axis=0)
    left, right = round(.38 * len(rim)), round(.62 * len(rim))
    level = np.median(rim[left:right])
    if level >= height:
        return None
    widest = 0
    for low in np.arange(level - tolerance, level + 1):
        near = (rim >= low) & (rim <= low + tolerance)
        edges = np.flatnonzero(np.diff(np.r_[False, near, False]))
        for a, b in edges.reshape(-1, 2):
            if a < right and b > left:
                widest = max(widest, int(b - a))
    return widest


def measure_rim(folder):
    """Compare full gold frames at matched remaining volumes, not clock bins."""
    meta = json.loads((folder / "motion.json").read_text(encoding="utf8"))
    if (not meta["completed"] or meta["color"] != 0 or meta.get("crop_box")
            or len(meta["frames"]) != meta["expected_frames"]):
        raise ValueError("Need an uncropped gold capture")
    values = []
    for i, frame in enumerate(meta["frames"]):
        geo, state = frame["geometry"], frame["transfer"]
        half = geo["half_width"]
        # Equivalent packed depth in units of mouth radius.
        depth = state["neck"] * (4./3.) * (geo["radius"] / half)**3
        if state["upper"] > 1e-9 or not .50 <= depth <= 1.55:
            continue
        x, y = round(geo["cx"]), round(geo["outlet_y"])
        reach = round(2 * half)
        path = folder / frame["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != frame["sha256"]:
            raise ValueError("Frame hash mismatch")
        with Image.open(path) as im:
            if x < reach or x + reach > im.width or not reach <= y <= im.height:
                raise ValueError("Rim lies outside the image")
            patch = np.asarray(im.crop((x-reach, y-reach, x+reach, y)).convert("RGB"),
                               dtype=np.int16)
        tolerance = max(1, round(geo["radius"] / 195.))
        spans = [flat_span(patch[..., 0] - patch[..., 2] > c, tolerance)
                 for c in (40, 65, 90)]
        if None in spans:
            raise ValueError(f"No central rim at frame {i}")
        values.append(dict(frame=i, seconds=frame["time"], span_px=spans))
    if not values:
        raise ValueError("No samples in the rim transition")
    return values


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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rim", action="store_true",
                      help="Measure central top spans at red-minus-blue thresholds 40/65/90")
    mode.add_argument("--bars", action="store_true",
                        help="Report horizontal gold rectangles for manual review separately")
    args = parser.parse_args()
    if args.rim:
        print(json.dumps(measure_rim(args.folder)))
    elif args.bars:
        print(json.dumps(scan_bars(args.folder), ensure_ascii=False))
    else:
        check_capture(args.folder, args.start, args.end)
