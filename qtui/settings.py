# -*- coding: utf-8 -*-
"""设置窗口（PySide6 原生自绘版，2026-09-17 重写）。

彻底去掉 qfluentwidgets：无边框圆角卡片，风格对齐图文面板（#1f1f1f 底、
黑底圆角输入框、绿色主按钮、11~12px 小字）；顶部标签自绘并复刻 Pivot 的
绿色滑动下划线动画。麦克风列表异步扫描（ffmpeg 枚举约 0.6s，不再卡构造）。

三个标签页：API / 录音与热键 / 其他；窗口固定 420×570。
配置仍走 paths.load_config/save_config。
"""
import os
import subprocess
import threading

from PySide6.QtCore import (
    Qt, QObject, Signal, Property, QPropertyAnimation, QEasingCurve,
    QPoint, QPointF, QRectF, QSize,
)
from PySide6.QtGui import (
    QPainter, QColor, QPen, QPainterPath, QFont, QFontMetrics, QIcon, QPixmap,
    QShortcut, QKeySequence,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget,
    QScrollArea, QLabel, QLineEdit, QComboBox, QCheckBox, QPushButton,
    QFileDialog, QAbstractButton, QToolTip,
)
from qfluentwidgets import FluentIcon

import hotkey
import llm_api
import logger
import paths
import recorder
import commands
from . import theme
from . import app_icon
from .context_menu import handle_undo_redo, localize as localize_context_menu
import i18n

# ---- 尺寸 / 配色（与图文面板一致）----
WIN_H, CORNER = 570, 9   # 2026-12-08：窗口高 570
BG = "#1f1f1f"
LINE = "#323232"
INPUT_BG = "#000000"
INPUT_LINE = "#32323d"
INPUT_FOCUS = "#4a4a5a"
FG = "#f2f2f5"
SUB = "#9a9aa8"
OK = "#3ddc84"
OK_HOVER = "#45d69a"
ERR = "#ff6b6b"
BTN_HOVER = "#26262e"
FONT = "Microsoft YaHei UI"
CARD_BG = "#242429"
CARD_LINE = "#2f2f37"
ROW_LINE = "#32323a"
ROW_H = 44
CTRL_W = 230

# 窗口宽度固定 420；标签栏扣掉左右各 14 后，按标签数量等分
WIN_W = 420

# 页面顺序必须与 _build_stack 的添加顺序一致
PAGE_ORDER = ["api", "record", "misc"]


def _font(px, bold=False):
    f = QFont(FONT)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


# 固定宽度：窗口恒为 420，标签栏宽度按当前标签数量等分（3 个标签各 130px）。


def tab_labels():
    return [
        ("api", "API"),
        ("record", i18n.t("录音与热键")),
        ("misc", i18n.t("其他")),
    ]


def tab_width(labels=None):
    """窗口宽固定 420，标签等分可用宽度（420 - 左右各 14）。"""
    n = len(labels or tab_labels())
    return (WIN_W - 28) // n


class _Sig(QObject):
    dispatch = Signal(object)


# ============================ 自绘控件 ============================

class _WinButton(QPushButton):
    """标题栏按钮：flat 无底板、hover 也不变色（对齐图文面板右上角关闭按钮）。"""

    def __init__(self, kind):
        super().__init__()
        self._kind = kind           # "min" | "close"
        self.setFixedSize(28, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(SUB), 1.5))
        if self._kind == "min":
            # 与关闭 X 的交叉中心严格水平（X 中心在 height/2）
            y = self.height() // 2
            p.drawLine(9, y, self.width() - 9, y)
        else:
            p.setBrush(Qt.NoBrush)
            r = QRectF(9, 5, self.width() - 18, self.height() - 10)
            p.drawLine(r.topLeft(), r.bottomRight())
            p.drawLine(r.topRight(), r.bottomLeft())
        p.end()


class _TabBar(QWidget):
    """顶部标签栏：绿色下划线指示条用动画平滑滑动（复刻 Pivot）。"""

    changed = Signal(str)

    def __init__(self, items, tab_w):
        super().__init__()
        self._items = items          # [(key, text)]
        self._current = items[0][0]
        self._tab_w = {k: tab_w for k, _t in items}
        self.setFixedSize(tab_w * len(items), 30)
        self.setMouseTracking(True)
        self._hover = None
        # 指示条初始就居中在第一个标签下（避免首次打开跑到最左侧）
        self._indicator_x = tab_w / 2 - 9
        self._ani = QPropertyAnimation(self, b"indicatorX")
        self._ani.setDuration(180)
        self._ani.setEasingCurve(QEasingCurve.OutCubic)

    def getIndicatorX(self):
        return self._indicator_x

    def setIndicatorX(self, v):
        self._indicator_x = float(v)
        self.update()

    indicatorX = Property(float, getIndicatorX, setIndicatorX)

    def _key_at(self, x):
        acc = 0
        for k, _t in self._items:
            w = self._tab_w[k]
            if acc <= x < acc + w:
                return k
            acc += w
        return None

    def currentKey(self):
        return self._current

    def setCurrent(self, key, animate=True):
        if key == self._current:
            return
        self._current = key
        self._slide(animate)
        self.update()

    def _slide(self, animate):
        idx = [k for k, _ in self._items].index(self._current)
        x = 0
        for i, (k, _t) in enumerate(self._items):
            if i == idx:
                break
            x += self._tab_w[k]
        w = self._tab_w[self._current]
        target = x + w / 2 - 9
        if not animate:
            self._indicator_x = target
            return
        self._ani.stop()
        self._ani.setStartValue(self._indicator_x)
        self._ani.setEndValue(target)
        self._ani.start()

    def mouseMoveEvent(self, e):
        self._hover = self._key_at(e.position().x())
        self.update()

    def leaveEvent(self, _e):
        self._hover = None
        self.update()

    def mousePressEvent(self, e):
        k = self._key_at(e.position().x())
        if k and k != self._current:
            self.changed.emit(k)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing | QPainter.TextAntialiasing)
        x = 0
        for k, t in self._items:
            w = self._tab_w[k]
            active = k == self._current
            if self._hover == k and not active:
                p.setPen(QColor("#c8c8d2"))
            else:
                p.setPen(QColor(FG if active else SUB))
            p.setFont(_font(12, active))
            p.drawText(QRectF(x, 0, w, self.height() - 4),
                       Qt.AlignCenter, t)
            x += w
        # 绿色滑动下划线
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(OK))
        p.drawRoundedRect(QRectF(self._indicator_x, self.height() - 4, 18, 3),
                          1.5, 1.5)
        p.end()


class _LineEdit(QLineEdit):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(28)
        self.setFont(_font(11))

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(theme.border_pen(INPUT_FOCUS if self.hasFocus()
                                  else INPUT_LINE))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(theme.border_rect(self), 4, 4)
        p.end()

    def contextMenuEvent(self, e):
        menu = self.createStandardContextMenu()
        localize_context_menu(menu)
        menu.exec(e.globalPos())
        menu.deleteLater()

    def keyPressEvent(self, e):
        if handle_undo_redo(self, e):
            return
        super().keyPressEvent(e)


class _ComboBox(QComboBox):
    """自绘：黑底圆角框 + 右侧 V 型箭头（QSS border 三角在部分环境渲染成方块）。"""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(28)
        self.setFont(_font(11))
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = theme.border_rect(self)
        p.setPen(theme.border_pen(INPUT_FOCUS if self.hasFocus() else INPUT_LINE))
        p.setBrush(QColor(INPUT_BG))
        p.drawRoundedRect(r, 4, 4)
        # 文字：起点 12px（实机比手填框偏左 3px，故 9+3），右侧给 V 箭头留 26px
        p.setPen(QColor(FG))
        p.setFont(self.font())
        text_x = 12
        text_w = self.width() - text_x - 26
        shown = QFontMetrics(self.font()).elidedText(
            self.currentText(), Qt.ElideRight, max(0, text_w))
        p.drawText(QRectF(text_x, 0, text_w, self.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, shown)
        # V 型（chevron）
        cx = self.width() - 15
        cy = self.height() / 2
        pen = QPen(QColor(SUB), 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawLine(QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2.5))
        p.drawLine(QPointF(cx, cy + 2.5), QPointF(cx + 4, cy - 2))
        p.end()


class _CheckBox(QCheckBox):
    """自绘复选框：黑底圆角框，选中填绿并画对勾（QSS 画不出对勾）。"""

    BOX = 15

    def __init__(self, text):
        super().__init__(text)
        self.setFont(_font(11))
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        fm = QFontMetrics(self.font())
        return QSize(self.BOX + 8 + fm.horizontalAdvance(self.text()), 20)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        box = QRectF(0, (self.height() - self.BOX) / 2, self.BOX, self.BOX)
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(OK))
            p.drawRoundedRect(box, 4, 4)
            # 白色对勾
            pen = QPen(QColor("#101418"), 1.8)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.drawLine(QPointF(box.left() + 3.5, box.center().y() + 0.5),
                       QPointF(box.left() + 6.2, box.bottom() - 3.5))
            p.drawLine(QPointF(box.left() + 6.2, box.bottom() - 3.5),
                       QPointF(box.right() - 3, box.top() + 3.5))
        else:
            r = theme.border_rect(self, box)
            p.setPen(theme.border_pen("#4a4a5a"))
            p.setBrush(QColor(INPUT_BG))
            p.drawRoundedRect(r, 4, 4)
        # 文字
        p.setPen(QColor(FG))
        p.setFont(self.font())
        tx = self.BOX + 8
        p.drawText(QRectF(tx, 0, self.width() - tx, self.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self.text())
        p.end()


class _Button(QPushButton):
    def __init__(self, text, primary=False):
        super().__init__(text)
        self.setFixedHeight(28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFont(_font(11, primary))
        self.setMinimumWidth(72)
        if primary:
            self.setObjectName("primary")

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            color = "#2a2a33"
        elif self.objectName() == "primary":
            color = OK_HOVER if self.underMouse() else OK
        elif self.underMouse():
            color = "#4a4a5a"
        else:
            color = "#3a3a44"
        p.setPen(theme.border_pen(color))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(theme.border_rect(self), 4, 4)
        p.end()


class _RoundButton(QPushButton):
    """圆形图标按钮：绿色对勾（确定）/ 深色叉（取消），不带文字。"""

    def __init__(self, kind, tooltip=""):
        super().__init__()
        self._kind = kind                 # "ok" | "cancel"
        self.setFixedSize(24, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        hover = self.underMouse() and self.isEnabled()
        r = theme.border_rect(self)
        if self._kind == "ok":
            if not self.isEnabled():
                fill = QColor("#2a2a33")
            elif self.isDown():
                fill = QColor("#2fc474")
            elif hover:
                fill = QColor(OK_HOVER)
            else:
                fill = QColor(OK)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawEllipse(r)
            pen = QPen(QColor("#101418"), 1.8)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            check = QPainterPath()
            check.moveTo(7.4, 12.6)
            check.lineTo(10.7, 15.9)
            check.lineTo(17.0, 8.6)
            p.drawPath(check)
        else:
            fill = QColor("#2e2e38" if hover else "#23232b")
            border = "#4a4a5a" if hover else "#3a3a44"
            p.setPen(theme.border_pen(border))
            p.setBrush(fill)
            p.drawEllipse(r)
            pen = QPen(QColor("#c9c9d4"), 1.6)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawLine(QPointF(8.4, 8.4), QPointF(15.6, 15.6))
            p.drawLine(QPointF(15.6, 8.4), QPointF(8.4, 15.6))
        p.end()


class _ElideLabel(QLabel):
    """单行标签：宽度不够时省略，不撑大布局。"""

    def __init__(self, text="", color=FG, px=11, parent=None):
        super().__init__(text, parent)
        self._color = color
        self.setFont(_font(px))

    def setText(self, text):
        super().setText(text)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setFont(self.font())
        p.setPen(QColor(self._color))
        fm = QFontMetrics(self.font())
        txt = fm.elidedText(self.text(), Qt.ElideRight, max(0, self.width()))
        p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, txt)
        p.end()


class _Switch(QAbstractButton):
    """36×20 拨动开关。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(32, 18)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._pos = 0.0
        self._ani = QPropertyAnimation(self, b"knob", self)
        self._ani.setDuration(120)
        self._ani.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on):
        self._ani.stop()
        self._ani.setStartValue(self._pos)
        self._ani.setEndValue(1.0 if on else 0.0)
        self._ani.start()

    def get_knob(self):
        return self._pos

    def set_knob(self, v):
        self._pos = float(v)
        self.update()

    knob = Property(float, get_knob, set_knob)

    def setChecked(self, checked):
        checked = bool(checked)
        self._pos = 1.0 if checked else 0.0
        super().setChecked(checked)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        r = h / 2.0
        if not self.isEnabled():
            track, knob = QColor("#2a2a33"), QColor("#6a6a78")
        elif self.isChecked():
            track, knob = QColor(OK), QColor("#ffffff")
        else:
            track, knob = QColor("#3a3a44"), QColor("#c9c9d4")
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, w, h), r, r)
        d = h - 6
        x = 3 + self._pos * (w - d - 6)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, 3, d, d))
        p.end()


class _Card(QWidget):
    """圆角卡片：内部按行堆放，行之间画分隔线。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 0, 16, 0)
        self.lay.setSpacing(0)

    def add_row(self, row):
        row._first = not self.rows
        self.rows.append(row)
        self.lay.addWidget(row)
        return row

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = theme.border_rect(self)
        p.setPen(theme.border_pen(CARD_LINE))
        p.setBrush(QColor(CARD_BG))
        p.drawRoundedRect(r, 6, 6)
        p.end()


class _Row(QWidget):
    """卡片里的一行：左标签（可带灰色说明），右控件。"""

    def __init__(self, label="", desc="", control=None, expand=False,
                 parent=None):
        super().__init__(parent)
        self._first = True
        self.desc_label = None
        self.setFixedHeight(ROW_H)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        has_left = bool(label or desc)
        h.setSpacing(10 if has_left else 0)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(1)
        left.addStretch(1)
        if label:
            lab = _ElideLabel(i18n.t(label), FG, 11)
            left.addWidget(lab)
        if desc:
            d = _ElideLabel(i18n.t(desc), SUB, 9)
            self.desc_label = d
            left.addWidget(d)
        left.addStretch(1)
        h.addLayout(left, 1 if has_left else 0)
        if control is not None:
            if expand:
                h.addWidget(control, 3)
            else:
                h.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)

    def paintEvent(self, _e):
        if self._first:
            return
        p = QPainter(self)
        p.setPen(QPen(QColor(ROW_LINE), 1))
        p.drawLine(0, 0, self.width(), 0)
        p.end()


class _IconButton(QPushButton):
    """32×32 圆角图标按钮（与输入框同一行使用）。"""

    def __init__(self, icon, size=28, radius=4, icon_px=15,
                 tooltip="", primary=False, check=False, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._radius = radius
        self._icon_px = icon_px
        self._primary = primary
        self._check = check
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = theme.border_rect(self)
        hover = self.underMouse() and self.isEnabled()
        if self._primary and self.isEnabled():
            p.setPen(theme.border_pen(OK))
            p.setBrush(QColor("#2e2e38" if hover else "#23232b"))
        else:
            p.setPen(theme.border_pen("#3a3a44"))
            p.setBrush(QColor("#2e2e38" if hover else "#23232b"))
        p.drawRoundedRect(r, self._radius, self._radius)
        if self._check:
            color = "#9a9aa8"
            pen = QPen(QColor(color), 1.8, Qt.SolidLine,
                       Qt.RoundCap, Qt.RoundJoin)
            p.setPen(pen)
            path = QPainterPath()
            path.moveTo(8.5, 14.5)
            path.lineTo(12.2, 18.2)
            path.lineTo(19.5, 10.2)
            p.drawPath(path)
        else:
            color = "#9a9aa8" if self.isEnabled() else "#55555f"
            s = self._icon_px
            rect = QRectF((self.width() - s) / 2, (self.height() - s) / 2, s, s)
            self._icon.render(p, rect, fill=color)
        p.end()


class _Scroll(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)


class _HLine(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setPen(QPen(QColor(LINE), 1))
        p.drawLine(0, 0, self.width(), 0)
        p.end()


# ============================ 主窗口 ============================

class SettingsWindow(QWidget):
    def __init__(self, master, cfg, on_saved=None, on_restart=None):
        super().__init__(None,
                         Qt.FramelessWindowHint
                         | Qt.WindowSystemMenuHint
                         | Qt.WindowMinimizeButtonHint
                         | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._labels = tab_labels()
        self._tab_w = tab_width(self._labels)
        self._win_w = WIN_W
        self.setFixedSize(self._win_w, WIN_H)

        self.cfg = cfg
        self.on_saved = on_saved
        self.on_restart = on_restart
        self._lang0 = str(cfg.get("ui", {}).get("language", "auto")
                          or "auto").lower()
        self.fields = {}          # "section.key" -> (widget, old_value)
        self._drag = None
        self._sig = _Sig()
        self._sig.dispatch.connect(lambda fn: fn())
        # Esc = 右上角 ×：不保存关闭（焦点在输入框/下拉里也生效）
        self._esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc.setContext(Qt.WidgetWithChildrenShortcut)
        self._esc.activated.connect(self.close)

        self.setWindowTitle(i18n.t("设置"))
        self.setWindowIcon(app_icon.qicon())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_title(root)
        self._build_tabs(root)
        self._build_stack(root)
        self._build_bottom(root)
        self.setStyleSheet(self._qss())
        self._tab_inited = False

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        h = theme.border_half(self)
        path.addRoundedRect(h, h, self.width() - 2 * h,
                            self.height() - 2 * h, CORNER, CORNER)
        p.setPen(theme.border_pen(LINE))
        p.setBrush(QColor(BG))
        p.drawPath(path)
        p.end()

    def _build_title(self, root):
        bar = QWidget()
        bar.setFixedHeight(40)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 8, 0)
        lay.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(app_icon.pixmap(16))
        lay.addWidget(icon)
        title = QLabel(i18n.t("设置"))
        title.setFont(_font(12, True))
        title.setStyleSheet(f"color:{FG};")
        lay.addWidget(title)
        lay.addStretch(1)
        b_min = _WinButton("min")
        b_min.clicked.connect(self.showMinimized)
        b_close = _WinButton("close")
        b_close.clicked.connect(self.close)
        lay.addWidget(b_min)
        lay.addWidget(b_close)
        root.addWidget(bar)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() <= 40:
            self._drag = (e.globalPosition().toPoint()
                          - self.frameGeometry().topLeft())

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        self._drag = None

    def _build_tabs(self, root):
        wrap = QWidget()
        wrap.setFixedHeight(34)
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(14, 0, 14, 0)
        self.tabs = _TabBar(self._labels, self._tab_w)
        self.tabs.changed.connect(self._switch)
        wl.addWidget(self.tabs)
        root.addWidget(wrap)
        root.addWidget(_HLine())

    def _switch(self, key):
        self.tabs.setCurrent(key, animate=True)
        self.stack.setCurrentIndex(PAGE_ORDER.index(key))

    def _build_stack(self, root):
        self.stack = QStackedWidget()
        pages = [self._tab_api(), self._tab_record(), self._tab_misc()]
        for w in pages:
            self.stack.addWidget(w)
        root.addWidget(self.stack, 1)

    def _build_bottom(self, root):
        bar = QWidget()
        # 遮罩 42：窗口总高不变，滚动区比原 48 多出 6px，
        # 两个 24px 圆形按钮在遮罩内垂直居中（上下各 9）。
        bar.setFixedHeight(42)
        g = QGridLayout(bar)
        g.setContentsMargins(14, 0, 14, 0)
        g.setHorizontalSpacing(0)
        g.setVerticalSpacing(0)

        btns = QWidget()
        bl = QHBoxLayout(btns)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(12)          # 两个圆按钮间距 12
        b_ok = _RoundButton("ok", i18n.t("确定"))
        b_ok.clicked.connect(self._save)
        b_cancel = _RoundButton("cancel", i18n.t("取消"))
        b_cancel.clicked.connect(self.close)
        bl.addWidget(b_ok)
        bl.addWidget(b_cancel)
        g.addWidget(btns, 0, 0, Qt.AlignCenter)
        root.addWidget(bar)

    def showEvent(self, e):
        super().showEvent(e)
        if not self._tab_inited:
            self.tabs.setCurrent(PAGE_ORDER[0], animate=False)
            self._tab_inited = True

    def _qss(self):
        return f"""
        QWidget {{ background:transparent; }}
        QLabel {{ color:{FG}; background:transparent; }}
        QToolTip {{ color:{FG}; background:#26262e; border:1px solid {LINE}; }}
        QLineEdit {{
            background:{INPUT_BG}; border:none;
            border-radius:4px; color:{FG}; padding:0 8px;
            selection-background-color:{OK}; selection-color:#101418;
        }}
        QLineEdit:focus {{ border:none; }}
        QComboBox QAbstractItemView {{
            background:#23232b; border:1px solid {LINE};
            border-radius:4px; color:{FG}; outline:none; padding:4px;
        }}
        QComboBox QAbstractItemView::item {{
            min-height:26px; border-radius:4px; padding:0 8px;
        }}
        QComboBox QAbstractItemView::item:selected,
        QComboBox QAbstractItemView::item:hover {{ background:#2e2e38; }}
        QCheckBox {{ background:transparent; }}
        QPushButton {{
            background:#23232b; border:none;
            border-radius:4px; color:{FG}; padding:0 12px;
        }}
        QPushButton:hover {{ background:{BTN_HOVER}; border:none; }}
        QPushButton:pressed {{ background:#1d1d24; }}
        QPushButton:disabled {{
            background:#1b1b21; border:none; color:#55555f;
        }}
        QPushButton#primary {{
            background:{OK}; border:none; color:#101418;
        }}
        QPushButton#primary:hover {{ background:{OK_HOVER}; border:none; }}
        QScrollArea {{ background:transparent; border:none; }}
        QScrollBar:vertical {{ background:transparent; width:6px; margin:2px 1px; }}
        QScrollBar::handle:vertical {{
            background:#4e4e5a; border-radius:3px; min-height:24px;
        }}
        QScrollBar::handle:vertical:hover {{ background:#5f5f6e; }}
        QScrollBar::handle:vertical:disabled {{ background:transparent; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
        """

    # ---------- 字段工厂 ----------

    def _page(self, scrollbar=True):
        scroll = _Scroll()
        inner = QWidget()
        v = QVBoxLayout(inner)
        # 上下各 8：窗口 570 高时，API/其他页正好不触发 1px 滚动条
        v.setContentsMargins(16, 8, 16, 8)
        v.setSpacing(0)
        scroll.setWidget(inner)
        return scroll, v

    def _group(self, layout, text, first=False, right=None):
        if not first:
            layout.addSpacing(18)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        lab = _ElideLabel(i18n.t(text), FG, 12)
        lab.setFont(_font(12, True))
        h.addWidget(lab)
        h.addStretch(1)
        if right is not None:
            h.addWidget(right, 0, Qt.AlignRight | Qt.AlignVCenter)
        row.setFixedHeight(26)
        layout.addWidget(row)
        layout.addSpacing(6)

    def _field_row(self, card, label, path, value, password=False, desc=""):
        w = _LineEdit()
        w.setFixedWidth(CTRL_W)
        if password:
            w.setEchoMode(QLineEdit.Password)
        w.setText(str(value))
        w.setCursorPosition(0)
        card.add_row(_Row(label, desc, w))
        self.fields[path] = (w, value)
        return w

    def _switch_row(self, card, label, path, value, desc=""):
        sw = _Switch()
        sw.setChecked(bool(value))
        card.add_row(_Row(label, desc, sw))
        self.fields[path] = (sw, bool(value))
        return sw

    def _combo_row(self, card, label, combo, desc=""):
        combo.setFixedWidth(CTRL_W)
        card.add_row(_Row(label, desc, combo))
        return combo

    def _action_row(self, card, label, buttons, desc=""):
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        for b in buttons:
            h.addWidget(b)
        return card.add_row(_Row(label, desc, box))

    def _control_row(self, card, label, control, desc=""):
        return card.add_row(_Row(label, desc, control, expand=True))

    def _label(self, text):
        lab = QLabel(i18n.t(text))
        lab.setFont(_font(11))
        lab.setStyleSheet(f"color:{SUB};")
        lab.setWordWrap(True)
        return lab

    def _section(self, text):
        """分区小标题（加粗、品牌绿，与字段名同一列起点；不能用负边距否则文字被裁）。"""
        lab = QLabel(i18n.t(text))
        lab.setFont(_font(11, True))
        lab.setStyleSheet(f"color:{OK};")
        lab.setContentsMargins(0, 8, 0, 0)
        return lab

    def _row(self, layout, r, label, path, value, password=False):
        layout.addWidget(self._label(label), r, 0)
        if isinstance(value, bool):
            w = _CheckBox("")
            w.setChecked(bool(value))
        else:
            w = _LineEdit()
            if password:
                w.setEchoMode(QLineEdit.Password)
            w.setText(str(value))
        layout.addWidget(w, r, 1)
        self.fields[path] = (w, value)
        return w

    def _emit(self, fn):
        try:
            self._sig.dispatch.emit(fn)
        except RuntimeError:
            pass                      # 窗口已销毁，后台线程不再回调

    def _say(self, text):
        # 底栏状态字已移除（不在按钮两侧放任何东西）；信息写入日志
        logger.info(f"settings.ui_message text={text!r}")

    # ---------- 各标签页 ----------

    def _set_apps_count(self, n):
        lab = getattr(self, "apps_desc_lab", None)
        if lab is None:
            return
        if n:
            lab.setText(i18n.t("已收录 {n} 个应用", n=n))
        else:
            lab.setText(i18n.t("尚未扫描应用，点右侧刷新"))

    def _refresh_apps(self):
        lab = getattr(self, "apps_desc_lab", None)
        if lab is not None:
            lab.setText(i18n.t("正在扫描…"))

        def work():
            try:
                n = len(commands.scan_apps(force=True))
            except Exception as e:
                logger.warn(f"apps.refresh_failed err={e!r}")
                n = commands.app_count()
            self._emit(lambda: self._set_apps_count(n))

        threading.Thread(target=work, daemon=True).start()

    def _tab_api(self):
        page, v = self._page()
        a = self.cfg["asr"]
        o = self.cfg["ocr"]

        self._group(v, "语音大模型", first=True)
        card = _Card()
        v.addWidget(card)
        e = self._field_row(card, "接口地址", "asr.base_url", a["base_url"])
        e.setPlaceholderText("https://api.example.com/v1")
        self._field_row(card, "API密钥", "asr.api_key", a["api_key"],
                        password=True)
        e = self._field_row(card, "模型", "asr.model", a["model"])
        e.setPlaceholderText(i18n.t("模型名称"))
        self._field_row(card, "语种（留空自动）", "asr.language",
                        a["language"])

        self._group(v, "语言大模型（OpenAI 兼容）")
        card = _Card()
        v.addWidget(card)
        e = self._field_row(card, "接口地址", "ocr.base_url", o["base_url"])
        e.setPlaceholderText("https://api.example.com/v1")
        self._field_row(card, "API密钥", "ocr.api_key", o["api_key"],
                        password=True)
        e = self._field_row(card, "模型", "ocr.model", o["model"])
        e.setPlaceholderText(i18n.t("模型名称"))
        th = self._field_row(card, "思考模式（可选）", "ocr.request_extra",
                             o.get("request_extra", ""))
        th.setPlaceholderText('例 {"enable_thinking": false}')
        self._thinking_edit = th
        v.addStretch(1)
        return page

    def _tab_record(self):
        page, v = self._page()
        r = self.cfg["record"]
        ui = self.cfg.get("ui", {}) or {}

        # ---- 录音 ----
        self._group(v, "录音", first=True)
        card = _Card()
        v.addWidget(card)
        self.device_box = _ComboBox()
        self.device_box.addItem(i18n.t("扫描设备中…"))
        self.device_box.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.device_box.setMinimumContentsLength(6)
        self.device_box.setFixedWidth(CTRL_W - 34)
        b_scan = _IconButton(FluentIcon.SYNC, tooltip=i18n.t("重新扫描"))
        b_scan.clicked.connect(lambda: self._scan(False))
        mic_ctrl = QWidget()
        mic_ctrl.setFixedWidth(CTRL_W)
        mh = QHBoxLayout(mic_ctrl)
        mh.setContentsMargins(0, 0, 0, 0)
        mh.setSpacing(6)
        mh.addWidget(self.device_box, 1)
        mh.addWidget(b_scan, 0)
        card.add_row(_Row("麦克风", "", mic_ctrl))
        self._field_row(card, "最长录音（秒）", "record.max_seconds",
                        r["max_seconds"])
        self._field_row(card, "最短录音（秒）", "record.min_seconds",
                        r["min_seconds"])

        # ---- 语音指令 ----
        self._group(v, "语音指令")
        card = _Card()
        v.addWidget(card)
        self._switch_row(card, "语音面板下录音识别完毕自动粘贴",
                         "ui.auto_paste_after_record",
                         ui.get("auto_paste_after_record", False))
        sw_cmd = self._switch_row(
            card, "启用语音指令", "record.command_enabled",
            r.get("command_enabled", True),
            desc="短句直接打开软件 / 网址；超过时长只转文字")
        cmd_edit = self._field_row(card, "指令最长时长（秒）",
                                   "record.command_max_seconds",
                                   r.get("command_max_seconds", 5))
        cmd_edit.setEnabled(sw_cmd.isChecked())
        sw_cmd.toggled.connect(cmd_edit.setEnabled)

        b_apps = _IconButton(FluentIcon.SYNC,
                               tooltip=i18n.t("刷新应用列表"))
        b_apps.clicked.connect(self._refresh_apps)
        n_apps = commands.app_count()
        count_text = (i18n.t("已收录 {n} 个应用", n=n_apps) if n_apps
                      else i18n.t("尚未扫描应用，点右侧刷新"))
        apps_row = card.add_row(_Row("应用索引", count_text, b_apps))
        self.apps_desc_lab = apps_row.desc_label

        # ---- 热键 ----
        self._group(v, "热键")
        card = _Card()
        v.addWidget(card)
        self.key_box = _ComboBox()
        self.key_box.addItems([hotkey.label_of(k) for k in hotkey.VK_CODES])
        self.key_box.setCurrentText(hotkey.label_of(self.cfg["hotkey"]["key"]))
        self._combo_row(card, "触发键", self.key_box)
        self._field_row(card, "长按判定（毫秒）", "hotkey.hold_ms",
                        self.cfg["hotkey"].get("hold_ms", 250))
        self._field_row(card, "双击间隔（毫秒）", "hotkey.double_gap_ms",
                        self.cfg["hotkey"].get("double_gap_ms", 400))

        v.addStretch(1)

        # 麦克风异步扫描：窗口先显示，ffmpeg 枚举（约 0.6s）在后台完成再填入
        self._scan(initial=True)
        return page

    def _tab_misc(self):
        page, v = self._page()
        ui = self.cfg.get("ui", {})

        # ---- 界面 ----
        # 只在选择与已保存值不同时点亮「应用」；点击后保存并重启进程。
        self._lang0 = str(ui.get("language", "auto") or "auto").lower()
        self.lang_apply = _IconButton(
            None, tooltip=i18n.t("应用"), primary=True, check=True)
        self.lang_apply.setEnabled(False)
        self.lang_apply.clicked.connect(self._apply_language)
        self._group(v, "界面", first=True)
        card = _Card()
        v.addWidget(card)
        self.lang_box = _ComboBox()
        for code, label in i18n.language_options():
            self.lang_box.addItem(label, code)
        idx = self.lang_box.findData(self._lang0)
        if idx >= 0:
            self.lang_box.setCurrentIndex(idx)
        self.lang_box.setFixedWidth(CTRL_W - 34)
        self.lang_box.currentIndexChanged.connect(self._sync_apply_button)
        lang_ctrl = QWidget()
        lang_ctrl.setFixedWidth(CTRL_W)
        lh = QHBoxLayout(lang_ctrl)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(6)
        lh.addWidget(self.lang_box, 1)
        lh.addWidget(self.lang_apply, 0)
        card.add_row(_Row("界面语言", "", lang_ctrl))

        # ---- 日志 ----
        self._group(v, "日志")
        card = _Card()
        v.addWidget(card)
        lg = self.cfg.get("log", {})
        days = _LineEdit()
        days.setFixedWidth(CTRL_W - 34)
        days.setText(str(lg.get("retention_days", 30)))
        days.setCursorPosition(0)
        self.fields["log.retention_days"] = (
            days, lg.get("retention_days", 30))
        b_log = _IconButton(FluentIcon.FOLDER,
                            tooltip=i18n.t("打开日志文件夹"))
        b_log.clicked.connect(self._open_logs)
        log_ctrl = QWidget()
        lh = QHBoxLayout(log_ctrl)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(6)
        lh.addWidget(days, 1)
        lh.addWidget(b_log, 0)
        card.add_row(_Row("日志保留（天）", "", log_ctrl))

        # ---- ffmpeg ----
        self._group(v, "FFmpeg")
        card = _Card()
        v.addWidget(card)
        ff = self.cfg.get("ffmpeg", {})
        self._ff_config_path = str(ff.get("path", "")).strip()
        self.ffmpeg_edit = _LineEdit()
        self.ffmpeg_edit.setReadOnly(True)
        self.ffmpeg_edit.setPlaceholderText(i18n.t("未设置"))
        b_browse = _IconButton(FluentIcon.FOLDER,
                               tooltip=i18n.t("浏览…"))
        b_browse.clicked.connect(self._browse_ffmpeg)
        b_reset = _IconButton(FluentIcon.SYNC,
                              tooltip=i18n.t("恢复内置"))
        b_reset.clicked.connect(self._reset_ffmpeg)
        ff_ctrl = QWidget()
        fh = QHBoxLayout(ff_ctrl)
        fh.setContentsMargins(0, 0, 0, 0)
        fh.setSpacing(6)
        fh.addWidget(self.ffmpeg_edit, 1)
        fh.addWidget(b_browse, 0)
        fh.addWidget(b_reset, 0)
        card.add_row(_Row("", "", ff_ctrl, expand=True))

        # 版本状态放在同一张卡片里，紧跟路径行
        self.ffmpeg_ver_lab = QLabel(i18n.t("正在检测 ffmpeg…"))
        self.ffmpeg_ver_lab.setFont(_font(10))
        self.ffmpeg_ver_lab.setStyleSheet(f"color:{SUB};")
        self.ffmpeg_ver_lab.setWordWrap(False)
        self.ffmpeg_ver_lab.setContentsMargins(0, 0, 0, 6)
        card.lay.addWidget(self.ffmpeg_ver_lab)

        self._group(v, "当前版本")
        # 版本卡片：与上方卡片同款底色，文字居中
        ver_card = _Card()
        ver_card.setFixedHeight(44)
        ver = QLabel("AltPilot_1.0.0")
        ver.setAlignment(Qt.AlignCenter)
        ver.setFont(_font(13))
        ver.setStyleSheet(f"color:{SUB};")
        ver_card.lay.addWidget(ver)
        v.addWidget(ver_card)
        v.addStretch(1)

        # 页面构建完即后台检测；找到的自动路径会回填到只读框
        self._refresh_ffmpeg_version()
        return page

    def _browse_ffmpeg(self):
        cur = getattr(self, "_ff_config_path", "")
        start = os.path.dirname(cur) if cur else str(paths.APP_ROOT)
        fn, _ = QFileDialog.getOpenFileName(
            self, i18n.t("选择 ffmpeg.exe"), start,
            i18n.t("可执行文件 (ffmpeg.exe);;所有文件 (*.*)"))
        if fn:
            self._ff_config_path = fn
            self._start_ffmpeg_detect()

    def _reset_ffmpeg(self):
        """清空自定义路径，回到随包内置的 ffmpeg。"""
        self._ff_config_path = ""
        self._start_ffmpeg_detect()

    def _start_ffmpeg_detect(self):
        self.ffmpeg_ver_lab.setStyleSheet(f"color:{SUB};")
        self.ffmpeg_ver_lab.setText(i18n.t("正在检测 ffmpeg…"))
        self._refresh_ffmpeg_version()

    def _refresh_ffmpeg_version(self):
        """后台解析 ffmpeg 并检测版本。

        手动路径有效就用它；失效时自动回退内置并在状态行提示。
        自动找到的路径只写进占位提示，不写进配置，避免把“内置”变成“自定义”。
        """
        self._ff_token = getattr(self, "_ff_token", 0) + 1
        token = self._ff_token
        manual = getattr(self, "_ff_config_path", "")
        cfg = dict(self.cfg)
        cfg["ffmpeg"] = {"path": manual}
        source = paths.ffmpeg_source(cfg)
        manual_missing = bool(manual) and not os.path.isfile(manual)

        def work():
            exe = paths.resolve_ffmpeg(cfg, refresh=True)
            ver = ""
            if exe:
                try:
                    proc = subprocess.run(
                        [exe, "-version"], capture_output=True,
                        creationflags=0x08000000, timeout=8)
                    lines = (proc.stdout or proc.stderr).decode(
                        "utf-8", errors="replace").splitlines()
                    ver = lines[0].strip() if lines else ""
                except Exception:
                    ver = ""
            self._emit(
                lambda: self._fill_ffmpeg_version(
                    token, exe, ver, source, manual_missing))

        threading.Thread(target=work, daemon=True).start()

    def _fill_ffmpeg_version(self, token, exe, ver, source, manual_missing):
        if token != getattr(self, "_ff_token", -1):
            return                      # 已被更新的一次检测取代
        lab = self.ffmpeg_ver_lab
        # 版本行跨两列：页宽 - 网格左右边距(32+32)，再留余量
        width = max(120, self.width() - 80)
        fm = lab.fontMetrics()
        if exe and ver:
            self.ffmpeg_edit.setToolTip(exe)
            if source in ("bundled", "manual_missing"):
                try:
                    rel = os.path.relpath(exe, paths.APP_ROOT)
                    rel = rel.replace(os.sep, "/")
                    disp = f"{paths.APP_ROOT.name}/{rel}"
                except Exception:
                    disp = exe
            else:
                disp = exe
            self.ffmpeg_edit.setText(disp)
            self.ffmpeg_edit.setCursorPosition(0)
            if manual_missing:
                lab.setStyleSheet("color:#f5b942;")
                lab.setToolTip(exe)
                lab.setText(fm.elidedText(
                    i18n.t("⚠ 自定义路径无效，已改用内置"), Qt.ElideRight, width))
            else:
                lab.setStyleSheet(f"color:{OK};")
                lab.setText(fm.elidedText(ver, Qt.ElideRight, width))
                lab.setToolTip(ver)
            # ffmpeg 从无到有：麦克风下拉立即重扫，不必重启软件。
            # 仅当设备列表还停在占位状态时触发，避免覆盖已扫好的列表。
            cur = self.device_box.currentText()
            placeholders = (
                i18n.t("扫描设备中…"),
                i18n.t("（未找到 ffmpeg，请在“其他”页设置）"),
                i18n.t("（未发现麦克风）"),
            )
            if cur in placeholders:
                self._scan(initial=True)
        elif exe:
            # 文件在但跑出版本失败：不是有效 ffmpeg
            lab.setStyleSheet(f"color:{ERR};")
            lab.setToolTip("")
            lab.setText(i18n.t("✗ 该文件无法运行，不是有效的 ffmpeg"))
        elif manual_missing:
            lab.setStyleSheet(f"color:{ERR};")
            lab.setToolTip("")
            lab.setText(i18n.t("✗ 找不到该文件，请重新点\"浏览…\"选择"))
        else:
            lab.setStyleSheet(f"color:{SUB};")
            lab.setToolTip("")
            lab.setText(i18n.t(
                "未设置 ffmpeg（内置文件缺失，请重新安装或点\"浏览…\"选择）"))

    # ---------- 设备扫描（异步，不卡窗口构造）----------

    def _scan(self, initial=False):
        self.device_box.clear()
        self.device_box.addItem(i18n.t("扫描设备中…"))
        self._scan_token = getattr(self, "_scan_token", 0) + 1
        token = self._scan_token

        def work():
            # 用配置里的自定义路径测试；为空则自动解析内置/PATH。
            ff_path = getattr(self, "_ff_config_path", "")
            cfg = self.cfg if not ff_path else {
                **self.cfg, "ffmpeg": {"path": ff_path}}
            ffmpeg = paths.resolve_ffmpeg(cfg, refresh=True)
            if not ffmpeg:
                devs = []
            else:
                devs = recorder.list_devices(cfg)
            self._emit(
                lambda: self._fill_devices(devs, token, initial, bool(ffmpeg)))

        threading.Thread(target=work, daemon=True).start()

    def _fill_devices(self, devs, token, initial, ffmpeg_ok=True):
        if token != getattr(self, "_scan_token", -1):
            return                      # 已被更新的一次扫描取代
        self.device_box.clear()
        if not ffmpeg_ok:
            self.device_box.addItems(
                [i18n.t("（未找到 ffmpeg，请在“其他”页设置）")])
        else:
            self.device_box.addItems(
                devs if devs else [i18n.t("（未发现麦克风）")])
        cur = self.cfg["record"]["device"]
        if cur and cur in devs:
            self.device_box.setCurrentText(cur)
        if not initial:
            self._say(i18n.t("找到{n}个音频设备", n=len(devs)))

    def _open_logs(self):
        try:
            os.startfile(str(paths.LOG_DIR))
        except Exception as e:
            self._say(i18n.t("打不开：{e}", e=e))

    # ---------- 收集 / 保存 ----------

    def _collect(self):
        cfg = {k: (dict(v) if isinstance(v, dict) else v)
               for k, v in self.cfg.items()}
        for path, (w, old) in self.fields.items():
            section, key = path.split(".", 1)
            if isinstance(old, bool):
                val = w.isChecked()
            elif isinstance(old, int):
                try:
                    val = int(float(w.text()))
                except (TypeError, ValueError):
                    val = old
            elif isinstance(old, float):
                try:
                    val = float(w.text())
                except (TypeError, ValueError):
                    val = old
            else:
                val = w.text().strip()
            cfg[section][key] = val
        cfg["record"]["device"] = self.device_box.currentText()
        label = self.key_box.currentText()
        for k in hotkey.VK_CODES:
            if hotkey.label_of(k) == label:
                cfg["hotkey"]["key"] = k
                break
        # 界面语言不在 fields 里（下拉框存的是 data，不是文本），单独取
        box = getattr(self, "lang_box", None)
        if box is not None:
            cfg.setdefault("ui", {})["language"] = self._chosen_language()
        # ffmpeg 路径单独保存：界面显示内置相对路径，配置只存用户手动指定
        cfg.setdefault("ffmpeg", {})["path"] = getattr(
            self, "_ff_config_path", "")
        return cfg

    def _validate_thinking(self, cfg):
        """思考模式必须是合法 JSON 对象；非法时红字提示并阻止保存。"""
        edit = getattr(self, "_thinking_edit", None)
        raw = str((cfg.get("ocr") or {}).get("request_extra") or "")
        try:
            llm_api.parse_extra(raw)
        except Exception as e:
            if edit is not None:
                edit.setStyleSheet(f"color:{ERR};")
                QToolTip.showText(
                    edit.mapToGlobal(QPoint(0, edit.height() + 2)),
                    i18n.t("JSON 格式错误，或留空"), edit)
            logger.warn(f"settings.request_extra_invalid err={e!r}")
            return False
        if edit is not None:
            edit.setStyleSheet("")
        return True

    def _save(self):
        cfg = self._collect()
        if not self._validate_thinking(cfg):
            return
        try:
            paths.save_config(cfg)
        except Exception as e:
            self._say(i18n.t("保存失败：{e}", e=e))
            return
        self.cfg.clear()
        self.cfg.update(cfg)
        if self.on_saved:
            self.on_saved(cfg)
        new_lang = str(cfg.get("ui", {}).get("language", "auto")
                       or "auto").lower()
        if new_lang != self._lang0 and self.on_restart:
            # 语言变了：保存后自动重启，首屏即为新语言（无需二次确认）
            self.on_restart()
            return
        self.close()

    # ---------- 界面语言 ----------

    def _chosen_language(self):
        data = self.lang_box.currentData()
        return str(data or "auto").lower()

    def _sync_apply_button(self, *_args):
        changed = self._chosen_language() != self._lang0
        self.lang_apply.setEnabled(changed)
        self.lang_apply.update()

    def _apply_language(self):
        """保存全部字段；语言有变化时通知主程序自动重启。"""
        code = self._chosen_language()
        if code == self._lang0:
            return
        cfg = self._collect()
        cfg.setdefault("ui", {})["language"] = code
        try:
            paths.save_config(cfg)
        except Exception as e:
            self._say(i18n.t("保存失败：{e}", e=e))
            return
        self.cfg.clear()
        self.cfg.update(cfg)
        logger.info(f"ui.language_change from={self._lang0} to={code}")
        if self.on_saved:
            self.on_saved(cfg)
        if self.on_restart:
            self.on_restart()
        else:
            self.close()
