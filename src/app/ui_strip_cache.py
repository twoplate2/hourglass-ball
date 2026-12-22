# -*- coding: utf-8 -*-
"""Pixel-exact cache for the static top/bottom UI strips.

The static controls (colour presets, duration/sound/reset buttons, version
label) never change during a benchmark run, yet Kivy replays dozens of canvas
instructions for them every frame.  Render them once into RGBA textures and
draw two quads instead.  The live start button and countdown label stay on
their normal canvas instructions so all dynamic states remain exact.

Captured pixels are opaque (background + widgets) and sampled 1:1 with nearest
filtering, which reproduces the framebuffer bit-for-bit.  The cache disables
itself while a cached button is pressed and never captures while a popup is
open; it fails open (keeps the original canvas) on any unsupported platform.
"""
import math
import os

_ENABLED = os.environ.get("HG_UI_CACHE", "1") != "0"
_DEBUG = os.environ.get("HG_UI_CACHE_DEBUG", "0") == "1"


class _RetryCapture(Exception):
    pass


class UIStripCache:
    def __init__(self, app, widget):
        self.app = app
        self.widget = widget
        self._installed = False
        self._dirty = True
        self._delay = 16
        self._failed = not _ENABLED
        self._pressed = False
        self._retries = 0
        self._strips = ()
        self._strips_disabled = ()
        self._active = None
        self._capturing = False
        self._parts = []
        self._top = app.color_btns[0][1].parent
        self._bottom = app.duration_btn.parent
        self._top_widgets = [btn for _name, btn in app.color_btns]
        self._bottom_widgets = [app._benchmark_area, app._reset_btn]
        self._live_bottom = [app.duration_btn, app.sound_btn, app.start_btn]
        self._buttons = self._top_widgets + [app._reset_btn]
        self._bind_events()

    # ---------- change tracking ----------
    def _bind_events(self):
        app = self.app
        for btn in self._buttons:
            try:
                btn.bind(state=self._on_state)
            except Exception:
                pass
            try:
                btn.bind(disabled=self._on_disabled)
            except Exception:
                pass
            for prop in ("text", "background_color", "color"):
                try:
                    btn.bind(**{prop: self._on_change})
                except Exception:
                    pass
        for wd in ([self._top, self._bottom] + self._top_widgets
                   + self._bottom_widgets + self._live_bottom):
            try:
                wd.bind(pos=self._on_change, size=self._on_change)
            except Exception:
                pass
        for child in getattr(app._benchmark_area, "children", ()):
            for prop in ("text", "pos", "size"):
                try:
                    child.bind(**{prop: self._on_change})
                except Exception:
                    pass
        try:
            from kivy.core.window import Window
            Window.bind(size=self._on_change)
        except Exception:
            pass

    def _on_change(self, *args):
        if self._capturing:
            return
        if _DEBUG:
            try:
                print("UICACHE on_change", args[:0], getattr(self.widget, "elapsed", None), flush=True)
            except Exception:
                pass
        if self._failed:
            return
        if self._installed:
            self._disable_cache()
        self._dirty = True
        self._delay = 3

    def _uniform_disabled(self):
        """'on' (all enabled), 'off' (all disabled) or None (mixed)."""
        n = 0
        for btn in self._buttons:
            try:
                if btn.disabled:
                    n += 1
            except Exception:
                return None
        if n == 0:
            return "on"
        if n == len(self._buttons):
            return "off"
        return None

    def _on_disabled(self, *args):
        if self._capturing or self._failed:
            return
        if _DEBUG:
            print("UICACHE on_disabled", getattr(self.widget, "elapsed", None), flush=True)
        state = self._uniform_disabled()
        if state is None:
            if self._installed:
                self._disable_cache()
            return
        strips = self._strips if state == "on" else self._strips_disabled
        if not strips or not self._strips_disabled:
            return
        if self._installed and self._active == state:
            return
        if self._installed:
            self._disable_cache()
        if self._dirty or self._pressed:
            return
        try:
            self._enable_cache(strips, state)
        except Exception as exc:
            self._fail(exc)

    def _on_state(self, *args):
        if self._capturing:
            return
        if _DEBUG:
            print("UICACHE on_state", getattr(self.widget, "elapsed", None), flush=True)
        if self._failed:
            return
        down = False
        for btn in self._buttons:
            try:
                if btn.state != "normal":
                    down = True
                    break
            except Exception:
                pass
        if down:
            self._pressed = True
            if self._installed:
                self._disable_cache()
        else:
            self._pressed = False
            if self._dirty or self._installed:
                return
            if self._strips:
                try:
                    self._enable_cache(self._strips, "on")
                except Exception as exc:
                    self._fail(exc)

    # ---------- idle capture ----------
    def _popup_open(self):
        for name in ("_sound_popup", "_dev_popup", "_duration_popup",
                     "_completion_popup", "_benchmark_popup"):
            popup = getattr(self.app, name, None)
            if popup is not None and getattr(popup, "parent", None) is not None:
                return True
        return False

    def idle_tick(self):
        if self._failed or not self._dirty or self._pressed:
            return
        if getattr(self.widget, "running", False):
            return
        if self._uniform_disabled() != "on":
            return
        runner = getattr(self.app, "_benchmark_runner", None)
        if runner is not None and getattr(runner, "active", False):
            return
        if self._popup_open():
            return
        if self._delay > 0:
            self._delay -= 1
            return
        try:
            from kivy.core.window import Window
            if Window.width > Window.height:
                # LandLayer rotates the whole tree in landscape; skip.
                return
            ww, wh = float(Window.width), float(Window.height)
            for wd in (self._top, self._bottom):
                if (wd.width < 1 or wd.height < 1 or wd.x + wd.width <= 0
                        or wd.y + wd.height <= 0 or wd.x >= ww or wd.y >= wh):
                    return
        except Exception:
            return
        try:
            self._capture()
            self._retries = 0
        except _RetryCapture:
            self._retries += 1
            if self._retries > 8:
                self._fail(ValueError("retry capture exhausted"))
            else:
                self._delay = 4
        except Exception as exc:
            self._fail(exc)

    def _capture(self):
        from kivy.core.window import Window
        from kivy.graphics.opengl import (glReadPixels, glFinish, GL_RGBA,
                                          GL_UNSIGNED_BYTE)
        from kivy.graphics.texture import Texture

        self._capturing = True
        try:
            if self._installed:
                self._disable_cache()
            Window.on_draw()
            glFinish()
            try:
                bgraw = glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE)
            except Exception:
                bgraw = None
            if bgraw and len(bgraw) >= 4:
                bg = bytes(bgraw[:4])
            else:
                cc = Window.clearcolor
                bg = bytes((int(round(max(0.0, min(1.0, c)) * 255.0))
                            for c in tuple(cc)[:3]) + (255,))
            ww, wh = int(Window.width), int(Window.height)

            def grab_strips():
                out = []
                for part, widget, mask_widgets in (
                        ("top", self._top, ()),
                        ("bottom", self._bottom,
                         tuple(self._live_bottom))):
                    x0 = max(0, int(math.floor(widget.x)))
                    y0 = max(0, int(math.floor(widget.y)))
                    x1 = min(ww, int(math.ceil(widget.x + widget.width)))
                    y1 = min(wh, int(math.ceil(widget.y + widget.height)))
                    w, h = x1 - x0, y1 - y0
                    if w <= 0 or h <= 0 or w > ww or h > wh:
                        raise _RetryCapture("bad UI strip %s" % part)
                    raw = glReadPixels(x0, y0, w, h, GL_RGBA,
                                       GL_UNSIGNED_BYTE)
                    if not raw or len(raw) != w * h * 4:
                        raise _RetryCapture("unexpected strip bytes %s" % part)
                    if mask_widgets:
                        buf = bytearray(raw)
                        for m in mask_widgets:
                            mx0 = max(x0, int(math.floor(m.x)))
                            my0 = max(y0, int(math.floor(m.y)))
                            mx1 = min(x1, int(math.ceil(m.x + m.width)))
                            my1 = min(y1, int(math.ceil(m.y + m.height)))
                            if mx1 <= mx0 or my1 <= my0:
                                continue
                            row = bg * (mx1 - mx0)
                            for yy in range(my0 - y0, my1 - y0):
                                a = (yy * w + (mx0 - x0)) * 4
                                buf[a:a + len(row)] = row
                        raw = bytes(buf)
                    tex = Texture.create(size=(w, h), colorfmt="rgba")
                    tex.mag_filter = tex.min_filter = "nearest"
                    tex.blit_buffer(raw, colorfmt="rgba", bufferfmt="ubyte")
                    out.append((part, widget, tex, x0, y0, w, h))
                return tuple(out)

            strips = grab_strips()
            changed = []
            try:
                for btn in self._buttons:
                    if not hasattr(btn, "disabled"):
                        continue
                    if not btn.disabled:
                        btn.disabled = True
                        changed.append(btn)
                for btn in changed:
                    try:
                        btn.texture_update()
                    except Exception:
                        pass
                if changed:
                    Window.on_draw()
                    glFinish()
                disabled_strips = grab_strips()
            except Exception:
                disabled_strips = ()
            finally:
                for btn in changed:
                    try:
                        btn.disabled = False
                    except Exception:
                        pass
                for btn in changed:
                    try:
                        btn.texture_update()
                    except Exception:
                        pass
            self._strips = strips
            self._strips_disabled = disabled_strips
            self._enable_cache(strips, "on")
            self._dirty = False
            self._delay = 0
            if _DEBUG:
                try:
                    print("ui strip cache installed top=%s bottom=%s disabled=%s" % (
                        (strips[0][3], strips[0][4], strips[0][5], strips[0][6]),
                        (strips[1][3], strips[1][4], strips[1][5], strips[1][6]),
                        len(disabled_strips)), flush=True)
                except Exception:
                    pass
        finally:
            self._capturing = False

    # ---------- canvas attach / detach ----------
    def _enable_cache(self, strips=None, state="on"):
        if _DEBUG:
            print("UICACHE enable el=", getattr(self.widget, "elapsed", None),
                  state, flush=True)
        if self._installed:
            return
        if strips is None:
            strips = self._strips
        if not strips:
            return
        from kivy.graphics import Color, Rectangle
        parts = []
        try:
            for part, widget, tex, x0, y0, w, h in strips:
                canvas = widget.canvas
                orig = list(canvas.children)
                live_list = []
                if part == "bottom":
                    live_set = [wd.canvas for wd in self._live_bottom]
                    live_list = [c for c in orig if any(c is k for k in live_set)]
                # Kivy 2.3's Canvas.remove() misbehaves on Rectangle
                # instructions, so swap the children list directly.
                canvas.children = []
                with canvas:
                    Color(1.0, 1.0, 1.0, 1.0)
                    Rectangle(pos=(x0, y0), size=(w, h), texture=tex)
                strip_kids = list(canvas.children)
                canvas.children = strip_kids + live_list
                parts.append({"canvas": canvas, "orig": orig,
                              "added": strip_kids, "keep": live_list})
        except Exception:
            for p in parts:
                try:
                    p["canvas"].children = list(p["orig"])
                except Exception:
                    pass
            raise
        self._parts = parts
        self._installed = True
        self._active = state
        self._ask_update()

    def _disable_cache(self):
        if _DEBUG:
            print("UICACHE disable el=", getattr(self.widget, "elapsed", None), flush=True)
        if not self._installed:
            return
        for p in self._parts:
            try:
                p["canvas"].children = list(p["orig"])
            except Exception:
                pass
        self._parts = []
        self._installed = False
        self._active = None
        self._ask_update()

    @staticmethod
    def _ask_update():
        try:
            from kivy.core.window import Window
            Window.canvas.ask_update()
        except Exception:
            pass

    def _fail(self, exc):
        self._failed = True
        self._dirty = False
        try:
            self._disable_cache()
        except Exception:
            pass
        try:
            print("ui strip cache unavailable: %r" % (exc,), flush=True)
        except Exception:
            pass
