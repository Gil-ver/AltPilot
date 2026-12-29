"""录音：ffmpeg dshow 抓麦克风，写 16k 单声道 wav。

按下热键 -> start()，松开 -> stop() 向 ffmpeg stdin 送 q，保证 wav 头写完整。
"""
import re
import subprocess
import threading
import time

import i18n
import paths

CREATE_NO_WINDOW = 0x08000000


def _run(args, timeout=15):
    return subprocess.run(
        args,
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
        timeout=timeout,
    )


def list_devices(cfg=None):
    """枚举 dshow 音频输入设备名。找不到 ffmpeg 或执行失败时返回 []。"""
    ffmpeg = paths.resolve_ffmpeg(cfg)
    if not ffmpeg:
        return []
    try:
        proc = _run([
            ffmpeg, "-hide_banner",
            "-list_devices", "true", "-f", "dshow", "-i", "dummy",
        ])
    except Exception:
        return []
    text = proc.stderr.decode("utf-8", errors="replace")
    names = []
    for line in text.splitlines():
        m = re.search(r'"([^"]+)"\s*\(audio\)', line)
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


class Recorder:
    """ffmpeg dshow 录音。

    注意：ffmpeg 启动 dshow 设备要 0.9~1.2 秒，这期间麦克风还没开。
    实测发现「wav 文件被创建」那一刻正是真正开始收音的时刻，
    所以用它当就绪信号：文件出现后才计时、才算录音上限。
    否则每次会白丢约 0.95 秒音频（说话开头被吞）。
    """

    def __init__(self, cfg):
        rec = cfg["record"]
        self.device = rec["device"]
        self.max_seconds = float(rec["max_seconds"])
        self.sample_rate = int(rec["sample_rate"])
        self.ffmpeg = paths.resolve_ffmpeg(cfg)
        self.proc = None
        self.started_at = 0.0        # 真正开始收音的时刻
        self.launched_at = 0.0       # Popen 返回的时刻
        self.ready = threading.Event()
        self._watch = None

    def start(self):
        if self.proc is not None:
            self.abort()
        if not self.ffmpeg:
            raise RuntimeError(
                i18n.t("找不到 ffmpeg.exe，请在 设置→其他 中指定 ffmpeg 路径"))
        paths.ensure_dirs()
        if paths.WAV_PATH.exists():
            try:
                paths.WAV_PATH.unlink()
            except Exception:
                pass

        self.ready.clear()
        self.started_at = 0.0

        # 录音上限从「就绪」开始算，所以给 ffmpeg 的 -t 要把启动耗时加进去，
        # 否则实际只能录到 max_seconds - 1 秒左右。
        limit = self.max_seconds + 3.0
        args = [
            self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "dshow",
            "-audio_buffer_size", "50",
            "-i", f"audio={self.device}",
            "-t", str(limit),
            "-ac", "1",
            "-ar", str(self.sample_rate),
            "-acodec", "pcm_s16le",
            str(paths.WAV_PATH),
        ]
        self.proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
        )
        self.launched_at = time.time()

        self._watch = threading.Thread(target=self._wait_ready, daemon=True)
        self._watch.start()

    def _wait_ready(self):
        """轮询 wav 文件是否出现；出现即代表麦克风真的开始收音了。"""
        deadline = time.time() + 6.0
        while time.time() < deadline:
            if self.proc is None:
                return
            if paths.WAV_PATH.exists():
                self.started_at = time.time()
                self.ready.set()
                return
            if self.proc.poll() is not None:
                # ffmpeg 已经退出（大概是设备打不开），别再等了
                self.ready.set()
                return
            time.sleep(0.01)
        # 超时也放行，免得界面一直卡在"准备中"
        self.started_at = time.time()
        self.ready.set()

    def wait_ready(self, timeout=6.0):
        return self.ready.wait(timeout)

    @property
    def is_ready(self):
        return self.ready.is_set() and self.started_at > 0

    @property
    def elapsed(self):
        """已录到的秒数。还没就绪时返回 0，避免界面上空转计时。"""
        if not self.started_at:
            return 0.0
        return time.time() - self.started_at

    def stop(self):
        """结束录音，返回 (wav路径 或 None, 时长秒, 错误信息)。

        返回的时长按 wav 实际字节数算，不用墙上时间——
        这样界面显示的秒数和真实录到的音频长度一致。
        """
        if self.proc is None:
            return None, 0.0, i18n.t("没有在录音")
        wall = self.elapsed
        stderr = b""
        try:
            if self.proc.poll() is None:
                try:
                    self.proc.stdin.write(b"q")
                    self.proc.stdin.flush()
                except Exception:
                    pass
            try:
                _, stderr = self.proc.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                _, stderr = self.proc.communicate(timeout=3)
        finally:
            self.proc = None
            self.started_at = 0.0
            self.ready.clear()

        err = (stderr or b"").decode("utf-8", errors="replace").strip()
        if not paths.WAV_PATH.exists() or paths.WAV_PATH.stat().st_size < 2048:
            return None, wall, err or i18n.t("没有录到声音")

        # 16bit 单声道，(字节数 - 44 字节 wav 头) / (采样率 * 2)
        size = paths.WAV_PATH.stat().st_size
        real = max(0.0, (size - 44) / float(self.sample_rate * 2))
        return paths.WAV_PATH, real, ""

    def abort(self):
        if self.proc is None:
            return
        try:
            self.proc.kill()
            self.proc.communicate(timeout=3)
        except Exception:
            pass
        self.proc = None
        self.started_at = 0.0
        self.ready.clear()


if __name__ == "__main__":
    print("音频设备：")
    for d in list_devices():
        print("  -", d)

    cfg = paths.load_config()
    if not cfg["record"]["device"]:
        devs = list_devices()
        if devs:
            cfg["record"]["device"] = devs[0]
    print("\n使用设备：", cfg["record"]["device"])

    r = Recorder(cfg)
    t0 = time.time()
    r.start()
    print(f"{time.time() - t0:5.2f}s  ffmpeg 已启动，等麦克风就绪…")
    r.wait_ready()
    print(f"{time.time() - t0:5.2f}s  就绪！现在开始说话，录 3 秒")
    time.sleep(3.0)
    path, dur, err = r.stop()
    print(f"{time.time() - t0:5.2f}s  停止")
    print("结果：", path)
    print(f"实际音频时长 {dur:.2f}s（应该接近 3.00s）", ("err=" + err) if err else "")
