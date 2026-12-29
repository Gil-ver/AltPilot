# -*- coding: utf-8 -*-
"""右下角悬浮状态小窗（PySide6 版）。

尺寸严格按设计稿 录音面板.psb（面板矩形 600x330 偏移 -30，画布裁出中间
540；下列坐标全部 ÷2 为逻辑像素）：
    底板        270x165，圆角 15
    圆形容器    75x75，圆心 (135, 67.5)（PSB 2026-09-18 由 90x90 缩小）
    状态文字    (30,129) 210x12，12px 居中，无底色色块，颜色按状态语义
                （2026-09-19 由 y=123 下移 6px，圆盘不动）
                （待机/结果灰、录音白、识别橙、出错红）
只有一行状态字；录音进度用圆形容器内壁的连续进度环表达，不再显示秒数。

对外接口：
    FloatingWindow(cfg) / set_state(state, detail, progress=None)
                      / show / hide / stop / run / margin_right / margin_bottom
"""
import math

from PySide6.QtCore import Qt, QObject, Signal, QTimer, QPointF, QRectF, QEvent
from PySide6.QtGui import (
    QColor, QPainter, QPainterPath, QPen, QBrush, QFont, QFontMetrics,
)
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import FluentIcon

from . import app_icon, theme
from .geometry import anchor_bottom_right
from .panel import IconButton
import i18n
import logger

# ---- 设计稿坐标（逻辑像素 = PSB ÷ 2）----
WIDTH, HEIGHT, CORNER = 270, 165, 15
CCX, CCY, CR = 135, 67.5, 37.5        # 圆形容器圆心、半径（PSB 2026-09-18：150px@2x）
RING_W = 3                            # 进度环线宽（保持不变）
RING_R = CR - RING_W / 2 - 2.5        # 进度环中线半径（外边缘离圆边线 2.5）
TEXT_X, TEXT_Y, TEXT_W, TEXT_H = 30, 126, 210, 18
TEXT_PX = 12                          # 设计稿 24px ÷ 2
# 文字按 TEXT_W-16 像素截断（15px 字号约 15 个汉字 + …），不设字符数常量

CIRCLE_FILL = QColor("#26262e")
CIRCLE_EDGE = QColor("#34343e")
TRACK_C = QColor("#2e2e38")           # 进度环暗轨
RED_C = QColor("#ff0000")             # 纯红：录音末段/出错/呼吸终点
ORANGE_C = QColor("#f5b942")
GREEN_C = QColor("#3ddc84")
CYAN_C = QColor("#00ffff")            # 准备中转弧
ERR_C = RED_C
IDLE_C = QColor("#5a5a68")
FG_C = QColor("#f2f2f5")
SUB_C = QColor("#9a9aa8")

# 各状态：(麦克风颜色, 文字颜色, 标题/默认文案)
# processing（识别中）麦克风颜色由呼吸动画在 橙↔红 间插值，这里给起始色橙。
STYLE = {
    "idle":       (IDLE_C,   SUB_C,    ""),
    "preparing":  (ORANGE_C, ORANGE_C, "准备中"),
    "recording":  (ORANGE_C, FG_C,     "正在听"),
    "processing": (ORANGE_C, ORANGE_C, "识别中"),
    "done":       (GREEN_C,  GREEN_C,  ""),
    "text":       (IDLE_C,   SUB_C,    ""),
    "error":      (ERR_C,    ERR_C,    ""),
}


def default_text(state):
    """状态的默认文案（按当前界面语言），idle 里带触发键名。"""
    if state == "idle":
        return i18n.t("按住 {key} 说话", key=i18n.t("右 Alt"))
    entry = STYLE.get(state)
    return i18n.t(entry[2]) if entry and entry[2] else ""

# 哪些状态默认带“.”→“..”→“...”省略号动画
DOTS_STATES = ("preparing", "recording", "processing")
DOTS_STEP = 0.4          # 每个点出现间隔（秒）
DOTS_MAX = 3
# 录音剩余多少秒起进度环变红。★用绝对秒数，不按百分比：上限从 10 秒放到
# 180 秒后，按 80% 要等到第 144 秒才变红，等于失去"快到头了"的提示。
RED_REMAIN_S = 10


class _Sig(QObject):
    # state, detail|None, progress|None, hide_after|None, marker|None, dots|None,
    # remain|None（录音剩余秒数）
    state = Signal(str, object, object, object, object, object, object)


class FloatingWindow(QWidget):
    def __init__(self, cfg, on_close=None):
        super().__init__(None,
                         Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint
                         | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(WIDTH, HEIGHT)
        self.setWindowOpacity(0.97)

        ui = cfg["ui"]
        self.margin_right = int(ui["margin_right"])
        self.margin_bottom = int(ui["margin_bottom"])
        self._on_close = on_close

        # 右上角关闭：和图文面板的关闭按钮同尺寸/同位置
        self.close_btn = IconButton(
            FluentIcon.CLOSE, color=SUB_C.name(), parent=self, flat=True)
        self.close_btn.move(WIDTH - 12 - 15, 12)
        self.close_btn.clicked.connect(self._close_clicked)

        self._state = "idle"
        self._detail = default_text("idle")
        self._progress = 0.0          # 录音进度 0..1
        self._remain = None           # 录音剩余秒数（决定进度环何时变红）
        self._spin_angle = 0          # 准备中转弧角度
        self._marker = ""             # 结局符号：✔ / ❌（截断时优先保留）
        self._breath_t = 0.0          # 识别中呼吸相位（秒，2s 一个来回）
        self._dots = False            # 是否播放省略号动画
        self._dots_t = 0.0            # 省略号计时（秒）
        self._dpr = None              # 上次绘制时的设备像素比
        self._rebuilding = False      # 防止重建表面时递归
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)   # ~30fps
        self._anim_timer.timeout.connect(self._tick)

        self._sig = _Sig()
        self._sig.state.connect(self._apply)

    # ---------- 线程安全的外部接口 ----------

    def set_state(self, state, detail=None, hide_after=None, progress=None,
                  marker="", dots=None, remain=None):
        # dots 默认：进行中三态开，其余关；显示识别原文等场景可显式传 False
        if dots is None:
            dots = state in DOTS_STATES and not marker
        self._sig.state.emit(state, detail, progress, hide_after, marker, dots,
                             remain)

    def stop(self):
        QApplication.quit()

    def run(self, on_ready=None):
        if on_ready:
            QTimer.singleShot(200, on_ready)
        QApplication.instance().exec()

    # ---------- 定位 ----------

    def _place(self):
        screen = QApplication.screenAt(self.pos()) or QApplication.primaryScreen()
        self.move(anchor_bottom_right(
            screen.geometry(), screen.availableGeometry(),
            WIDTH, HEIGHT, self.margin_right, self.margin_bottom))

    def showEvent(self, e):
        self._place()
        super().showEvent(e)
        # 无边框窗口被遮挡时可能收不到 expose；显式标记 mapped 并同步重绘，
        # 避免 show() 之后一直显示上一帧（投影切换/DPI 变化后尤其明显）。
        self.setAttribute(Qt.WA_Mapped, True)
        self._check_dpr()
        self.update()
        self.repaint()

    def event(self, e):
        et = e.type()
        if et in (QEvent.Type.ScreenChangeInternal,
                  QEvent.Type.DevicePixelRatioChange):
            QTimer.singleShot(0, self._on_screen_changed)
        return super().event(e)

    def _on_screen_changed(self):
        """显示器/DPI 变化：重新贴边并检查是否需要重建绘制表面。"""
        self._place()
        self._check_dpr()
        self.update()
        self.repaint()

    def _check_dpr(self):
        try:
            dpr = float(self.devicePixelRatioF() or 1.0)
        except Exception:
            return
        old = getattr(self, "_dpr", None)
        if old is None:
            self._dpr = dpr
            return
        if abs(dpr - old) < 0.01:
            return
        self._dpr = dpr
        try:
            logger.info(f"window.dpr_change old={old:g} new={dpr:g}")
        except Exception:
            pass
        QTimer.singleShot(0, self._rebuild_surface)

    def _rebuild_surface(self):
        """强制重建原生窗口，让分层窗口按新 DPI 重新分配 backing store。

        Qt 6.11 在显示器切换后不会自动刷新半透明窗口的表面，表现为
        窗口能显示/隐藏、但内容永远停在切换前的一帧。
        """
        if getattr(self, "_rebuilding", False):
            return
        self._rebuilding = True
        try:
            flags = self.windowFlags()
            self.setWindowFlags(flags)   # 重建原生句柄
            self._place()
            self.show()
            self.update()
            self.repaint()
            try:
                logger.info("window.surface_rebuilt")
            except Exception:
                pass
        except Exception as e:
            try:
                logger.warn(f"window.rebuild_failed err={e!r}")
            except Exception:
                pass
        finally:
            self._rebuilding = False

    # ---------- 状态应用（主线程）----------

    def _apply(self, state, detail, progress, hide_after, marker, dots, remain):
        prev_state = self._state
        prev_dots = self._dots
        # 旧状态的隐藏定时器作废：否则它可能在下一轮录音中途把小窗藏掉
        self._hide_timer.stop()
        self._state = state if state in STYLE else "idle"
        self._remain = None if remain is None else float(remain)
        if progress is not None:
            self._progress = max(0.0, min(1.0, float(progress)))
        if detail is not None:
            self._detail = detail
        self._marker = marker or ""
        self._dots = bool(dots)
        # 刚进入省略号状态时从头开始；同状态连续刷新（如录音进度）不重置
        if self._dots and not prev_dots:
            self._dots_t = 0.0
        if self._state in ("recording", "preparing", "processing"):
            if self._state == "preparing":
                self._spin_angle = 0
            if self._state == "processing":
                self._breath_t = 0.0
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        else:
            self._anim_timer.stop()
            if self._state == "idle":
                self._progress = 0.0
        # ★先 show 再重绘：隐藏状态下 update() 会被 Qt 丢弃，而无边框
        # 半透明窗口（分层窗口）在 show() 时不一定收到 WM_PAINT，必须主动
        # 同步重绘一次，否则会一直显示上一帧。
        self.show()
        self.update()
        self.repaint()
        # WindowStaysOnTopHint 保证可见层级，WA_ShowWithoutActivating
        # 保证不抢当前窗口的输入焦点
        if hide_after:
            self._hide_timer.start(int(hide_after))
        if state != prev_state:
            try:
                logger.info(f"window.state state={self._state} "
                            f"dpr={(self.devicePixelRatioF() or 1.0):g}")
            except Exception:
                pass

    def _close_clicked(self):
        self.hide()
        if self._on_close:
            try:
                self._on_close()
            except Exception:
                pass

    def _dots_count(self):
        # +1e-9 抵消逐帧累加的浮点误差（如 1.2/0.4=2.999…）
        n = int(self._dots_t / DOTS_STEP + 1e-9) % (DOTS_MAX + 1)
        return n

    def _tick(self):
        dt = 33 / 1000.0
        if self._state == "preparing":
            self._spin_angle = (self._spin_angle + 6) % 360
        elif self._state == "processing":
            # 2 秒一个来回：0..1..0 正弦相位
            self._breath_t = (self._breath_t + dt) % 2.0
        if self._dots:
            self._dots_t += dt
        # 同步重绘：分层窗口的 update() 在异常状态下可能不生效
        self.repaint()

    def _breath_color(self):
        """识别中：麦克风在 橙#f5b942 ↔ 红#ff0000 间 2 秒一个来回。"""
        k = (1 - math.cos(math.pi * self._breath_t)) / 2   # 0..1..0
        return QColor(
            int(ORANGE_C.red()   + (RED_C.red()   - ORANGE_C.red())   * k),
            int(ORANGE_C.green() + (RED_C.green() - ORANGE_C.green()) * k),
            int(ORANGE_C.blue()  + (RED_C.blue()  - ORANGE_C.blue())  * k),
        )

    # ---------- 绘制 ----------

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        # 底板（设计稿：30px 圆角 @200% = 15）
        body = QPainterPath()
        h = theme.border_half(self)
        body.addRoundedRect(h, h, WIDTH - 2 * h, HEIGHT - 2 * h,
                            CORNER, CORNER)
        p.setPen(theme.border_pen("#323232"))
        p.setBrush(QBrush(QColor("#1f1f1f")))
        p.drawPath(body)
        p.setClipPath(body)

        mic_c, text_c, _default = STYLE[self._state]
        # 识别中：麦克风橙↔红呼吸（2s 一个来回），其余状态用 STYLE 静态色
        if self._state == "processing":
            mic_c = self._breath_color()

        # 圆形容器
        p.setPen(QPen(CIRCLE_EDGE, 1))
        p.setBrush(QBrush(CIRCLE_FILL))
        p.drawEllipse(QPointF(CCX, CCY), CR, CR)

        # ---- 圆环 ----
        rect = (CCX - RING_R, CCY - RING_R, RING_R * 2, RING_R * 2)
        if self._state == "recording":
            # 暗轨整圈（平头，避免接缝处出现圆头凸起）
            p.setPen(QPen(TRACK_C, RING_W, Qt.SolidLine, Qt.FlatCap))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(CCX, CCY), RING_R, RING_R)
            # 进度弧：12 点顺时针；剩余 ≤RED_REMAIN_S 秒转纯红
            # （2026-09-24：原来按 80% 比例，180 秒上限下要到第 144 秒才变红）
            if self._remain is None:
                hot = self._progress >= 0.8        # 兜底：没传剩余秒数时按比例
            else:
                hot = self._remain <= RED_REMAIN_S
            arc_c = RED_C if hot else ORANGE_C
            pen = QPen(arc_c, RING_W, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            span = max(0.0, min(1.0, self._progress)) * 360 * 16
            if span > 0:
                p.drawArc(*[int(round(v)) for v in rect], 90 * 16, int(round(-span)))
        elif self._state == "preparing":
            # 灰底环 + 青色 1/4 弧旋转
            p.setPen(QPen(TRACK_C, RING_W, Qt.SolidLine, Qt.FlatCap))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(CCX, CCY), RING_R, RING_R)
            pen = QPen(CYAN_C, RING_W, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            start = (90 - self._spin_angle) * 16
            p.drawArc(*[int(round(v)) for v in rect], start, -90 * 16)
        # processing（识别中）不画圆环，只让麦克风呼吸

        # ---- 麦克风：自定义 ICON.svg 外形，按状态色染色 ----
        mic_size = 37              # 随圆盘 90→75 等比缩小（44×75/90）
        # 外形蒙版按尺寸缓存，这里只按当前状态色染色（识别中呼吸变色也不耗性能）。
        # pixmap 与 mic_size 同尺寸，1:1 绘制（左上角 135.5-18.5=117 为整数）。
        # 按当前屏幕 DPR 栅格化（窗口可能在不同分辨率屏间移动，每帧取，缓存命中无开销）
        dpr = self.devicePixelRatioF() or 1.0
        mic_pm = app_icon.pixmap(mic_size, mic_c, dpr)
        p.drawPixmap(QPointF(CCX - mic_size / 2, CCY - mic_size / 2), mic_pm)

        # ---- 单行状态文字：无底色色块，按状态语义色、框宽像素级截断 ----
        text = self._detail or default_text(self._state)
        text = " ".join(str(text).split())   # 换行/多空格压成一行
        f = QFont(theme.FONT_FAMILY)
        f.setPixelSize(TEXT_PX)
        p.setFont(f)
        fm = QFontMetrics(f)
        budget = TEXT_W - 16
        p.setPen(text_c)
        align_v = Qt.AlignVCenter

        if self._dots:
            # 省略号动画：右侧固定预留 3 个点的宽度，整块居中，
            # 基础文字起点与点数无关 → 不会左右跳动
            # 保险：若文案误带结尾省略号，先剥掉，避免和动画点叠成两排
            text = text.rstrip("….")
            dot_w = fm.horizontalAdvance(".")
            gap_w = fm.horizontalAdvance(" ")
            slot_w = gap_w + dot_w * DOTS_MAX
            base = fm.elidedText(text, Qt.ElideRight, max(0, budget - slot_w))
            base_w = fm.horizontalAdvance(base)
            x0 = TEXT_X + (TEXT_W - base_w - slot_w) / 2
            p.drawText(QRectF(x0, TEXT_Y, base_w, TEXT_H),
                       Qt.AlignLeft | align_v, base)
            n = self._dots_count()
            if n > 0:
                p.drawText(QRectF(x0 + base_w + gap_w, TEXT_Y,
                                  dot_w * DOTS_MAX, TEXT_H),
                           Qt.AlignLeft | align_v, "." * n)
        elif self._marker:
            # 结局符号 ✔/❌ 优先保留：只压缩前面的识别原文，再整体居中
            marker = self._marker
            gap = fm.horizontalAdvance(" ")
            mw = fm.horizontalAdvance(marker)
            text = fm.elidedText(text, Qt.ElideRight,
                                 max(0, budget - mw - gap))
            p.drawText(QRectF(TEXT_X, TEXT_Y, TEXT_W, TEXT_H),
                       Qt.AlignHCenter | align_v, text + " " + marker)
        else:
            text = fm.elidedText(text, Qt.ElideRight, budget)
            p.drawText(QRectF(TEXT_X, TEXT_Y, TEXT_W, TEXT_H),
                       Qt.AlignHCenter | align_v, text)
        p.end()


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    theme.init_theme(app)
    w = FloatingWindow({"ui": {"margin_right": 24, "margin_bottom": 24}})
    w.show()
    QTimer.singleShot(700, lambda: w.set_state("recording", "正在听", progress=0.15))
    QTimer.singleShot(1600, lambda: w.set_state("recording", "正在听", progress=0.62))
    QTimer.singleShot(2500, lambda: w.set_state("recording", "正在听", progress=0.92))
    QTimer.singleShot(3400, lambda: w.set_state("processing", "识别中"))
    QTimer.singleShot(5200, lambda: w.set_state(
        "done", "今天天气怎么样，帮我查一下明天要不要带伞出门"))
    QTimer.singleShot(7600, app.quit)
    sys.exit(app.exec())
