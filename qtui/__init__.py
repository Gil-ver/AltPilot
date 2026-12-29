# -*- coding: utf-8 -*-
"""PySide6 + Fluent 界面层。

业务模块（asr/recorder/ocr/...）不依赖本包；main.py 通过 bridge 信号
把后台线程的状态投递到 UI 线程。
"""
