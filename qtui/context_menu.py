# -*- coding: utf-8 -*-
"""原生右键菜单本地化。

QTextEdit / QLineEdit 的 createStandardContextMenu() 返回的菜单项文本里
自带 "&Undo\\tCtrl+Z" 这类英文和快捷键。这里只改文字、清掉快捷键，
不重建菜单，所以原有的图标、圆角、禁用状态全部保持原样。
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor, QFontMetrics, QIcon, QImage, QKeySequence, QPainter, QPalette,
    QPixmap,
)
from PySide6.QtWidgets import QStyle

import i18n

# 标准菜单暗色规范：调色板管文字/背景，图标必须单独染色
_MENU_BG = QColor("#1f1f1f")
_MENU_FG = QColor("#f2f2f5")
_MENU_ICON = QColor("#c8c8d2")
_MENU_DISABLED = QColor("#6a6a78")
_MENU_SEL = QColor("#2e2e38")
_MENU_LINE = QColor("#323232")

# 标准菜单前 7 个非分隔项的顺序（Windows 下 QTextEdit/QLineEdit 一致）
_LABELS = ("撤销", "重做", "剪切", "复制", "粘贴", "删除", "全选")

# 菜单项布局：图标区约 30，右侧留 12；Qt 默认最小项宽 100，需要覆盖
_TEXT_LEFT = 30
_RIGHT_PAD = 12
_MIN_WIDTH = 64


def _fit_width(menu):
    """按最长的菜单项文字收紧菜单宽度，去掉右侧多余空白。"""
    fm = QFontMetrics(menu.font())
    widths = []
    for action in menu.actions():
        if action.isSeparator():
            continue
        text = action.text().split("\t", 1)[0].replace("&", "")
        widths.append(fm.horizontalAdvance(text))
    if widths:
        menu.setFixedWidth(max(_MIN_WIDTH,
                               _TEXT_LEFT + max(widths) + _RIGHT_PAD))


def _apply_dark(menu):
    """强制菜单使用暗色，不跟随系统浅色模式；不改绘制方式。"""
    pal = menu.palette()
    for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        pal.setColor(group, QPalette.Window, _MENU_BG)
        pal.setColor(group, QPalette.Base, _MENU_BG)
        pal.setColor(group, QPalette.AlternateBase, _MENU_BG)
        pal.setColor(group, QPalette.Button, _MENU_BG)
        pal.setColor(group, QPalette.Light, _MENU_LINE)
        pal.setColor(group, QPalette.Midlight, _MENU_LINE)
        pal.setColor(group, QPalette.Dark, _MENU_BG)
        pal.setColor(group, QPalette.Mid, _MENU_BG)
        pal.setColor(group, QPalette.Shadow, _MENU_BG)
        text = _MENU_DISABLED if group == QPalette.Disabled else _MENU_FG
        pal.setColor(group, QPalette.WindowText, text)
        pal.setColor(group, QPalette.Text, text)
        pal.setColor(group, QPalette.ButtonText, text)
        pal.setColor(group, QPalette.BrightText, text)
        pal.setColor(group, QPalette.Highlight, _MENU_SEL)
        pal.setColor(group, QPalette.HighlightedText, _MENU_FG)
    menu.setPalette(pal)


def _tint_pixmap(pm, color):
    """保留透明通道，把所有可见像素染成指定颜色。"""
    if pm.isNull():
        return pm
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    p = QPainter(img)
    p.setCompositionMode(QPainter.CompositionMode_SourceIn)
    p.fillRect(img.rect(), color)
    p.end()
    out = QPixmap.fromImage(img)
    out.setDevicePixelRatio(pm.devicePixelRatio())
    return out


def _tinted_icon(icon, size):
    """把系统主题图标染成暗色菜单可读的浅灰/禁用灰。"""
    src = icon.pixmap(size, QIcon.Normal, QIcon.Off)
    if src.isNull():
        src = icon.pixmap(size)
    normal = _tint_pixmap(src, _MENU_ICON)
    disabled = _tint_pixmap(src, _MENU_DISABLED)
    out = QIcon()
    for mode in (QIcon.Normal, QIcon.Active, QIcon.Selected):
        out.addPixmap(normal, mode, QIcon.Off)
    out.addPixmap(disabled, QIcon.Disabled, QIcon.Off)
    return out


def _apply_icons(menu):
    """Qt 标准菜单图标是位图，调色板不会改；这里统一染色。"""
    size = menu.style().pixelMetric(QStyle.PM_SmallIconSize, None, menu)
    if size <= 0:
        size = 16
    for action in menu.actions():
        if action.isSeparator() or action.icon().isNull():
            continue
        action.setIcon(_tinted_icon(action.icon(), size))


def localize(menu):
    """就地本地化标准右键菜单，去掉快捷键提示、收紧宽度并锁定暗色。"""
    idx = 0
    for action in menu.actions():
        if action.isSeparator():
            continue
        if idx >= len(_LABELS):
            break
        action.setText(i18n.t(_LABELS[idx]))
        action.setShortcut(QKeySequence())
        idx += 1
    _fit_width(menu)
    _apply_dark(menu)
    _apply_icons(menu)
    return menu


def handle_undo_redo(widget, event):
    """Ctrl+Z 撤销，Ctrl+Shift+Z 重做；命中返回 True。"""
    if event.key() != Qt.Key_Z:
        return False
    mods = event.modifiers()
    if mods == (Qt.ControlModifier | Qt.ShiftModifier):
        widget.redo()
        event.accept()
        return True
    if mods == Qt.ControlModifier:
        widget.undo()
        event.accept()
        return True
    return False
