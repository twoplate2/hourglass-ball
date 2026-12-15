"""v1.244 ballistic splashes and surface damping, with local jet reentry culling."""

import math

try:
    import numpy as np
except ImportError:
    np = None


def follow_rising_impact(w, rise, dt, heights, inv):
    """Carry a shallow outward rebound with a rapidly rising impact surface."""
    radius = getattr(w, "_lower_radius", w._R_inner)
    if rise <= .20 * radius * dt or np is None:
        return
    n = w._sn
    if n >= 128 and getattr(getattr(w, "_b13_mesh", None), "native_splashes", False):
        from splash_native import carry
        if carry(w, rise, dt, heights, inv):
            return
    x, y = w.sx[:n], w.sy[:n]
    local = (x - w._cx + radius) * inv
    bed = w._lower_sand_bot + np.interp(local, np.arange(len(heights)), heights)
    clearance = y - (bed - rise)
    half = w._taper['t_in']
    outward = w.svx[:n] * (x - w._cx) > 0.
    # Resting grains stay buried. Active rolling surface grains ride on top of
    # the freshly deposited layer so fast short-period mounds do not bury them
    # on frame 1; airborne outward grains get a gentle shoulder displacement.
    rolling = (w.srest[:n] > 0.) & (w.shas[:n] == 0.)
    if np.any(rolling):
        y[rolling] = np.maximum(y[rolling], bed[rolling])
    active = ((w.srest[:n] == 0.) & (w.shas[:n] == 0.) & outward
              & (abs(x - w._cx) > .42 * half) & (clearance >= -w.shh[:n])
              & (clearance < .095 * radius))
    # Rebounds already carry a permanent gravity multiplier. Light grains
    # follow the rising surface further; separate arcs do not form a rim.
    if not active.any():
        return
    carried = np.clip(1.60 - .70 * w.sgd[:n][active], .42, 1.15)
    shift = min(rise - .20 * radius * dt, .035 * radius) * carried
    # The growing impact patch displaces grains out along both shoulders.
    # Clip the displacement to the actual inner circle at the grain's height.
    radial = x[active] - w._cx
    wall = np.sqrt(np.maximum(0., radius**2 - (y[active] - w._lower_y_c)**2))
    outward_step = np.minimum(.32 * shift, np.maximum(0., wall - abs(radial) - w.shw[:n][active]))
    radial += np.sign(radial) * outward_step
    x[active] = w._cx + radial
    roof = w._lower_y_c + np.sqrt(np.maximum(0., radius**2 - radial**2))
    y[active] += np.minimum(shift, np.maximum(0., roof - y[active] - w.shh[:n][active]))


def step(w, table, radius, inv, bottom, center, gravity, scale, pixel, jet,
         scalar=False):
    if scalar or np is None:
        return _scalar(w, table, radius, inv, bottom, center, gravity, jet)
    if w._sn and getattr(getattr(w, "_b13_mesh", None), "native_splashes", False):
        from splash_native import advance
        keep = advance(w, table, radius, inv, bottom, center, gravity, jet)
        if keep is not None:
            return keep
    return _vector(w, table, radius, inv, bottom, center, gravity, jet)


def _limits(w):
    # These are the v1.244 surface response settings, not a new rolling model.
    return w._splash_limits


def _surface_step(w, table, radius, inv, bottom, center, gravity, scalar=False):
    """Keep landed grains on the slope until they settle; never lift buried grains.

    srest already records the first surface contact. Reusing it preserves the
    emitter, particle identities and random stream without another particle pool.
    A genuinely receding surface releases the grain to the existing ballistic
    path. The usual small downhill displacement follows the same contact table.
    """
    n=w._sn
    min_vx,damp,rest_life,still_life,slope_gain=_limits(w)
    if scalar or np is None:
        handled,keep=[False]*n,[True]*n
        if table is None:return handled,keep
        def height(x):
            z=(x-w._cx+radius)*inv;k=int(z)
            return (bottom+table[0] if k<0 else bottom+table[-1] if k>=len(table)-1
                    else bottom+table[k]+(table[k+1]-table[k])*(z-k))
        for i in range(n):
            if w.srest[i]<=0.0 or w.shas[i]:continue
            dt=w.sdt[i]
            if dt<=0.0:handled[i]=True;continue
            old_x,old_y=w.sx[i],w.sy[i]
            old_surface=height(old_x)
            half=max(.1,w.shh[i])
            if old_surface<old_y-half:continue
            handled[i]=True
            if old_surface>old_y+half:
                w.svx[i]=w.svy[i]=0.0;w.shas[i]=1.0
                w.sstill[i]+=dt
            else:
                x=old_x+w.svx[i]*dt;y=height(x)
                w.sx[i],w.sy[i],w.svy[i]=x,y,0.0
                w.srest[i]+=dt
                if abs(w.svx[i])<min_vx:
                    w.svx[i]=0.0;w.shas[i]=1.0;w.sstill[i]+=dt
                else:
                    if slope_gain>0.0:
                        m=(height(x+2.0)-height(x-2.0))/4.0
                        w.svx[i]+=(1.0 if x>=w._cx else -1.0)*gravity*abs(m)/math.hypot(1,m)*slope_gain*dt
                    w.svx[i]*=max(0.0,1.0-damp*dt)
            if (abs(w.sx[i]-w._cx)+1.0)**2+(w.sy[i]-center)**2>radius**2:
                reason='glass'
            elif w.shas[i] and w.sstill[i]>still_life:reason='settled'
            elif not w.shas[i] and w.srest[i]>rest_life:reason='expired'
            else:reason=None
            if reason:keep[i]=False;w._splash_stats[reason]+=1
            w.srw[i],w.srh[i]=w.shw[i],w.shh[i]
        return handled,keep
    handled=np.zeros(n,dtype=bool);keep=np.ones(n,dtype=bool)
    if table is None:return handled,keep
    eligible=(w.srest[:n]>0.0)&(w.shas[:n]==0.0)
    handled[eligible&(w.sdt[:n]<=0.0)]=True
    ids=np.flatnonzero(eligible&(w.sdt[:n]>0.0))
    if not len(ids):return handled,keep
    tab=np.asarray(table)
    def height(x):
        return _table_height(tab, x-w._cx, radius, inv, bottom)
    old_y=w.sy[ids];old_surface=height(w.sx[ids]);half=np.maximum(.1,w.shh[ids])
    supported=old_surface>=old_y-half
    if not supported.all():
        ids,old_y,old_surface,half=[a[supported] for a in (ids,old_y,old_surface,half)]
    handled[ids]=True
    buried=old_surface>old_y+half
    bi,ri=ids[buried],ids[~buried]
    w.svx[bi],w.svy[bi],w.shas[bi]=0.0,0.0,1.0
    w.sstill[bi]+=w.sdt[bi]
    w.sx[ri]+=w.svx[ri]*w.sdt[ri]
    w.sy[ri],w.svy[ri]=height(w.sx[ri]),0.0
    w.srest[ri]+=w.sdt[ri]
    stop=np.abs(w.svx[ri])<min_vx
    si,mi=ri[stop],ri[~stop]
    w.svx[si],w.shas[si]=0.0,1.0
    w.sstill[si]+=w.sdt[si]
    if slope_gain>0.0:
        m=(height(w.sx[mi]+2.0)-height(w.sx[mi]-2.0))/4.0
        w.svx[mi]+=np.where(w.sx[mi]>=w._cx,1.0,-1.0)*gravity*np.abs(m)/np.hypot(1,m)*slope_gain*w.sdt[mi]
    w.svx[mi]*=np.maximum(0.0,1.0-damp*w.sdt[mi])
    outside=(np.abs(w.sx[ids]-w._cx)+1.0)**2+(w.sy[ids]-center)**2>radius**2
    stopped=w.shas[ids]!=0.0
    for reason,dead in [('glass',outside),('settled',stopped&(w.sstill[ids]>still_life)),
                        ('expired',~stopped&(w.srest[ids]>rest_life))]:
        actual=ids[dead&keep[ids]];keep[actual]=False
        w._splash_stats[reason]+=len(actual)
    w.srw[ids],w.srh[ids]=w.shw[ids],w.shh[ids]
    return handled,keep


def _table_height(tab, dx, radius, inv, bottom):
    z = (dx + radius)*inv
    i = z.astype(np.intp)
    k = np.clip(i, 0, len(tab)-2)
    h = bottom + tab[k] + (tab[k+1]-tab[k])*(z-k)
    return np.where(i < 0, bottom+tab[0], np.where(i >= len(tab)-1, bottom+tab[-1], h))


def _jet(jet, x, y, half, margin=None):
    low, high, inv, left, right = jet
    i = np.clip(((y-low)*inv).astype(np.intp), 0, len(left)-1)
    lo, hi = left[i], right[i]
    valid = (y >= low) & (y <= high) & (lo <= hi)
    inside = valid & (x >= lo-half) & (x <= hi+half)
    if margin is None:
        return inside, valid
    wide = half + margin
    return inside, valid, valid & (x >= lo-wide) & (x <= hi+wide)


def _vector(w, table, radius, inv, bottom, center, gravity, jet):
    n = w._sn
    sx, sy, vx, vy = w.sx[:n], w.sy[:n], w.svx[:n], w.svy[:n]
    rest, still, has, dt = w.srest[:n], w.sstill[:n], w.shas[:n], w.sdt[:n]
    min_vx, damp, rest_life, still_life, slope_gain = _limits(w)
    stopped = has != 0.0
    still[stopped] += dt[stopped]
    keep = ~(stopped & (still > still_life))
    w._splash_stats["settled"] += int(np.count_nonzero(~keep))
    tab = None if table is None else np.asarray(table)
    surface, surface_keep = _surface_step(w, tab, radius, inv, bottom, center, gravity)
    keep &= surface_keep
    w.srw[:n], w.srh[:n] = w.shw[:n], w.shh[:n]

    # Sliding grains have already moved. Gather only ballistic grains,
    # keeping their original indices for contact, stats and compaction.
    ids = np.flatnonzero(~(stopped | surface))
    age = dt[ids]
    old_x, old_y = sx[ids], sy[ids]
    g = -gravity * w.sgd[ids]
    x = old_x + vx[ids] * age
    y = old_y + vy[ids] * age + 0.5 * g * age * age
    speed = vy[ids] + g * age
    dx = x - w._cx
    out = (np.abs(dx) + 1.0)**2 + (y - center)**2 > radius**2
    expired = np.zeros(len(ids), dtype=bool)
    if tab is not None:
        surf = _table_height(tab, dx, radius, inv, bottom)
        hit = ~out & (speed < 0.) & (y <= surf)
        if hit.any():
            hi = ids[hit]
            y[hit], speed[hit] = surf[hit], 0.
            rest[hi] += dt[hi]
            stop = np.abs(vx[hi]) < min_vx
            si, ri = hi[stop], hi[~stop]
            vx[si], has[si] = 0., 1.
            still[si] += dt[si]
            keep[si] &= ~(still[si] > still_life)
            if slope_gain > 0. and len(ri):
                rx = x[hit][~stop]
                m = (_table_height(tab, rx+2.-w._cx, radius, inv, bottom)
                     - _table_height(tab, rx-2.-w._cx, radius, inv, bottom)) * .25
                vx[ri] += np.where(rx >= w._cx, 1., -1.) * gravity * np.abs(m) / np.hypot(1., m) * slope_gain * dt[ri]
            vx[ri] *= np.maximum(0., 1. - damp * dt[ri])
            expired[hit] = ~stop & (rest[hi] > rest_life)
    sx[ids], sy[ids], vy[ids] = x, y, speed
    reentry = np.zeros(len(ids), dtype=bool)
    if jet is not None:
        half = w.shw[ids]
        inside, valid, near = _jet(jet, x, y, half, .1*w._contact_flow_diameter())
        free = (y > bottom) & (speed != 0.)
        away = free & (w.saway[ids] != 0.)
        reentry = away & inside
        mid = away & ~inside
        if mid.any():
            mid_inside, _ = _jet(jet, .5*(old_x[mid]+x[mid]), .5*(old_y[mid]+y[mid]), half[mid])
            reentry[mid] = mid_inside
        w.saway[ids[free & valid & ~near]] = 1.
    live = keep[ids]
    for reason, mask in (("glass", out | (y < center-radius)), ("reentered", reentry),
                         ("expired", expired)):
        dead = live & mask
        w._splash_stats[reason] += int(np.count_nonzero(dead))
        live &= ~dead
    keep[ids] = live
    return keep


def _scalar(w, table, radius, inv, bottom, center, gravity, jet):
    min_vx, damp, rest_life, still_life, slope_gain = _limits(w)
    keep = [True] * w._sn
    surface,surface_keep=_surface_step(w,table,radius,inv,bottom,center,gravity,scalar=True)
    for i in range(w._sn):
        if surface[i]:
            keep[i]=surface_keep[i]
            continue
        dt = w.sdt[i]
        if w.shas[i]:
            w.sstill[i] += dt
            if w.sstill[i] > still_life:
                keep[i] = False
                w._splash_stats["settled"] += 1
            continue
        old_x, old_y = w.sx[i], w.sy[i]
        g = -gravity * w.sgd[i]
        x = old_x + w.svx[i] * dt
        y = old_y + w.svy[i] * dt + 0.5 * g * dt * dt
        vy = w.svy[i] + g * dt
        w.sx[i], w.sy[i], w.svy[i] = x, y, vy
        dx = x - w._cx
        reason = None
        if (abs(dx) + 1.0) ** 2 + (y - center) ** 2 > radius ** 2:
            reason = "glass"
        elif table is not None and vy < 0.0:
            z = (dx + radius) * inv
            k = int(z)
            surf = (bottom + table[0] if k < 0 else
                    bottom + table[-1] if k >= len(table) - 1 else
                    bottom + table[k] + (table[k + 1] - table[k]) * (z - k))
            if y <= surf:
                w.sy[i], w.svy[i] = surf, 0.0
                w.srest[i] += dt
                if abs(w.svx[i]) < min_vx:
                    w.svx[i], w.shas[i] = 0.0, 1.0
                    w.sstill[i] += dt
                    if w.sstill[i] > still_life:
                        reason = "settled"
                else:
                    if slope_gain > 0.0:
                        m = (w._mound_top_at(x + 2.0) - w._mound_top_at(x - 2.0)) / 4.0
                        w.svx[i] += (1.0 if dx >= 0 else -1.0) * gravity * abs(m) / math.hypot(1, m) * slope_gain * dt
                    w.svx[i] *= max(0.0, 1.0 - damp * dt)
                    if w.srest[i] > rest_life:
                        reason = "expired"
        if reason is None and jet is not None and w.svy[i] != 0.0:
            low, high, rate, left, right = jet
            def inside(xx, yy, half):
                if not low <= yy <= high:
                    return False, False
                row = min(len(left) - 1, max(0, int((yy - low) * rate)))
                valid = left[row] <= right[row]
                return valid and left[row] - half <= xx <= right[row] + half, valid
            in_jet, valid = inside(x, w.sy[i], w.shw[i])
            mid, _ = inside(0.5 * (old_x + x), 0.5 * (old_y + w.sy[i]), w.shw[i])
            near, _ = inside(x, w.sy[i], w.shw[i] + 0.1 * w._contact_flow_diameter())
            if w.saway[i] and (in_jet or mid):
                reason = "reentered"
            if valid and not near:
                w.saway[i] = 1.0
        if reason is None and w.sy[i] < center - radius:
            reason = "glass"
        if reason:
            keep[i] = False
            w._splash_stats[reason] += 1
        w.srw[i], w.srh[i] = w.shw[i], w.shh[i]
    return keep
