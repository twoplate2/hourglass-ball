"""Opt-in, read-only tracing for B13 geometry, impacts and optical support."""
import hashlib
import json
import math
import numpy as np


class TailTrace:
    def __init__(self, widget, output):
        self.w = widget
        self.path = output / "tail.jsonl"
        self.events = []
        self.visual = None
        self._attach()

    def _attach(self):
        w = self.w
        collide, cover, draw = w._compact_after_hits, w._settle_covered_cohorts, w._b13_mesh.update
        self.originals = collide, cover, draw

        def contacts(ids):
            self.events.extend(self._impact(i, "impact") for i in ids)
            return collide(ids)

        def covered():
            before = [self._impact(j, "covered") for j in range(w.pn)]
            changed = cover()
            if changed:
                alive = {(float(w.pbt[j]), int(w.pquiet[j])) for j in range(w.pn)}
                self.events.extend(row for row in before if tuple(row[:2]) not in alive)
            return changed

        def render(grains, *args, **kwargs):
            self.visual = grains
            return draw(grains, *args, **kwargs)

        w._compact_after_hits = contacts
        w._settle_covered_cohorts = covered
        w._b13_mesh.update = render

    def _impact(self, j, kind):
        w = self.w
        return [float(w.pbt[j]), int(w.pquiet[j]), float(w.pmass[j]),
                float(w.px[j]-w._cx), kind, float(w.elapsed+w._stream_settle_age)]

    def frame(self, index, t):
        w = self.w
        lip = 2.*w._neck_y-w._taper["y_bot"]
        r = getattr(w, "_lower_radius", w._R_inner)
        profile = [w._mound_contact_h(x) for x in np.linspace(-r,r,129)]
        grains = self.visual
        visual = []
        if grains is not None and len(grains.x):
            # Values in the renderer's reference coordinates. Keep the actual
            # serial numbers, not a renumbered list of surviving samples.
            visual = list(zip(grains.serial.tolist(), grains.x.tolist(),
                              grains.depth.tolist(), grains.radius.tolist()))
        packets = []
        for k in range(w.pn):
            x,y = float(w.px[k]),float(w.py[k])
            packets.append([float(w.pbt[k]), int(w.pquiet[k]), float(w.pmass[k]),
                            x-w._cx, lip-y, y-w._mound_top_at(x), -float(w.pvy[k])])
        row = dict(index=index, time=t, half=w._taper["t_in"], radius=w._R_inner, lower_radius=r,
                   pole=lip-w._lower_sand_top, charge=w._sand_neck.charged_volume_ratio,
                   transfer=w.sand_transfer_state(), pending=w._sand_pending,
                   surface=profile, impacts=self.events, live=packets, grains=visual)
        if not self.path.exists():
            row["roof"] = [r+math.sqrt(max(0.,r*r-x*x))+
                           (w._lower_shoulder.at(x) if getattr(w,"_lower_shoulder",None) else 0.)
                           for x in np.linspace(-r,r,129)]
        with self.path.open("a",encoding="utf8") as stream:
            stream.write(json.dumps(row,allow_nan=False,separators=(",",":"))+"\n")
        self.events.clear()
        self.visual = None

    def finish(self):
        w = self.w
        w._compact_after_hits, w._settle_covered_cohorts, w._b13_mesh.update = self.originals
        return dict(file=self.path.name, sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())
