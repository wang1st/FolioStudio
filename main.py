"""Native desktop entry point and offline packaging check."""

from pathlib import Path
import os
import sys
import tempfile


def main():
    sys.dont_write_bytecode = True
    if len(sys.argv) == 4 and sys.argv[1] == "--offline-stage":
        from folio.core import ENGINE

        sys.path.insert(0, str(ENGINE))
        from pipeline.build import build_book
        from pipeline.pron_audit import audit_book
        from pipeline.config import Book

        action = {"build": build_book, "pron": audit_book}[sys.argv[2]]
        action(Book.load(sys.argv[3]))
        return 0
    verify = "--self-test" in sys.argv
    if verify:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QLockFile, QStandardPaths
    from PySide6.QtWidgets import QApplication, QMessageBox
    from folio.design import setup
    from folio.studio import Studio

    app = QApplication(sys.argv)
    app.setApplicationName("FolioStudio")
    app.setApplicationDisplayName("Folio Studio")
    setup(app)
    home = os.getenv("FOLIO_HOME")
    portable = Path(sys.executable).parent / "FolioData"
    if verify:
        temporary = tempfile.TemporaryDirectory()
        home = temporary.name
    if not home and getattr(sys, "frozen", False) and portable.is_dir():
        home = portable
    if not home:
        home = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
    home = Path(home)
    home.mkdir(exist_ok=True, parents=True)
    lock = QLockFile(str(home / "folio.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        if not verify:
            QMessageBox.warning(
                None, "工作区正在使用", "已有 Folio Studio 在使用这个数据目录。"
            )
        return 2
    window = Studio(home)
    window.show()
    if verify:
        app.processEvents()
        assert len(window.lib.voices) == 4
        assert len(window.project["chapters"]) == 5
        for voice in window.lib.voices.values():
            window.preview(voice, False)
            assert window.transport.wave.peaks
        for i in [1, 2, 3, 0]:
            window.navigate(i)
        for i in [1, 2, 0]:
            window.tab(i)
            app.processEvents()
        from PySide6.QtCore import QEventLoop, QTimer
        from folio.core import read, exports

        render = "--render-test" in sys.argv
        if render:
            prefs = read(Path(os.environ["FOLIO_HOME"]) / "preferences.json")
            window.lib.prefs.update(
                {k: v for k, v in prefs.items() if k not in ("last", "local_voices")}
            )
        assert not window.lib.problems(window.project, render)
        loop = QEventLoop()
        outcome = []
        window.runner.done.connect(
            lambda ok, msg: (outcome.append((ok, msg)), loop.quit())
        )
        window.runner.run(window.project, "本章" if render else "校音", [1])
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(900000 if render else 60000)
        if not outcome:
            loop.exec()
        timer.stop()
        root = window.runner.root
        assert outcome and outcome[0][0], (outcome, window.log.toPlainText()[-1000:])
        assert read(root / "output" / "pron_audit.json")["rule_hits"] >= 2
        if render:
            assert 1 in exports(root)
        window.close()
        lock.unlock()
        app.processEvents()
        # Multimedia backends may release their last file handle asynchronously.
        import time

        for attempt in range(30):
            try:
                temporary.cleanup()
                break
            except PermissionError:
                if attempt == 29:
                    raise
                app.processEvents()
                time.sleep(0.05)
        return 0
    result = app.exec()
    lock.unlock()
    return result


if __name__ == "__main__":
    sys.exit(main())
