"""Performance history and one-run detail. Only details expose an export action."""
import platform as device

from kivy.core.text import Label as CoreLabel
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.metrics import dp, sp
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.recycleboxlayout import RecycleBoxLayout
from kivy.uix.recycleview import RecycleView
from kivy.uix.recycleview.views import RecycleDataViewBehavior
from kivy.uix.scrollview import ScrollView
from kivy.utils import get_color_from_hex as rgb, platform

from app.benchmark_history import frame_rate_curve
from app.benchmark_power import power_text
from app.frame_benchmark import BenchmarkFrameChart

INK = rgb("#332c22")
MUTED = rgb("#706453")
GOLD = rgb("#e6b95f")
AMBER = rgb("#985806")
JADE = rgb("#127565")
RED = rgb("#9e3e26")
PAPER = rgb("#fffcf5")
COLS = (.17, .26, .25, .32)


def device_name():
    if platform != "android":
        return device.system()
    from jnius import autoclass
    return str(autoclass("android.os.Build").MODEL)


def all_plugged(rows):
    return bool(rows) and all(row.get("power_status") == "外接电源"
                              and row.get("power_w") is None for row in rows)


def surface(widget, color):
    with widget.canvas.before:
        paint = Color(*color)
        rect = Rectangle(pos=widget.pos, size=widget.size)

    def sync(*_):
        rect.pos, rect.size = widget.pos, widget.size
    widget.bind(pos=sync, size=sync)
    return paint


def fit_font(text, size, width, bold=False):
    # Measure again after each step because glyph widths round to pixels.
    px = sp(size)
    while px > dp(10) and CoreLabel(font_size=px, bold=bold).get_extents(text)[0] > width:
        px -= dp(.5)
    return px


def label(text, size, color=INK, align="center", *, fit=False, **kwargs):
    item = Label(text=text, font_size=sp(size), color=color, halign=align,
                 valign="middle", **kwargs)
    item.bind(size=lambda w, s: setattr(w, "text_size", s))
    if fit:
        def resize(*_):
            if not item.text or item.width <= dp(5):
                return
            item.font_size = fit_font(item.text, size, item.width - dp(1), item.bold)
        item.bind(width=resize, text=resize)
        resize()
    return item


def command(text, action, bg, color=INK, width=1):
    btn = Button(text=text, background_normal="", background_color=bg, color=color,
                 font_size=sp(15), size_hint_x=width, bold=True)
    btn.bind(on_release=action)
    return btn


def strip(height, pad=10, **kwargs):
    return BoxLayout(size_hint_y=None, height=dp(height), padding=[dp(pad), 0], **kwargs)


def columns():
    row = strip(38)
    surface(row, rgb("#f0ebdf"))
    titles = ("档位", "平均帧率", "1% Low", "平均功耗/W")
    for title, width, align in zip(titles, COLS, ("left", "center", "center", "right")):
        cell = label(title, 18, INK, align, size_hint_x=width, bold=True)
        row.add_widget(cell)

    def fit_columns(_, width):
        available = width - row.padding[0] - row.padding[2]
        size = min(fit_font(text, 18, available * fraction - dp(3), bold=True)
                   for text, fraction in zip(titles, COLS))
        for cell in row.children:
            cell.font_size = size

    row.bind(width=fit_columns)
    return row


class Reading(BoxLayout):
    def __init__(self, large=False):
        super().__init__(size_hint_y=None, height=dp(42 if large else 34), padding=[dp(10), 0])
        self.large = large
        self.unavailable = True
        self.cells = []
        for i, (width, color) in enumerate(zip(COLS, (INK, JADE, INK, AMBER))):
            align = ("left", "center", "center", "right")[i]
            cell = label("", 16, color, align, bold=i in (1, 3), size_hint_x=width)
            self.cells.append(cell)
            self.add_widget(cell)
        self.bind(width=self._fit)

    def _fit(self, *_):
        size = min(sp(21 if self.large else 17), (self.width - dp(20)) * .072)
        for i, cell in enumerate(self.cells):
            cell.font_size = (min(sp(12), size) if i == 3 and self.unavailable
                              else min(sp(15), size) if i == 0 else size)

    def show(self, row, plugged=False):
        self.unavailable = row.get("power_w") is None
        texts = (f"{row['period']} 秒", f"{row['average_fps']:.1f}",
                 f"{row['one_percent_low_fps']:.1f}", "—" if plugged else power_text(row))
        for cell, text in zip(self.cells, texts):
            cell.text = text
        self.cells[-1].color = MUTED if self.unavailable else AMBER
        self._fit()


class RunRow(RecycleDataViewBehavior, ButtonBehavior, BoxLayout):
    """Recycle only visible records, independent of total history size."""
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", **kwargs)
        self.bg = surface(self, PAPER)
        top = strip(40)
        self.date = label("", 14, INK, "left", size_hint_x=None, bold=True)
        self.mode = label("", 13, MUTED, "right", fit=True)
        self.date_font = CoreLabel(font_size=sp(14), bold=True)
        top.add_widget(self.date)
        top.add_widget(self.mode)
        self.add_widget(top)
        self.lines = [Reading() for _ in range(3)]
        for line in self.lines:
            self.add_widget(line)
        rule = strip(1)
        surface(rule, rgb("#cfc3ae"))
        self.add_widget(rule)

    def refresh_view_attrs(self, rv, index, data):
        self.record, self.open_record = data["entry"], data["open_record"]
        plugged = all_plugged(self.record["rows"])
        self.date.text = self.record["time"] + ("   最近" if index == 0 and not plugged else "")
        self.date.width = self.date_font.get_extents(self.date.text)[0] + dp(3)
        self.mode.text = ("外接电源 · " if plugged else "") + self.record["mode"] + " >"
        self.bg.rgba = rgb("#fff3d9") if index == 0 else PAPER
        for line, row in zip(self.lines, self.record["rows"]):
            line.show(row, plugged)

    def on_press(self):
        self.pressed_id = self.record["id"]

    def on_release(self):
        if self.pressed_id == self.record["id"]:
            self.open_record(self.record)


class ChartScroll(ScrollView):
    """曲线横移与详情纵向滚动共用一次触摸，超过阈值后锁定方向。"""
    _gesture = None

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos) or touch.is_mouse_scrolling:
            return super().on_touch_down(touch)
        if self._gesture is not None:
            return True
        pos = self.to_local(*touch.pos)
        chart = next((child for child in self.children[0].children
                      if isinstance(child, BenchmarkFrameChart) and child.collide_point(*pos)), None)
        if chart is None:
            return super().on_touch_down(touch)
        self._gesture = (touch, chart, touch.x, touch.y, chart.first, self.scroll_y)
        self._direction = None
        touch.grab(self)
        return True

    def _drag(self, touch):
        _, chart, x, y, first, scroll_y = self._gesture
        dx, dy = touch.x - x, touch.y - y
        if self._direction is None and max(abs(dx), abs(dy)) >= dp(6):
            self._direction = "x" if abs(dx) > abs(dy) else "y"
        if self._direction == "x":
            chart.pan_from(first, dx)
        elif self._direction == "y":
            excess = self.viewport_size[1] - self.height
            if excess > 0:
                self.scroll_y = min(1., max(0., scroll_y - dy / excess))

    def on_touch_move(self, touch):
        if self._gesture is None or self._gesture[0] is not touch:
            return super().on_touch_move(touch)
        if touch.grab_current is self:
            self._drag(touch)
        return True

    def on_touch_up(self, touch):
        if self._gesture is None or self._gesture[0] is not touch:
            return super().on_touch_up(touch)
        self._drag(touch)
        if self._direction is None:
            self._gesture[1].select_at(self.to_local(*touch.pos)[0])
        self._gesture = None
        touch.ungrab(self)
        return True


class BenchmarkView(BoxLayout):
    def __init__(self, store, start, export, popup_type):
        super().__init__(orientation="vertical")
        self.store = store
        self.start = start
        self.export = export
        self.popup_type = popup_type
        self.current = self.confirmation = None
        self.save = None
        self.history_scroll = 1.
        self.popup = popup_type(content=self, size_hint=(.94, None),
                                height=min(dp(760), max(Window.size)*.91),
                                auto_dismiss=False, title_size=sp(24), title_align="center")
        surface(self, PAPER)
        self.popup.bind(width=self._title)

    def _title(self, *_):
        if not hasattr(self, "heading"):
            return
        line = self.heading
        if self.current is not None:
            # 列表保留短日期，旧记录的编号也带有四位年份。
            stamp = f"{self.current['id'][:4]}/{self.current['time']}"
            line = f"{stamp}的{self.heading}"
        self.popup.title_size = fit_font(line, 24, self.popup.width - dp(46))
        self.popup.title = line

    def _page(self, heading):
        self.clear_widgets()
        self.heading = heading
        self._title()

    def _buttons(self, *actions):
        self.hint = label("", 12, MUTED, size_hint_y=None, height=0)
        self.add_widget(self.hint)
        footer = BoxLayout(size_hint_y=None, height=dp(66), padding=dp(8), spacing=dp(7))
        surface(footer, rgb("#f6f0e5"))
        for btn in actions:
            footer.add_widget(btn)
        self.add_widget(footer)

    def message(self, text):
        self.hint.height = dp(34)
        self.hint.text = text

    def overview(self, notice=""):
        self.current = self.save = None
        try:
            dev = device_name().strip()
        except Exception:
            dev = ""
        try:
            entries = self.store.entries()
        except OSError:
            entries, notice = [], "历史记录暂时无法读取"
        self.entries = entries
        self._page(f"对设备 {dev} 的性能测试" if dev else "对当前设备的性能测试")
        if entries:
            self.add_widget(columns())
            scroll = RecycleView(do_scroll_x=False, bar_width=dp(3), scroll_type=["bars", "content"])
            layout = RecycleBoxLayout(orientation="vertical", size_hint_y=None,
                                      default_size=(None, dp(143)), default_size_hint=(1, None))
            layout.bind(minimum_height=layout.setter("height"))
            scroll.add_widget(layout)
            scroll.viewclass = RunRow
            scroll.data = [dict(entry=entry, open_record=self.select) for entry in entries]
            self.add_widget(scroll)
            self.scroll = scroll
            scroll.scroll_y = self.history_scroll
        else:
            self.add_widget(label("暂无测试记录\n\n完成测试后，三档结果会自动保存在这里。", 14, MUTED))
        self.clear = command("清空历史", self.ask_clear, rgb("#f7e1d6"), RED, 1.25)
        self.clear.disabled = not entries
        self._buttons(command("开始测试", self.start, GOLD, width=1.3), self.clear,
                      command("关闭", lambda *_: self.popup.dismiss(), rgb("#e8e1d5")))
        if notice:
            self.message(notice)

    def select(self, entry):
        if self.current is not None or self.confirmation or not self.popup.parent:
            return
        try:
            record = self.store.read(entry)
        except Exception as exc:
            print("Cannot read benchmark:", exc)
            self.message("这条记录无法读取")
            return
        self.history_scroll = max(0., min(1., self.scroll.scroll_y))
        self.details(record)

    def details(self, record):
        self.current = record
        self.scroll = None
        plugged = all_plugged(record["rows"])
        self._page("测试详情")
        bar = strip(38)
        power = "外接电源" if plugged else "整机功耗估算"
        bar.add_widget(label(record["mode"], 16, INK, "left", size_hint_x=.55, fit=True))
        bar.add_widget(label(power, 16, AMBER, "right", size_hint_x=.45, fit=True))
        self.add_widget(bar)
        self.add_widget(columns())
        scroll = ChartScroll(do_scroll_x=False, always_overscroll=False)
        body = BoxLayout(orientation="vertical", size_hint_y=None)
        body.bind(minimum_height=body.setter("height"))
        charts = []
        curves = [frame_rate_curve(row["frame_trace"], row["period"]) for row in record["rows"]]
        axis = BenchmarkFrameChart.shared_axis(curves)
        for row, curve in zip(record["rows"], curves):
            line = Reading(large=True)
            line.show(row, plugged)
            body.add_widget(line)
            chart = BenchmarkFrameChart(curve, axis, size_hint_y=None, height=dp(116))
            body.add_widget(chart)
            charts.append(chart)

        def fit_charts(_, height):
            # Keep every time axis in view when possible. Short windows scroll.
            for chart in charts:
                chart.height = max(dp(94), int(height/3 - dp(42)) - 1)
        scroll.bind(height=fit_charts)
        scroll.add_widget(body)
        self.add_widget(scroll)
        self.add_widget(label("每 0.1 秒最低帧率  ·  左右滑动查看，点选看耗时", 12, MUTED, fit=True,
                              size_hint_y=None, height=dp(24)))
        self.save = command("保存文件", lambda btn: self.export(btn, record), PAPER, width=1.25)
        self._buttons(command("重新测试", self.start, GOLD, width=1.3), self.save,
                      command("返回", lambda *_: self.overview(), rgb("#e8e1d5")))

    def ask_clear(self, *_):
        if self.current or self.confirmation or not self.entries:
            return
        confirmed = self.entries
        content = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(10))
        content.add_widget(label(f"将删除全部 {len(confirmed)} 次测试记录。\n清空后无法恢复。\n已导出的文件会保留。", 14))
        buttons = strip(48, 0, spacing=dp(10))
        content.add_widget(buttons)
        dialog = self.popup_type(title="清空历史记录？", title_size=sp(19),
                                 content=content, size_hint=(.90, None), height=dp(232))
        self.confirmation = dialog

        def erase(*_):
            if self.confirmation is not dialog or not self.popup.parent:
                return
            dialog.dismiss(animation=False)
            try:
                self.store.clear(confirmed)
                self.history_scroll = 1.
                self.overview("历史记录已清空")
            except (OSError, ValueError) as exc:
                print("Cannot clear history:", exc)
                self.overview("未能清空全部记录，请核对后重试")

        dialog.bind(on_dismiss=lambda *_: setattr(self, "confirmation", None))
        buttons.add_widget(command("取消", lambda *_: dialog.dismiss(), rgb("#e8e1d5")))
        buttons.add_widget(command("确认清空", erase, RED, rgb("#ffffff")))
        dialog.open()
