# -*- coding: utf-8 -*-
"""界面多语言（简体中文 / 日本語 / English）。

设计：
- 中文原文就是 key，EN/JA 里查表；漏翻直接回退英文、再回退中文原文，
  永远不会出现空字符串或键名。
- 语言设置存 ui.language：auto / zh / ja / en。auto 在启动时按系统
  「显示语言偏好列表」解析（BCP 47 主标签，忽略地区）；zh-Hans、zh-Hant
  都算中文，ja 算日文，其余（de/fr/ar…）一律回退英文。
- init() 必须在创建任何界面组件之前调用；切换语言由「应用」按钮
  保存后自动重启进程生效。

日志文案不走这里：日志统一英文，见各模块 logger.* 调用。
"""
import sys

LANGS = ("auto", "zh", "ja", "en")
_ENDONYM = {"zh": "中文", "ja": "日本語", "en": "English"}

_current = "zh"
_setting = "auto"


# ---------------- 系统语言 ----------------

def pick_language(tags):
    """从 BCP 47 偏好列表里选第一个支持的主语言；都不支持返回 None。"""
    for tag in tags or []:
        if not tag:
            continue
        primary = str(tag).replace("_", "-").split("-")[0].lower()
        if primary in ("zh", "ja", "en"):
            return primary
    return None


def system_language():
    """按系统显示语言返回 zh/ja/en；不支持的语言回退 en。"""
    tags = []
    try:
        from PySide6.QtCore import QLocale
        tags = list(QLocale.system().uiLanguages())
    except Exception:
        tags = []
    if not tags:
        # 无 Qt 时的兜底（例如命令行小工具）
        import locale
        loc = ""
        try:
            loc = locale.getlocale()[0] or ""
        except Exception:
            loc = ""
        tags = [loc] if loc else []
    return pick_language(tags) or "en"


def resolve(setting):
    s = str(setting or "auto").strip().lower()
    return s if s in ("zh", "ja", "en") else system_language()


def init(cfg):
    """按配置初始化当前语言；返回实际语言代码。"""
    global _current, _setting
    ui = (cfg or {}).get("ui", {}) or {}
    _setting = str(ui.get("language", "auto") or "auto").lower()
    if _setting not in LANGS:
        _setting = "auto"
    _current = resolve(_setting)
    return _current


def current():
    return _current


def setting():
    return _setting


def language_options():
    """下拉框内容：[(代码, 显示名)]。auto 跟随界面语言，其余用本族写法。"""
    auto_label = {"zh": "自动", "ja": "自動", "en": "Auto"}.get(_current, "自动")
    return [
        ("auto", auto_label),
        ("zh", _ENDONYM["zh"]),
        ("ja", _ENDONYM["ja"]),
        ("en", _ENDONYM["en"]),
    ]


# ---------------- 翻译 ----------------

def t(src, **fmt):
    """把中文原文翻成当前语言；fmt 用于 {name} 占位符。"""
    if _current == "zh":
        text = src
    else:
        table = _TABLE.get(_current, {})
        if src in table:
            text = table[src]
        elif src in EN:
            text = EN[src]
        else:
            text = src
            try:
                import logger
                logger.warn(f"i18n.missing lang={_current} key={src!r}")
            except Exception:
                pass
    if fmt:
        try:
            return text.format(**fmt)
        except Exception:
            return text
    return text


def mkerr(cls, key, **fmt):
    """构造本地化异常；异常上带 en（英文详情，写日志用）。"""
    e = cls(t(key, **fmt))
    e.key = key
    e.en = mkerr_en(key, **fmt)
    return e


def en_of(exc):
    """异常 -> 英文详情（日志用）。"""
    en = getattr(exc, "en", None)
    if en:
        return en
    try:
        return repr(exc)
    except Exception:
        return "<unprintable error>"


def _en(key, **fmt):
    text = EN.get(key, key)
    if fmt:
        try:
            text = text.format(**fmt)
        except Exception:
            pass
    return text


mkerr_en = _en


# ---------------- 词典 ----------------

EN = {'设置': 'Settings',
 '取消': 'Cancel',
 '确定': 'OK',
 '应用': 'Apply',
 '界面语言': 'Language',
 '录音与热键': 'Recording',
 '其他': 'Misc',
 '设置…': 'Settings…',
 '退出': 'Exit',
 '开机启动': 'Launch at startup',
 '暂停快捷键': 'Pause hotkey',
 '恢复快捷键': 'Resume hotkey',
 '撤销': 'Undo',
 '重做': 'Redo',
 '剪切': 'Cut',
 '复制': 'Copy',
 '粘贴': 'Paste',
 '删除': 'Delete',
 '全选': 'Select All',
 '图片': 'Images',
 '拖入或粘贴图片': 'Drop or paste images',
 '文字': 'Text',
 '已识别并复制': 'Recognized and copied',
 '已识别（复制失败）': 'Recognized (copy failed)',
 '读不到大小': 'Size unknown',
 '加了 {n} 张，跳过 {m} 个非图片': 'Added {n}, skipped {m} non-image file(s)',
 '加了 {n} 张图': 'Added {n} image(s)',
 '加了 {n} 个文件': 'Added {n} file(s)',
 '这不是图片：{name}': 'Not an image: {name}',
 '没找到可用的图片': 'No usable images found',
 '剪贴板里的图读不出来': 'Cannot read the clipboard image',
 '从剪贴板加了 {n} 个文件': 'Added {n} file(s) from the clipboard',
 '选择图片': 'Select images',
 '图片 (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff);;所有文件 (*.*)': 'Images (*.png *.jpg *.jpeg *.gif '
                                                                        '*.bmp *.webp *.tif *.tiff);;All '
                                                                        'files (*.*)',
 '列表里没有图片，先加一张': 'No images in the list; add one first',
 '识别中…': 'Recognizing…',
 '图片中没有文字': 'No text in the image',
 '已识别 {n} 字': 'Recognized {n} characters',
 '读剪贴板失败：{e}': 'Clipboard read failed: {e}',
 '文字框是空的': 'The text box is empty',
 '复制失败：{e}': 'Copy failed: {e}',
 '翻译中…': 'Translating…',
 '✓ 已翻译': '✓ Translated',
 '按住 {key} 说话': 'Hold {key} to talk',
 '准备中': 'Preparing',
 '正在听': 'Listening',
 '正在听 {s}s': 'Listening {s}s',
 '识别中': 'Recognizing',
 '已暂停': 'Paused',
 '今天天气怎么样，帮我查一下明天要不要带伞出门': "What's the weather like? Should I take an umbrella tomorrow?",
 '语音大模型': 'Speech model',
 '接口地址': 'Endpoint',
 'API密钥': 'API key',
 '模型': 'Model',
 '语种（留空自动）': 'Language (auto)',
 '语言大模型（OpenAI 兼容）': 'Language model (OpenAI-compatible)',
 '思考模式（可选）': 'Thinking mode (optional)',
 'JSON 格式错误，或留空': 'Invalid JSON; leave blank instead',
 '思考模式不是有效的 JSON：{text}': 'Invalid thinking-mode JSON: {text}',
 '思考模式必须是 JSON 对象，例如 enable_thinking: false': 'Thinking mode must be a JSON object, e.g. enable_thinking: '
                                              'false',
 '麦克风': 'Microphone',
 '扫描设备中…': 'Scanning devices…',
 '重新扫描': 'Rescan',
 '最长录音（秒）': 'Max recording (s)',
 '最短录音（秒）': 'Min recording (s)',
 '指令最长时长（秒）': 'Max command time (s)',
 '触发键': 'Trigger key',
 '长按判定（毫秒）': 'Hold time (ms)',
 '双击间隔（毫秒）': 'Double-press gap (ms)',
 '语音面板下录音识别完毕自动粘贴': 'Auto-paste recognized text in the voice panel',
 '日志保留（天）': 'Keep logs (days)',
 '打开日志文件夹': 'Open log folder',
 '浏览…': 'Browse…',
 '正在检测 ffmpeg…': 'Detecting ffmpeg…',
 '选择 ffmpeg.exe': 'Select ffmpeg.exe',
 '可执行文件 (ffmpeg.exe);;所有文件 (*.*)': 'Executables (ffmpeg.exe);;All files (*.*)',
 '（未找到 ffmpeg，请在“其他”页设置）': '(ffmpeg not found; set it on the Misc tab)',
 '（未发现麦克风）': '(no microphone found)',
 '✗ 该文件无法运行，不是有效的 ffmpeg': '✗ Cannot run this file; not a valid ffmpeg',
 '✗ 找不到该文件，请重新点"浏览…"选择': '✗ File not found; click "Browse…" again',
 '找到{n}个音频设备': 'Found {n} audio device(s)',
 '打不开：{e}': 'Cannot open: {e}',
 '保存失败：{e}': 'Save failed: {e}',
 '启动录音失败：{e}': 'Failed to start recording: {e}',
 '太短了（{s}s）': 'Too short ({s}s)',
 '内部错误：{e}': 'Internal error: {e}',
 '复制失败': 'Copy failed',
 '右 Alt': 'Right Alt',
 '左 Alt': 'Left Alt',
 '右 Ctrl': 'Right Ctrl',
 '左 Ctrl': 'Left Ctrl',
 '右 Shift': 'Right Shift',
 '左 Shift': 'Left Shift',
 '右 Win': 'Right Win',
 '找不到 ffmpeg.exe，无法压缩音频': 'ffmpeg.exe not found; cannot compress audio',
 '转码失败：{e}': 'Transcoding failed: {e}',
 '转码失败（输出为空）': 'Transcoding failed (empty output)',
 '网络错误：{e}': 'Network error: {e}',
 '我没有听清楚，请再说一遍。': "I didn't catch that. Please say it again.",
 '返回格式异常：{text}': 'Unexpected response format: {text}',
 '没有识别出内容：{text}': 'No speech recognized: {text}',
 '没有配置 API Key': 'API key is not configured',
 '音频文件不存在：{path}': 'Audio file not found: {path}',
 '音频太小': 'Audio file is too short',
 '模型「{model}」的接口结构已弃用：请到 设置 → API 把「模型」改成 {new}，或把「接口类型」换成 openai 兼容': 'The endpoint layout for model '
                                                                       '"{model}" is deprecated: set Model '
                                                                       'to {new} under Settings → API, or '
                                                                       'switch the interface type to '
                                                                       'OpenAI-compatible',
 '三种接口都不通：{last}': 'All three protocols failed: {last}',
 '返回格式异常': 'Unexpected response format',
 '返回内容为空': 'Empty response content',
 '接口限流（429）：请求过于频繁或额度受限，请稍后再试': 'Rate limited (429): too many requests or quota exceeded. Please retry '
                                'later.',
 'API Key 无效或无权限（HTTP {status}）：{msg}': 'Invalid API key or no permission (HTTP {status}): {msg}',
 '模型或接口不存在（HTTP 404）：{msg}': 'Model or endpoint not found (HTTP 404): {msg}',
 'HTTP {status}：{msg}': 'HTTP {status}: {msg}',
 '（request-id {rid}）': ' (request-id {rid})',
 '请求超时': 'Request timed out',
 '识图超时（{seconds} 秒）': 'Image recognition timed out ({seconds} s)',
 '翻译超时（{seconds} 秒）': 'Translation timed out ({seconds} s)',
 '没有配置语言模型 API Key': 'Language model API key is not configured',
 '没有配置接口地址': 'API endpoint is not configured',
 '没有配置模型': 'Model is not configured',
 '模型名称': 'Model name',
 '读不了图片：{e}': 'Cannot read the image: {e}',
 '图片中无文字': 'No text in the image',
 '文本是空的': 'Text is empty',
 '找不到 ffmpeg.exe，请在 设置→其他 中指定 ffmpeg 路径': 'ffmpeg.exe not found; set the ffmpeg path under Settings → Misc',
 '没有在录音': 'Not recording',
 '没有录到声音': 'No sound was recorded',
 '刷新应用列表': 'Refresh app list',
 '已收录 {n} 个应用': '{n} apps found',
 '尚未扫描应用，点右侧刷新': 'No apps indexed yet; click refresh',
 '正在扫描…': 'Scanning…',
 '已打开网址': 'Opened the URL',
 '打开网址失败': 'Failed to open the URL',
 '已搜索 {q}': 'Searched for {q}',
 '搜索失败': 'Search failed',
 '已打开 {name}': 'Opened {name}',
 '打开失败：{name}': 'Failed to open {name}',
 '执行失败': 'Execution failed',
 '恢复内置': 'Use bundled',
 '⚠ 自定义路径无效，已改用内置': '⚠ Custom path is invalid; using the bundled ffmpeg',
 '未设置 ffmpeg（内置文件缺失，请重新安装或点"浏览…"选择）': 'ffmpeg not set (bundled copy missing; reinstall or browse)',
 '录音': 'Recording',
 '语音指令': 'Voice commands',
 '启用语音指令': 'Enable voice commands',
 '热键': 'Hotkeys',
 '界面': 'Interface',
 '日志': 'Logs',
 '短句直接打开软件 / 网址；超过时长只转文字': 'Short phrases open apps/URLs; longer recordings are transcribed, not executed.',
 '应用索引': 'Applications',
 'ffmpeg': 'ffmpeg',
 'FFmpeg': 'FFmpeg',
 '未设置': 'Not set',
 '当前版本': 'Current version'}

JA = {'设置': '設定',
 '取消': 'キャンセル',
 '确定': 'OK',
 '应用': '適用',
 '界面语言': '表示言語',
 '录音与热键': '録音・キー',
 '其他': 'その他',
 '设置…': '設定…',
 '退出': '終了',
 '开机启动': 'スタートアップに登録',
 '暂停快捷键': 'ホットキーを一時停止',
 '恢复快捷键': 'ホットキーを再開',
 '撤销': '元に戻す',
 '重做': 'やり直し',
 '剪切': '切り取り',
 '复制': 'コピー',
 '粘贴': '貼り付け',
 '删除': '削除',
 '全选': 'すべて選択',
 '图片': '画像',
 '拖入或粘贴图片': '画像をドロップまたは貼り付け',
 '文字': 'テキスト',
 '已识别并复制': '認識してコピーしました',
 '已识别（复制失败）': '認識しました（コピー失敗）',
 '读不到大小': 'サイズ不明',
 '加了 {n} 张，跳过 {m} 个非图片': '{n} 件追加、画像以外 {m} 件をスキップ',
 '加了 {n} 张图': '画像を {n} 件追加',
 '加了 {n} 个文件': '{n} 件追加',
 '这不是图片：{name}': '画像ではありません：{name}',
 '没找到可用的图片': '使用できる画像が見つかりません',
 '剪贴板里的图读不出来': 'クリップボードの画像を読み取れません',
 '从剪贴板加了 {n} 个文件': 'クリップボードから {n} 件追加',
 '选择图片': '画像を選択',
 '图片 (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff);;所有文件 (*.*)': '画像 (*.png *.jpg *.jpeg *.gif *.bmp '
                                                                        '*.webp *.tif *.tiff);;すべてのファイル '
                                                                        '(*.*)',
 '列表里没有图片，先加一张': 'リストに画像がありません。先に追加してください',
 '识别中…': '認識中…',
 '图片中没有文字': '画像にテキストがありません',
 '已识别 {n} 字': '{n} 文字を認識しました',
 '读剪贴板失败：{e}': 'クリップボードの読み取りに失敗：{e}',
 '文字框是空的': 'テキスト欄が空です',
 '复制失败：{e}': 'コピーに失敗：{e}',
 '翻译中…': '翻訳中…',
 '✓ 已翻译': '✓ 翻訳しました',
 '按住 {key} 说话': '{key} を押して話す',
 '准备中': '準備中',
 '正在听': '聞き取り中',
 '正在听 {s}s': '聞き取り中 {s}s',
 '识别中': '認識中',
 '已暂停': '一時停止中',
 '今天天气怎么样，帮我查一下明天要不要带伞出门': '今日の天気は？明日傘が必要か調べて',
 '语音大模型': '音声モデル',
 '接口地址': 'エンドポイント',
 'API密钥': 'API キー',
 '模型': 'モデル',
 '语种（留空自动）': '言語（空欄で自動）',
 '语言大模型（OpenAI 兼容）': '言語モデル（OpenAI 互換）',
 '思考模式（可选）': '思考モード（任意）',
 'JSON 格式错误，或留空': 'JSON 形式が不正です。空欄にしてください',
 '思考模式不是有效的 JSON：{text}': '思考モードの JSON が不正です：{text}',
 '思考模式必须是 JSON 对象，例如 enable_thinking: false': '思考モードは JSON オブジェクトで指定してください（例：enable_thinking: false）',
 '麦克风': 'マイク',
 '扫描设备中…': 'デバイスをスキャン中…',
 '重新扫描': '再スキャン',
 '最长录音（秒）': '最長録音（秒）',
 '最短录音（秒）': '最短録音（秒）',
 '指令最长时长（秒）': 'コマンド最長時間（秒）',
 '触发键': 'トリガーキー',
 '长按判定（毫秒）': '長押し時間（ms）',
 '双击间隔（毫秒）': '2 回押し間隔（ms）',
 '语音面板下录音识别完毕自动粘贴': '音声パネルで認識後に自動貼り付け',
 '日志保留（天）': 'ログ保持（日）',
 '打开日志文件夹': 'ログフォルダーを開く',
 '浏览…': '参照…',
 '正在检测 ffmpeg…': 'ffmpeg を検出中…',
 '选择 ffmpeg.exe': 'ffmpeg.exe を選択',
 '可执行文件 (ffmpeg.exe);;所有文件 (*.*)': '実行ファイル (ffmpeg.exe);;すべてのファイル (*.*)',
 '（未找到 ffmpeg，请在“其他”页设置）': '（ffmpeg が見つかりません。「その他」で設定してください）',
 '（未发现麦克风）': '（マイクが見つかりません）',
 '✗ 该文件无法运行，不是有效的 ffmpeg': '✗ このファイルは実行できません。有効な ffmpeg ではありません',
 '✗ 找不到该文件，请重新点"浏览…"选择': '✗ ファイルが見つかりません。「参照…」で再選択してください',
 '找到{n}个音频设备': 'オーディオデバイスを {n} 件検出',
 '打不开：{e}': '開けません：{e}',
 '保存失败：{e}': '保存に失敗：{e}',
 '启动录音失败：{e}': '録音を開始できません：{e}',
 '太短了（{s}s）': '短すぎます（{s}s）',
 '内部错误：{e}': '内部エラー：{e}',
 '复制失败': 'コピー失敗',
 '右 Alt': '右 Alt',
 '左 Alt': '左 Alt',
 '右 Ctrl': '右 Ctrl',
 '左 Ctrl': '左 Ctrl',
 '右 Shift': '右 Shift',
 '左 Shift': '左 Shift',
 '右 Win': '右 Win',
 '找不到 ffmpeg.exe，无法压缩音频': 'ffmpeg.exe が見つからないため音声を圧縮できません',
 '转码失败：{e}': '変換に失敗：{e}',
 '转码失败（输出为空）': '変換に失敗（出力が空）',
 '网络错误：{e}': 'ネットワークエラー：{e}',
 '我没有听清楚，请再说一遍。': '聞き取れませんでした。もう一度話してください。',
 '返回格式异常：{text}': '応答形式が異常です：{text}',
 '没有识别出内容：{text}': '音声を認識できませんでした：{text}',
 '没有配置 API Key': 'API キーが設定されていません',
 '音频文件不存在：{path}': '音声ファイルがありません：{path}',
 '音频太小': '音声が短すぎます',
 '模型「{model}」的接口结构已弃用：请到 设置 → API 把「模型」改成 {new}，或把「接口类型」换成 openai 兼容': 'モデル「{model}」のエンドポイント形式は廃止されました。設定 → '
                                                                       'API で「モデル」を {new} '
                                                                       'に変更するか、「インターフェース種別」を OpenAI '
                                                                       '互換にしてください',
 '三种接口都不通：{last}': '3 つの方式すべて失敗：{last}',
 '返回格式异常': '応答形式が異常です',
 '返回内容为空': '応答が空です',
 '接口限流（429）：请求过于频繁或额度受限，请稍后再试': 'レート制限（429）：リクエスト過多または利用枠の上限です。しばらくしてから再試行してください。',
 'API Key 无效或无权限（HTTP {status}）：{msg}': 'API キーが無効、または権限がありません（HTTP {status}）：{msg}',
 '模型或接口不存在（HTTP 404）：{msg}': 'モデルまたはエンドポイントがありません（HTTP 404）：{msg}',
 'HTTP {status}：{msg}': 'HTTP {status}：{msg}',
 '（request-id {rid}）': '（request-id {rid}）',
 '请求超时': 'リクエストがタイムアウトしました',
 '识图超时（{seconds} 秒）': '画像認識がタイムアウトしました（{seconds} 秒）',
 '翻译超时（{seconds} 秒）': '翻訳がタイムアウトしました（{seconds} 秒）',
 '没有配置语言模型 API Key': '言語モデルの API キーが設定されていません',
 '没有配置接口地址': 'API エンドポイントが設定されていません',
 '没有配置模型': 'モデルが設定されていません',
 '模型名称': 'モデル名',
 '读不了图片：{e}': '画像を読み取れません：{e}',
 '图片中无文字': '画像にテキストがありません',
 '文本是空的': 'テキストが空です',
 '找不到 ffmpeg.exe，请在 设置→其他 中指定 ffmpeg 路径': 'ffmpeg.exe が見つかりません。設定 → その他 でパスを指定してください',
 '没有在录音': '録音中ではありません',
 '没有录到声音': '音声が録音されていません',
 '刷新应用列表': 'アプリ一覧を更新',
 '已收录 {n} 个应用': '{n} 件のアプリを検出',
 '尚未扫描应用，点右侧刷新': '未スキャンです。右の更新を押してください',
 '正在扫描…': 'スキャン中…',
 '已打开网址': 'URL を開きました',
 '打开网址失败': 'URL を開けませんでした',
 '已搜索 {q}': '{q} を検索しました',
 '搜索失败': '検索に失敗しました',
 '已打开 {name}': '{name} を開きました',
 '打开失败：{name}': '{name} を開けませんでした',
 '执行失败': '実行に失敗しました',
 '恢复内置': '内蔵版に戻す',
 '⚠ 自定义路径无效，已改用内置': '⚠ 指定パスが無効なため、内蔵 ffmpeg を使用します',
 '未设置 ffmpeg（内置文件缺失，请重新安装或点"浏览…"选择）': 'ffmpeg 未設定（内蔵ファイルが見つかりません。再インストールするか「参照…」で選択してください）',
 '录音': '録音',
 '语音指令': '音声コマンド',
 '启用语音指令': '音声コマンドを有効化',
 '热键': 'ホットキー',
 '界面': '表示',
 '日志': 'ログ',
 '短句直接打开软件 / 网址；超过时长只转文字': '短い指示でアプリ / URL を開く。上限を超える録音は文字起こしのみ',
 '应用索引': 'アプリ一覧',
 'ffmpeg': 'ffmpeg',
 'FFmpeg': 'FFmpeg',
 '未设置': '未設定',
 '当前版本': '現在のバージョン'}

_TABLE = {"en": EN, "ja": JA}


def _install_stdout_utf8():
    """Windows 下用 python main.py 调试时避免中文输出报编码错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_install_stdout_utf8()
