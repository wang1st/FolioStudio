"""Local environment preparation. Only the GUI thread saves selected paths."""

from __future__ import annotations

import threading

from PySide6.QtCore import (
    QObject,
    QRunnable,
    QThreadPool,
    Signal,
    Slot,
    Qt,
    QEventLoop,
    QTimer,
)
from PySide6.QtWidgets import QDialog, QMessageBox, QProgressBar

from .design import button, layout, text, ACCENT, MUTE
from .discover import discover
from .installer import install_runtime, verify_runtime
from .model_install import install_models, MODEL_SIZES

PROGRAMS = {"python", "qa_python", "ffmpeg"}
KEYS = PROGRAMS | {"model", "asr_model", "hf_home"}
LABELS = {
    "python": "语音合成",
    "qa_python": "语音质检",
    "ffmpeg": "MP3 编码",
    "model": "VoxCPM2",
    "asr_model": "Whisper large-v3",
}


def snapshot(prefs):
    return {key: prefs.get(key, "") for key in KEYS}


def install_summary(home, needed, replaced):
    lines = ["将准备 " + "、".join(v for k, v in LABELS.items() if k in needed)]
    programs = needed & PROGRAMS
    if programs:
        size = "数十 MB"
        if "python" in programs:
            size = "数百 MB 至数 GB，取决于显卡及缓存"
        elif "qa_python" in programs:
            size = "数百 MB"
        lines.append(
            "运行工具约需下载 " + size + "。按需访问 PyPI、PyTorch 和 GitHub。"
        )
    weights = sum(MODEL_SIZES[k] for k in needed & MODEL_SIZES.keys())
    if weights:
        lines.append(
            f"从 Hugging Face 下载模型，完整文件约 {weights / 1e9:.2f} GB，支持续传。"
        )
    lines.append(
        f"\n保存位置\n{home / 'runtime'}\n\n使用独立环境，保留原文件和系统设置。"
    )
    if replaced:
        lines.append(
            "安装成功后切换以下设置\n" + "、".join(LABELS[k] for k in sorted(replaced))
        )
    lines.append("关闭设置页后仍会继续安装，可随时回来停止。")
    return "\n".join(lines)


def prepare(home, prefs, mode, needed, progress, cancelled, verified=None):
    """No mutation of the project or settings from the worker."""
    installed = {}
    if mode == "install":
        if needed & PROGRAMS:
            installed.update(
                install_runtime(home, needed & PROGRAMS, progress, cancelled)
            )
        if not cancelled() and needed & MODEL_SIZES.keys():
            installed.update(
                install_models(home, needed & MODEL_SIZES.keys(), progress, cancelled)
            )
    if cancelled():
        raise InterruptedError
    report = discover(home, {**prefs, **installed})
    changes = report["updates"]
    changes.update(installed)
    merged = {**prefs, **changes}
    missing = report["missing"]
    # Static inspection cannot always see packages supplied via .pth files.
    # A user-selected interpreter may still work. Check it on explicit use.
    if mode == "verify" and not (missing.keys() - PROGRAMS):
        if verified != merged or missing:
            failures = verify_runtime(home, merged, progress, cancelled)
            for key in PROGRAMS:
                if key in failures:
                    missing[key] = failures[key]
                else:
                    missing.pop(key, None)
                    report["suggestions"].pop(key, None)
    if cancelled():
        raise InterruptedError
    return report


class Signals(QObject):
    progress = Signal(str)
    finished = Signal(object, str)


class Work(QRunnable):
    def __init__(self, *args):
        super().__init__()
        self.events = Signals()
        self.stopped = threading.Event()
        self.args = args

    def run(self):
        try:
            home, prefs, mode, needed, verified = self.args
            report = prepare(
                home,
                prefs,
                mode,
                needed,
                self.events.progress.emit,
                self.stopped.is_set,
                verified,
            )
            self.events.finished.emit(report, "")
        except InterruptedError:
            self.events.finished.emit(None, "操作已停止，可重新检测或重试。")
        except Exception as exc:
            self.events.finished.emit(None, str(exc) or "准备失败，请重新检测。")


class Environment(QObject):
    """One operation per workspace. Downloads can outlive the settings window."""

    changed = Signal()
    finished = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.lib = window.lib
        self.busy = window.production_active
        self.report = None
        self.mode = self.message = self.error = ""
        self.verified = self.job = None

    @property
    def ready(self):
        return bool(self.report and not self.report["missing"] and not self.error)

    def start(self, mode="scan", needed=None):
        if self.job or self.busy():
            return False
        if mode != "verify":
            self.verified = None
        self.mode = mode
        self.error = ""
        self.message = {
            "scan": "正在识别本机环境…",
            "install": "正在准备安装…",
            "verify": "正在检查制作环境…",
        }[mode]
        self.before = snapshot(self.lib.prefs)
        self.job = Work(self.lib.home, self.before, mode, needed, self.verified)
        self.job.events.progress.connect(self.progress)
        self.job.events.finished.connect(self.complete)
        self.changed.emit()
        QThreadPool.globalInstance().start(self.job)
        return True

    @Slot(str)
    def progress(self, message):
        if self.job and not self.job.stopped.is_set():
            self.message = message
            self.changed.emit()

    def cancel(self):
        if self.job:
            self.job.stopped.set()
            self.message = "正在停止…"
            self.changed.emit()

    @Slot(object, str)
    def complete(self, report, error):
        mode, stopped = self.mode, self.job.stopped.is_set()
        self.mode = self.message = ""
        self.job = None
        if stopped:
            error = "操作已停止，可重新检测或重试。"
        elif self.before != snapshot(self.lib.prefs) or self.busy():
            error = "设置或任务已变化，本次检测结果未应用。请重新检测。"
            self.report = None
        elif report:
            updates = {
                k: v
                for k, v in report["updates"].items()
                if k in KEYS and v != self.before[k]
            }
            try:
                if updates:
                    self.lib.configure(**updates)
                self.report = report
                if mode == "verify" and not report["missing"]:
                    self.verified = snapshot(self.lib.prefs)
            except (OSError, ValueError, RuntimeError) as exc:
                error = "未能保存环境设置，请确认工作区可写。\n" + str(exc)
                self.report = None
        self.error = error
        self.changed.emit()
        self.finished.emit()

    def install(self, parent):
        if self.job or not self.report:
            return
        needed = (self.report["missing"].keys() & LABELS.keys()) - self.report[
            "suggestions"
        ].keys()
        if not needed:
            return
        replaced = {
            k
            for k in needed
            if self.lib.prefs.get(k)
            and (k != "asr_model" or self.lib.prefs[k] != "large-v3")
        }
        confirm = QMessageBox(parent)
        confirm.setWindowTitle("准备本机环境")
        confirm.setTextFormat(Qt.PlainText)
        confirm.setText(install_summary(self.lib.home, needed, replaced))
        yes = confirm.addButton("下载并安装", QMessageBox.AcceptRole)
        back = confirm.addButton("暂不安装", QMessageBox.RejectRole)
        confirm.setDefaultButton(back)
        confirm.exec()
        if confirm.clickedButton() is yes:
            self.start("install", needed)

    def check(self, parent):
        """Keep the original production action pending without freezing Qt."""
        if self.mode == "install":
            return False
        dialog = QDialog(parent)
        dialog.setWindowTitle("准备制作")
        dialog.setMinimumWidth(420)
        box = layout(dialog, margin=22, gap=14)
        box.addWidget(text("检查本机环境", 17, ACCENT, 600))
        message = text("", 13, MUTE, wrap=True)
        box.addWidget(message)
        bar = QProgressBar()
        bar.setRange(0, 0)
        box.addWidget(bar)
        stop = button("取消", role="secondary")
        stop.clicked.connect(dialog.reject)
        box.addWidget(stop)

        def update():
            message.setText(self.message)

        # A quick recheck should not flash a dialog. Block actions on the
        # parent immediately while continuing to dispatch paint and worker events.
        loop = QEventLoop()
        delay = QTimer(dialog, singleShot=True, interval=350)
        delay.timeout.connect(dialog.open)
        dialog.rejected.connect(self.cancel)
        self.changed.connect(update)
        self.finished.connect(loop.quit)
        parent.setEnabled(False)
        dialog.setEnabled(True)
        delay.start()
        try:
            if self.job:
                update()
                loop.exec()
                if self.error:
                    return None
            if not self.start("verify"):
                return None
            loop.exec()
            return self.ready if not self.error else None
        finally:
            delay.stop()
            self.changed.disconnect(update)
            self.finished.disconnect(loop.quit)
            dialog.hide()
            dialog.deleteLater()
            parent.setEnabled(True)
