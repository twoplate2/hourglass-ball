"""Performance history and one-run detail. Only details expose an export action."""
import platform as device

from kivy.config import Config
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

from app.benchmark_power import power_text
from app.frame_benchmark import BenchmarkFrameChart

INK = rgb("#332c22")
MUTED = rgb("#706453")
GOLD = rgb("#e6b95f")
AMBER = rgb("#985806")
JADE = rgb("#127565")
RED = rgb("#9e3e26")
PAPER = rgb("#fffcf5")
COLS = (.16, .30, .285, .255)


def device_info():
    if platform != "android":
        return device.system(), None
    from jnius import autoclass
    model = str(autoclass("android.os.Build").MODEL)
    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    hz = activity.getWindowManager().getDefaultDisplay().getRefreshRate()
    return model, hz


def limit_text(value):
    try:
        cap = int(value)
    except (ValueError, TypeError):
        return "未知"
    return f"{cap} FPS" if cap > 0 else "未设限"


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


def label(text, size, color=INK, align="center", **kwargs):
    item = Label(text=text, font_size=sp(size), color=color, halign=align,
                 valign="middle", **kwargs)
    item.bind(size=lambda w, s: setattr(w, "text_size", s))
    return item


def command(text, action, bg, color=INK, width=1):
    btn = Button(text=text, background_normal="", background_color=bg, color=color,
                 font_size=sp(15), size_hint_x=width, bold=True)
    btn.bind(on_release=action)
    return btn


def strip(height, pad=10, **kwargs):
    return BoxLayout(size_hint_y=None, height=dp(height), padding=[dp(pad), 0], **kwargs)


def columns():
    row = strip(34)
    surface(row, rgb("#f0ebdf"))
    titles = ("档位", "平均帧率 FPS", "1% Low FPS", "平均功耗 W")
    cells = []
    for width, align in zip(COLS, ("left", "center", "center", "right")):
        cell = label("", 12, MUTED, align, size_hint_x=width)
        cells.append(cell)
        row.add_widget(cell)

    # Use the actual font and label widths. Switch all units together, never
    # let an isolated unit wrap or shrink the text to fit a narrow window.
    font = CoreLabel(font_size=sp(12))
    widths = [font.get_extents(title)[0] for title in titles]

    def fit(*_):
        inline = all(cell.width >= w + dp(1) for cell, w in zip(cells, widths))
        row.height = max(dp(34), sp(23)) if inline else max(dp(44), sp(38))
        for cell, title in zip(cells, titles):
            cell.text = title if inline else "\n".join(title.rsplit(" ", 1))

    for cell in cells:
        cell.bind(width=fit)
    fit()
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
        self.mode = label("", 13, MUTED, "right")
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
                                auto_dismiss=False, title_size=sp(19), title_align="center")
        surface(self, PAPER)
        self.popup.bind(width=self._title)

    def _title(self, *_):
        if not hasattr(self, "heading"):
            return
        line = self.heading + "     " + self.subtitle
        probe = CoreLabel(text=line, font_size=sp(19))
        if probe.get_extents(line)[0] > self.popup.width - dp(46):
            line = self.heading + "\n" + self.subtitle
        self.popup.title = line

    def _page(self, heading, subtitle, left, right="整机功耗估算", display=None):
        self.clear_widgets()
        self.heading, self.subtitle = heading, subtitle
        self._title()
        if display is not None:
            # The display's reported Hz and the app's frame limit are independent.
            cap = limit_text(Config.get("graphics", "maxfps"))
            info = strip(37)
            surface(info, rgb("#f1eddf"))
            info.add_widget(label(f"刷新率：{display}", 15, INK, "left", size_hint_x=.46))
            info.add_widget(label(f"帧率上限：{cap}", 15, INK, "right", size_hint_x=.54))
            self.add_widget(info)
        bar = strip(38)
        bar.add_widget(label(left, 14, INK, "left", size_hint_x=.65))
        bar.add_widget(label(right, 13, AMBER, "right", size_hint_x=.35))
        self.add_widget(bar)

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
            dev, hz = device_info()
        except Exception:
            dev, hz = "Android", None
        try:
            entries = self.store.entries()
        except OSError:
            entries, notice = [], "历史记录暂时无法读取"
        self.entries = entries
        self._page("性能测试", f"设备：{dev}", f"历史记录   共 {len(entries)} 次",
                   display=f"{hz:.0f} Hz" if hz else "未知")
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
        hz = record.get("refresh")
        plugged = all_plugged(record["rows"])
        self._page("测试详情", record["time"],
                   record["mode"] + (f"   刷新率：{hz:.0f} Hz" if hz else ""),
                   "外接电源" if plugged else "整机功耗估算")
        self.add_widget(columns())
        scroll = ScrollView(do_scroll_x=False)
        body = BoxLayout(orientation="vertical", size_hint_y=None)
        body.bind(minimum_height=body.setter("height"))
        charts = []
        axis = BenchmarkFrameChart.shared_axis(record["rows"])
        for row in record["rows"]:
            line = Reading(large=True)
            line.show(row, plugged)
            body.add_widget(line)
            chart = BenchmarkFrameChart(row, axis=axis, size_hint_y=None, height=dp(116))
            body.add_widget(chart)
            charts.append(chart)

        def fit_charts(_, height):
            # Keep every time axis in view when possible. Short windows scroll.
            for chart in charts:
                chart.height = max(dp(94), int(height/3 - dp(42)) - 1)
        scroll.bind(height=fit_charts)
        scroll.add_widget(body)
        self.add_widget(scroll)
        self.add_widget(label("实线为帧率    ·    虚线为平均帧率", 12, MUTED,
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
