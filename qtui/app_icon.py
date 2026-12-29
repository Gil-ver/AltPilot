# -*- coding: utf-8 -*-
"""应用图标：加载 界面设计/ICON.svg 的外形，统一染成品牌绿 #3ddc84。

只取 SVG 的 alpha 轮廓（SourceIn 蒙版），不使用其原色；透明背景。
SVG 缺失或渲染失败时回退到手画绿色麦克风，保证托盘/设置窗不崩。
"""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPixmap, QPainter, QColor, QIcon, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer

import paths

GREEN = "#3ddc84"
# 冻结后 SVG 在 _MEIPASS\界面设计\ 下；开发时在项目根 界面设计\
_SVG_PATH = paths.resource_path("界面设计", "ICON.svg")

_renderer = None
_renderer_failed = False
_icon_cache = None
# (size, dpr) -> 白色外形 QPixmap（只保留 SVG 的 alpha 轮廓）
_shape_cache = {}


def _get_renderer():
    global _renderer, _renderer_failed
    if _renderer is None and not _renderer_failed:
        try:
            r = QSvgRenderer(str(_SVG_PATH))
            if r.isValid():
                _renderer = r
            else:
                _renderer_failed = True
        except Exception:
            _renderer_failed = True
    return _renderer


def _render_shape(psize, dpr):
    """把 SVG 外形按比例居中渲染到 psize×psize 透明画布（原色，未染色）。

    psize 已是物理像素（逻辑 size × dpr）；高分屏按物理分辨率栅格化，
    画回逻辑尺寸时边缘细腻，不会出现 4K 上的像素化。
    """
    r = _get_renderer()
    if r is None:
        return _fallback_pixmap(psize, dpr=1.0)
    src = QPixmap(psize, psize)
    src.fill(Qt.transparent)
    p = QPainter(src)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    vb = r.viewBoxF()
    scale = min(psize / vb.width(), psize / vb.height())
    w = vb.width() * scale
    h = vb.height() * scale
    target = QRectF((psize - w) / 2, (psize - h) / 2, w, h)
    r.render(p, target)
    p.end()
    return src


def _shape_pixmap(size, dpr):
    """返回 psize×psize（psize=size*dpr）白色外形（alpha=SVG 轮廓），按 (size,dpr) 缓存。

    画布按物理像素 size*dpr 栅格化。★这里的 pixmap 保持 devicePixelRatio=1：
    它是离屏合成用的物理像素蒙版，若给它设 dpr，后续 drawPixmap(0,0) 会按
    逻辑尺寸只画进左上角 1/(dpr²) 区域。染色只需这张白色蒙版：先铺目标色
    再 DestinationIn。语音面板 30fps 换色直接复用缓存，不重新渲染 SVG。
    """
    key = (size, round(float(dpr), 3))
    if key not in _shape_cache:
        psize = max(1, int(round(size * dpr)))
        src = _render_shape(psize, dpr)
        white = QPixmap(psize, psize)
        white.fill(Qt.transparent)
        p = QPainter(white)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawRect(0, 0, psize, psize)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawPixmap(0, 0, src)
        p.end()
        _shape_cache[key] = white
    return _shape_cache[key]


def _fallback_pixmap(size, color=GREEN, dpr=1.0):
    """SVG 不可用时的手画麦克风（与旧版一致，约占 70%），染成 color。

    size 为逻辑像素；按 dpr 提高物理栅格分辨率。返回物理像素 pixmap
    （devicePixelRatio 保持 1），由调用处按物理像素绘制。
    """
    psize = max(1, int(round(size * dpr)))
    px = QPixmap(psize, psize)
    px.fill(Qt.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = psize / 64.0
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    cap = QPainterPath()
    cap.addRoundedRect(24 * s, 9 * s, 16 * s, 28 * s, 8 * s, 8 * s)
    p.drawPath(cap)
    pen = QPen(QColor(color), 3.4 * s)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(18 * s, 22 * s, 28 * s, 28 * s), 200 * 16, 140 * 16)
    p.drawLine(int(32 * s), int(46 * s), int(32 * s), int(53 * s))
    p.drawLine(int(24 * s), int(53 * s), int(40 * s), int(53 * s))
    p.end()
    # 直接返回给 floating 时按 dpr 标记（物理 psize、逻辑 size）；
    # 当物理蒙版使用时调用方传 dpr=1.0，设了也无影响
    px.setDevicePixelRatio(dpr)
    return px


def pixmap(size, color=GREEN, dpr=1.0):
    """返回物理像素图标：尺寸 (size*dpr)²、透明底、染成 color（只取 SVG 外形）。

    color 可传 QColor 或 "#rrggbb"；语音面板用它按状态色（灰/橙/红/绿）染色。
    dpr 为设备像素比（如 4K@200% 传 2.0）：按 size*dpr 物理像素栅格化，
    高分屏不发虚。★返回 pixmap 的 devicePixelRatio 保持 1，它就是一张物理
    像素图；floating 用 drawPixmap(QPointF, pm) 画到逻辑 size 的位置，
    由 widget 自身的坐标变换把物理像素铺满。
    SVG 不可用时回退到手画麦克风（同样染成 color、按 dpr 渲染）。
    """
    if _get_renderer() is None:
        return _fallback_pixmap(size, color, dpr)

    # 白色外形蒙版按 (size,dpr) 缓存；这里只铺目标色 + DestinationIn，30fps 也很省
    shape = _shape_pixmap(size, dpr)
    psize = max(1, int(round(size * dpr)))
    out = QPixmap(psize, psize)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRect(0, 0, psize, psize)
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.drawPixmap(0, 0, shape)
    p.end()
    # ★最终输出要设 dpr：物理 psize、逻辑 size，floating drawPixmap(QPointF,out)
    # 才能映射到逻辑 size 的圆盘区域（中间蒙版 shape 保持 dpr=1，不能设）
    out.setDevicePixelRatio(dpr)
    return out


def qicon(dpr=1.0):
    """多尺寸 QIcon（任务栏/标题栏缩放都清晰）。

    托盘图标会在多种 DPI 下显示，额外补一组 2x 物理像素的图，高分屏不糊。
    """
    global _icon_cache
    if _icon_cache is None or dpr != getattr(_icon_cache, "_dpr", 1.0):
        ic = QIcon()
        for s in (16, 20, 24, 32, 48, 64):
            ic.addPixmap(pixmap(s))
            # 2x 栅格化版本：逻辑尺寸同为 s，供高 DPI 模式选用
            ic.addPixmap(pixmap(s, dpr=2.0))
        ic._dpr = dpr
        _icon_cache = ic
    return _icon_cache
