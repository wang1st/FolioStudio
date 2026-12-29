"""Small, modal, keyboard-accessible project controls."""

import re
from pathlib import Path
import uuid
import wave
from PySide6.QtWidgets import QDialog, QLineEdit, QComboBox, QMessageBox, QFileDialog

from .design import button, layout, text, MUTE, ACCENT, line


class Form(QDialog):
    def __init__(self, parent, title, width=490):
        super().__init__(parent)
        self.setMinimumWidth(width)
        self.setWindowTitle(title)
        self.body = layout(self, margin=23, gap=11)
        self.body.addWidget(text(title, 20, weight=600))
        self.fields = {}

    def entry(self, key, label, value="", pick=None, hint=None):
        row = layout(horizontal=True, gap=8)
        lab = text(label, 13, MUTE)
        lab.setFixedWidth(105)
        row.addWidget(lab)
        field = self.fields[key] = QLineEdit(value)
        field.setAccessibleName(label)
        if hint:
            field.setPlaceholderText(hint)
        row.addWidget(field, 1)
        if pick:

            def choose():
                if pick == "dir":
                    result = QFileDialog.getExistingDirectory(self, label)
                else:
                    result = QFileDialog.getOpenFileName(self, label, "", pick)[0]
                if result:
                    field.setText(result)

            open_file = button("", "folder", tip="选择" + label)
            open_file.clicked.connect(choose)
            row.addWidget(open_file)
        self.body.addLayout(row)
        return field

    def ok(self, label="保存"):
        self.body.addSpacing(7)
        controls = layout(horizontal=True, gap=9)
        controls.addStretch()
        back, go = button("取消"), button(label, role="primary")
        controls.addWidget(back)
        controls.addWidget(go)
        back.clicked.connect(self.reject)
        go.clicked.connect(self.accept)
        go.setDefault(True)
        self.body.addLayout(controls)
        if self.fields:
            next(iter(self.fields.values())).setFocus()

    def values(self):
        return {k: f.text().strip() for k, f in self.fields.items()}


class Settings(Form):
    def __init__(self, parent, lib):
        super().__init__(parent, "引擎与本机数据", 650)
        self.lib = lib
        p = lib.prefs
        self.body.addWidget(
            text(
                "VoxCPM2 在单独的本地环境运行。此处只选择你信任的程序和模型。",
                13,
                MUTE,
                wrap=True,
            )
        )
        for key, name, pick, hint in [
            ("python", "合成 Python", "程序 (*)", "包含 voxcpm、torch 的解释器"),
            ("qa_python", "质检 Python", "程序 (*)", "若共用合成环境，可留空"),
            ("model", "语音模型", "dir", "含 config.json 的 VoxCPM2 目录"),
            ("ffmpeg", "FFmpeg", "程序 (*)", "留空时从系统 PATH 查找"),
            ("hf_home", "模型缓存", "dir", "Hugging Face 缓存根目录"),
            ("asr_model", "识别模型", "dir", "large-v3 或本地模型目录"),
        ]:
            self.entry(key, name, p.get(key, ""), pick, hint)
        row = layout(horizontal=True, gap=8)
        lab = text("推理设备", 13, MUTE)
        lab.setFixedWidth(105)
        row.addWidget(lab)
        self.device = QComboBox()
        self.device.addItems(["auto", "cuda", "cpu", "mps"])
        self.device.setCurrentText(p["device"])
        self.device.setAccessibleName("推理设备")
        row.addWidget(self.device, 1)
        self.body.addLayout(row)
        self.body.addWidget(line())
        self.body.addWidget(text("数据目录　" + str(lib.home), 12, ACCENT, wrap=True))
        self.body.addWidget(
            text("声线和书稿留在本地。设置 FOLIO_HOME 可切换数据目录。", 12, MUTE)
        )
        self.ok()

    def accept(self):
        p = self.values()
        for key in ("python", "qa_python", "ffmpeg"):
            if p[key] and not Path(p[key]).is_file():
                QMessageBox.warning(self, "无法保存", "所选程序不存在\n" + p[key])
                return
        self.lib.prefs.update(p, device=self.device.currentText())
        self.lib.configure()
        super().accept()


def new_voice(parent, lib):
    form = Form(parent, "添加本机声线", 560)
    form.body.addWidget(
        text(
            "仅使用有授权的清晰录音。参考音与逐字稿须一致，文件留在本机原位置。",
            13,
            MUTE,
            wrap=True,
        )
    )
    form.entry("name", "显示名称")
    form.entry("ref", "参考音频", pick="WAV (*.wav)")
    form.entry("prompt", "逐字稿", pick="UTF-8 (*.txt)")
    form.ok("添加")
    while form.exec():
        data = form.values()
        try:
            if (
                not data["name"]
                or len(data["name"]) > 18
                or any(v.name == data["name"] for v in lib.voices.values())
            ):
                raise ValueError("请输入未使用的名称，限 18 个字")
            with wave.open(data["ref"]) as source:
                if source.getnframes() / source.getframerate() < 2:
                    raise ValueError("录音过短，建议使用 8–15 秒")
            if not Path(data["prompt"]).read_text("utf-8-sig").strip():
                raise ValueError("逐字稿为空")
        except (ValueError, OSError, EOFError, wave.Error) as e:
            QMessageBox.warning(parent, "无法添加", str(e))
            continue
        lib.prefs["local_voices"].append(dict(id=uuid.uuid4().hex, **data))
        lib.configure()
        return True
    return False


def override(parent, project, word):
    form = Form(parent, "设置本书读音")
    form.body.addWidget(
        text(
            "只调整送入模型的读音，保留书稿原字。每个字填一个带声调数字的拼音。",
            13,
            MUTE,
            wrap=True,
        )
    )
    form.entry("word", "字词", word)
    form.entry(
        "pinyin",
        "指定读音",
        project["overrides"].get(word, ""),
        hint="例如  chong2 die2",
    )
    form.ok("应用到本书")
    while form.exec():
        d = form.values()
        w = d["word"]
        sounds = d["pinyin"].lower().replace("ü", "v").split()
        if (
            not re.fullmatch("[一-鿿]{1,24}", w)
            or len(sounds) != len(w)
            or not all(re.fullmatch("[a-z]{1,7}[1-5]", s) for s in sounds)
        ):
            QMessageBox.warning(
                form, "请检查拼音", "只填汉字和等量拼音。用空格分开音节，轻声标 5。"
            )
            continue
        project["overrides"][w] = " ".join(sounds)
        return True
    return False
