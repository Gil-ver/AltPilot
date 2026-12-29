# -*- coding: utf-8 -*-
"""系统托盘（PySide6 版）。

右键菜单保持 qfluentwidgets 的 SystemTrayMenu 外观（暗色圆角卡片），
但用 WA_ShowWithoutActivating + 不抢焦点显示，避免 Win11「隐藏图标」
浮窗在菜单弹出时自动收起；点外部/Esc 关闭由 menu_hooks 临时钩子处理。
对外接口：
    TrayIcon(tooltip, on_settings, on_exit, on_startup,
             startup_state=..., on_pause=..., paused_state=...)
    start() / remove() / notify(title, text)
菜单：暂停快捷键（暂停后变「恢复快捷键」）/ 设置… /
      开机启动（可勾选，弹出时按注册表真实状态刷新）/ 退出。
"""
from PySide6.QtCore import Qt, QObject, QCoreApplication, QEvent, QPointF
from PySide6.QtGui import QCursor, QHoverEvent
from PySide6.QtWidgets import QSystemTrayIcon
from qfluentwidgets import SystemTrayMenu, Action

import logger
import i18n
from . import app_icon, menu_hooks

STARTUP_LABEL = "开机启动"   # 勾选时显示为「开机启动  ✓」，未勾选仅 4 字，菜单自适应缩短


def _make_icon():
    """托盘图标：ICON.svg 外形染品牌绿（透明底）。"""
    return app_icon.qicon()


class _TrayMenu(SystemTrayMenu):
    """托盘菜单：保持 Fluent 外观，但不抢前台焦点。"""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)

    def hideEvent(self, e):
        menu_hooks.notify_popup_end(self)
        menu_hooks.uninstall()
        super().hideEvent(e)

    def closeEvent(self, e):
        menu_hooks.notify_popup_end(self)
        menu_hooks.uninstall()
        super().closeEvent(e)


class TrayIcon(QObject):
    def __init__(self, tooltip, on_settings, on_exit, on_startup,
                 startup_state=None, on_pause=None, paused_state=None):
        super().__init__()
        self.tooltip = tooltip
        self.on_settings = on_settings
        self.on_exit = on_exit
        self.on_startup = on_startup
        self.startup_state = startup_state or (lambda: False)
        self.on_pause = on_pause or (lambda: None)
        self.paused_state = paused_state or (lambda: False)
        self.tray = None
        self.menu = None

    def start(self):
        self.menu = _TrayMenu()

        # 临时暂停热键：放在第一项，点击后文字在「暂停/恢复」间切换
        self.a_pause = Action(i18n.t("暂停快捷键"))
        self.a_pause.triggered.connect(lambda: self._toggle_pause())
        a_settings = Action(i18n.t("设置…"))
        a_settings.triggered.connect(lambda: self.on_settings())
        self.a_startup = Action(i18n.t(STARTUP_LABEL))
        self.a_startup.triggered.connect(lambda: self.on_startup())
        a_exit = Action(i18n.t("退出"))
        a_exit.triggered.connect(lambda: self.on_exit())

        for a in (self.a_pause, a_settings, self.a_startup, a_exit):
            self.menu.addAction(a)
        self.menu.aboutToShow.connect(self._on_about_to_show)

        self.tray = QSystemTrayIcon(_make_icon())
        self.tray.setToolTip(self.tooltip)
        # 不设置 setContextMenu：右键由 activated(Context) 手动弹菜单
        self.tray.activated.connect(self._on_activated)
        self.tray.show()

    def _on_activated(self, reason):
        # 右键（Context）和双击托盘都弹出同一个 Fluent 菜单
        if reason in (QSystemTrayIcon.Context, QSystemTrayIcon.DoubleClick):
            self._popup_menu()

    def _popup_menu(self):
        """弹 Fluent 菜单（不抢前台）；点外部/Esc 由临时钩子关闭。"""
        hidden = self.tray is not None and self.tray.geometry().isNull()
        flyout = menu_hooks.capture_flyout() if hidden else None
        logger.info(f"tray.menu hidden={hidden} flyout={flyout}")

        menu_hooks.install(self.menu)
        menu_hooks.notify_popup_start(self.menu)
        self.menu.popup(QCursor.pos())
        if not self.menu.isVisible():
            menu_hooks.uninstall()
            return
        if flyout:
            menu_hooks.restore_flyout(flyout)

    def _on_about_to_show(self):
        self._refresh_check()
        self._clear_hover()

    def _toggle_pause(self):
        self.on_pause()
        self.refresh_pause_state()

    def refresh_pause_state(self):
        try:
            paused = bool(self.paused_state())
        except Exception:
            paused = False
        self.a_pause.setText(i18n.t("恢复快捷键" if paused else "暂停快捷键"))

    def _clear_hover(self):
        """菜单关闭时 qfluentwidgets 只 clearSelection，不清 QListWidget 的
        hover 索引；鼠标原地不动再次弹出，上次点的项仍带悬停高亮。
        弹出前给内部列表补发 Leave，强制清掉残留 hover。"""
        try:
            view = getattr(self.menu, "view", None)
            if view is None:
                return
            leave = QHoverEvent(QEvent.HoverLeave, QPointF(), QPointF())
            QCoreApplication.sendEvent(view, leave)
            QCoreApplication.sendEvent(view.viewport(), leave)
        except Exception:
            pass

    def _refresh_check(self):
        try:
            checked = bool(self.startup_state())
        except Exception:
            checked = False
        self.a_startup.setText(
            i18n.t(STARTUP_LABEL) + ("  ✓" if checked else ""))
        self.refresh_pause_state()

    def warmup(self):
        """启动后预热菜单内部控件/样式（不弹窗），消除首次右键的初始化卡顿。"""
        try:
            self.menu.ensurePolished()
            view = getattr(self.menu, "view", None)
            if view is not None:
                view.ensurePolished()
        except Exception:
            pass

    def remove(self):
        menu_hooks.uninstall()
        if self.tray:
            self.tray.hide()
            self.tray = None

    def notify(self, title, text):
        if self.tray:
            self.tray.showMessage(title, text, QSystemTrayIcon.Information, 3000)
