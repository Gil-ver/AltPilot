<p align="center">
  <img src="images/logo.png" width="72" alt="AltPilot">
</p>

<h1 align="center">AltPilot</h1>

> Windows 语音输入 + 图文小工具：按住右 Alt 说话就变成文字，双击右 Alt 打开图文面板，截图 OCR、图片翻译、文字翻译都在这里。
[![License: GPL v3](https://img.shields.io/badge/%E8%AE%B8%E5%8F%AF%E8%AF%81-GPLv3-green.svg)](./LICENSE)
[![Platform](https://img.shields.io/badge/Windows-x64-0078D4)](https://github.com/Gil-ver/AltPilot/releases)
[![Python](https://img.shields.io/badge/Python-3.13-3776AB)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/PySide6-6.11-41CD52)](https://doc.qt.io/qtforpython-6/)

免安装的 Windows 托盘小工具：录音、语音识别、图片文字识别、翻译、打开本机软件/网址/搜索，都在本地完成。模型接口只填地址、Key、模型名，可使用任意 OpenAI 兼容服务；配置和 Key 只保存在本机的 `data\config.json`，不会上传。

---

## 功能

- **按住右 Alt 说话**：右下角悬浮窗依次显示「准备中 → 正在听 → 识别结果」，识别完成的文字自动复制到剪贴板（可在设置里开启“识别完毕自动粘贴”）。
- **双击右 Alt 打开图文面板**：
  - 文字区：手打、粘贴或语音识别结果，含翻译按钮（中 / あ / A）；
  - 图片区：支持拖放、`Ctrl+V` 粘截图、选择文件；放大镜按钮做 **OCR**（识别第一张图里的文字）；
  - 图片直译：**中 / あ / A** 三个按钮，先 OCR 再翻译；源语言与目标语言相同（或无法判断）时只识别、不翻译；
  - 图片文字和译文会填进文字框并复制到剪贴板。
- **本机指令**：短句（默认 5 秒以内）会自动尝试当成指令：打开已安装的软件、打开网址、搜索；没命中就按普通文字处理。超过 5 秒的录音只做语音打字。
- **应用索引**：设置里可扫描电脑已安装的应用（开始菜单 / UWP / 注册表），用于“打开 XX”的本地匹配；全部本地完成，不依赖在线指令服务。
- **语音大模型自动识别协议**：只填接口地址、Key、模型，底层自动在千问原生 / OpenAI 转写 / OpenAI Chat 音频三种规范中选择。
- **任意 OpenAI 兼容语言模型**：OCR 与翻译共用一套 `接口地址 + Key + 模型`，请求体只发 `model + messages`；需要关闭模型思考模式时，可在「思考模式（可选）」里自己填对应厂商的 JSON 参数，留空则不发任何附加参数。
- **中 / 英 / 日界面**：自动跟随系统，也可在设置里手动切换。
- **便携**：解压即用，数据写在 exe 同级的 `data\`，不写注册表、不装服务；重复启动不会多开。

---

## 截图

**长按 Alt · 语音输入**（准备中 → 正在听 → 识别结果）

<img src="images/long-press.png" width="840" alt="长按 Alt 语音输入">

**双击 Alt · 图文面板**（截图 OCR · 图片翻译 · 文字翻译 · 语音转文字）

<img src="images/panel.png" width="290" alt="图文面板">

---

## 下载与安装

1. 打开 [Releases](../../releases)，下载最新的 `AltPilot-v*-win64.zip`；
2. 解压到任意目录（路径建议不含中文以外的特殊字符），里面包含 `AltPilot.exe`、`bin\`、`ffmpeg.exe`；
3. 双击 `AltPilot.exe`。首次启动会自动打开设置并停在 **API** 页，填入下面两组模型信息后点 ✓ 保存即可。

不需要安装 Python 或 ffmpeg（发行包已内置）。

---

## 首次配置

### 1. 语音大模型

| 字段 | 说明 |
|---|---|
| 接口地址 | 兼容服务的 base_url，例如 `https://…/v1`（填到版本层即可，程序会按协议自动拼路径） |
| API 密钥 | 该服务的 Key |
| 模型 | 语音识别模型名，例如 `qwen-audio-3.1-asr-flash` 或其他兼容模型 |
| 语种（留空自动） | 留空让模型自动判断，或填 `zh` 等 |

底层支持三种协议并自动尝试：千问原生多模态接口、OpenAI 兼容 `/audio/transcriptions`、OpenAI 兼容 `/chat/completions` + `input_audio`。一般无需手动选择协议。

### 2. 语言大模型（OpenAI 兼容）

用于 **图片 OCR**、**图片翻译** 和 **文字翻译**，共用一组配置：

| 字段 | 说明 |
|---|---|
| 接口地址 | OpenAI 兼容接口的 base_url，例如 `https://…/v1` |
| API 密钥 | 该服务的 Key |
| 模型 | **必须支持图片输入**（OCR 要读图）；只做文字翻译也需要同一接口 |
| 思考模式（可选） | 留空 = 请求只发 `model + messages`；需要强制关闭/开启思考时填对应厂商的 JSON，例如 `{"enable_thinking": false}` |

- 请求只发最小标准字段 `model + messages`，不附加任何厂商私有参数；
- 识图 / 翻译单次超时默认 **18 秒**（每次运行有硬截止，不会无限等待）；
- 语音识别等待上限默认 **60 秒**；
- 思考模式留空时不会因多传字段被接口拒绝。

---

## 使用说明

### 手势

| 操作 | 效果 |
|---|---|
| **按住**右 Alt（超过 0.25 秒） | 开始录音；松开后识别，结果复制到剪贴板（可选自动粘贴） |
| **双击**右 Alt | 打开 / 关闭图文面板 |
| 面板打开时按住右 Alt | 只做语音转文字：结果填进面板文字框并复制，不执行任何指令 |
| 单击右 Alt | 不触发任何操作（防误触） |

热键、长按判定、双击间隔都可以在 **设置 → 录音与热键** 里修改。

> 按住后会先显示 **「准备中」**（约 1 秒，等 ffmpeg 打开麦克风），变成 **「正在听」** 再开口，就不会吞字。

### 图文面板

- 文字区直接输入或粘贴；右侧 **中 / あ / A** 按钮把文字翻译成对应语言。
- 图片可以：
  1. 拖文件/文件夹进图片区；
  2. 截图后直接 `Ctrl+V`；
  3. 复制图片文件路径（或 `file://` 路径）后 `Ctrl+V`；
  4. 点面板上的“粘贴剪贴板图片 / 选择文件”按钮。
- 图片区放大镜 = OCR；**中 / あ / A** = OCR 后翻译（同语言或无法判断时只识别）。
- 每个操作都有超时看门狗，出口慢了也会自动强制结束，不会卡在“识别中”。

### 本机指令（短句）

- “打开计算器”、“打开 Photoshop”（按名称/别名匹配，应用列表来自本机扫描）；
- “搜索 xxx”、“百度一下 xxx”；
- 直接说网址/域名，例如 `github.com`、`bilibili.com`。

命中后小窗显示绿色结果；没命中就按普通文字显示（文字已在识别完成时复制/粘贴）。

---

## 设置说明

- **API**：语音大模型、语言大模型（见上）。
- **录音与热键**：麦克风选择（异步扫描）、最长/最短录音、启用语音指令、指令最长时长、应用索引刷新、触发键、长按判定、双击间隔。
- **其他**：界面语言（自动/中文/日本語/English）、日志保留天数、打开日志文件夹、ffmpeg 路径（可留空使用内置）。
- 底部 ✓ 保存，✕ 或右上角 × 或 `Esc` 不保存关闭。
- 所有配置保存在 `data\config.json`；日志在 `data\logs\YYYY-MM-DD.log`（按天，自动清理）。

---

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 首次打开没有配置，点确定没反应 | 首次启动会自动打开设置并停在 API 页，填好接口地址、Key、模型后再点 ✓ |
| 提示“没有录到声音” / 录不到音 | 麦克风设备名不对。打开 **设置 → 录音与热键 → 麦克风**，点刷新重新选择当前电脑的麦克风，保存 |
| 从别的电脑复制了 `data` 后录不到音 | 同上，`record.device` 是每台机器的设备名，重新选一次麦克风 |
| OCR 报“返回格式异常”或 400 | 所选模型不支持图片输入，换一个支持视觉的模型；或检查接口地址是否填到 base_url |
| 提示“识图超时（18 秒）”/“翻译超时（18 秒）” | 模型响应太慢；换更快的模型，或改用默认不思考的模型 |
| 双击没有打开面板 | 两次按键间隔太短/第一次按太久；可在设置里调大双击间隔或长按判定 |
| 说了短句打开了意料之外的软件 | 应用索引按名称模糊匹配；在设置里刷新应用索引，或说完整软件名 |
| 想看详细过程 | 托盘右键 → 打开日志文件夹 |

---

## 从源码运行 / 构建

**环境**：Windows 10/11 x64，Python 3.13（建议带 `PySide6-Fluent-Widgets` 等依赖的虚拟环境）。

```powershell
pip install -r requirements.txt
python main.py            # 开发运行（带控制台）
```

打包（onedir，无需安装版）：

```powershell
# 需要先准备 ffmpeg.exe（放到项目根或 PATH，或用环境变量指定）
$env:ALTPILOT_PY = "C:\path\to\python.exe"       # 可选：指定已装依赖的 Python
$env:ALTPILOT_FFMPEG = "C:\path\to\ffmpeg.exe"   # 可选：指定要内置的 ffmpeg
powershell -ExecutionPolicy Bypass -File build.ps1
```

产物在 `dist\AltPilot\`（包含 `AltPilot.exe`、`bin\`、`ffmpeg.exe`、`ffmpeg-LICENSE.txt`）。把整个文件夹压成 zip 即为发行包。

> 直接运行 exe 时，数据目录是 exe 同级的 `data\`；从源码运行时，数据目录是项目根的 `data\`。

---

## 目录结构

```
AltPilot/
├─ main.py            主程序：托盘、热键、状态机、录音→识别→指令流程
├─ paths.py           路径、配置默认值、旧配置迁移
├─ recorder.py        ffmpeg dshow 录音
├─ asr.py             语音识别（自动识别三种协议）
├─ llm_api.py         OpenAI 兼容 Chat Completions 公共层（最小请求、硬超时）
├─ ocr.py             图片 OCR
├─ translate.py       语言检测 + 文本/图片翻译
├─ commands.py        本机指令（打开软件 / 网址 / 搜索）+ 应用扫描
├─ clipboard.py       剪贴板与截图
├─ hotkey.py          全局热键（长按 / 双击）
├─ startup.py         开机自启快捷方式
├─ i18n.py            中 / 英 / 日文案
├─ logger.py          按天日志
├─ qtui/              PySide6 界面（悬浮窗、图文面板、设置窗、托盘、主题）
├─ tools/i18n_check.py  文案完整性检查
├─ 界面设计/          ICON.svg（麦克风图标）+ logo.png
├─ images/            README 截图与图标
├─ build.ps1          PyInstaller 一键打包
├─ AltPilot.spec      打包配置
├─ requirements.txt
├─ LICENSE / THIRD_PARTY_LICENSES.md
```

---

## 许可证

本项目以 **GPL-3.0** 开源，详见 [LICENSE](./LICENSE)。
第三方组件及许可证见 [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md)。
