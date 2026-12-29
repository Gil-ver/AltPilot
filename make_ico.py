# -*- coding: utf-8 -*-
"""把 界面设计/logo.png 转成 Windows 多尺寸 app.ico（供 PyInstaller 用）。

用法：python make_ico.py
输出：项目根 app.ico，含 16/24/32/48/64/128/256 多帧，保留透明通道。
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "界面设计" / "logo.png"
DST = ROOT / "app.ico"
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def main():
    if not SRC.is_file():
        raise SystemExit(f"找不到源图：{SRC}")
    im = Image.open(SRC)
    im.load()
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    im.save(DST, format="ICO", sizes=SIZES)
    print(f"已生成 {DST}（{DST.stat().st_size // 1024} KB）")


if __name__ == "__main__":
    main()
