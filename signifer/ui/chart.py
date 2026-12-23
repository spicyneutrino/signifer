"""A line over the last 24 hours."""
import time

from gi.repository import Adw, Graphene, Gsk, Gtk

DAY_S = 24 * 3600
GAP_S = 30 * 60  # a longer time without readings breaks the line
UNREADABLE = "The history can’t be read right now"


def segments(points: list, steady: float = -1) -> list[list]:
    """The points in pieces, split where readings are missing.

    A value that is within `steady` after a long time did not change, so that is not a gap."""
    pieces = []
    for point in points:
        last = pieces and pieces[-1][-1]
        if not last or point[0] - last[0] > GAP_S and abs(point[1] - last[1]) > steady:
            pieces.append([])
        pieces[-1].append(point)
    return pieces


def hours(start: float, end: float) -> list[float]:
    """Midnight, 6:00, noon and 18:00, where they fall between start and end."""
    day = time.localtime(start)
    marks = (time.mktime((day.tm_year, day.tm_mon, day.tm_mday, hour, 0, 0, 0, 0, -1)) for hour in range(0, 49, 6))
    return [mark for mark in marks if start <= mark <= end]


class Chart(Gtk.Widget):
    def __init__(self, unit, marks, steady):
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG, height_request=170, hexpand=True,
                         css_classes=["caption", "numeric"])
        self._unit, self._marks, self._steady = unit, marks, steady
        self._points, self._now = [], 0
        style = Adw.StyleManager.get_default()
        for name in ("accent-color", "dark", "high-contrast"):
            style.connect(f"notify::{name}", lambda *_: self.queue_draw())

    def show_points(self, points, now):
        self._points, self._now = points, now
        self.queue_draw()

    def do_snapshot(self, snapshot):
        style = Adw.StyleManager.get_default()
        accent = style.get_accent_color().to_standalone_rgba(style.get_dark())
        text, grid = self.get_color(), self.get_color()
        strong = style.get_high_contrast()
        text.alpha *= 1 if strong else 0.7
        grid.alpha *= 0.5 if strong else 0.15
        labels = [self.create_pango_layout(f"{mark}{self._unit}") for mark in self._marks]
        text_height = labels[0].get_pixel_size()[1]
        left = max(label.get_pixel_size()[0] for label in labels) + 8
        width, top = self.get_width() - left - 4, text_height / 2
        height = self.get_height() - top - text_height - 8
        values = [value for _, value in self._points]
        low, high = min(self._marks[0], *values), max(self._marks[-1], *values)
        start = self._now - DAY_S

        def x(moment):
            return left + width * (moment - start) / DAY_S

        def y(value):
            return top + height * (high - value) / (high - low)

        def write(layout, right, above):
            snapshot.save()
            snapshot.translate(Graphene.Point().init(right, above))
            snapshot.append_layout(layout, text)
            snapshot.restore()

        for mark, label in zip(self._marks, labels):
            snapshot.append_color(grid, Graphene.Rect().init(left, round(y(mark)), width, 1))
            write(label, left - 8 - label.get_pixel_size()[0], y(mark) - text_height / 2)
        for moment in hours(start, self._now):
            label = self.create_pango_layout(time.strftime("%H:%M", time.localtime(moment)))
            half = label.get_pixel_size()[0] / 2
            if left + half <= x(moment) <= left + width - half:
                snapshot.append_color(grid, Graphene.Rect().init(round(x(moment)), top, 1, height))
                write(label, x(moment) - half, top + height + 8)

        line, dots = Gsk.PathBuilder(), Gsk.PathBuilder()
        for piece in segments(self._points, self._steady):
            line.move_to(x(piece[0][0]), y(piece[0][1]))
            for moment, value in piece[1:]:
                line.line_to(x(moment), y(value))
            if len(piece) == 1:
                dots.add_circle(Graphene.Point().init(x(piece[0][0]), y(piece[0][1])), 2)
        stroke = Gsk.Stroke.new(2)
        stroke.set_line_join(Gsk.LineJoin.ROUND)
        stroke.set_line_cap(Gsk.LineCap.ROUND)
        snapshot.append_stroke(line.to_path(), stroke, accent)
        snapshot.append_fill(dots.to_path(), Gsk.FillRule.WINDING, accent)


class History(Gtk.Stack):
    """The chart, or a sentence that says why there is none."""

    def __init__(self, name, unit, marks, extreme, steady=-1):
        super().__init__(css_classes=["card"])
        self._name, self._unit, self._extreme = name, unit, extreme
        self._message = Gtk.Label(label="Loading…", wrap=True, justify=Gtk.Justification.CENTER,
                                  css_classes=["dim-label"], margin_start=12, margin_end=12)
        self._chart = Chart(unit, marks, steady)
        for side in ("start", "end", "top", "bottom"):
            self._chart.set_property(f"margin-{side}", 12)
        self.add_child(self._message)
        self.add_child(self._chart)
        self.summary = ""

    def show_points(self, points, error, period="over 24 hours"):
        now = time.time()
        points = [point for point in points or [] if now - DAY_S <= point[0] <= now + 60]
        if points:
            word, pick = self._extreme
            latest = "now" if now - points[-1][0] <= GAP_S else "last"
            self.summary = (f"{self._name} {period}: {latest} {points[-1][1]:.0f}{self._unit}, "
                            f"{word} {pick(value for _, value in points):.0f}{self._unit}")
            self._chart.update_property([Gtk.AccessibleProperty.LABEL], [self.summary])
            self._chart.show_points(points, now)
        self._message.set_label(UNREADABLE if error else "No readings yet")
        self.set_visible_child(self._chart if points else self._message)
