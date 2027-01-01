"""Small, modal, keyboard-accessible project controls."""

import html
import re
from pathlib import Path
import uuid
import wave
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QDialog,
    QLineEdit,
    QProgressBar,
    QComboBox,
    QMessageBox,
    QFileDialog,
    QDoubleSpinBox,
    QCheckBox,
    QScrollArea,
    QWidget,
    QLabel,
    QPushButton,
)

from .core import import_options, validate_setting, validate_voice, voices
from .design import button, icon, layout, text, MUTE, ACCENT, line, panel
from .environment import snapshot, LABELS


class Choice(QComboBox):
    def __init__(self):
        super().__init__()
        chevron = QLabel(self)
        chevron.setPixmap(icon("down", MUTE).pixmap(16, 16))
        chevron.setAttribute(Qt.WA_TransparentForMouseEvents)
        row = layout(self, True, (0, 0, 8, 0))
        row.addStretch()
        row.addWidget(chevron)

    def wheelEvent(self, event):
        event.ignore()


class Speed(QDoubleSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class Form(QDialog):
    def __init__(self, parent, title, width=490, *, scroll=False):
        super().__init__(parent)
        self.setMinimumWidth(width)
        self.setWindowTitle(title)
        self.shell = layout(self, margin=23, gap=11)
        self.shell.addWidget(text(title, 20, weight=600))
        self.body = self.shell
        if scroll:
            area = QScrollArea()
            area.setWidgetResizable(True)
            inner = QWidget()
            self.body = layout(inner, margin=(0, 0, 10, 0), gap=8)
            self.body.setAlignment(Qt.AlignTop)
            area.setWidget(inner)
            self.shell.addWidget(area, 1)
            self.resize(
                width, min(600, self.screen().availableGeometry().height() - 90)
            )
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
        self.shell.addSpacing(7)
        controls = layout(horizontal=True, gap=9)
        controls.addStretch()
        back, go = button("取消"), button(label, role="primary")
        self.back, self.go = back, go
        controls.addWidget(back)
        controls.addWidget(go)
        back.clicked.connect(self.reject)
        go.clicked.connect(self.accept)
        go.setDefault(True)
        self.shell.addLayout(controls)
        if self.fields:
            next(iter(self.fields.values())).setFocus()

    def values(self):
        return {k: f.text().strip() for k, f in self.fields.items()}


ENGINE_FIELDS = [
    ("python", "合成 Python", "程序 (*)", "包含 voxcpm、torch 的解释器"),
    ("qa_python", "质检 Python", "程序 (*)", "若共用合成环境，可留空"),
    ("model", "语音模型", "dir", "含 config.json 的 VoxCPM2 目录"),
    ("ffmpeg", "FFmpeg", "程序 (*)", "留空时从系统 PATH 查找"),
    ("hf_home", "模型缓存", "dir", "Hugging Face 缓存根目录"),
    ("asr_model", "识别模型", "dir", "large-v3 或本地模型目录"),
]


class ImportPreview(Form):
    """Every path is opt-in. Applying only changes the pending settings form."""

    def __init__(self, parent, source, options, warnings):
        super().__init__(parent, "从本机配置中选择", 650, scroll=True)
        self.body.addWidget(text(str(source), 12, MUTE, wrap=True))
        self.body.addWidget(
            text(
                "只勾选可信路径。制作时会运行所选程序。声线按原路径引用，重名时自动编号。",
                13,
                ACCENT,
                wrap=True,
            )
        )
        self.boxes = []
        labels = {key: title for key, title, *_ in ENGINE_FIELDS}
        labels["device"] = "推理设备"
        for key, value in options:
            if key == "local_voices":
                title = "私人声线 · " + value["name"]
                description = f"参考音　{value['ref']}\n逐字稿　{value['prompt']}"
            else:
                title = labels[key]
                description = value
            check = QCheckBox(title.replace("&", "&&"))
            self.boxes.append((check, key, value))
            self.body.addWidget(check)
            # A read-only edit keeps a long path selectable even at small sizes.
            for path in description.splitlines():
                field = QLineEdit(path)
                field.setReadOnly(True)
                field.setAccessibleName(title)
                field.setCursorPosition(0)
                field.setToolTip("<qt>" + html.escape(path) + "</qt>")
                self.body.addWidget(field)
            self.body.addWidget(line())
        if not options:
            self.body.addWidget(
                text(
                    "没有可导入的变化。已有声线和相同的配置会自动跳过。",
                    13,
                    MUTE,
                    wrap=True,
                )
            )
        if warnings:
            self.body.addWidget(text("\n".join(warnings), 12, "#f3c188", wrap=True))
        self.ok("确认所选路径" if options else "关闭")

    def selected(self):
        return [(key, value) for check, key, value in self.boxes if check.isChecked()]


class Settings(Form):
    def __init__(self, parent, lib):
        super().__init__(parent, "本机设置", 650, scroll=True)
        self.env = getattr(parent, "environment", None)
        self.resume = False
        self.resize(650, min(478, self.height()))
        self.original = snapshot(lib.prefs)
        self.setup_panel()
        self.body.addSpacing(6)
        self.lib = lib
        p = lib.prefs
        self.pending_voices = []
        self.imported = {}
        header = layout(horizontal=True, gap=8)
        header.addWidget(text("新书默认值", 15, weight=600))
        header.addStretch()
        self.restore = restore = button("导入本机配置", "folder", "secondary")
        restore.clicked.connect(self.import_settings)
        header.addWidget(restore)
        self.body.addLayout(header)
        row = layout(horizontal=True, gap=8)
        row.addWidget(text("声线", 13, MUTE))
        self.default_voice = Choice()
        self.default_voice.setAccessibleName("新书默认声线")
        self.refresh_defaults(p.get("default_voice"))
        row.addWidget(self.default_voice, 1)
        row.addSpacing(10)
        row.addWidget(text("语速", 13, MUTE))
        self.default_tempo = Speed()
        self.default_tempo.setAccessibleName("新书默认语速")
        self.default_tempo.setRange(0.7, 1.35)
        self.default_tempo.setSingleStep(0.01)
        self.default_tempo.setSuffix(" ×")
        self.default_tempo.setValue(lib.default_tempo)
        self.default_tempo.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.default_tempo.setAlignment(Qt.AlignCenter)
        self.default_tempo.setFixedWidth(88)
        self.less = less = button("", "minus", "secondary", "降低语速")
        self.more = more = button("", "plus", "secondary", "提高语速")
        less.clicked.connect(self.default_tempo.stepDown)
        more.clicked.connect(self.default_tempo.stepUp)
        row.addWidget(less)
        row.addWidget(self.default_tempo)
        row.addWidget(more)
        self.body.addLayout(row)
        self.hint = text(
            "新建和导入书稿时使用，已建项目保持原设置。", 12, MUTE, wrap=True
        )
        self.body.addWidget(self.hint)
        self.body.addWidget(line())
        self.toggle = button("高级设置", "sliders")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.toggle_paths)
        self.body.addWidget(self.toggle, 0, Qt.AlignLeft)
        self.advanced = QWidget()
        outer = self.body
        self.body = layout(self.advanced, gap=8)
        self.body.addWidget(
            text(
                "只选择你信任的程序和模型。推理设备设为 auto 时，由引擎自动选择。",
                13,
                MUTE,
                wrap=True,
            )
        )
        for key, name, pick, hint in ENGINE_FIELDS:
            self.entry(key, name, p.get(key, ""), pick, hint)
        row = layout(horizontal=True, gap=8)
        lab = text("推理设备", 13, MUTE)
        lab.setFixedWidth(105)
        row.addWidget(lab)
        self.device = Choice()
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
        self.body = outer
        self.body.addWidget(self.advanced)
        self.advanced.hide()
        self.ok()
        self.go.setFocus()
        self.refresh_health()
        for field in self.fields.values():
            field.textChanged.connect(self.edited_paths)
        if self.env:
            self.env.changed.connect(self.refresh_health)

    def setup_panel(self):
        card = panel("card")
        group = layout(card, margin=16, gap=9)
        head = layout(horizontal=True, gap=6)
        self.health = text("本机制作环境", 16, weight=600)
        head.addWidget(self.health)
        head.addStretch()
        self.rescan = button("重新检测", "search", "secondary")
        self.rescan.clicked.connect(lambda: self.env.start())
        head.addWidget(self.rescan)
        group.addLayout(head)
        self.parts = {}
        row = layout(horizontal=True, gap=12)
        for label in ("语音合成", "离线质检", "MP3 编码"):
            block = layout(horizontal=True, gap=6)
            dot = QLabel()
            dot.setFixedSize(9, 9)
            block.addWidget(dot)
            block.addWidget(text(label, 13))
            state = text("待检测", 12, MUTE)
            self.parts[label] = (dot, state)
            block.addWidget(state)
            row.addLayout(block)
            row.addStretch()
        group.addLayout(row)
        self.gauge = QProgressBar()
        self.gauge.setRange(0, 0)
        self.gauge.setTextVisible(False)
        group.addWidget(self.gauge)
        self.explain = text("", 13, MUTE, wrap=True)
        self.explain.setTextInteractionFlags(Qt.TextSelectableByMouse)
        group.addWidget(self.explain)
        actions = layout(horizontal=True, gap=6)
        self.install_btn = button("安装缺失组件", role="primary")
        self.install_btn.clicked.connect(lambda: self.env.install(self))
        self.repair_btn = button("使用找到的路径", role="secondary")
        self.repair_btn.clicked.connect(self.repair)
        self.stop_btn = button("停止安装", "stop", "danger")
        self.stop_btn.clicked.connect(lambda: self.env.cancel())
        for btn in (self.install_btn, self.repair_btn, self.stop_btn):
            actions.addWidget(btn)
        actions.addStretch()
        group.addLayout(actions)
        self.body.addWidget(card)

    def toggle_paths(self, opened):
        self.advanced.setVisible(opened)
        self.toggle.setText("  收起高级设置" if opened else "  高级设置")
        available = self.screen().availableGeometry().height() - 90
        self.resize(self.width(), min(815 if opened else 478, available))
        if opened:
            self.findChild(QScrollArea).ensureWidgetVisible(self.fields["python"])

    def repair(self):
        suggestions = self.env.report["suggestions"]
        for key, path in suggestions.items():
            self.fields[key].setText(path)
        self.toggle.setChecked(True)
        self.hint.setText("已填入可用路径，保存后生效。取消可保留原设置。")

    def refresh_health(self):
        env = self.env
        report = env.report if env else None
        busy = bool(env and env.job)
        installing = busy and env.mode == "install"
        # Preserve any manual edits made while the background check ran.
        for key, field in self.fields.items():
            if field.text() == self.original[key]:
                with QSignalBlocker(field):
                    field.setText(self.lib.prefs[key])
        self.original = snapshot(self.lib.prefs)
        self.advanced.setEnabled(not busy)
        for control in (self.default_voice, self.default_tempo, self.less, self.more):
            control.setEnabled(not installing)
        self.restore.setEnabled(not busy)
        self.go.setEnabled(not busy and (not self.resume or env.ready))
        self.back.setText("后台继续" if installing else "取消")
        self.stop_btn.setVisible(installing)
        self.rescan.setEnabled(bool(env) and not busy)
        self.gauge.setVisible(busy)
        missing = report["missing"] if report else {}
        suggestions = report["suggestions"] if report else {}
        self.repair_btn.setVisible(bool(suggestions) and not busy)
        self.install_btn.setVisible(
            bool((missing.keys() & LABELS.keys()) - suggestions.keys()) and not busy
        )
        self.install_btn.setText("重试安装" if env and env.error else "安装缺失组件")
        for (dot, state), keys in zip(
            self.parts.values(),
            [{"python", "model"}, {"qa_python", "asr_model", "hf_home"}, {"ffmpeg"}],
        ):
            known = bool(report)
            gaps = keys & missing.keys()
            color = MUTE if not known else "#f3c188" if gaps else ACCENT
            dot.setStyleSheet(f"background:{color};border-radius:4px;")
            state.setText("待检测" if not known else "待准备" if gaps else "已找到")
            if report:
                state.setToolTip(
                    "\n".join(
                        missing.get(k) or report["details"].get(k, "")
                        for k in sorted(keys)
                    ).strip()
                )
        title = "本机制作环境"
        note = "导入书稿、分段与校音可直接使用。"
        if busy:
            title = "正在准备制作环境" if installing else "正在检查本机环境"
            note = env.message
        elif env and env.error:
            title = "环境准备未完成"
            note = env.error
        elif missing:
            title = "还需准备制作环境"
            if suggestions:
                note = "部分原路径已失效。已找到本机替代项，核对并保存即可切换。"
            elif len(missing) > 1:
                note = "可一次安装所缺的工具和模型。准备期间仍能导入书稿、分段与校音。"
            else:
                note = next(iter(missing.values())) + "  也可在高级设置中选择已有文件。"
            self.explain.setToolTip("\n".join(missing.values()))
        elif report:
            title = "已识别本机制作环境"
            note = "首次制作时自动检查程序能否运行。书稿和声线始终留在本机。"
            if env.verified == self.original:
                title = "制作环境已通过检查"
                note = "本机合成、语音质检和 MP3 编码程序均可运行。"
        self.health.setText(title)
        self.explain.setText(note)
        if not missing:
            self.explain.setToolTip("")

    def edited_paths(self):
        if self.values() != self.original:
            self.go.setEnabled(True)
            self.health.setText("已修改本机路径")
            self.explain.setText("保存后会重新检查。取消可保留原设置。")
            for btn in (self.install_btn, self.repair_btn, self.rescan):
                btn.setEnabled(False)
        else:
            self.refresh_health()
            self.install_btn.setEnabled(True)
            self.repair_btn.setEnabled(True)

    def inspect_only(self):
        self.readonly = True
        self.hint.setText("制作中可查看本机配置。暂停任务后即可更改。")
        for field in self.fields.values():
            field.setReadOnly(True)
        for widget in self.findChild(QScrollArea).findChildren(QWidget):
            if isinstance(widget, (QComboBox, QDoubleSpinBox, QPushButton)):
                widget.setDisabled(True)
        self.toggle.setEnabled(True)
        self.go.hide()
        self.back.setText("关闭")
        self.back.setDefault(True)
        self.back.setFocus()

    def local_voices(self):
        return [*self.lib.prefs["local_voices"], *self.pending_voices]

    def refresh_defaults(self, selected):
        self.default_voice.clear()
        for voice in voices(dict(local_voices=self.local_voices())).values():
            self.default_voice.addItem(
                voice.name + (" · 私人" if voice.private else ""), voice.id
            )
        self.default_voice.setCurrentIndex(
            max(0, self.default_voice.findData(selected))
        )

    def import_settings(self):
        source = QFileDialog.getOpenFileName(
            self,
            "选择另一套客户端的配置",
            "",
            "本机设置 (preferences.json);;JSON (*.json)",
        )[0]
        if not source:
            return
        current = dict(
            self.values(),
            device=self.device.currentText(),
            local_voices=self.local_voices(),
        )
        try:
            options, warnings = import_options(source, current)
        except (ValueError, OSError, RuntimeError, RecursionError) as exc:
            QMessageBox.warning(self, "无法读取配置", str(exc))
            return
        preview = ImportPreview(self, source, options, warnings)
        if not preview.exec():
            return
        selected = preview.selected()
        if not selected:
            return
        for key, value in selected:
            if key == "local_voices":
                self.pending_voices.append(value)
            elif key == "device":
                self.device.setCurrentText(value)
            else:
                self.fields[key].setText(value)
                self.imported[key] = value
        self.refresh_defaults(self.default_voice.currentData())
        self.hint.setText(
            f"已选 {len(selected)} 项，点击保存后生效。可在上方指定新书默认声线。"
        )
        self.findChild(QScrollArea).verticalScrollBar().setValue(0)

    def accept(self):
        if getattr(self, "readonly", False):
            return self.reject()
        if self.env and self.env.job:
            return
        p = self.values()
        for key in ("python", "qa_python", "ffmpeg"):
            if p[key] and p[key] != self.original[key] and not Path(p[key]).is_file():
                QMessageBox.warning(self, "无法保存", "所选程序不存在\n" + p[key])
                return
        try:
            for key, value in self.imported.items():
                if p[key] == value:
                    validate_setting(key, value)
            for voice in self.pending_voices:
                validate_voice(voice)
            p.update(
                device=self.device.currentText(),
                default_voice=self.default_voice.currentData(),
                default_tempo=self.default_tempo.value(),
                local_voices=self.local_voices(),
            )
            self.lib.configure(**p)
        except (OSError, ValueError, RuntimeError, EOFError, wave.Error) as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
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
            if any(
                v.name.casefold() == data["name"].casefold()
                for v in lib.voices.values()
            ):
                raise ValueError("请输入未使用的名称，限 18 个字")
            validate_voice(data)
            voice = dict(id=uuid.uuid4().hex, **data)
            lib.configure(local_voices=[*lib.prefs["local_voices"], voice])
        except (ValueError, OSError, RuntimeError, EOFError, wave.Error) as e:
            QMessageBox.warning(parent, "无法添加", str(e))
            continue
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
