from array import array
from pathlib import Path
import sys
import wave

from PySide6.QtCore import Qt, QUrl, Signal, QProcess, QPointF
from PySide6.QtGui import QColor, QPen, QPainter
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtWidgets import QSlider, QWidget, QSizePolicy
from .design import ACCENT, DARK, MUTE, text, button, layout, icon


def envelope(data):
    a = array("h")
    a.frombytes(data[: len(data) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    step = max(1, len(a) // 750)
    peaks = [max(map(abs, a[i : i + step])) for i in range(0, len(a), step)]
    maximum = max(peaks, default=0) or 1
    return [(p / maximum) ** 0.62 for p in peaks]


def clock(ms):
    sec = ms // 1000
    return f"{sec // 60:02d}:{sec % 60:02d}"


class Wave(QWidget):
    seek = Signal(float)

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("音频进度，可点击定位")
        self.setMinimumSize(100, 52)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.fraction = 0
        self.peaks = []

    def mousePressEvent(self, e):
        self.seek.emit(min(1, max(0, e.position().x() / self.width())))

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.mousePressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        mid = self.height() / 2
        cols = max(1, self.width() // 4)
        for n in range(cols):
            start, end = n * len(self.peaks) // cols, (n + 1) * len(self.peaks) // cols
            peak = max(self.peaks[start : max(end, start + 1)], default=0)
            h = max(1.4, peak * (mid - 3))
            p.setPen(
                QPen(
                    QColor(ACCENT if n / cols < self.fraction else "#60757a"),
                    2.25,
                    Qt.SolidLine,
                    Qt.RoundCap,
                )
            )
            p.drawLine(QPointF(n * 4 + 2, mid - h), QPointF(n * 4 + 2, mid + h))
        x = self.width() * self.fraction
        p.setPen(QPen(QColor(ACCENT), 1.8))
        p.drawLine(QPointF(x, 1), QPointF(x, 2 * mid - 1))
        p.end()


class Transport(QWidget):
    issue = Signal(str)

    def __init__(self):
        super().__init__()
        self.media = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.media.setAudioOutput(self.output)
        self.output.setVolume(0.7)
        self.path = None
        self.duration = 0
        bar = layout(self, True, (20, 13, 22, 13), 12)
        self.name = text("本地试听", 14, weight=600)
        self.name.setFixedWidth(149)
        self.caption = text("参考声线", 12, MUTE)
        details = layout(gap=4)
        details.addWidget(self.name)
        details.addWidget(self.caption)
        bar.addLayout(details)
        self.toggle = button("", "play", "round", "播放或暂停", 21)
        self.toggle.setFixedSize(44, 44)
        self.toggle.clicked.connect(self.play)
        self.wave = Wave()
        before = button("", "prev", tip="后退 5 秒")
        after = button("", "next", tip="前进 5 秒")
        before.clicked.connect(
            lambda: self.media.setPosition(max(0, self.media.position() - 5000))
        )
        after.clicked.connect(
            lambda: self.media.setPosition(
                min(self.duration, self.media.position() + 5000)
            )
        )
        self.now = text("00:00", 12, ACCENT, 500)
        self.end = text("00:00", 12, MUTE)
        self.now.setMinimumWidth(42)
        self.end.setMinimumWidth(42)
        for c in [before, self.toggle, after, self.now, self.wave, self.end]:
            bar.addWidget(c)
        bar.addSpacing(7)
        speaker = button("", "volume", tip="静音或恢复音量")
        speaker.clicked.connect(lambda: self.output.setMuted(not self.output.isMuted()))
        self.output.mutedChanged.connect(
            lambda muted: speaker.setIcon(icon("volume", "#ef967e" if muted else MUTE))
        )
        bar.addWidget(speaker)
        slider = QSlider(Qt.Horizontal)
        slider.setAccessibleName("试听音量")
        slider.setRange(0, 100)
        slider.setFixedWidth(82)
        slider.setValue(70)
        slider.valueChanged.connect(lambda v: self.output.setVolume(v / 100))
        bar.addWidget(slider)
        self.wave.seek.connect(lambda f: self.media.setPosition(int(f * self.duration)))
        self.media.positionChanged.connect(self.position)
        self.media.durationChanged.connect(self.length)
        self.media.playbackStateChanged.connect(self.state)
        self.media.errorOccurred.connect(
            lambda *args: self.issue.emit("播放失败 · " + self.media.errorString())
        )
        self.toggle.setEnabled(False)
        self.decode = None

    def state(self, state):
        self.toggle.setIcon(
            icon("pause" if state == QMediaPlayer.PlayingState else "play", DARK)
        )

    def position(self, value):
        self.now.setText(clock(value))
        self.wave.fraction = value / max(1, self.duration)
        self.wave.update()

    def length(self, value):
        self.duration = value
        self.end.setText(clock(value))

    def play(self):
        if self.path:
            if self.media.isPlaying():
                self.media.pause()
            else:
                self.media.play()

    def release(self):
        """Close both readers before reassembly or moving an audio file on Windows."""
        proc, self.decode = self.decode, None
        if proc and proc.state() != QProcess.NotRunning:
            proc.kill()
            proc.waitForFinished(2500)
        self.media.stop()
        self.media.setSource(QUrl())
        self.path = None
        self.toggle.setEnabled(False)
        self.wave.peaks = []
        self.wave.update()
        self.name.setText("本地试听")
        self.caption.setText("选择声线或章节")
        self.position(0)
        self.length(0)

    def load(self, path, name, caption, play=True, ffmpeg=""):
        path = Path(path)
        if not path.is_file():
            self.issue.emit("找不到音频文件")
            return
        self.release()
        self.path = path
        self.name.setText(self.name.fontMetrics().elidedText(name, Qt.ElideRight, 149))
        self.name.setToolTip(name)
        self.caption.setText(caption)
        self.toggle.setEnabled(True)
        self.wave.peaks = []
        self.position(0)
        self.media.setSource(QUrl.fromLocalFile(str(path)))
        if path.suffix.lower() == ".wav":
            try:
                with wave.open(str(path)) as stream:
                    if stream.getsampwidth() == 2:
                        self.wave.peaks = envelope(
                            stream.readframes(min(stream.getnframes(), 48000 * 90))
                        )
                        self.length(
                            round(stream.getnframes() * 1000 / stream.getframerate())
                        )
            except (OSError, EOFError, wave.Error):
                pass
        if not self.wave.peaks:
            proc = self.decode = QProcess(self)

            def complete(*args):
                if self.decode is proc:
                    self.wave.peaks = envelope(bytes(proc.readAllStandardOutput()))
                    self.wave.update()
                proc.deleteLater()
                if self.decode is proc:
                    self.decode = None

            proc.finished.connect(complete)
            proc.start(
                ffmpeg or "ffmpeg",
                [
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    str(path),
                    "-vn",
                    "-ar",
                    "2000",
                    "-ac",
                    "1",
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
            )
        self.wave.update()
        if play:
            self.media.play()
