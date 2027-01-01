"""Asynchronous stage supervisor. A job captures an immutable snapshot of one book."""

import codecs
import os
import signal
import sys
from pathlib import Path
from PySide6.QtCore import QProcess, QProcessEnvironment, QObject, Signal, QTimer
from .core import ROOT, ENGINE, certify, read, save, record_event, chapter_audio
from .batch import stamp

STAGES = {
    "build": "分段",
    "pron": "校音",
    "all": "合成与质检",
    "synth": "片段重录",
    "decode": "成品解码检查",
}


class Runner(QObject):
    output = Signal(str)
    stage = Signal(str)
    done = Signal(bool, str)

    def __init__(self, library):
        super().__init__()
        self.lib = library
        self.active = False
        self.job = None
        self.proc = None

    def run(self, project, mode, selected, jid=None):
        if self.active:
            raise RuntimeError("已有制作任务在执行")
        run = self.lib.prepare(project)
        self.job = dict(
            title=project["title"],
            project=project["id"],
            run=run.name,
            mode=mode,
            chapters=list(selected),
        )
        self.root = run
        self.cancelled = False
        self.checked = {}
        self.steps = [("build", []), ("pron", [])]
        selector = ["--chapters", ",".join(map(str, selected))]
        if mode != "校音":
            if jid:
                self.steps.append(("synth", [*selector, "--ids", jid, "--redo"]))
            self.steps.append(("all", selector))
            self.steps.extend(("decode", i) for i in selected)
            record = read(run / "verified.json", {})
            for chapter in selected:
                record.pop(str(chapter), None)
            save(run / "verified.json", record)
        self.active = True
        self._log("运行中")
        self._advance()

    def _log(self, status):
        record_event(self.lib.home, {**self.job, "status": status})

    def _advance(self):
        if self.cancelled:
            self._finish(False, "已停止")
            return
        if not self.steps:
            try:
                if self.job["mode"] != "校音":

                    def validate(path):
                        if self.checked.get(path) != stamp(path):
                            raise ValueError("成品在核验期间发生变化")

                    certify(self.root, self.job["chapters"], validate=validate)
            except (ValueError, IndexError, OSError, KeyError) as exc:
                self._finish(False, str(exc))
                return
            self._finish(True, "已完成")
            return
        self.command, flags = self.steps.pop(0)
        if self.command == "decode":
            try:
                path = chapter_audio(self.root, flags)
                self.checked[path] = stamp(path)
            except (OSError, ValueError) as exc:
                self._finish(False, str(exc))
                return
            flags = [
                "-v",
                "error",
                "-xerror",
                "-nostdin",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-f",
                "null",
                "-",
            ]
        self.stage.emit(STAGES[self.command])
        self.output.emit(f"\n── {STAGES[self.command]} ──\n")
        p = self.lib.prefs
        proc = self.proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.setWorkingDirectory(str(ENGINE))
        if sys.platform != "win32":
            proc.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        env = QProcessEnvironment.systemEnvironment()
        for key in (
            "PYTHONPATH",
            "PYTHONHOME",
            "VIRTUAL_ENV",
            "QT_PLUGIN_PATH",
            "QT_QPA_PLATFORM_PLUGIN_PATH",
            "QML2_IMPORT_PATH",
        ):
            env.remove(key)
        if sys.platform.startswith("linux"):
            if env.contains("LD_LIBRARY_PATH_ORIG"):
                env.insert("LD_LIBRARY_PATH", env.value("LD_LIBRARY_PATH_ORIG"))
            else:
                env.remove("LD_LIBRARY_PATH")
        for k, val in dict(
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            HF_HUB_OFFLINE="1",
            HF_HOME=p["hf_home"],
            FFMPEG_BINARY=p["ffmpeg"],
            NUMBA_CACHE_DIR=str(self.lib.home / "cache"),
        ).items():
            if val:
                env.insert(k, val)
        offline = self.command in ("build", "pron")
        if offline:
            env.insert("PYINSTALLER_RESET_ENVIRONMENT", "1")
        proc.setProcessEnvironment(env)
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        proc.readyReadStandardOutput.connect(self._drain)
        proc.finished.connect(self._exit)
        proc.errorOccurred.connect(self._error)
        options = [
            "-B",
            "-u",
            "-X",
            "utf8",
            "-m",
            "pipeline.cli",
            "--book",
            str(self.root / "book.json"),
            self.command,
            *flags,
        ]
        program = p["python"]
        if self.command == "decode":
            program = p["ffmpeg"] or "ffmpeg"
            options = flags
        if offline:
            program = sys.executable
            options = ["--offline-stage", self.command, str(self.root / "book.json")]
            if not getattr(sys, "frozen", False):
                options[:0] = ["-B", str(ROOT / "main.py")]
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            import ctypes

            ctypes.windll.kernel32.SetDllDirectoryW(None)
            try:
                proc.start(program, options)
                proc.waitForStarted(1500)
            finally:
                ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
        else:
            proc.start(program, options)

    def _drain(self):
        if not self.proc:
            return
        data = self.decoder.decode(bytes(self.proc.readAllStandardOutput()))
        if data:
            self.output.emit(data)
            with (self.root / "session.log").open("a", encoding="utf-8") as f:
                f.write(data)

    def _error(self, code):
        if code == QProcess.FailedToStart:
            self._finish(False, "无法启动合成 Python，请核对引擎设置")

    def _exit(self, code, status):
        self._drain()
        if self.proc:
            self.proc.deleteLater()
            self.proc = None
        if self.cancelled:
            self._finish(False, "已停止")
        elif code or status != QProcess.NormalExit:
            self._finish(False, f"{STAGES[self.command]}未通过 · 退出码 {code}")
        else:
            self._advance()

    def stop(self):
        if self.active and self.proc and self.proc.processId():
            self.cancelled = True
            pid = int(self.proc.processId())
            if os.name == "nt":
                self.killer = QProcess(self)
                self.killer.start(
                    str(Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"),
                    ["/PID", str(pid), "/T", "/F"],
                )
            else:
                try:
                    os.killpg(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            QTimer.singleShot(4500, lambda: self._check_stop(pid))

    def _check_stop(self, pid):
        if self.proc and self.proc.processId() == pid:
            if os.name != "nt":
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                self.output.emit("\n终止进程树失败，任务仍在运行。\n")

    def _finish(self, ok, message):
        self.active = False
        self._log(message)
        self.done.emit(ok, message)
