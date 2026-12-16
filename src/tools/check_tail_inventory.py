"""Screen the near-full endpoint against a reference and audit lossless tail pairs.

The geometric bounds are conditional on a centre-high bed in a spherical cup.
Run on complete, uncropped --volume-audit captures, optionally with a paired
v3.64 capture covering the tail. A positive margin does not prove feasibility.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path


def maximum_gap(radius, pole_gap, fraction):
    """Largest central clearance in a filled sphere at a given volume fraction."""
    if not math.isfinite(fraction) or fraction < 0 or radius <= 0:
        raise ValueError("Invalid radius or volume fraction")
    if fraction > 1.:
        return None
    low, high = 0., 2.*radius
    empty = (1.-fraction)*4.*radius**3/3.
    for _ in range(60):
        h = (low+high)*.5
        if h*h*(radius-h/3.) > empty:
            high = h
        else:
            low = h
    return pole_gap+(low+high)*.5


def volume_margin(radius, pole_gap, required_gap, jet_radius, below_lip):
    """Volume in sphere units, counting pi on neither side.

    Below the requested height plane, give the bed ALL of the remaining
    sphere. Above it, grant a solid cylinder from the lip to that plane.
    Even grains below the plane but still falling are covered by this bound.
    """
    h = min(2.*radius, max(0., required_gap-pole_gap))
    cap = h*h*(radius-h/3.)
    return 1.-below_lip + (jet_radius**2*required_gap-cap)/(4.*radius**3/3.)


def missing_runs(samples):
    intervals = []
    for index, flight, identical in samples:
        if identical and flight > 1e-9:
            if intervals and intervals[-1][1]+1 == index:
                intervals[-1] = (intervals[-1][0], index)
            else:
                intervals.append((index, index))
    return intervals


def has_neck_seam(mask, geo):
    """Find an unbroken gold run across most of the mouth, not scattered grains."""
    import numpy as np
    cx, half = geo["cx"], geo["half_width"]
    lip = round(geo["outlet_y"])
    left, right = round(cx-.9*half), round(cx+.9*half)
    if right-left < 4 or left < 0 or right > mask.shape[1] or not 2 <= lip < len(mask)-1:
        raise ValueError("Need the uncropped mouth at its original scale")
    for row in mask[lip-2:lip+2, left:right]:
        edges = np.flatnonzero(np.diff(np.r_[False, row, False]))
        if np.any(edges[1::2]-edges[::2] >= .8*len(row)):
            return True
    return False


def check_neck(folder, data):
    """Test only a resolved, sub-grain neck layer before the last release."""
    from check_visible_sand_volume import _gold
    if data["color"] != 0 or not data.get("tail_trace"):
        raise ValueError("Neck review needs a gold --tail-audit capture")
    eligible, seams = [], []
    for i, frame in enumerate(data["frames"]):
        state, geo = frame["transfer"], frame["geometry"]
        if frame["time"] >= data["period"] or state["upper"] > 1e-9:
            continue
        # Equivalent depth is a sampling proxy. It never changes the ledger.
        depth = state["neck"] * (4./3.) * geo["radius"]**3 / geo["half_width"]**2
        if not .35 <= depth <= 1.5:
            continue
        eligible.append(i)
        mask = _gold(folder/frame["no_stream"], data["dimensions"], frame["no_stream_sha256"])
        if has_neck_seam(mask, geo):
            seams.append(i)
    if not eligible:
        raise ValueError("No thin-layer frame sampled. Increase capture fps around cutoff.")
    return dict(neck_samples=eligible, neck_seams=seams)


def read_capture(folder):
    data = json.loads((folder/"motion.json").read_text(encoding="utf8"))
    frames = data["frames"]
    if (not data["completed"] or data.get("crop_box") or len(frames) != data["expected_frames"]
            or data["source_files"] != data["source_files_end"] or not frames):
        raise ValueError("Incomplete, cropped, or mixed-source capture")
    start = frames[0]["time"]
    for i, row in enumerate(frames):
        if abs(row["time"]-start-i/data["sample_rate"]) > 1e-7:
            raise ValueError("Non-contiguous sample clock")
    return data


def trace_rows(folder, data):
    """Verify same-clock, lossless trace identity before replaying any contacts."""
    meta = data["tail_trace"]
    path = folder / meta["file"]
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != meta["sha256"]:
        raise ValueError("Tail trace hash mismatch")
    previous = None
    with path.open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line)
            i = row["index"]
            frame = data["frames"][i]
            if (row["time"] != frame["time"] or row["transfer"] != frame["transfer"]
                    or (previous is not None and i != previous + 1)):
                raise ValueError("Tail trace and video do not share a clock")
            previous = i
            yield row
    if previous != len(data["frames"])-1:
        raise ValueError("Incomplete tail trace")


def check_trace(rows, period):
    """Count each unique hit once and verify the optical anchor after cutoff."""
    prev = None
    credited = set()
    missing = []
    anchors = 0
    for row in rows:
        state = row["transfer"]
        live = row["live"]
        actual = math.fsum(x[2] for x in live) + row["pending"]
        if abs(actual-state["flight"]) > 1e-9:
            raise ValueError("Missing carrier mass")
        for hit in row["impacts"]:
            key = tuple(hit[:2])
            if key in credited:
                raise ValueError("Double credit")
            credited.add(key)
        if prev is not None:
            delta = state["landed"]-prev["transfer"]["landed"]
            if abs(delta-math.fsum(hit[2] for hit in row["impacts"])) > 1e-9:
                raise ValueError("Unexplained bed growth")
            current = {tuple(x[:2]) for x in live}
            if not current.isdisjoint(credited):
                raise ValueError("Credited batch is still in flight")
            if any(tuple(x[:2]) not in current and tuple(x[:2]) not in credited
                   for x in prev["live"]):
                raise ValueError("Carrier disappeared between frames")
        prev = row
        if row["time"] < period:
            continue
        scale = row["radius"]/208.845
        # A grain ID encodes its birth time (microseconds), lane kind and rank.
        visible = {int(g[0]):g for g in row["grains"]}
        if len(visible) != len(row["grains"]):
            raise ValueError("Ambiguous optical ID")
        if not live and visible:
            missing.append(row["index"])
        for b, kind, _, x, z, *_ in live:
            ident = (round(b*1e6)*2 + int(kind == 2))*16384
            g = visible.get(ident)
            if not g or abs(scale*g[1]-x) > 1e-6 or abs(scale*g[2]-z) > 1e-6:
                missing.append(row["index"])
            else:
                anchors += 1
    return dict(missing_anchor_frames=sorted(set(missing)), anchors=anchors,
                impacts=len(credited))


def audit(folder, reference=None, radius_factor=1.5):
    data = read_capture(folder)
    frames, period = data["frames"], data["period"]
    if not data.get("volume_audit") or frames[0]["time"] != 0 or frames[-1]["time"] < period+1:
        raise ValueError("Need paired --volume-audit frames from start through settling")
    if not math.isfinite(radius_factor) or radius_factor <= 0:
        raise ValueError("Invalid jet radius factor")
    geo = frames[0]["geometry"]
    radius = geo.get("lower_radius", geo["radius"])
    pole = geo["surface_y"] - geo["outlet_y"] - 2*radius
    jet = geo["half_width"] * radius_factor
    fps = data["sample_rate"]
    pairs = []
    stop = data.get("release_end", period)
    for i, row in enumerate(frames):
        if row["time"] < stop:
            continue
        state = row["transfer"]
        flight = state["flight"]
        if (not math.isclose(flight, row["carrier_mass"], rel_tol=0, abs_tol=1e-9)
                or abs(math.fsum(state.values())-1.) > 1e-9):
            raise ValueError("Invalid mass ledger")
        blobs = []
        for name, digest in (("file","sha256"),("no_stream","no_stream_sha256")):
            blob = (folder/row[name]).read_bytes()
            if hashlib.sha256(blob).hexdigest() != row[digest]:
                raise ValueError("Capture hash mismatch")
            blobs.append(blob)
        same = blobs[0] == blobs[1]
        if not same:
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(blobs[0])) as a, Image.open(BytesIO(blobs[1])) as b:
                same = a.convert("RGB").tobytes() == b.convert("RGB").tobytes()
        pairs.append((i, flight, same))
    result = {"period":period, "jet_radius_px":jet, "pole_gap_px":pole,
              "unexplained_frames":missing_runs(pairs), "reference_samples":[]}
    if data.get("tail_trace"):
        result.update(check_trace(trace_rows(folder,data), stop))
    if reference is None:
        return result
    ref = read_capture(reference)
    for name in ("period","dimensions","sample_rate","color","grain","opening_seed","b13_path"):
        if data[name] != ref[name]:
            raise ValueError(f"Not a paired reference: {name}")
    if str(ref["version"]) != "3.64":
        raise ValueError("Need v3.64 for the visual reference")
    rg = ref["frames"][0]["geometry"]
    if any(abs(geo[k]-rg[k]) > 1e-6 for k in ("cx","radius","outlet_y","half_width")):
        raise ValueError("Different glass geometry")
    # Reference native size is 464 x 860. Never shift the clock or the bed.
    tolerance = 4.*radius/194.98868421052632
    for other in ref["frames"]:
        t = other["time"]
        if not period-1.5 <= t <= period+.60:
            continue
        i = round(t*fps)
        if i >= len(frames) or abs(t-frames[i]["time"]) > 1e-7:
            raise ValueError("Clocks differ")
        state = frames[i]["transfer"]
        target = other["geometry"]["surface_y"]-geo["outlet_y"]
        gap = frames[i]["geometry"]["surface_y"]-geo["outlet_y"]
        below = state["landed"]+state["flight"]
        result["reference_samples"].append(dict(
            index=i, time=t, target_px=target, gap_px=gap,
            fixed_mass_limit_px=maximum_gap(radius,pole,state["landed"]),
            margin=volume_margin(radius,pole,target-tolerance,jet,below)))
    if not result["reference_samples"]:
        raise ValueError("No overlapping reference window")
    rows = result["reference_samples"]
    # Test only the prescribed dense-tail window. This bound is conditional
    # on the stated envelope and centre-high geometry, not a fitted density.
    conflicts = []
    for a,b in zip(rows,rows[1:]):
        if (period <= a["time"] and b["time"] <= period+.05+1e-8
                and b["index"] == a["index"]+1 and max(a["margin"], b["margin"]) < 0.):
            conflicts.append((a["index"], b["index"]))
    result["excluded_under_assumptions"] = conflicts
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--radius-factor", type=float, default=1.5)
    parser.add_argument("--neck-seam", action="store_true",
                        help="Require a thin-layer sample and reject a horizontal line at the lip")
    args = parser.parse_args()
    result = audit(args.capture, args.reference, args.radius_factor)
    if args.neck_seam:
        result.update(check_neck(args.capture, read_capture(args.capture)))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    failed = (result["unexplained_frames"] or result.get("missing_anchor_frames")
              or result.get("neck_seams") or result.get("excluded_under_assumptions"))
    raise SystemExit(1 if failed else 0)
