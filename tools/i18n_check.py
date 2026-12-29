# -*- coding: utf-8 -*-
"""校验 i18n 词典完整性（开发用，不随程序打包）。

用法：python tools/i18n_check.py
- 扫描代码里所有界面字符串的调用点，检查 EN / JA 词典是否覆盖；
- 列出词典里「代码中已找不到对应中文串」的条目（可能是废键）。

退出码 0 = 通过，1 = 缺少翻译。
"""
import ast
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import i18n  # noqa: E402

SKIP_DIRS = {"dist", "build", "__pycache__", ".git", "tools"}
# 第一个参数是中文 key 的 i18n API
KEY_ARG = {"t": 0, "mkerr_en": 0, "mkerr": 1}
# 这些本地辅助函数的指定参数也会进 i18n.t（见 qtui/settings.py）
LOCAL_KEY_ARG = {"_label": 0, "_section": 0, "_row": 2,
                 "_group": 1, "_field_row": 1, "_switch_row": 1,
                 "_combo_row": 1, "_action_row": 1, "_control_row": 1,
                 "_Row": 0}
SCAN_ROOTS = ("qtui",)
SCAN_FILES = ("main.py", "asr.py", "ocr.py", "translate.py", "llm_api.py",
              "recorder.py", "hotkey.py", "startup.py", "paths.py",
              "commands.py", "qtui\\settings.py", "qtui\\panel.py",
              "qtui\\tray.py", "qtui\\floating.py")


def iter_files():
    for d, dirs, files in os.walk(ROOT):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        if not os.path.relpath(d, ROOT).startswith(SCAN_ROOTS):
            continue
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(d, f)
    for f in SCAN_FILES:
        p = os.path.join(ROOT, f)
        if os.path.isfile(p):
            yield p


def key_of(node):
    """从调用节点取中文 key（可能是第 1/2 个参数）。"""
    if not isinstance(node, ast.Call):
        return None
    fn = node.func
    name = getattr(fn, "attr", getattr(fn, "id", ""))
    idx = KEY_ARG.get(name)
    if idx is None:
        idx = LOCAL_KEY_ARG.get(name)
    if idx is None or len(node.args) <= idx:
        return None
    arg = node.args[idx]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    return None


def extra_keys(node):
    """_Row 的第二个参数是灰色说明，也会进 i18n.t。"""
    if not isinstance(node, ast.Call):
        return []
    name = getattr(node.func, "attr", getattr(node.func, "id", ""))
    if name != "_Row" or len(node.args) < 2:
        return []
    arg = node.args[1]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return [arg.value] if arg.value else []
    return []


def main():
    used = {}
    dynamic = []
    constants = set()
    for path in iter_files():
        with io.open(path, encoding="utf-8-sig") as f:
            src = f.read()
        rel = os.path.relpath(path, ROOT)
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                constants.add(node.value)
            if isinstance(node, ast.Call):
                key = key_of(node)
                if key:
                    used.setdefault(key, set()).add(rel)
                elif getattr(node.func, "attr", "") in ("t", "mkerr"):
                    dynamic.append((rel, node.lineno))
                for k in extra_keys(node):
                    used.setdefault(k, set()).add(rel)

    missing_en = sorted(k for k in used if k not in i18n.EN)
    missing_ja = sorted(k for k in used if k not in i18n.JA)
    only_en = sorted(set(i18n.EN) - set(i18n.JA))
    only_ja = sorted(set(i18n.JA) - set(i18n.EN))
    # 词典里存在、但代码里找不到同一中文串的条目（常量扫描，宽松判断）
    unused = sorted(k for k in i18n.EN if k not in constants)

    def show(title, items):
        if items:
            print(f"\n{title} ({len(items)})")
            for k in items:
                print("  -", k.replace("\n", "\\n"))

    print(f"keys used: {len(used)}  EN: {len(i18n.EN)}  JA: {len(i18n.JA)}")
    show("missing in EN", missing_en)
    show("missing in JA", missing_ja)
    show("only in EN", only_en)
    show("only in JA", only_ja)
    show("not found in code (maybe stale)", unused)
    if dynamic:
        print(f"\ndynamic keys (skipped): {len(dynamic)}")

    bad = missing_en or missing_ja or only_en or only_ja
    print("\nFAIL" if bad else "\nOK")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
