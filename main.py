"""AltPilot 主程序：托盘常驻，按住热键录音 -> 识别 -> 本机指令 / 文字输出。

运行：
    pythonw.exe main.py      （静默）
    python.exe  main.py      （带控制台，调试用）
"""
import ctypes
import os
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtWidgets import QApplication

import asr
import clipboard
import commands
import hotkey
import i18n
import logger
import paths
import recorder
import startup
from qtui import app_icon, theme
from qtui.floating import FloatingWindow
from qtui.tray import TrayIcon

SINGLETON_MUTEX = "Global\\AltPilotSingleton"
_singleton_handle = None   # 必须在整个进程生命周期持有，否则互斥锁会被 GC 释放


class _Bridge(QObject):
    """热键/后台线程 -> Qt UI 线程的信号桥（替代旧 tk root.after）。"""
    toggle_panel = Signal()
    open_settings = Signal()
    start_tick = Signal()


def already_running():
    global _singleton_handle
    try:
        import win32api
        import win32event
        import winerror
        # 句柄存到模块全局：函数返回后也不能被回收，锁才会一直持有到进程退出
        _singleton_handle = win32event.CreateMutex(None, False, SINGLETON_MUTEX)
        return win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
    except Exception:
        return False


def release_singleton():
    """重启前主动释放单实例锁，新进程才能立刻启动。"""
    global _singleton_handle
    if not _singleton_handle:
        return
    try:
        import win32api
        win32api.CloseHandle(_singleton_handle)
    except Exception:
        pass
    _singleton_handle = None


class App:
    def __init__(self):
        paths.ensure_dirs()
        self._first_run = not paths.CONFIG_PATH.exists()
        self.cfg = paths.load_config()
        # 界面语言必须在任何窗口/控件创建之前确定（auto -> 系统显示语言）
        lang = i18n.init(self.cfg)

        # Qt 应用必须最先创建；Qt6 默认 per-monitor DPI aware，200% 原生渲染
        self.app = QApplication.instance() or QApplication(sys.argv)
        self.app.setQuitOnLastWindowClosed(False)   # 常驻托盘，关窗不退出
        # 任务栏分组/图标：不设 AppUserModelID 的话，窗口会被归到 python.exe
        # 的默认组并显示 Python 图标
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "AltPilot.1.0")
        except Exception:
            pass
        self.app.setWindowIcon(app_icon.qicon())
        theme.init_theme(self.app)

        if paths.resolve_ffmpeg(self.cfg):
            if not self.cfg["record"]["device"]:
                devs = recorder.list_devices(self.cfg)
                if devs:
                    self.cfg["record"]["device"] = devs[0]
                    paths.save_config(self.cfg)
        else:
            logger.warn("ffmpeg.not_found hint=\"settings > misc\"")

        self._op_id = 0            # 每次录音一个编号；关闭小窗时作废旧结果
        self._rec_op = 0
        self._busy_op = None
        self._op_lock = threading.Lock()
        self.window = FloatingWindow(self.cfg, on_close=self.cancel_voice)
        self.recorder = None
        self.busy = threading.Lock()
        self.recording = False
        self._timer_job = None
        self.panel = None          # 面板 2，第一次双击时才创建
        self.to_panel = False      # 本次录音的结果是给面板还是执行指令

        # 热键线程 -> UI 线程
        self.bridge = _Bridge()
        self.bridge.toggle_panel.connect(self._toggle_panel)
        self.bridge.open_settings.connect(self._open_settings_ui)
        self.bridge.start_tick.connect(self._tick_timer)

        hk = self.cfg["hotkey"]
        self.watcher = hotkey.HotkeyWatcher(
            hk["key"],
            on_hold_start=self.on_press,
            on_hold_end=self.on_release,
            on_double=self.on_double,
            hold_ms=hk.get("hold_ms", 250),
            double_gap_ms=hk.get("double_gap_ms", 400),
        )
        self.tray = TrayIcon(
            # 悬浮文字只留软件名（原为“AltPilot（按住 右Alt 说话，双击开面板）”，
            # 手势提示改在小窗待机文案里表达，见下方 idle()）
            "AltPilot",
            on_settings=self.open_settings,
            on_exit=self.quit,
            on_startup=self.toggle_startup,
            startup_state=startup.is_enabled,
            on_pause=self.toggle_hotkey_pause,
            paused_state=lambda: self.watcher.paused,
        )

    # ---------- 生命周期 ----------

    def run(self):
        logger.info(f"app.start lang={i18n.current()}")
        # 清掉上次发送失败留下的临时截图（只删 temp\clip_*.png）
        try:
            n = clipboard.cleanup_temp_images()
            if n:
                logger.info(f"temp_images.cleaned count={n}")
        except Exception:
            pass
        # 清理过期的按天日志（保留期在设置里配，默认 30 天）
        try:
            n = logger.cleanup_old()
            if n:
                logger.info(f"logs.cleaned count={n}")
        except Exception:
            pass
        self.tray.start()
        # 预热托盘菜单内部样式，消除首次右键近 1 秒的初始化卡顿
        QTimer.singleShot(500, self.tray.warmup)
        self.watcher.start()
        # 本机指令的应用索引：缺失/过期时后台扫描（不阻塞启动）
        try:
            commands.ensure_apps_async()
        except Exception as e:
            logger.warn(f"apps.refresh_failed err={e!r}")
        self.idle()
        # 首次启动：自动打开设置，默认停在 API 页，让用户先填接口信息
        if self._first_run:
            logger.info("app.first_run")
            QTimer.singleShot(400, self.open_settings)
        self.window.set_state("idle", hide_after=2500)
        self.window.run()
        logger.info("app.exit")

    def _after(self, ms, fn):
        """UI 线程定时器（替代旧 tk root.after）。"""
        QTimer.singleShot(int(ms), fn)

    def quit(self):
        self.watcher.stop()
        if self.recorder:
            self.recorder.abort()
        if self.panel is not None:
            try:
                self.panel.close()
                self.panel.deleteLater()
            except Exception:
                pass
            self.panel = None
        self.tray.remove()
        self.window.stop()

    def restart_app(self):
        """保存后重启自身（切换界面语言用），不弹二次确认。"""
        logger.info("app.restart reason=language_change")
        if getattr(sys, "frozen", False):
            cmd = [sys.executable]
        else:
            cmd = [sys.executable,
                   os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "main.py")]
        self.quit()
        release_singleton()
        flags = 0x00000008 | 0x00000200      # DETACHED | NEW_PROCESS_GROUP
        try:
            subprocess.Popen(cmd, cwd=str(paths.APP_ROOT),
                             creationflags=flags)
        except Exception as e:
            logger.error(f"app.restart_failed err={e!r}")

    def idle(self, detail=None):
        self.window.set_state(
            "idle",
            detail or i18n.t("按住 {key} 说话",
                             key=hotkey.label_of(self.cfg["hotkey"]["key"])))

    @property
    def panel_open(self):
        return bool(self.panel and self.panel.visible)

    # ---------- 面板 2 ----------

    def on_double(self):
        """双击热键：开/关面板。在监听线程里被调用，信号转到 UI 线程执行。"""
        if self.watcher.paused:
            logger.info("hotkey.double ignored=paused")
            return
        logger.info("hotkey.double")
        self.bridge.toggle_panel.emit()

    def toggle_hotkey_pause(self):
        """托盘菜单：临时暂停/恢复热键响应（不写配置，重启即恢复）。"""
        paused = not self.watcher.paused
        if paused and self.recording:
            # 暂停发生在录音中：立即丢弃本次录音，不再走识别/执行流程
            rec, self.recorder = self.recorder, None
            self.recording = False
            if rec is not None:
                try:
                    rec.abort()
                except Exception:
                    pass
            if self.to_panel and self.panel is not None:
                self.panel.set_voice_state(i18n.t("已暂停"), "#9a9aa8")
            else:
                self.window.set_state("idle", i18n.t("已暂停"), hide_after=1200)
        self.watcher.set_paused(paused)
        logger.info(f"hotkey.paused paused={paused}")
        if not paused and self.panel_open:
            self.panel.set_voice_state("", "#9a9aa8")
        self.tray.refresh_pause_state()

    def _toggle_panel(self):
        try:
            if self.panel is None:
                from qtui.panel import SendPanel
                self.panel = SendPanel(None, self.cfg)
                logger.info("panel.create")
            self.panel.toggle()
            if self.panel.visible:
                # 面板开着时小窗让位，避免两个窗口叠在一起
                self.window.hide()
                self._force_foreground(self.panel)
                self.panel.text_box.setFocus()
                logger.info("panel.open")
            else:
                logger.info("panel.close")
        except Exception as e:
            import traceback
            logger.error(f"panel.error err={e!r} trace={traceback.format_exc()}")

    # ---------- 热键回调（在监听线程） ----------

    def on_press(self):
        if self.watcher.paused or self.recording or self.busy.locked():
            return
        self._op_id += 1
        self._rec_op = self._op_id
        try:
            self.recorder = recorder.Recorder(self.cfg)
            self.recorder.start()
        except Exception as e:
            logger.error(f"record.start_failed err={e!r}")
            self.fail(i18n.t("启动录音失败：{e}", e=e))
            self.recorder = None
            return
        self.recording = True
        # 面板开着时，状态显示在面板上；否则用右下角小窗
        self.to_panel = self.panel_open
        logger.info(f"record.start panel_mode={self.to_panel}")
        # ffmpeg 要花约 1 秒才真正打开麦克风，这段先显示"准备中"，
        # 等就绪了再切成"正在听"并开始计时，免得用户对着没开的麦克风说话。
        if self.to_panel:
            self.panel.set_voice_state(i18n.t("准备中") + "…", "#f5b942")
        else:
            # 省略号由小窗动画逐点出现，文案本身不带“…”
            self.window.set_state("preparing", i18n.t("准备中"))
        self.bridge.start_tick.emit()

    def on_release(self):
        if not self.recording:
            return
        self.recording = False
        rec, self.recorder = self.recorder, None
        if rec is None:
            return
        # 暂停时被状态机强制收尾的录音直接丢弃，不再走识别/执行
        if self.watcher.paused:
            try:
                rec.abort()
            except Exception:
                pass
            return
        threading.Thread(
            target=self._finish, args=(rec, self._rec_op), daemon=True).start()

    def _tick_timer(self):
        if not self.recording or self.recorder is None:
            return
        rec = self.recorder

        if not rec.is_ready:
            # 还没就绪，继续等，不计时
            self._after(30, self._tick_timer)
            return

        el = rec.elapsed
        limit = float(self.cfg["record"]["max_seconds"])
        if self.to_panel:
            self.panel.set_voice_state(
                i18n.t("正在听 {s}s", s=f"{el:.1f}"), "#ff5f56")
        else:
            # 小窗：只显示"正在听"，进度交给圆环，不再显示秒数
            # remain 让圆环在"剩余 ≤10 秒"时变红（上限 180 秒后按比例已无意义）
            self.window.set_state(
                "recording", i18n.t("正在听"),
                progress=(el / limit if limit else 0),
                remain=(limit - el))
        if el >= limit:
            self.on_release()
            return
        self._after(100, self._tick_timer)

    # ---------- 主流程 ----------

    def _op_alive(self, op):
        return op == self._op_id

    def cancel_voice(self):
        """关闭语音小窗：中止录音，并作废正在识别/发送的那一次操作。"""
        with self._op_lock:
            self._op_id += 1
            self._rec_op = 0
            if self._busy_op is not None:
                self._busy_op = None
                try:
                    self.busy.release()
                except RuntimeError:
                    pass
        if self.recording:
            rec, self.recorder = self.recorder, None
            self.recording = False
            if rec is not None:
                try:
                    rec.abort()
                except Exception:
                    pass
        self.window.hide()
        logger.info("voice.cancel")

    def _finish(self, rec, op):
        if op != self._op_id:
            rec.abort()
            return
        if not self.busy.acquire(blocking=False):
            rec.abort()
            return
        with self._op_lock:
            if op != self._op_id:
                self.busy.release()
                rec.abort()
                return
            self._busy_op = op
        to_panel = self.to_panel
        try:
            path, dur, err = rec.stop()
            if not self._op_alive(op):
                return
            min_s = float(self.cfg["record"]["min_seconds"])
            if path is None:
                logger.warn("record.no_audio")
                self._oops(to_panel, err or i18n.t("没有录到声音"))
                return
            if dur < min_s:
                logger.info(f"record.too_short duration={dur:.2f} min={min_s}")
                self._oops(to_panel, i18n.t("太短了（{s}s）", s=f"{dur:.1f}"))
                return
            if not self._op_alive(op):
                return

            logger.info(f"record.done duration={dur:.2f} "
                        f"size_kb={path.stat().st_size // 1024}")
            if to_panel:
                self.panel.set_voice_state(i18n.t("识别中") + "…", "#f5b942")
            else:
                # 省略号由小窗动画逐点出现，文案本身不带“…”
                self.window.set_state("processing", i18n.t("识别中"))

            try:
                text, meta = asr.transcribe(path, self.cfg)
            except asr.AsrError as e:
                if not self._op_alive(op):
                    return
                logger.error(f"asr.failed err={i18n.en_of(e)}")
                self._oops(to_panel, str(e))
                return
            if not self._op_alive(op):
                logger.info("asr.discarded reason=op_cancelled")
                return
            logger.info(f"asr.result text={text!r} meta={meta}")

            # ---- 面板模式：只转文字 + 进剪贴板，不执行任何指令 ----
            if to_panel:
                if not self._op_alive(op):
                    return
                copied = True
                try:
                    clipboard.set_text(text)
                except Exception as e:
                    copied = False
                    logger.warn(f"clipboard.copy_failed err={e!r}")
                if not self._op_alive(op):
                    return
                self.panel.set_voice_text(text, copied=copied)
                if not copied:
                    self.panel.set_voice_state(i18n.t("复制失败"), "#ff6b6b")
                return

            # 识别出非空文本即静默复制（方便语音打字粘贴），不弹任何提示；
            # 无论后续判定是不是命令都复制，失败只记日志。
            if text.strip():
                if not self._op_alive(op):
                    return
                try:
                    clipboard.set_text(text)
                except Exception as e:
                    logger.warn(f"clipboard.silent_copy_failed err={e!r}")
                if not self._op_alive(op):
                    return
                # 语音面板（floating）下识别完毕自动 Ctrl+V 到用户当前光标处。
                # 剪贴板刚写入，立即发全局粘贴；失败只记日志，不影响后续执行。
                if self.cfg.get("ui", {}).get("auto_paste_after_record", False):
                    try:
                        clipboard.paste()
                        logger.info("clipboard.auto_paste ok=true")
                    except Exception as e:
                        logger.warn(f"clipboard.auto_paste_failed err={e!r}")

            # ---- 语音指令分流 ----
            # 短录音（≤ 指令最长时长）才当指令执行；长录音必然是语音打字。
            # 「启用语音指令」关掉后，所有录音都只转文字。
            if not self._op_alive(op):
                return
            cmd_enabled = bool(self.cfg["record"].get("command_enabled", True))
            cmd_max = float(self.cfg["record"].get("command_max_seconds", 5) or 0)
            if not cmd_enabled or (cmd_max > 0 and dur > cmd_max):
                logger.info(f"record.text_only duration={dur:.1f} "
                            f"cmd_max={cmd_max:g} enabled={cmd_enabled}")
                self.text_only(text)
                return

            # 这里显示识别原文，不加省略号动画
            self.window.set_state("processing", text, dots=False)
            if not self._op_alive(op):
                return

            # 本机指令：打开软件 / 网址 / 搜索
            try:
                res = commands.handle(text, self.cfg)
            except Exception as e:
                logger.error(f"cmd.error err={e!r}")
                res = {"matched": False, "ok": False, "label": ""}
            if not self._op_alive(op):
                return
            if res.get("ok"):
                logger.info(f"cmd.executed label={res.get('label')!r}")
                self.done(text)
                return
            if res.get("matched"):
                logger.warn(f"cmd.failed label={res.get('label')!r}")
                self.fail(res.get("label") or i18n.t("执行失败"))
                return

            # 没命中任何本机指令：当普通文字处理
            logger.info("cmd.unmatched")
            self.reject(text)
        except Exception as e:
            if self._op_alive(op):
                logger.error(f"flow.error err={e!r}")
                self._oops(to_panel, i18n.t("内部错误：{e}", e=e))
        finally:
            with self._op_lock:
                if self._busy_op == op:
                    self._busy_op = None
                    self.busy.release()

    def _oops(self, to_panel, msg):
        """出错提示：面板开着就显示在面板上，否则用小窗。"""
        if to_panel and self.panel:
            self.panel.set_voice_state(msg[:24], "#ff6b6b")
        else:
            self.fail(msg)

    def done(self, detail):
        # 指令执行成功：绿色文字，无符号
        hold = int(self.cfg["ui"]["done_hold_ms"])
        self.window.set_state("done", detail, hide_after=hold)

    def reject(self, detail):
        # 识别成功但不是指令：灰色文字，无符号
        hold = int(self.cfg["ui"]["done_hold_ms"]) + 900
        self.window.set_state("text", detail, hide_after=hold)

    def text_only(self, detail):
        # 长录音只转文字（语音打字）：灰色文字，无符号
        hold = int(self.cfg["ui"]["done_hold_ms"])
        self.window.set_state("text", detail, hide_after=hold)

    def fail(self, detail):
        # 真出错：纯错误信息，无符号
        hold = int(self.cfg["ui"]["done_hold_ms"]) + 900
        self.window.set_state("error", detail, hide_after=hold)

    # ---------- 托盘菜单 ----------

    def open_settings(self):
        # 托盘回调在 Qt 主线程，直接打开即可（保留信号方式以兼容任意线程调用）
        self.bridge.open_settings.emit()

    def _open_settings_ui(self):
        # 托盘 Action 触发时菜单仍占着前台；本程序没有普通主窗口（只有托盘 +
        # Qt.Tool 小窗），立即 show() 的窗口第一次会被 Windows 拒绝置前。
        # 短延迟等菜单关闭后再显示，并用 AttachThreadInput 强制抢到前台。
        # 设置窗构造已无 ffmpeg 阻塞（麦克风异步扫描），80ms 足够且体感快。
        def _open():
            try:
                w = getattr(self, "_settings", None)
                if w is None:
                    from qtui.settings import SettingsWindow
                    w = SettingsWindow(None, self.cfg, on_saved=self._reload,
                                       on_restart=self.restart_app)
                    self._settings = w      # 单例复用，重复点击不叠窗
                w.show()
                w.raise_()
                w.activateWindow()
                self._force_foreground(w)
            except Exception as e:
                logger.error(f"settings.open_failed err={e!r}")

        QTimer.singleShot(80, _open)

    @staticmethod
    def _force_foreground(widget):
        """绕过 Windows 前台锁：把当前前台线程的输入队列附加到本线程再置前。"""
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            u.GetForegroundWindow.restype = wintypes.HWND
            u.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            u.GetWindowThreadProcessId.restype = wintypes.DWORD
            u.AttachThreadInput.argtypes = [
                wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
            u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            u.BringWindowToTop.argtypes = [wintypes.HWND]
            u.SetForegroundWindow.argtypes = [wintypes.HWND]
            hwnd = int(widget.winId())
            fg = u.GetForegroundWindow()
            pid = wintypes.DWORD()
            fg_tid = u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            cur_tid = k.GetCurrentThreadId()
            attached = fg_tid != cur_tid and bool(
                u.AttachThreadInput(fg_tid, cur_tid, True))
            u.ShowWindow(hwnd, 9)          # SW_RESTORE
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            if attached:
                u.AttachThreadInput(fg_tid, cur_tid, False)
        except Exception:
            pass

    def _reload(self, cfg):
        hk = cfg["hotkey"]
        self.watcher.set_key(hk["key"])
        self.watcher.set_timing(hk.get("hold_ms"), hk.get("double_gap_ms"))
        self.window.margin_right = int(cfg["ui"]["margin_right"])
        self.window.margin_bottom = int(cfg["ui"]["margin_bottom"])
        # 面板里缓存了热键名和目标群名，配置变了就重建
        if self.panel is not None:
            try:
                self.panel.close()
                self.panel.deleteLater()
            except Exception:
                pass
            self.panel = None
        logger.info("config.reloaded")
        self.idle()
        self.window.set_state("idle", hide_after=2000)

    def open_logs(self):
        try:
            os.startfile(str(paths.LOG_DIR))
        except Exception as e:
            logger.error(f"logs.open_failed err={e!r}")

    def toggle_startup(self):
        # 只切注册表；勾选态由托盘菜单 aboutToShow -> _refresh_check 按真实状态刷新，
        # 不再在语音小窗弹“已开启/已关闭”
        ok, msg = startup.toggle()
        if ok:
            logger.info(f"startup.toggle ok=true msg={msg}")
        else:
            logger.error(f"startup.toggle_failed msg={msg}")

def main():
    # 多开静默：已有实例时直接退出，不弹窗、不叠第二个进程
    if already_running():
        return 0
    App().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
