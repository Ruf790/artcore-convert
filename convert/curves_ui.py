"""2.7: the curve editor of the ⚙ window of «Curves»: the whole picture and red / green / blue, points moved with the
mouse. The line drawn is the one ffmpeg's curves makes (a natural cubic spline through the points)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from . import style
from .filters import curve_points
from .i18n import t

COLORS = {"m": "", "r": "#e5484d", "g": "#30a46c", "b": "#3e82f7"}
MOST = 12                                                  # points on one curve


def spline(pts: list[tuple[float, float]]):
    """y(x) through the points: a natural cubic spline, level before the first and after the last one (as ffmpeg)."""
    n = len(pts)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    if n == 1:
        return lambda x: ys[0]
    h = [max(1e-9, xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [0.0] * n                                          # the second derivatives (0 at both ends)
    if n > 2:
        c, d = [0.0] * n, [0.0] * n
        for i in range(1, n - 1):
            r = 6 * ((ys[i + 1] - ys[i]) / h[i] - (ys[i] - ys[i - 1]) / h[i - 1])
            k = 2 * (h[i - 1] + h[i]) - h[i - 1] * c[i - 1]
            c[i], d[i] = h[i] / k, (r - h[i - 1] * d[i - 1]) / k
        for i in range(n - 2, 0, -1):
            m[i] = d[i] - c[i] * m[i + 1]

    def y(x: float) -> float:
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        i = max(j for j in range(n - 1) if xs[j] <= x)
        a, b = xs[i + 1] - x, x - xs[i]
        v = (m[i] * a ** 3 + m[i + 1] * b ** 3) / (6 * h[i]) + (ys[i] / h[i] - m[i] * h[i] / 6) * a + \
            (ys[i + 1] / h[i] - m[i + 1] * h[i] / 6) * b
        return max(0.0, min(1.0, v))
    return y


class _Board(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 300)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.pts = {k: [] for k in COLORS}
        self.ch = "m"
        self.drag = -1

    def area(self) -> QRectF:
        s = min(self.width(), self.height()) - 16
        return QRectF((self.width() - s) / 2, (self.height() - s) / 2, s, s)

    def shown(self, ch: str) -> list[tuple[float, float]]:
        return curve_points(self.pts[ch]) or [(0.0, 0.0), (1.0, 1.0)]

    def _at(self, x: float, y: float) -> QPointF:
        r = self.area()
        return QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())

    def _val(self, p: QPointF) -> tuple[float, float]:
        r = self.area()
        return (max(0.0, min(1.0, (p.x() - r.left()) / r.width())),
                max(0.0, min(1.0, (r.bottom() - p.y()) / r.height())))

    def _hit(self, p: QPointF) -> int:
        best, at = 14.0, -1
        for i, (x, y) in enumerate(self.shown(self.ch)):
            q = self._at(x, y) - p
            dist = (q.x() ** 2 + q.y() ** 2) ** 0.5
            if dist < best:
                best, at = dist, i
        return at

    def mousePressEvent(self, e):
        pts = self.shown(self.ch)
        i = self._hit(e.position())
        if e.button() == Qt.RightButton:
            if 0 < i < len(pts) - 1:
                self._remove(i)
            return
        if e.button() != Qt.LeftButton:
            return
        if i < 0:
            x, y = self._val(e.position())
            if len(pts) >= MOST or any(abs(x - q[0]) < 0.02 for q in pts):
                return
            pts = sorted(pts + [(x, y)])
            i = pts.index((x, y))
            self.pts[self.ch] = [list(q) for q in pts]
        else:
            self.pts[self.ch] = [list(q) for q in pts]
        self.drag = i
        self.update()

    def mouseDoubleClickEvent(self, e):
        i = self._hit(e.position())
        if 0 < i < len(self.shown(self.ch)) - 1:
            self._remove(i)

    def _remove(self, i: int):
        self.drag = -1
        self.pts[self.ch] = [list(q) for n, q in enumerate(self.shown(self.ch)) if n != i]
        self.update()
        self.changed.emit()

    def mouseMoveEvent(self, e):
        if self.drag < 0:
            return
        pts = self.pts[self.ch]
        x, y = self._val(e.position())
        lo = pts[self.drag - 1][0] + 0.02 if self.drag else 0.0
        hi = pts[self.drag + 1][0] - 0.02 if self.drag < len(pts) - 1 else 1.0
        pts[self.drag] = [max(lo, min(hi, x)), y]
        self.update()

    def mouseReleaseEvent(self, _e):
        if self.drag >= 0:
            self.drag = -1
            self.pts[self.ch] = [[round(x, 3), round(y, 3)] for x, y in self.pts[self.ch]]
            self.changed.emit()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.area()
        ink = self.palette().windowText().color()
        soft = QColor(ink)
        soft.setAlpha(38)
        p.setPen(QPen(soft, 1))
        for i in range(5):
            a = r.left() + r.width() * i / 4
            b = r.top() + r.height() * i / 4
            p.drawLine(QPointF(a, r.top()), QPointF(a, r.bottom()))
            p.drawLine(QPointF(r.left(), b), QPointF(r.right(), b))
        p.setPen(QPen(soft, 1, Qt.DashLine))
        p.drawLine(r.bottomLeft(), r.topRight())
        for ch in [c for c in COLORS if c != self.ch and curve_points(self.pts[c])] + [self.ch]:
            c = QColor(COLORS[ch]) if COLORS[ch] else QColor(ink)
            if ch != self.ch:
                c.setAlpha(110)
            f = spline(self.shown(ch))
            path = QPainterPath(self._at(0, f(0)))
            for i in range(1, 129):
                path.lineTo(self._at(i / 128, f(i / 128)))
            p.setPen(QPen(c, 2 if ch == self.ch else 1.3))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        c = QColor(COLORS[self.ch]) if COLORS[self.ch] else QColor(ink)
        p.setPen(QPen(self.palette().window().color(), 1.5))
        p.setBrush(c)
        for x, y in self.shown(self.ch):
            p.drawEllipse(self._at(x, y), 5.5, 5.5)
        p.end()


class CurveEdit(QWidget):
    """The channels' buttons over the board; changed(channel, points) when a curve is let go."""
    changed = Signal(str, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for k in COLORS:
            b = QToolButton()
            b.setObjectName("ctlText")
            b.setCheckable(True)
            b.setText(t("f_curves_ch_" + k))
            b.setCursor(Qt.PointingHandCursor)
            if COLORS[k]:
                b.setIcon(style.icon("fa6s.circle", COLORS[k]))
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.clicked.connect(lambda _c=False, c=k: self.show_channel(c))
            b.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)      # the words whole
            self.group.addButton(b)
            self.buttons[k] = b
            row.addWidget(b)
        row.addStretch(1)
        self.b_reset = QToolButton()
        self.b_reset.setObjectName("ctlText")
        self.b_reset.setText(t("f_curves_reset"))
        self.b_reset.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.b_reset.clicked.connect(self.reset)
        row.addWidget(self.b_reset)
        lay.addLayout(row)
        self.board = _Board()
        self.board.changed.connect(lambda: self._out(self.board.ch))
        lay.addWidget(self.board, 1)
        self.buttons["m"].setChecked(True)

    def _out(self, ch: str):
        pts = [list(p) for p in curve_points(self.board.pts[ch])]
        self.changed.emit(ch, pts)

    def show_channel(self, ch: str):
        self.board.ch = ch
        self.buttons[ch].setChecked(True)
        self.board.update()

    def reset(self):
        ch = self.board.ch
        self.board.pts[ch] = []
        self.board.update()
        self.changed.emit(ch, [])

    def load(self, f: dict):
        if self.board.drag >= 0:
            return                                         # being moved right now: the hand knows better
        self.board.pts = {k: [list(p) for p in (f.get(k) or [])] for k in COLORS}
        self.board.update()
