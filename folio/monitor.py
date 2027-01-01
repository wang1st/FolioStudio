"""Read the current worker snapshot and attach a fresh desktop window to it."""

from pathlib import Path
import os
import re
import sys
import subprocess
import time

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QHeaderView
from .design import ACCENT, MUTE
from .batch import background
from .core import ROOT, progress, save, exports


def launch(lib, project):
    """The worker holds its own OS lock and uses a snapshot of the book."""
    if background(lib.home).get("active"):
        raise ValueError("已有后台任务，请勿重复启动")
    run = lib.prepare(project)
    worker = [sys.executable]
    if not getattr(sys, "frozen", False):
        worker.extend(["-B", str(ROOT / "main.py")])
    worker.extend(["--batch", str(lib.home), str(run)])
    last = background(lib.home)
    if (
        last.get("delivery")
        and run.name == last.get("run")
        and last.get("project") == project["id"]
    ):
        worker.append(last["delivery"])
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with (run / "worker.log").open("ab") as output:
        return subprocess.Popen(
            worker,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            cwd=run,
            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
            creationflags=creation,
            start_new_session=os.name != "nt",
        )


def tail(path):
    try:
        with path.open("rb") as f:
            if f.seek(0, 2) > 26000:
                f.seek(-26000, 2)
                f.readline()
            else:
                f.seek(0)
            return f.read().decode("utf8", "replace")
    except OSError:
        return ""


def stage(job, log):
    state = job.get("stage", "准备")
    if not job.get("active") or "解码" in state or not job.get("current", 1):
        return state
    for line in reversed(log.splitlines()):
        line = line.strip()
        if "level_median=" in line or ".mp3 " in line or " tagged " in line:
            return "组装章节与写入标签"
        step = re.match(r"\[(\d+/\d+)\]", line)
        if step:
            if "rtf=" in line:
                return "语音合成"
            if " f0 " in line:
                return f"音高重录 {step[1]} 段"
            if "flagged=" in line:
                return f"语音识别核对 {step[1]} 段"
        if line.startswith(("qa:", "qa jobs=", "FLAG ", "LISTENED ")):
            return "语音识别核对"
        if line.startswith(("f0", "measured ")):
            return "音高复查"
        if line.startswith(("Loading", "model ready", "synth ", "jobs=")):
            return "加载模型"
        if re.match(r"\d{4}-\d\d-\d\d ", line):
            break
    return state


def request_stop(home, job):
    current = background(home)
    if (
        not current.get("active")
        or current["id"] != job.get("id")
        or not re.fullmatch(r"[a-f0-9]{32}", current["id"])
    ):
        return False
    save(home / ("stop-" + current["id"]), "pause")
    return True


class Chapters(QTreeWidget):
    """Show the checked chapter outputs separately from work in progress."""

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setAccessibleName("全书章节进度，双击试听已验收章节")
        self.setRootIsDecorated(False)
        self.setHeaderLabels(["序号", "章节", "合成片段", "状态", "复听"])
        self.setColumnWidth(0, 68)
        self.setColumnWidth(2, 136)
        self.setColumnWidth(3, 132)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.setColumnWidth(4, 86)
        self.setStyleSheet("""
            QTreeWidget{outline:none;background:#13171b;border:1px solid #293239;border-radius:6px;color:#dce4ea;font-size:14px;}
            QTreeWidget::item{height:36px;border-bottom:1px solid #242c30;padding-left:9px;}
            QTreeWidget::item:selected{background:#203933;color:#9bead6;}
            QTreeWidget::item:hover{background:#21292e;}
            QHeaderView::section{border:none;background:#1e2429;color:#aab8c5;font-size:13px;padding:8px 9px;}
        """)
        self.itemActivated.connect(self.listen)
        self.itemClicked.connect(
            lambda row, col: self.listen(row, col) if col == 4 else None
        )
        self.snapshot = None

    def listen(self, row, column):
        i = self.indexOfTopLevelItem(row) + 1
        if i in self.checked:
            self.studio.transport.load(
                self.checked[i],
                row.text(1),
                "本章成品  ·  MP3",
                True,
                self.studio.lib.prefs["ffmpeg"],
            )

    def render(self, project, job, root, counts, totals):
        self.checked = exports(root)
        key = (root, tuple(c["title"] for c in project["chapters"]))
        if self.snapshot != key:
            self.clear()
            for i, ch in enumerate(project["chapters"], 1):
                QTreeWidgetItem(self, [f"{i:02}", ch["title"]])
            self.snapshot = key
            self.follow = None
        for i, count in enumerate(counts, 1):
            item = self.topLevelItem(i - 1)
            live = job["active"] and i == job["current"]
            ready = i in self.checked
            goal = totals.get(i, 0)
            item.setText(2, f"{count} / {goal}" if goal else "待分段")
            label = (
                "已验收"
                if ready
                else ("合成中" if count < goal else "质检与组装")
                if live
                else "待复查"
                if i in job["failed"]
                else "可续跑"
                if count
                else "待制作"
            )
            item.setText(3, label)
            item.setText(4, "▶  播放" if ready else "—")
            for c in [0, 2, 3, 4]:
                color = (
                    ACCENT
                    if (ready or live) and (c != 4 or ready)
                    else "#f2bc91"
                    if label == "待复查"
                    else MUTE
                )
                item.setForeground(c, QColor(color))
            if live and i != self.follow:
                self.scrollToItem(item)
                self.follow = i


def update_window(w):
    job = background(w.lib.home)
    if (
        not job
        or job.get("project") not in w.lib.projects
        or not re.fullmatch(r"[a-f0-9]{16}", job.get("run", ""))
    ):
        return
    active = job.get("active", False)
    if w.launching and not active and job.get("id") == w.last_job:
        return
    if w.launching and (active or job.get("id") != w.last_job):
        w.launching = False
    w.last_job = job.get("id")
    old = w.external
    w.external = job if active else {}
    p = w.lib.projects[job["project"]]
    root = w.lib.folder(p) / "runs" / job["run"]
    w.external_root = root
    locked = active and p["id"] == w.project["id"]
    w.editor.setReadOnly(locked)
    w.tempo.setDisabled(locked)
    w.voice_picker.setDisabled(locked)
    if locked:
        w.saved.setText("制作中 · 只读")
    elif not w.autosave.isActive():
        w.saved.setText("已保存")
    if w.runner.active or (not active and not old and w.runner.job):
        return
    if active:
        if not w.ticker.isActive():
            w.ticker.start()
        w.cancel.show()
        w.cancel.setText("  暂停制作")
        w.startbtn.setText("  查看进度")
    elif old:
        w.ticker.stop()
        w.cancel.hide()
        w.startbtn.setText("  开始制作")
        w.notify(job["stage"])
        w.history_rows()
    same = root == w.run_dir
    if same:
        counts, totals = w.have, w.totals
    else:
        counts, totals = progress(root, len(p["chapters"]))
    goal = sum(totals.values())
    ready = sum(counts)
    ch = job.get("current", 0)
    stamp = (
        root,
        (root / "session.log").stat().st_size
        if (root / "session.log").exists()
        else -1,
    )
    if stamp != getattr(w, "tail_stamp", None):
        w.tail_stamp = stamp
        w.worker_tail = tail(root / "session.log")
        w.log.setPlainText(w.worker_tail)
        w.log.moveCursor(w.log.textCursor().MoveOperation.End)
    if w.detail_btn.isHidden():
        w.detail_btn.show()
        w.toggle_detail(w.detail_btn.isChecked())
    w.report.render(p, job, root, counts, totals)
    current = stage(job, w.worker_tail)
    section = ""
    if ch and ch <= len(counts):
        section = f"第 {ch} 章   {counts[ch - 1]} / {totals.get(ch, 0)} 段    ·    "
    if active:
        minutes = max(0, int(time.time() - job["started"]) // 60)
        elapsed = (
            f"{minutes // 60} 小时 {minutes % 60} 分"
            if minutes >= 60
            else f"{minutes} 分钟"
        )
        current += f"    ·    已运行 {elapsed}    ·    关窗后继续"
    w.job_title.setText(
        f"{p['title']}    /    已验收 {len(w.report.checked)} / {len(counts)} 章"
    )
    reuse = f"（含上版复用 {job['reused']:,} 段）" if job.get("reused") else ""
    w.job_status.setText(
        f"{section}{current}    ·    全书合成 {ready:,} / {goal:,} 段{reuse}"
    )
    w.job_status.setWordWrap(True)
    w.job_meter.setRange(0, max(goal, 1))
    w.job_meter.setValue(ready)
    if active and same:
        w.overview.setText(
            f"已验收 {len(w.audio)}/{len(counts)} 章   ·   合成 {ready:,}/{goal:,} 段"
        )
        w.task_btn.setText(f"  第 {ch} 章 · 查看任务" if ch else "  查看制作任务")
    else:
        w.task_btn.setText("  查看制作任务")
    w.delivery = Path(job["delivery"]) if job.get("delivery") else root / "audio"
    w.result_folder.setVisible(w.delivery.is_dir())
