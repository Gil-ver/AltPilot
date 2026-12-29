# -*- coding: utf-8 -*-
"""窗口右下角锚定几何。

规则（两个面板共用，保证左/右/底三边对齐）：
- 任务栏在底部 → 底边锚工作区底（即任务栏顶部），净空 margin_bottom；
- 任务栏在上/左/右，或该屏没有任务栏（副屏）→ 底边回退锚屏幕物理底；
- 右侧同理：任务栏恰好在右侧时锚任务栏左缘，其余情况锚屏幕物理右缘。

screen.geometry() 是屏幕物理矩形，screen.availableGeometry() 是 Windows
扣除任务栏/应用栏后的工作区；比较两者即可判断任务栏占了哪条边。
"""
from PySide6.QtCore import QPoint


def anchor_bottom_right(geom, avail, w, h, margin_right, margin_bottom):
    """返回窗口左上角 QPoint，使右/底边距参考边缘各 margin_right/margin_bottom。

    geom/avail 为 QRect；w/h 为窗口逻辑像素尺寸。
    """
    # 底部有保留区（任务栏在底）→ 锚工作区底；否则锚屏幕物理底
    bottom_ref = avail.bottom() if avail.bottom() < geom.bottom() else geom.bottom()
    # 右侧有保留区（任务栏在右）→ 锚工作区右；否则锚屏幕物理右
    right_ref = avail.right() if avail.right() < geom.right() else geom.right()

    x = right_ref - w + 1 - margin_right
    y = bottom_ref - h + 1 - margin_bottom
    # 任务栏在左/顶时，不能让窗口被挤出屏幕，用物理边兜底
    return QPoint(max(geom.left(), x), max(geom.top(), y))
