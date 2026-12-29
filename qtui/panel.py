# -*- coding: utf-8 -*-
"""双击热键弹出的图文面板（PySide6 版，1:1 复刻 图文面板.psb）。

设计稿 540x570 @200%，本文件所有坐标/尺寸/字号均为 ÷2 后的逻辑像素：
    窗口        270x285，圆角 9，底色 #1F1F1F，描边 #323232
    标题        AltPilot，15px（PS 30px ÷2）粗体 #434343，左右各留 12（24@2x）
    标签        图片/文字，12px #9A9AA8
    拖放框/文本框 纯黑 #000，1px #323232，圆角 6，高 60
    标题栏按钮   15x15，填充 #1B1B1B，描边 #323232，圆角 3
    操作按钮     21x21，填充同上，圆角 6，图标 13px
    联系人按钮   高15，宽度按名字自适应（≤7 个中文字），12px 文字
    状态文本     “文字”标签同行右侧，9px 右对齐
    关闭按钮     无底板，白色 X
手打文字 / OCR / 语音识别结果共用同一个文本框；语音状态走文字标签右侧状态条。
所有圆角一律在 paintEvent 里用抗锯齿路径自绘，不用 QSS 圆角压自绘控件，
从根上避免硬边锯齿。
"""
import os
import threading

from PySide6.QtCore import Qt, QObject, Signal, QTimer, QRectF, QRect, QPoint, QEvent, QSize, QUrl
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QKeySequence, QFontMetrics, QFont, QCursor
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout,
    QApplication, QPushButton, QTextEdit, QScrollBar, QStyle,
    QStyleOptionSlider,
)
from qfluentwidgets import SmoothScrollArea, FluentIcon

import clipboard
import i18n
import logger
import ocr
import translate
from . import theme
from .context_menu import handle_undo_redo, localize as localize_context_menu
from .geometry import anchor_bottom_right

# ---- 设计稿常量（逻辑像素）----
WIDTH, HEIGHT, CORNER = 270, 285, 9
MARGIN = 12
BG = "#1f1f1f"
BTN_BG = "#1b1b1b"
BTN_HOVER = "#26262e"
FRAME_BG = "#000000"
LINE = "#323232"
FG = "#f2f2f5"
SUB = "#9a9aa8"
BTN_R = 3             # 标题栏按钮/联系人按钮圆角
ICON_PX = 11          # 15px 按钮内的图标边长
ACTION = 21           # 图片/文字区操作按钮边长（设计稿 42px ÷2）
ACTION_R = 4          # 操作按钮圆角（收紧，避免小控件显得太圆）
ACTION_ICON = 13      # 操作按钮内图标边长
TRANSLATE_W = 34      # 翻译文字按钮宽（高同 ACTION=21，两按钮等宽）

IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")


def _parse_paths(raw):
    """从输入里抽出图片路径。支持列表、多行文本、带引号、分号分隔。"""
    if isinstance(raw, (list, tuple)):
        return [str(p).strip().strip('"').strip("'") for p in raw
                if str(p).strip()]
    out = []
    for line in str(raw or "").replace(";", "\n").splitlines():
        p = line.strip().strip('"').strip("'").strip()
        if p:
            out.append(p)
    return out


class _Sig(QObject):
    say = Signal(str, str, str, bool)   # 消息, 颜色, 区域(text/image), sticky
    voice_state = Signal(str, str, int)
    voice_text = Signal(str, bool, int)
    dispatch = Signal(object)       # 后台线程 -> 主线程执行一个 callable


class _DropFrame(QFrame):
    """图片拖放区：纯黑 3px 圆角框。高亮由 SendPanel 控制。"""

    def __init__(self, on_files, parent=None):
        super().__init__(parent)
        self.setObjectName("imgwrap")
        self.setAcceptDrops(True)
        self._on_files = on_files
        self.setStyleSheet(
            "QFrame#imgwrap{background:#000;border:none;border-radius:4px;}")

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(theme.border_pen("#32323d"))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(theme.border_rect(self), 4, 4)
        p.end()

    def _paths(self, e):
        md = e.mimeData()
        out = []
        if md.hasUrls():
            for u in md.urls():
                p = u.toLocalFile()
                if p:
                    out.append(p)
        return out

    def dragEnterEvent(self, e):
        if self._paths(e):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if self._paths(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = self._paths(e)
        if paths:
            e.acceptProposedAction()
            self._on_files(paths)


class _CapsuleScrollBar(QScrollBar):
    """8px 宽的滚动条：滑块按可用宽度画成胶囊，尺寸与原滑块一致。"""

    def __init__(self, parent=None):
        super().__init__(Qt.Vertical, parent)
        self.setFixedWidth(8)
        self.setAttribute(Qt.WA_Hover, True)

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        r = self.style().subControlRect(
            QStyle.CC_ScrollBar, opt, QStyle.SC_ScrollBarSlider, self)
        if r.isEmpty():
            p.end()
            return
        radius = r.width() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#5a5a68" if self.underMouse() else "#4a4a56"))
        p.drawRoundedRect(r, radius, radius)
        p.end()


class _TextEdit(QTextEdit):
    """面板文本框：右键菜单本地化，Ctrl+Shift+Z 重做。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        # 给自绘 1.5 物理像素边框留出可见区域，避免被 viewport 盖住
        self.setViewportMargins(1, 1, 1, 1)

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(theme.border_pen("#4a4a5a" if self.hasFocus()
                                  else "#32323d"))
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


class IconButton(QPushButton):
    """自绘圆角图标按钮（抗锯齿）。

    标题栏用 15x15/r3；图片/文字区操作按钮用 21x21/r6（设计稿 42px/12px ÷2）。
    flat=True 时不画底板（用于右上角关闭）。
    """

    def __init__(self, icon, color=SUB, parent=None, flat=False,
                 size=15, radius=BTN_R, icon_px=ICON_PX):
        super().__init__(parent)
        self._icon = icon
        self._color = QColor(color)
        self._flat = flat
        self._radius = radius
        self._icon_px = icon_px
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = theme.border_rect(self)
        if not self._flat:
            p.setPen(theme.border_pen(LINE))
            p.setBrush(QColor(BTN_HOVER if self.underMouse() else BTN_BG))
            p.drawRoundedRect(r, self._radius, self._radius)
        if self._icon is not None:
            s = self._icon_px
            rect = QRectF((self.width() - s) / 2, (self.height() - s) / 2, s, s)
            self._icon.render(p, rect, fill=self._color.name())
        p.end()


class TextActionButton(QPushButton):
    """文字操作按钮（翻译用）：高21、圆角6，风格与 IconButton 操作按钮一致。

    12px 文字；两个翻译按钮等宽等高，与右侧发送按钮垂直居中。
    """

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        # 21x21、圆角6，与其他操作按钮长宽圆角完全一致
        self.setFixedSize(ACTION, ACTION)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setText(text)

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = theme.border_rect(self)
        p.setPen(theme.border_pen(LINE))
        p.setBrush(QColor(BTN_HOVER if self.underMouse() else BTN_BG))
        p.drawRoundedRect(r, ACTION_R, ACTION_R)
        p.setPen(QColor(SUB))
        f = QFont(theme.FONT_FAMILY)
        f.setPixelSize(12)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, self.text())
        p.end()


class SendPanel(QWidget):
    def __init__(self, master, cfg, on_close=None):
        super().__init__(None,
                         Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint
                         | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(WIDTH, HEIGHT)

        self.cfg = cfg
        self.on_close = on_close
        # 双击打开时由 main 强制置前并把焦点放进文字框
        self.visible = False
        # 每次打开/关闭递增：后台任务返回时若编号变了，结果直接丢弃
        self._session = 0
        # 每个异步操作独立编号；面板级 watchdog 到时作废旧操作
        self._ocr_token = 0
        self._img_tr_token = 0
        self._translate_token = 0
        self._ocr_running = False
        self._img_tr_running = False
        self.items = []
        self.dnd_ok = True   # Qt 原生拖放，恒可用

        self._sig = _Sig()
        self._sig.say.connect(self._on_say)
        self._sig.voice_state.connect(self._on_voice_state)
        self._sig.voice_text.connect(self._on_voice_text)
        self._sig.dispatch.connect(lambda fn: fn())

        self._build_ui()
        self.setStyleSheet(self._qss())

    def _ui(self, fn):
        """后台线程安全地把 fn 投递到 UI 线程执行。"""
        self._sig.dispatch.emit(fn)

    def _content_stats(self):
        """当前内容规模（只记长度，不记内容，避免日志泄露）。"""
        try:
            text_len = len(self.text_box.toPlainText())
        except Exception:
            text_len = 0
        return text_len, len(self.items)

    def _ui_if(self, session, fn, op="task"):
        """只把属于当前打开会话的结果投递到 UI 线程。

        关闭/再次打开都会递增 _session；旧任务返回时直接丢弃，
        避免“关闭已清空、后台结果又写回隐藏面板”。
        """
        def run():
            if session == self._session and self.visible:
                fn()
            else:
                logger.info(f"panel.stale_drop op={op} session={session} "
                            f"current={self._session} visible={self.visible}")
        self._ui(run)

    def _ui_if_token(self, session, token_attr, token, fn, op="task"):
        """会话 + 操作 token 都匹配才执行；watchdog 作废后结果自动丢弃。"""
        def run():
            if (session == self._session and self.visible
                    and token == getattr(self, token_attr, 0)):
                fn()
            else:
                logger.info(f"panel.stale_drop op={op} session={session} "
                            f"token={token} current={getattr(self, token_attr, 0)}")
        self._ui(run)

    def _ocr_budget(self, mult=1):
        """单次 LLM 操作的总时长：timeout × 步数。

        图片翻译是 OCR + 翻译两步，传 mult=2；普通识图/翻译传 1。
        """
        o = self.cfg.get("ocr", {}) or {}
        try:
            t = float(o.get("timeout") or 18)
        except (TypeError, ValueError):
            t = 18.0
        return max(1.0, t * max(1, mult))

    def _image_tr_buttons(self):
        return tuple(b for b in (
            getattr(self, "img_tr_a", None),
            getattr(self, "img_tr_b", None),
            getattr(self, "img_tr_c", None)) if b is not None)

    def _set_image_actions_enabled(self, on):
        for b in (getattr(self, "ocr_btn", None),) + self._image_tr_buttons():
            if b is not None:
                b.setEnabled(on)

    def _arm_watchdog(self, token_attr, token, session, running_attr,
                      total, kind, area):
        """面板级硬截止：API/DNS/回调都不回来也强制结束。"""
        QTimer.singleShot(
            int((max(1.0, total) + 1.0) * 1000),
            lambda: self._watchdog_fire(
                token_attr, token, session, running_attr, total, kind, area))

    def _watchdog_fire(self, token_attr, token, session, running_attr,
                       total, kind, area):
        if (token != getattr(self, token_attr, 0)
                or session != self._session
                or not self.visible
                or not getattr(self, running_attr, False)):
            return
        setattr(self, running_attr, False)
        setattr(self, token_attr, token + 1)
        logger.warn(f"panel.watchdog kind={kind} session={self._session} "
                    f"timeout={total:g}")
        if kind in ("ocr", "img_tr"):
            self._set_image_actions_enabled(True)
        elif kind == "translate":
            self._translating = False
            for b in self._tr_buttons():
                b.setEnabled(True)
        key = ("识图超时（{seconds} 秒）" if kind in ("ocr", "img_tr")
               else "翻译超时（{seconds} 秒）")
        self._say(i18n.t(key, seconds=f"{total:g}"), theme.ERR_C, area=area)

    # ---------- 全局 QSS ----------

    def _qss(self):
        # 只给文本框/标签用 QSS；圆角按钮一律自绘，避免两套圆角互相裁剪
        return (
            "QTextEdit{background:#000;border:none;border-radius:4px;"
            "color:#f2f2f5;padding:3px;selection-background-color:#3ddc84;"
            "selection-color:#101418;}"
            "QLabel#hint{color:#6a6a78;}"
            "QScrollBar:vertical{background:transparent;width:8px;"
            "margin:2px 1px 2px 0;}"
            "QScrollBar::handle:vertical{background:#4a4a56;border-radius:4px;"
            "min-height:20px;}"
            "QScrollBar::handle:vertical:hover{background:#5a5a68;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{"
            "background:transparent;}"
        )

    # ---------- 圆角底板 ----------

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

    # ---------- 布局 ----------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(MARGIN, MARGIN, MARGIN, MARGIN)
        root.setSpacing(0)
        self._build_title(root)          # 高 15
        root.addSpacing(18)
        self._build_image(root)          # 12 + 6 + 60 + 6 + 21 = 105
        root.addSpacing(18)
        self._build_text(root)           # 12 + 6 + 60 + 6 + 21 = 105
        # 无 stretch：内容精确 285，底边距锚定 12（PSB 546→570 = 24px@2x）
        QApplication.instance().installEventFilter(self)

    def _px_font(self, px, bold=False):
        from PySide6.QtGui import QFont
        f = QFont(theme.FONT_FAMILY)
        f.setPixelSize(px)
        f.setBold(bold)
        return f

    def _build_title(self, root):
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        title = QLabel("AltPilot")
        title.setStyleSheet("color:#434343;")
        title.setFont(self._px_font(15, bold=True))   # PSB：30px 粗体
        title.setFixedHeight(15)
        bar.addWidget(title)
        bar.addStretch(1)

        close_btn = IconButton(FluentIcon.CLOSE, color=SUB, flat=True)
        close_btn.clicked.connect(lambda: self.hide("button"))
        bar.addWidget(close_btn)
        root.addLayout(bar)

    def _section_label(self, text):
        lab = QLabel(text)
        lab.setStyleSheet("color:#9a9aa8;")
        lab.setFixedHeight(12)
        lab.setFont(self._px_font(12))
        return lab

    def _icon_button(self, icon, slot, attr=None, color=SUB):
        # 图片/文字区操作按钮：21x21、圆角 6（设计稿 42px 方块 / 12px 圆角 ÷2）
        b = IconButton(icon, color=color,
                       size=ACTION, radius=ACTION_R, icon_px=ACTION_ICON)
        if slot:
            b.clicked.connect(slot)
        if attr:
            setattr(self, attr, b)
        return b

    def _build_image(self, root):
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(self._section_label(i18n.t("图片")))
        head.addStretch(1)
        self.img_status = QLabel("")
        self.img_status.setStyleSheet("color:#9a9aa8;")
        self.img_status.setFont(self._px_font(9))
        self.img_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.img_status.setMaximumWidth(120)
        self.img_status.setFixedHeight(12)
        head.addWidget(self.img_status)
        root.addLayout(head)
        root.addSpacing(6)          # PSB：标签底 114 → 框顶 126 = 12px@2x

        self.img_wrap = _DropFrame(self._add_paths)
        self.img_wrap.setFixedHeight(60)
        wrap_lay = QVBoxLayout(self.img_wrap)
        wrap_lay.setContentsMargins(1, 1, 1, 1)
        self.img_hint = QLabel(i18n.t("拖入或粘贴图片"))
        self.img_hint.setObjectName("hint")
        self.img_hint.setAlignment(Qt.AlignCenter)
        self.img_hint.setFont(self._px_font(10))
        wrap_lay.addWidget(self.img_hint)
        self.img_scroll = SmoothScrollArea()
        self.img_scroll.setWidgetResizable(True)
        self.img_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 右侧留出滚动条的位置，避免滚动条盖住每行最右边的删除按钮
        self.img_scroll.setViewportMargins(0, 0, 10, 0)
        self.img_scroll.setStyleSheet("background:transparent;border:none;")
        self.img_list = QWidget()
        self.img_list.setStyleSheet("background:transparent;")
        self.img_list_lay = QVBoxLayout(self.img_list)
        self.img_list_lay.setContentsMargins(4, 2, 10, 2)
        self.img_list_lay.setSpacing(2)
        self.img_list_lay.addStretch(1)
        self.img_scroll.setWidget(self.img_list)
        self.img_scroll.hide()
        wrap_lay.addWidget(self.img_scroll)
        root.addWidget(self.img_wrap)
        root.addSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self._icon_button(FluentIcon.PASTE, self.paste_clip_image))
        row.addWidget(self._icon_button(FluentIcon.FOLDER, self.pick_files))
        row.addWidget(self._icon_button(FluentIcon.DELETE, self.clear_images))
        row.addStretch(1)
        self.ocr_btn = self._icon_button(FluentIcon.SEARCH, self.recognize_text)
        row.addWidget(self.ocr_btn)
        # 图片区直接翻译按钮：与文字区同一套 21×21 按钮，顺序 中/あ/A
        self.img_tr_a = TextActionButton(translate.LANG_SHORT["zh"])
        self.img_tr_b = TextActionButton(translate.LANG_SHORT["ja"])
        self.img_tr_c = TextActionButton(translate.LANG_SHORT["en"])
        for btn, code in ((self.img_tr_a, "zh"), (self.img_tr_b, "ja"),
                          (self.img_tr_c, "en")):
            btn._target = code
            btn.clicked.connect(
                lambda _checked=False, b=btn: self._translate_image(b))
            row.addWidget(btn)
        root.addLayout(row)

    def _build_text(self, root):
        # “文字”标签同行右侧放语音识别状态文本（设计稿：右对齐 18px 细体 ÷2 = 9px）
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(self._section_label(i18n.t("文字")))
        head.addStretch(1)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#9a9aa8;")
        self.status.setFont(self._px_font(9))
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status.setMaximumWidth(120)
        self.status.setFixedHeight(12)
        head.addWidget(self.status)
        root.addLayout(head)
        root.addSpacing(6)          # PSB：标签底 360 → 框顶 372 = 12px@2x

        # QTextEdit 的垂直滚动按像素，拖动/滚轮都平滑；QPlainTextEdit
        # 默认按行滚动，滑块会一格一格跳。
        self.text_box = _TextEdit()
        self.text_box.setAcceptRichText(False)
        self.text_box.setFrameShape(QFrame.NoFrame)
        self.text_box.setFixedHeight(60)
        self.text_box.setFont(self._px_font(11))
        self.text_box.setLineWrapMode(QTextEdit.WidgetWidth)
        self.text_box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text_box.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.text_box.setVerticalScrollBar(_CapsuleScrollBar(self.text_box))
        root.addWidget(self.text_box)
        root.addSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self._icon_button(FluentIcon.PASTE, self.paste_text))
        row.addWidget(self._icon_button(FluentIcon.COPY, self.copy_text))
        row.addWidget(self._icon_button(FluentIcon.DELETE, self.clear_text))
        row.addStretch(1)
        # 翻译按钮：中 / あ / A 三个目标语言常显，顺序固定
        self.tr_a = TextActionButton(translate.LANG_SHORT["zh"])
        self.tr_b = TextActionButton(translate.LANG_SHORT["ja"])
        self.tr_c = TextActionButton(translate.LANG_SHORT["en"])
        for btn, code in ((self.tr_a, "zh"), (self.tr_b, "ja"),
                          (self.tr_c, "en")):
            btn._target = code
            btn.clicked.connect(
                lambda _checked=False, b=btn: self._do_translate(b))
            row.addWidget(btn)
        root.addLayout(row)

        self._translating = False

    # ---------------- 显示控制 ----------------

    def _place(self):
        self.adjustSize()
        w, h = self.width(), self.height()
        screen = QApplication.screenAt(self.pos()) or QApplication.primaryScreen()
        mr = int(self.cfg["ui"]["margin_right"])
        mb = int(self.cfg["ui"]["margin_bottom"])
        self.move(anchor_bottom_right(
            screen.geometry(), screen.availableGeometry(), w, h, mr, mb))

    def show_panel(self):
        # 打开就是一个新会话：先作废旧后台任务，再强制清空一次
        text_len, images = self._content_stats()
        self._session += 1
        self._reset_content()
        # visible 立刻置位，main.py 靠它判断本次录音走哪条路
        self.visible = True
        self._place()
        self.show()
        logger.info(f"panel.show session={self._session} "
                    f"text_len={text_len} images={images}")

    def hide(self, reason="manual"):
        text_len, images = self._content_stats()
        self._session += 1
        self.visible = False
        super().hide()
        self._reset_content()      # 关闭即清空：下次打开是干净面板
        logger.info(f"panel.hide session={self._session} reason={reason} "
                    f"text_len={text_len} images={images}")
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass

    def closeEvent(self, e):
        # Alt+F4 / panel.close() 也要走清空，不能绕过 hide()
        text_len, images = self._content_stats()
        self._session += 1
        self.visible = False
        self._reset_content()
        logger.info(f"panel.close_event session={self._session} "
                    f"text_len={text_len} images={images}")
        super().closeEvent(e)

    def _reset_content(self):
        """静默清空图片/文本/状态（关闭和重新打开时都调用，不弹 toast）。

        只清 UI 内容；临时截图文件不在此删除，沿用启动时
        cleanup_temp_images() 统一清理，避免误删用户原图。
        """
        for it in list(self.items):
            try:
                it["row"].setParent(None)
            except Exception:
                pass
        self.items.clear()
        self._refresh_images()
        self.text_box.clear()
        self.status.setText("")
        img_lab = getattr(self, "img_status", None)
        if img_lab is not None:
            img_lab.setText("")
        for timer in (getattr(self, "_status_timers", None) or {}).values():
            timer.stop()
        # 上一个会话的异步操作可能把按钮留在禁用态，打开时统一恢复
        self._translating = False
        self._ocr_running = False
        self._img_tr_running = False
        try:
            for b in self._tr_buttons():
                b.setEnabled(True)
        except Exception:
            pass
        try:
            self._set_image_actions_enabled(True)
        except Exception:
            pass

    def toggle(self):
        self.hide("toggle") if self.visible else self.show_panel()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide("escape")
        else:
            super().keyPressEvent(e)

    def eventFilter(self, obj, e):
        # 面板可见时的 Ctrl+V：
        #   本地图片文件（资源管理器复制的文件列表）→ 加入图片列表；
        #   焦点在文字框且是文本 → 纯文本插入；
        #   位图 → 存成临时图加入列表。
        if (self.visible
                and e.type() == QEvent.KeyPress
                and e.key() == Qt.Key_V
                and e.modifiers() == Qt.ControlModifier):
            md = QApplication.clipboard().mimeData()
            files = []
            if md and md.hasUrls():
                for u in md.urls():
                    p = u.toLocalFile()
                    if not p:
                        continue
                    if os.path.isdir(p) or p.lower().endswith(IMG_EXT):
                        files.append(p)
            if files:
                self._add_paths(files)
                return True
            w = QApplication.focusWidget()
            focus_text = (w is self.text_box
                          or (w is not None and self.text_box.isAncestorOf(w)))
            text = md.text() if md and md.hasText() else ""
            if focus_text and text:
                # 文本本身就是本地图片路径（file:///... 或 C:\...\x.jpg）
                paths = []
                for raw in _parse_paths(text):
                    p = (QUrl(raw).toLocalFile()
                         if raw.lower().startswith("file://") else raw)
                    if p and os.path.isfile(p) and p.lower().endswith(IMG_EXT):
                        paths.append(p)
                if paths:
                    self._add_paths(paths)
                    return True
                self.text_box.insertPlainText(text)
                self.text_box.setFocus()
                return True
            if (md and md.hasImage()) or not focus_text:
                self.on_paste()
                return True
        return False

    # ---------------- 语音结果（main.py 调用，线程安全）----------------

    def set_voice_state(self, text, color=theme.SUB):
        if not self.visible:
            return
        self._sig.voice_state.emit(text, color, self._session)

    def set_voice_text(self, text, copied=True):
        if not self.visible:
            return
        self._sig.voice_text.emit(text, copied, self._session)

    def _on_voice_state(self, text, color, session):
        if session != self._session or not self.visible:
            logger.info(f"panel.stale_drop op=voice_state session={session} "
                        f"current={self._session} visible={self.visible}")
            return
        # 录音状态统一进底部状态条（不再有独立语音区）
        timer = (getattr(self, "_status_timers", None) or {}).get("text")
        if timer is not None:
            timer.stop()
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{color};")

    def _on_voice_text(self, text, copied, session):
        if session != self._session or not self.visible:
            logger.info(f"panel.stale_drop op=voice_text session={session} "
                        f"current={self._session} visible={self.visible}")
            return
        # 识别结果追加进唯一文字框（换行分隔），不覆盖用户正在打的字
        cur = self.text_box.toPlainText().strip()
        merged = (cur + "\n" + text.strip()).strip() if cur else text.strip()
        self.text_box.setPlainText(merged)
        self.text_box.setFocus()
        tip = (i18n.t("已识别并复制") if copied
               else i18n.t("已识别（复制失败）"))
        self._say(tip, theme.OK_C if copied else theme.ERR_C)

    # ---------------- 状态提示 ----------------

    def _say(self, msg, color=theme.SUB, area="text", sticky=False):
        lab = (self.img_status if area == "image"
               and getattr(self, "img_status", None) is not None
               else self.status)
        fm = QFontMetrics(lab.font())
        text = fm.elidedText(str(msg), Qt.ElideRight, 120)
        lab.setText(text)
        lab.setStyleSheet(f"color:{color};")
        self._arm_status_timer(area, text, sticky)

    def _arm_status_timer(self, area, text, sticky):
        """普通提示 5 秒后自动清空；进行中提示由结果替换。"""
        timers = getattr(self, "_status_timers", None)
        if timers is None:
            timers = self._status_timers = {}
        expected = getattr(self, "_status_expected", None)
        if expected is None:
            expected = self._status_expected = {}
        expected[area] = text
        timer = timers.get(area)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(
                lambda a=area: self._clear_status_if_current(a))
            timers[area] = timer
        timer.stop()
        if not text or sticky:
            return
        timer.start(5000)

    def _clear_status_if_current(self, area):
        expected = (getattr(self, "_status_expected", None) or {}).get(area, "")
        lab = (self.img_status if area == "image"
               and getattr(self, "img_status", None) is not None
               else self.status)
        if expected and lab.text() == expected:
            lab.setText("")
            self._status_expected[area] = ""

    def _say_async(self, msg, color=theme.SUB, area="text", sticky=False):
        self._sig.say.emit(msg, color, area, sticky)

    def _on_say(self, msg, color, area="text", sticky=False):
        if not self.visible:
            return
        self._say(msg, color, area, sticky)

    # ---------------- 发送目标 ----------------

    def _refresh_images(self):
        if not self.items:
            self.img_scroll.hide()
            self.img_hint.show()
            return
        self.img_hint.hide()
        self.img_scroll.show()

    def _make_thumb(self, path):
        """PIL 读图缩到 28px，再转 QPixmap。"""
        try:
            from PIL import Image
            from PySide6.QtGui import QImage
            im = Image.open(path)
            im.thumbnail((28, 28))
            im = im.convert("RGBA")
            data = im.tobytes("raw", "RGBA")
            qimg = QImage(data, im.width, im.height,
                          im.width * 4, QImage.Format_RGBA8888).copy()
            return QPixmap.fromImage(qimg)
        except Exception:
            return None

    def add_image(self, path, temp=False, quiet=False):
        path = str(path)
        if any(os.path.normcase(i["path"]) == os.path.normcase(path)
               for i in self.items):
            return False

        row = QFrame()
        row.setStyleSheet("background:transparent;")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)

        photo = self._make_thumb(path)
        if photo is not None:
            thumb = QLabel()
            thumb.setPixmap(photo)
            thumb.setFixedSize(28, 28)
            thumb.setStyleSheet("background:transparent;")
            thumb.setAlignment(Qt.AlignCenter)
            rl.addWidget(thumb)
        else:
            q = QLabel("?")
            q.setFixedSize(28, 28)
            q.setAlignment(Qt.AlignCenter)
            q.setStyleSheet("background:#2e2e38;color:#9a9aa8;border-radius:3px;")
            rl.addWidget(q)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(0)
        n_lab = QLabel(os.path.basename(path)[:24])
        n_lab.setStyleSheet("color:#f2f2f5;")
        n_lab.setFont(self._px_font(10))
        info.addWidget(n_lab)
        try:
            size = os.path.getsize(path)
            if size >= 1024 * 1024:
                extra = f"{size / (1024 * 1024):.1f} MB"
            else:
                extra = f"{size // 1024} KB"
        except Exception:
            extra = i18n.t("读不到大小")
        e_lab = QLabel(extra)
        e_lab.setStyleSheet("color:#9a9aa8;")
        e_lab.setFont(self._px_font(9))
        info.addWidget(e_lab)
        rl.addLayout(info, 1)

        item = {"path": path, "temp": temp, "row": row}
        rm = IconButton(FluentIcon.CLOSE)
        rm.setFixedSize(15, 15)
        rm.clicked.connect(lambda: self.remove_image(item))
        rl.addWidget(rm)

        self.items.append(item)
        self.img_list_lay.insertWidget(self.img_list_lay.count() - 1, row)
        self._refresh_images()
        return True

    def remove_image(self, item):
        # 只从列表移除；临时文件留着，等清理时统一处理
        try:
            item["row"].setParent(None)
        except Exception:
            pass
        if item in self.items:
            self.items.remove(item)
        self._refresh_images()

    def clear_images(self):
        for it in list(self.items):
            try:
                it["row"].setParent(None)
            except Exception:
                pass
        self.items.clear()
        self._refresh_images()

    def _add_paths(self, paths):
        """拖放回调：支持文件夹（不递归）、过滤非图片。"""
        added, skipped = 0, []
        for p in paths:
            p = str(p).strip()
            if not p:
                continue
            if os.path.isdir(p):
                try:
                    for name in sorted(os.listdir(p)):
                        fp = os.path.join(p, name)
                        if os.path.isfile(fp) and name.lower().endswith(IMG_EXT):
                            if self.add_image(fp, quiet=True):
                                added += 1
                except Exception:
                    pass
                continue
            if not os.path.isfile(p):
                continue
            if not p.lower().endswith(IMG_EXT):
                skipped.append(os.path.basename(p))
                continue
            if self.add_image(p, quiet=True):
                added += 1
        if added and skipped:
            self._say(i18n.t("加了 {n} 张，跳过 {m} 个非图片",
                             n=added, m=len(skipped)), theme.OK_C,
                      area="image")
        elif added:
            self._say(i18n.t("加了 {n} 张图", n=added), theme.OK_C,
                      area="image")
        elif skipped:
            self._say(i18n.t("这不是图片：{name}", name=skipped[0]),
                      theme.ERR_C, area="image")
        else:
            self._say(i18n.t("没找到可用的图片"), theme.ERR_C, area="image")

    def on_paste(self):
        """Ctrl+V：先试图片，再试文本路径。"""
        session = self._session

        def work():
            try:
                has_img = clipboard.has_image()
            except Exception:
                has_img = False
            if has_img:
                path = clipboard.save_image()
                if path:
                    temp = clipboard.is_temp_image(path)
                    self._ui_if(session, lambda: self.add_image(path, temp=temp),
                                "paste_image")
                    return
                self._say_async(i18n.t("剪贴板里的图读不出来"), theme.ERR_C, area="image")
                return
            try:
                txt = clipboard.get_text()
            except Exception:
                txt = ""
            cands = [p for p in _parse_paths(txt) if os.path.isfile(p)]
            if cands:
                def apply():
                    n = sum(1 for p in cands if self.add_image(p, quiet=True))
                    self._say(i18n.t("从剪贴板加了 {n} 个文件", n=n),
                              theme.OK_C if n else theme.ERR_C,
                              area="image")
                self._ui_if(session, apply, "paste_files")
                return

        threading.Thread(target=work, daemon=True).start()

    def pick_files(self):
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(
            self, i18n.t("选择图片"), "",
            i18n.t("图片 (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff);;"
                   "所有文件 (*.*)"))
        if not files:
            return
        n = sum(1 for f in files if self.add_image(f, quiet=True))
        self._say(i18n.t("加了 {n} 个文件", n=n),
                  theme.OK_C if n else theme.SUB, area="image")

    def paste_clip_image(self):
        session = self._session

        def work():
            path = clipboard.save_image()
            if not path:
                return
            temp = clipboard.is_temp_image(path)
            self._ui_if(session, lambda: self.add_image(path, temp=temp),
                        "paste_clip_image")

        threading.Thread(target=work, daemon=True).start()

    # ---------------- 文字识别（OCR） ----------------

    def recognize_text(self):
        if not self.items:
            self._say(i18n.t("列表里没有图片，先加一张"), theme.ERR_C, area="image")
            return
        session = self._session
        image_path = self.items[0]["path"]   # 只识别第一张
        self._ocr_token += 1
        token = self._ocr_token
        self._ocr_running = True
        self._set_image_actions_enabled(False)
        self._say(i18n.t("识别中…"), theme.BUSY_C, area="image", sticky=True)
        total = self._ocr_budget()
        self._arm_watchdog("_ocr_token", token, session, "_ocr_running",
                           total, "ocr", "image")

        def work():
            try:
                text = ocr.recognize(image_path, self.cfg)
            except ocr.OCRError as e:
                self._ui_if_token(session, "_ocr_token", token,
                                  lambda: self._ocr_done(token, error=e),
                                  "ocr_error")
                return
            self._ui_if_token(session, "_ocr_token", token,
                              lambda: self._ocr_done(token, text=text),
                              "ocr")

        threading.Thread(target=work, daemon=True).start()

    def _ocr_done(self, token, text=None, error=None):
        if token != self._ocr_token:
            return
        self._ocr_running = False
        self._set_image_actions_enabled(True)
        if error is not None:
            self._say(f"✗ {error}", theme.ERR_C, area="image")
            return
        if not text:
            self._say(i18n.t("图片中没有文字"), theme.BUSY_C, area="image")
            return
        self.text_box.setPlainText(text)
        self.text_box.setFocus()
        try:
            clipboard.set_text(text)
        except Exception:
            pass
        self._say(i18n.t("已识别 {n} 字", n=len(text)), theme.OK_C, area="image")

    # ---------------- 动作 ----------------

    def clear_text(self):
        self.text_box.clear()
        self._say("")

    def paste_text(self):
        """把剪贴板文字追加到文字框末尾。"""
        try:
            t = clipboard.get_text()
        except Exception as e:
            self._say(i18n.t("读剪贴板失败：{e}", e=e), theme.ERR_C)
            return
        if not t:
            return
        cur = self.text_box.toPlainText()
        sep = "" if (not cur or cur.endswith("\n")) else "\n"
        self.text_box.setPlainText(cur + sep + t)
        self.text_box.setFocus()

    def copy_text(self):
        t = self.text_box.toPlainText().strip()
        if not t:
            return
        try:
            clipboard.set_text(t)
        except Exception as e:
            self._say(i18n.t("复制失败：{e}", e=e), theme.ERR_C)

    def _tr_buttons(self):
        return (self.tr_a, self.tr_b, self.tr_c)

    def _translate_image(self, btn):
        """图片直译：OCR 后按目标语言翻译；同语言/无法判断只识别。"""
        target = getattr(btn, "_target", None)
        if not target:
            return
        if not self.items:
            self._say(i18n.t("列表里没有图片，先加一张"), theme.ERR_C, area="image")
            return
        session = self._session
        image_path = self.items[0]["path"]
        self._img_tr_token += 1
        token = self._img_tr_token
        self._img_tr_running = True
        self._set_image_actions_enabled(False)
        self._say(i18n.t("识别中…"), theme.BUSY_C, area="image", sticky=True)
        # OCR + 翻译两步，每步 18 秒；总上限 36 秒，到点强制停止
        total = self._ocr_budget(2)
        self._arm_watchdog("_img_tr_token", token, session,
                           "_img_tr_running", total, "img_tr", "image")

        def work():
            try:
                text = ocr.recognize(image_path, self.cfg)
            except ocr.OCRError as e:
                self._ui_if_token(session, "_img_tr_token", token,
                                  lambda: self._img_tr_done(token, error=e),
                                  "img_tr_error")
                return
            if not text:
                self._ui_if_token(session, "_img_tr_token", token,
                                  lambda: self._img_tr_done(token, empty=True),
                                  "img_tr_empty")
                return
            if token != self._img_tr_token:
                return

            src = translate.detect_language(text)
            if src == target or src == "unknown":
                self._ui_if_token(session, "_img_tr_token", token,
                                  lambda: self._img_tr_done(
                                      token, text=text, translated=False),
                                  "img_tr_ocr")
                return

            self._ui_if_token(
                session, "_img_tr_token", token,
                lambda: self._say(i18n.t("翻译中…"), theme.BUSY_C,
                                  area="image", sticky=True),
                "img_tr_status")
            try:
                result = translate.translate(text, target, self.cfg)
            except translate.TranslateError as e:
                self._ui_if_token(
                    session, "_img_tr_token", token,
                    lambda: self._img_tr_done(
                        token, text=text, translated=False, error=e),
                    "img_tr_translate_error")
                return
            self._ui_if_token(session, "_img_tr_token", token,
                              lambda: self._img_tr_done(
                                  token, text=result, translated=True),
                              "img_tr_translate")

        threading.Thread(target=work, daemon=True).start()

    def _img_tr_done(self, token, text=None, translated=False,
                     error=None, empty=False):
        if token != self._img_tr_token:
            return
        self._img_tr_running = False
        self._set_image_actions_enabled(True)
        if error is not None:
            if text:
                self._set_result(text)
            self._say(f"✗ {error}", theme.ERR_C, area="image")
            return
        if empty:
            self._say(i18n.t("图片中没有文字"), theme.BUSY_C, area="image")
            return
        if not text:
            self._say(i18n.t("图片中没有文字"), theme.BUSY_C, area="image")
            return
        self._set_result(text)
        if translated:
            self._say(i18n.t("✓ 已翻译"), theme.OK_C, area="image")
        else:
            self._say(i18n.t("已识别 {n} 字", n=len(text)),
                      theme.OK_C, area="image")

    def _set_result(self, text):
        self.text_box.setPlainText(text)
        self.text_box.setFocus()
        try:
            clipboard.set_text(text)
        except Exception:
            pass

    def _do_translate(self, btn):
        """点击翻译按钮：后台翻译，译文替换原文（可链式再译）。"""
        target = getattr(btn, "_target", None)
        text = self.text_box.toPlainText().strip()
        if not target:
            return
        if not text:
            self._say(i18n.t("文字框是空的"), theme.ERR_C)
            return
        session = self._session
        self._translate_token += 1
        token = self._translate_token
        self._translating = True
        for b in self._tr_buttons():
            b.setEnabled(False)
        self._say(i18n.t("翻译中…"), theme.BUSY_C, sticky=True)
        total = self._ocr_budget()
        self._arm_watchdog("_translate_token", token, session,
                           "_translating", total, "translate", "text")

        def work():
            try:
                result = translate.translate(text, target, self.cfg)
            except translate.TranslateError as e:
                self._ui_if_token(
                    session, "_translate_token", token,
                    lambda: self._translate_failed(token, e),
                    "translate_error")
                return
            self._ui_if_token(
                session, "_translate_token", token,
                lambda: self._translate_ok(token, result),
                "translate")

        threading.Thread(target=work, daemon=True).start()

    def _translate_ok(self, token, result):
        if token != self._translate_token:
            return
        self._translating = False
        for b in self._tr_buttons():
            b.setEnabled(True)
        self.text_box.setPlainText(result)
        self._say(i18n.t("✓ 已翻译"), theme.OK_C)

    def _translate_failed(self, token, error):
        if token != self._translate_token:
            return
        self._translating = False
        for b in self._tr_buttons():
            b.setEnabled(True)
        self._say(f"✗ {error}", theme.ERR_C)

    def _translate_done(self):
        """翻译结束（成功/失败）收尾：恢复三个按钮。"""
        self._translating = False
        for b in self._tr_buttons():
            b.setEnabled(True)

