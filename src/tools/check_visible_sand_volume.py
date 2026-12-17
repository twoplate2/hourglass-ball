"""Measure gold sand in full-size capture_stream_motion PNGs, independent of the ledger.

Capture from t=0 through settling. Each image column represents half a ring
of an axially symmetric glass. Count the two sides separately, including the
free jet and its gaps. This estimates occupied volume from a projection.
"""

import argparse
import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image


VISIBLE_VOLUME_ERROR = .025  # fraction of the initial packed volume
PHYSICS_STEP = 1. / 120.  # logical time step in capture_stream_motion


def _gold(path, size, expected=None):
    raw = path.read_bytes()
    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"图像摘要不匹配 {path.name}")
    with Image.open(io.BytesIO(raw)) as image:
        if list(image.size) != list(size):
            raise ValueError(f"图像尺寸不匹配 {path.name}")
        rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    return (rgb[:, :, 0] - rgb[:, :, 2] > 45) & (rgb[:, :, 0] - rgb[:, :, 1] > 14)


def measure(capture, opening_samples=None, *, tail_samples=None):
    meta = json.loads((capture / "motion.json").read_text(encoding="utf8"))
    frames = meta["frames"]
    stop = release_stop(meta)
    if (not meta["completed"] or meta["color"] != 0 or meta.get("crop_box")
            or len(frames) < 2 or frames[0]["time"] != 0
            or len(frames) != meta["expected_frames"] or meta["sample_rate"] <= 0
            or any(abs(f["time"] - i / meta["sample_rate"]) > 1e-7
                   for i, f in enumerate(frames))):
        raise ValueError("需要从满杯开始、正常尺寸的完整金沙画面")
    size = meta["dimensions"]
    geo = frames[0]["geometry"]
    radius = geo["radius"]
    offsets = np.arange(size[0]) + .5 - geo["cx"]
    rings = np.where(abs(offsets) <= radius + 1, abs(offsets), 0.)
    outlet = round(geo["outlet_y"])
    floor = round(geo["surface_y"])
    jet = abs(offsets) <= geo["half_width"]
    connected = False
    volumes = []
    visible_run = 0
    cx = round(geo['cx'])
    for frame in frames:
        gold = _gold(capture / frame["file"], size, frame.get("sha256"))
        if not connected:
            # A large pre-drawn heap could hide a missing jet's mass in the
            # total. Look for a deposit on the floor while the jet is detached.
            filled = np.flatnonzero(gold[outlet:floor, jet].any(axis=1))
            gap = np.diff(np.r_[-1, filled, floor - outlet]).max() - 1
            connected = gap <= max(3, .02 * radius)
            bed = gold[floor-round(.05*radius):floor, jet]
            if not connected and bed.mean() > .30:
                raise ValueError(f"{frame['time']:.2f} 秒底部已经成堆，沙柱仍与落点分离")
        above = float(np.dot(gold[:outlet].sum(axis=0), rings))
        below = float(np.dot(gold[outlet:].sum(axis=0), rings))
        if opening_samples is not None and visible_run < 2:
            # Require a small continuous bridge across the lip. Isolated
            # gold-coloured pixels in the lower bulb cannot end this audit.
            bridge = gold[outlet-1:outlet+2, jet].all(axis=0)
            crossed = bool(np.any(bridge[:-1] & bridge[1:]))
            central_rows = np.flatnonzero(gold[:outlet, cx-1:cx+2].sum(axis=1) >= 2)
            top = int(central_rows[0]) if central_rows.size else None
            opening_samples.append((frame["time"], top, above, below, crossed))
            visible_run = visible_run + 1 if crossed else 0
        if tail_samples is not None and frame["time"] >= stop:
            # Both images use the SAME charge and clock. Other lower layers
            # include splashes; the pixel difference is not a particle count.
            name = frame.get("no_stream")
            if not name or not frame.get("no_stream_sha256"):
                raise ValueError(f"{frame['time']:.3f} 秒缺少同帧隐藏自由沙流的原图或摘要")
            other = _gold(capture / name, size, frame["no_stream_sha256"])
            rest = float(np.dot(other[outlet:].sum(axis=0), rings))
            tail_samples.append((frame["time"], below - rest, rest))
        volumes.append((above, below))
    capacity = volumes[0][0]
    if not .95 < capacity / (4. * radius**3 / 3.) < 1.05 or volumes[0][1]:
        raise ValueError("首帧应当是满上杯、空下杯")
    if tail_samples is not None:
        tail_samples[:] = [(t, jet / capacity, rest / capacity) for t, jet, rest in tail_samples]
    return [(f["time"], a/capacity, b/capacity) for f, (a, b) in zip(frames, volumes)]


def check(samples):
    worst = max(samples, key=lambda s: abs(s[1] + s[2] - 1.))
    if abs(worst[1] + worst[2] - 1.) > VISIBLE_VOLUME_ERROR:
        raise ValueError(f"{worst[0]:.2f} 秒，可见沙量占初始量的 {worst[1]+worst[2]:.1%}，"
                         f"出口以上 {worst[1]:.1%}，出口以下 {worst[2]:.1%}")
    if samples[-1][1] > .001 or abs(samples[-1][2] - 1.) > .005:
        raise ValueError(f"落定后下杯为开场沙量的 {samples[-1][2]:.2%}，初末允差为半个百分点")
    return worst


def _gentle_head_time(period):
    return min(period * .16, 1.6 * (period / 10.)**.25, 2.28)


GENTLE_PROFILES = ("gentle-tail-v1", "gentle-tail-v2")


def gentle_release(times, duration, reference_half, *, profile="gentle-tail-v2"):
    """Integrate the swept head and all subsequent rates by quadrature.
    Recover the polynomial coefficients from the contact and timing constraints.
    """
    times = np.asarray(times, dtype=float)
    original = _gentle_head_time(duration)
    if profile not in GENTLE_PROFILES:
        raise ValueError("未知的渐变出沙曲线")
    # Reconstruct the new opening from the measured design anchors.
    # Both profiles keep the same cutoff; the v1 clock remains replayable.
    a = length = (original if profile == "gentle-tail-v1" else
                  float(np.interp(duration, [0.,5.,10.,42.], [0.,.8,1.,2.28])))
    if duration <= 2.:
        a = float(np.interp(duration,[1.,2.],[0.135,0.28]))
        length = duration * 0.15
    start_flat = a + length
    r = 208.845
    charge = 4.*r**3 / (3.*reference_half**2)
    def rate(t):
        v = 34.2/a
        g = 2.*(2.15*r - 34.2)/a**2
        z = v*t + .5*g*t*t
        return (v+g*t)*(.64+.36*(1.+760.*z/7744.)**(-.29))**2
    nodes, weights = np.polynomial.legendre.leggauss(32)
    def integ(fun, span):
        return sum(w*fun(span*(n+1.)*.5) for w,n in zip(weights,nodes))*.5*span
    stretch = max(1., integ(rate, a) * duration / (.38*charge*a))
    q = integ(rate, a)/stretch
    v = rate(a)/stretch
    h = a*1.e-5
    g = (rate(a+h)-rate(a-h))/(2.*h*stretch)
    taper = min(20., .65*reference_half,.025*q)
    def shoulder(u, p):
        return v*(1.+2.*u)*(1.-u)**2 + g*length*u*(1.-u)**2 + p*u*u*(3.-2.*u)
    p = (.5*charge-q-length*integ(lambda x: shoulder(x,0.),1.))/(.5*duration-a-.5*length)
    x = np.minimum(times,duration*.5)
    start = integ(rate, np.clip(x,0.,a))/stretch
    start += length*integ(lambda u: shoulder(u,p), np.clip((x-a)/length,0.,1.))
    start += p*np.maximum(x-start_flat,0.)

    # Independent quadrature over the three intervals after half time.
    # Solve for the plateau by probing two trial rates.
    stop = duration - original*.08
    half = duration * .5
    finish = .58*a
    last = .16*a
    wait = stop-half-a-finish-last
    scale = np.clip((duration-1200.)/2400., 0., 1.)
    reserve = .004*charge*scale**2*(3.-2.*scale)

    def delta(s, low, high, span):
        z = np.clip(s/span, 0., 1.)
        return span*integ(lambda u: low+(high-low)*u*u*(3.-2.*u), z)

    def carried(s, b):
        return (delta(s-half, p, b, a) + b*np.clip(s-half-a, 0., wait)
                + delta(s-stop+finish+last, b, .105*v, finish)
                + .105*v*np.clip(s-stop+last, 0., last))

    zero = carried(stop, 0.)
    plateau = (.5*(charge+taper)-reserve-zero)/(carried(stop, 1.)-zero)
    z = .5*(charge+taper)-carried(times, plateau)
    if reserve:
        z -= reserve*integ(lambda u: 30.*(u*(1.-u))**2,
                           np.clip((times-stop+last+finish+15.)/15., 0., 1.))
    b = np.clip(z/taper, 0., 1.)
    extra = taper*integ(lambda u: (3.-2.*u)*u**2, b)+np.maximum(z-taper, 0.)
    return np.where(times>half, 1.-extra/charge, start/charge)


def release_stop(meta):
    """Predict the cutoff independently of the sampled ledger."""
    period = meta["period"]
    if meta.get("outlet_profile") in GENTLE_PROFILES:
        end = period-.08*_gentle_head_time(period)
        if not math.isclose(meta.get("release_end", math.nan), end, rel_tol=0., abs_tol=1.e-7):
            raise ValueError("渐变出沙的实际停供时刻与周期不符")
        return end
    if meta.get("outlet_profile") == "uniform-tail-c":
        stop = period - min(.006 * period, .06)
        if not math.isclose(meta.get("release_end", math.nan), stop, rel_tol=0., abs_tol=1e-7):
            raise ValueError("方案 C 停供时刻与周期不符")
        return stop
    if meta.get("outlet_profile") not in ("swept-volume-v2", "swept-volume-v3"):
        return period
    geo = meta["frames"][0]["geometry"]
    gap = (geo["surface_y"] - 2.*geo["lower_radius"] - geo["outlet_y"]) * 208.845 / geo["radius"]
    short = min(1., max(0., (10.-period) / 9.))
    scale = 1. + 1.72*short**2 + 3.35*short**8
    speed = 15.*scale * (1.45 + 1.25 * min(1., max(0., (period-1.) / 10.)))
    gravity = 160.*scale**2
    if not math.isfinite(gap) or gap <= 0.:
        raise ValueError("缺少有效的末粒落程")
    flight = (math.sqrt(speed**2 + 2.*gravity*1.05*gap) - speed) / gravity
    stop = period - min(.20*period, flight)
    if not math.isclose(meta.get("release_end", math.nan), stop, rel_tol=0., abs_tol=1e-7):
        raise ValueError("实际停供时刻与末粒落程不符")
    return stop


def swept_release(times, duration, reference_half, release_end=None, *, adaptive=False):
    """Independent volume-law reference, in the 208.845 px reference glass.

    Integrate the analytic contracted section instead of the renderer's
    interpolation table. Integrate cubic velocity transitions by Simpson's
    rule, exact on each full or partial ramp. Never read the runtime ledger.
    """
    if not math.isfinite(reference_half) or reference_half <= 0.:
        raise ValueError("缺少有效的出口半径")
    radius = 208.845
    t = np.clip(np.asarray(times, dtype=float), 0., duration if release_end is None else release_end)
    short = np.clip((10. - max(.5, duration)) / 9., 0., 1.)
    scale = 1. + 1.72 * short**2 + 3.35 * short**8
    v0, gravity = 15. * scale, 160. * scale**2
    k = 2. * 380. / 88.**2

    def column_volume(depth):
        # Integral of (.64 + .36 * (1 + k*z)**(-.29))**2 dz.
        log = np.log1p(k * depth)
        return (.64**2 * depth + 2. * .64 * .36 * np.expm1(.71 * log) / (.71 * k)
                + .36**2 * np.expm1(.42 * log) / (.42 * k))

    def transition(dt, span, initial, final):
        def speed(u):
            return initial + (final - initial) * u**2 * (3. - 2.*u)
        u = dt / span
        return dt * (initial + 4. * speed(.5*u) + speed(u)) / 6.

    start = min(.48 * duration, (math.sqrt(v0**2 + 4.3 * gravity * radius) - v0) / gravity)
    head = start * (v0 + .5 * gravity * start)
    initial = (v0 + gravity * start) * (.64 + .36 * (1. + k * head)**(-.29))**2
    if release_end is not None:
        duration = release_end
    rise = min(.24 * (duration - start), .42 / scale)
    fall = (min(.17 * (duration - start), .30 / scale) if release_end is None
            else min(.34 * (duration - start), .80 / scale))
    capacity = 4. * radius**3 / (3. * reference_half**2)
    taper = min(.65 * reference_half, 20.)
    end = capacity + .5 * taper
    if adaptive:
        # Predict the change of flux from the analytic head volume and
        # remaining charge, independently of the runtime motion table.
        remaining = duration - start
        ratio = (end - column_volume(head)) / (initial * remaining)
        transition_time = start * (1. - min(ratio, 1. / ratio))
        rise = min(.24 * remaining, max(rise, transition_time))
    plateau = ((end - column_volume(head) - .5 * (initial * rise + v0 * fall))
               / (duration - start - .5 * (rise + fall)))
    before = np.minimum(t, start)
    depth = before * (v0 + .5 * gravity * before)
    swept = (column_volume(depth)
             + transition(np.clip(t - start, 0., rise), rise, initial, plateau)
             + plateau * np.clip(t - start - rise, 0., duration - start - rise - fall)
             + transition(np.maximum(t - duration + fall, 0.), fall, plateau, v0))
    core = (swept - .5 * np.maximum(0., swept - (end-taper))**2 / taper) / capacity
    span = min(.14 * duration, .34 / scale)
    rate = min(.16, 2./reference_half) * min(v0, plateau) / capacity
    edge = rate * (t - .5 * np.maximum(0., t - duration + span)**2 / span)
    cumulative = core * (1. - rate * (duration - .5 * span)) + edge
    return np.where(t >= duration, 1., cumulative)


def uniform_release(times, duration, reference_half):
    """Independent C reference, normalized to one final window of discharge."""
    if not math.isfinite(reference_half) or reference_half <= 0.:
        raise ValueError("缺少有效的出口半径")
    span = min(1., duration / 10.)
    start = duration - span
    t = np.asarray(times, dtype=float)
    u = np.clip((t - start) / span, 0., .94)
    length = 4. * 208.845**3 * span / (3. * reference_half**2 * duration)
    taper = min(.65 * reference_half / length, 20. / length, .016)

    # Integrate the two cubic velocity transitions by Simpson's rule.
    def segment(a, b, v0, v1):
        z = np.clip((u - a) / (b - a), 0., 1.)
        def speed(x):
            return v0 + (v1 - v0) * (3. - 2.*x) * x**2
        return (b-a) * z * (v0 + 4.*speed(.5*z) + speed(z)) / 6.

    peak = (1. + .5*taper - .10 - .045*.12) / (.10 + .65 + .045)
    swept = (segment(0., .20, 1., peak) + peak * np.clip(u-.20, 0., .65)
             + segment(.85, .94, peak, .12))
    emitted = swept - .5 * np.maximum(0., swept - (1. - .5*taper))**2 / taper
    return np.where(t < start, t / duration, (start + span * emitted) / duration)


def check_outlet_flow(samples, duration, *, pixels=False, reference_half=None, release_end=None,
                      adaptive=False, uniform_tail=False, gentle_profile=None):
    """Check both sides of the outlet against one full bulb per selected period.

    Time starts at the start button. Samples must include the deadline and tail.
    Above includes the neck. Below includes both flying and deposited sand.
    """
    data = np.asarray(samples, dtype=float)
    if (not math.isfinite(duration) or duration <= 0 or data.ndim != 2
            or data.shape[1] != 3 or len(data) < 2 or not np.isfinite(data).all()):
        raise ValueError("需要有限的档位时长和完整的逐帧沙量")
    times, above, below = data.T
    window = min(1., duration / 4.)
    if (times[0] != 0. or times[-1] < duration + PHYSICS_STEP - 1e-9
            or np.any(np.diff(times) <= 0.) or np.max(np.diff(times)) > window / 2. + 1e-9):
        raise ValueError("取样必须从按下开始连续覆盖整档和到点以后，并能分辨检查窗口")
    if pixels:
        # Accumulate at least 10% of the bulb when a long timer's one-second
        # signal is too small for this projection. The ledger still uses 1 s.
        window = max(window, 4. * VISIBLE_VOLUME_ERROR * duration)
        cumulative_error = window_error = VISIBLE_VOLUME_ERROR
    else:
        cumulative_error = PHYSICS_STEP / duration + 1e-9
        window_error = 2. * cumulative_error

    # Use observed frames on both sides of each window. If the deadline falls
    # between frames, the target stops there even though the next frame is later.
    starts = np.flatnonzero(times < duration)
    ends = np.searchsorted(times, np.minimum(times[starts] + window, duration) - 1e-9)
    # Legacy captures and uniform-flow controls retain their original law.
    if gentle_profile is not None:
        expected = gentle_release(times, duration, reference_half, profile=gentle_profile)
    elif uniform_tail:
        expected = uniform_release(times, duration, reference_half)
    elif reference_half is None:
        expected = np.minimum(times / duration, 1.)
    else:
        expected = swept_release(times, duration, reference_half, release_end, adaptive=adaptive)
    target = expected[ends] - expected[starts]
    errors = []
    for name, discharged in (("出口以上减少", 1. - above), ("出口以下增加", below)):
        if uniform_tail and not pixels:
            seconds = np.arange(0., duration + 1.)
            by_second = np.interp(seconds, times, discharged)
            if np.any(abs(np.diff(by_second) - 1./duration) > 1.e-8):
                errors.append(f"{name}，每个完整计时秒的通过量不相等")
            if np.any(np.diff(discharged) > 1.15 * np.diff(times) / duration + 1.e-9):
                errors.append(f"{name}，瞬时流量超过正常流量的 115%")
        delta = discharged[ends] - discharged[starts]
        i = np.argmax(np.abs(discharged - expected))
        j = np.argmax(np.abs(delta - target))
        if abs(discharged[i] - expected[i]) > cumulative_error:
            errors.append(f"{name}，{times[i]:.2f} 秒累计 {discharged[i]:.2%}，应为 {expected[i]:.2%}")
        if abs(delta[j] - target[j]) > window_error:
            errors.append(f"{name}，{times[starts[j]]:.2f}–{times[ends[j]]:.2f} 秒 "
                          f"{delta[j]:.2%}，应为 {target[j]:.2%}")
        if not pixels and np.any(np.abs(discharged[times >= duration + PHYSICS_STEP - 1e-9] - 1.) > 1e-8):
            errors.append(f"{name}，计时到点后仍有沙未通过杯口")
    if errors:
        raise ValueError("；".join(errors))
    return window


def check_opening_inventory(rows, radius, half):
    """Detect unsupported crown recession using pixels alone, including neck fill."""
    _, initial_y, full, _, _ = rows[0]
    if initial_y is None:
        raise ValueError("首帧无法辨认上杯中央沙面")
    run = 0
    worst = None
    for time, top, above, below, crossed in rows:
        if crossed:
            run = 0
            continue
        if top is None:
            raise ValueError("首落前无法辨认上杯中央沙面")
        drop = top-initial_y
        # Two image rows of uncertainty at each moving surface. A sphere cap
        # of height h has cross-section radius squared h*(2R-h).
        h = min(radius, max(0., drop)+2.)
        allowance = 2.*(h*(2.*radius-h) + half**2)
        missing = full-above-below
        run = run+1 if drop > 2 and missing > allowance else 0
        if run >= 2 and (worst is None or missing > worst[0]):
            worst = (missing, time, drop)
    if worst:
        missing, time, drop = worst
        raise ValueError(f"{time:.3f} 秒上杯露空 {drop} 原像素，未见连续越口；"
                         f"计入颈内和颈下金沙后，画面仍短少满杯的 {missing/full:.3%}")


def check_first_crossing(frames, samples, duration):
    """Check the first actual grains separately from the full-glass volume tolerance."""
    if not math.isfinite(duration) or duration <= 0.:
        raise ValueError("首落检查需要有效的计时档位")
    worst = None
    visible_frames = 0
    for frame, (_, _, below) in zip(frames, samples):
        particles = frame.get("draw_state", {}).get("rendered_particles")
        if particles is None:
            raise ValueError("缺少首落绘制记录，无法核对首粒越口")
        if below > 0. and particles > 0:
            visible_frames += 1
            if visible_frames == 2:
                break
        else:
            visible_frames = 0
        # Only an empty lower image AND an empty renderer establish that
        # material was booked before any visible sand reached the lower cup.
        if below == 0. and particles == 0:
            flight = frame["transfer"]["flight"]
            if flight > PHYSICS_STEP / duration + 1e-9 and (worst is None or flight > worst[0]):
                worst = (flight, frame["time"])
    if worst is not None:
        flight, time = worst
        raise ValueError(f"{time:.3f} 秒颈下画面与颗粒记录均为空，在途已记满杯的 {flight:.3%}")

    if visible_frames < 2:
        raise ValueError("缺少连续两帧颈下金沙及颗粒记录，首落无法核验")


def phase_errors(frames, samples, period):
    """Report both TC-06 failures even when the global worst is elsewhere."""
    first_landing = next((row["time"] for row in frames
                          if row["transfer"]["landed"] > 1e-9), None)
    if first_landing is None:
        return ["缺少入堆记录，无法区分首落前和收尾"]
    errors = []
    for label, rows in (
        ("首落前", [s for s in samples if s[0] < first_landing]),
        ("停供后", [s for s in samples if s[0] >= period]),
    ):
        if not rows:
            errors.append(f"{label}缺少采样")
            continue
        t, above, below = max(rows, key=lambda s: abs(s[1] + s[2] - 1.))
        if abs(above + below - 1.) > VISIBLE_VOLUME_ERROR:
            errors.append(f"{label} {t:.3f} 秒，可见总量 {above+below:.2%}，"
                          f"出口以上 {above:.2%}，出口以下 {below:.2%}")
    return errors


def check_tail_transfer(frames, tail_samples, period, *, above_at=None):
    """Audit a sparse tail independently, even if an overfull bed hides it."""
    stopped = [f for f in frames if f["time"] >= period]
    if not stopped or len(stopped) != len(tail_samples):
        raise ValueError("停供后缺少完整的同帧对照")
    worst = None
    for frame, (time, visible, rest) in zip(stopped, tail_samples):
        if time != frame["time"] or not all(math.isfinite(v) for v in (visible, rest)):
            raise ValueError("停供后同帧对照时刻不一致或体积无效")
        flight = frame["transfer"]["flight"]
        # Include any visible sand still above the lip. Exclude the final
        # residual jet so no material is credited as landing twice.
        above = 0. if above_at is None else above_at[time]
        growth = tail_samples[-1][2] - rest
        available = visible + above - tail_samples[-1][1]
        error = max(abs(visible - flight), abs(available - growth))
        if worst is None or error > worst[0]:
            worst = error, time, visible, flight, growth
    error, time, visible, flight, growth = worst
    if error > VISIBLE_VOLUME_ERROR:
        raise ValueError(f"停供后 {time:.3f} 秒，账本在途 {flight:.3%}，"
                         f"可见自由沙流 {visible:.3%}，下杯其余部分此后增长 {growth*100:.3f} 个百分点")


def check_capture(capture):
    meta = json.loads((capture / "motion.json").read_text(encoding="utf8"))
    opening = []
    tail = [] if meta.get("volume_audit") else None
    samples = measure(capture, opening, tail_samples=tail)
    errors = []
    geo = meta["frames"][0]["geometry"]
    profile = meta.get("outlet_profile", "linear")
    if profile not in ("linear", "swept-volume-v1", "swept-volume-v2", "swept-volume-v3", "uniform-tail-c", *GENTLE_PROFILES):
        raise ValueError("未知出沙曲线，不能判定")
    reference_half = (208.845 * geo["half_width"] / geo["radius"]
                      if profile != "linear" else None)
    stop = release_stop(meta)
    end = stop if profile in ("swept-volume-v2", "swept-volume-v3", "uniform-tail-c", *GENTLE_PROFILES) else None
    flow_options = dict(reference_half=reference_half, release_end=end,
                        adaptive=profile == "swept-volume-v3", uniform_tail=profile == "uniform-tail-c",
                        gentle_profile=profile if profile in GENTLE_PROFILES else None)
    try:
        check_opening_inventory(opening, geo["radius"], geo["half_width"])
    except ValueError as error:
        errors.append(str(error))
    try:
        check(samples)
    except ValueError as error:
        errors.append(f"可见总量：{error}")
    try:
        check_outlet_flow(samples, meta["period"], pixels=True, **flow_options)
    except ValueError as error:
        errors.append(f"可见流量：{error}")
    frames = meta["frames"]
    if all("transfer" in frame for frame in frames):
        errors.extend(phase_errors(frames, samples, stop))
        if tail is not None:
            try:
                check_tail_transfer(frames, tail, stop,
                                    above_at={t: above for t, above, _ in samples})
            except ValueError as error:
                errors.append(str(error))
        try:
            check_first_crossing(frames, samples, meta["period"])
        except ValueError as error:
            errors.append(str(error))
        if end is not None:
            at_bell = next(f for f in frames if f["time"] >= meta["period"])
            if at_bell["transfer"]["flight"] > 1.e-9 or at_bell["transfer"]["landed"] < 1.-1.e-9:
                errors.append("归零时尾沙未落定")
            if not any(stop <= f["time"] < meta["period"] and f["transfer"]["flight"] > 1.e-9
                       for f in frames):
                errors.append("缺少停供至归零间的在途尾沙")
        ledger = []
        for frame in frames:
            state = frame["transfer"]
            amounts = [state[k] for k in ("upper", "neck", "flight", "landed")]
            if tail is not None and not math.isclose(frame.get("carrier_mass", math.nan),
                                                     state["flight"], rel_tol=0., abs_tol=1e-9):
                errors.append(f"{frame['time']:.3f} 秒真实在途样本与账本不一致")
                break
            if (any(not math.isfinite(v) or v < -1e-9 for v in amounts)
                    or abs(sum(amounts) - 1.) > 1e-9):
                errors.append(f"运行记录：{frame['time']:.2f} 秒的沙量不守恒")
                break
            ledger.append((frame["time"], state["upper"] + state["neck"],
                           state["flight"] + state["landed"]))
        else:
            try:
                check_outlet_flow(ledger, meta["period"], **flow_options)
            except ValueError as error:
                errors.append(f"逐秒出沙量：{error}")
            if frames[-1]["transfer"]["landed"] < 1. - 1e-8:
                errors.append("取证结束时仍有沙没有落定")
    else:
        errors.append("缺少逐帧运行沙量，仅可复核原图")
    if errors:
        raise ValueError("\n".join(errors))
    return len(samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    try:
        count = check_capture(parser.parse_args().capture)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(f"已检查 {count} 帧的总量、杯口逐秒出沙量和可见体积变化")
