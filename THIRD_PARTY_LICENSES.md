# 第三方组件与许可证

AltPilot 本身以 **GPL-3.0** 发布（见 [LICENSE](./LICENSE)）。
发行包中打包了以下第三方组件，各自的许可证如下：

| 组件 | 版本 | 许可证 | 说明 |
|---|---|---|---|
| Python | 3.13 | PSF License | 解释器运行时 |
| PySide6 (Qt for Python) | 6.11.2 | LGPL-3.0 / GPL-3.0 | Qt 运行时以动态库形式随包分发（`bin/`） |
| PySide6-Fluent-Widgets (qfluentwidgets) | 1.11.3 | GPL-3.0 | 界面控件与图标 |
| qframelesswindow | - | GPL-3.0 | 无边框窗口（qfluentwidgets 依赖） |
| requests | 2.33.x | Apache-2.0 | HTTP 请求 |
| pywin32 | 312 | PSF License | 热键 / 托盘 / 开机自启 |
| Pillow | 12.x | MIT-CMU (HPND) | 图片读取、压缩与缩略图 |
| PyInstaller | 6.x | GPL-2.0 with bootloader exception | 仅构建时使用，bootloader 随 exe 分发 |
| FFmpeg | - | LGPL / GPL（取决于构建） | `ffmpeg.exe` 随发行包分发，许可证原文见包内 `ffmpeg-LICENSE.txt` |

## 说明

- 本项目使用了 GPL-3.0 的 PySide6-Fluent-Widgets / qframelesswindow，因此整体以 GPL-3.0 开源发布；完整源码即本仓库。
- 发行包不修改上述第三方组件的许可证文本；各组件版权归其原作者所有。
- 如需替换 FFmpeg 为其他构建，请保留对应许可证文件。
