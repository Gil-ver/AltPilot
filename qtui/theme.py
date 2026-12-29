# -*- coding: utf-8 -*-
"""统一配色、字体与 Fluent 主题初始化。

配色沿用旧 tk 界面，保证 1:1 复刻时观感一致；
强调色用品牌绿（旧发送按钮色 #3ddc84）。
"""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QPen
from PySide6.QtWidgets import QApplication

# ---- 旧界面配色（逻辑色值，与 panel.py/ui.py 保持一致）----
BG = "#1c1c22"       # 窗口底色
CARD = "#23232b"     # 卡片/输入框底
FG = "#f2f2f5"       # 主文字
SUB = "#9a9aa8"      # 次要文字
LINE = "#33333d"     # 分隔线/描边
OK_C = "#3ddc84"     # 成功/主行动
OK_HOVER = "#45d69a"
ERR_C = "#ff6b6b"
BUSY_C = "#f5b942"
IDLE_C = "#5a5a68"
REC_C = "#ff5f56"

FONT_FAMILY = "Microsoft YaHei UI"

# 圆角矩形描边统一宽度：1.5 物理像素（按 devicePixelRatio 计算，避免 2x 缩放下拐角变粗）
BORDER_W = 1.5
BORDER_HALF = BORDER_W / 2


def border_pen(color):
    """1.5 物理像素的圆角描边笔（不随 DPI 放大）。"""
    pen = QPen(QColor(color))
    pen.setCosmetic(True)
    pen.setWidthF(BORDER_W)
    return pen


def border_half(widget):
    """描边居中所需的逻辑像素内缩量（按物理像素换算）。"""
    dpr = widget.devicePixelRatioF() or 1.0
    return BORDER_HALF / dpr


def border_rect(widget, rect=None):
    """把控件矩形按设备像素内缩，保证描边落在整像素上。"""
    r = QRectF(widget.rect()) if rect is None else QRectF(rect)
    h = border_half(widget)
    return r.adjusted(h, h, -h, -h)


def font(size: int, bold: bool = False) -> QFont:
    f = QFont(FONT_FAMILY, size)
    f.setBold(bold)
    return f


def init_theme(app: QApplication) -> None:
    """初始化 Fluent 深色主题 + 绿色强调色 + 全局字体。必须在创建窗口前调用。"""
    from qfluentwidgets import Theme, setTheme, setThemeColor

    setTheme(Theme.DARK)
    setThemeColor(OK_C)
    app.setFont(font(9))
