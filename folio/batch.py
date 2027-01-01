"""Non-interactive chapter production. Keep the supervisor alive when the window closes."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from .core import (
    ENGINE,
    Library,
    certify,
    clean_title,
    exports,
    read,
    save,
    record_event,
)
from .reading import narration_text


def acquire(home):
    """The OS releases this lock even when a worker crashes."""
    stream = (home / "batch.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        raise RuntimeError("本工作区已有制作任务") from None
    return stream


def background(home):
    info = read(home / "production.json", {})
    if not info or not info.get("active"):
        return info
    try:
        acquire(home).close()
    except RuntimeError:
        return info
    return dict(info, active=False, stage="进程已中断，可续跑")


def stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_copy(src, target, ffmpeg):
    """Return a stamp for the verified delivery without replacing another edition."""
    before = stamp(src)
    subprocess.run(
        [
            ffmpeg or "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-nostdin",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        ],
        check=True,
        timeout=600,
        stdout=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if stamp(src) != before:
        raise ValueError("解码时源文件已变化")
    if not target:
        return before
    target.mkdir(parents=True, exist_ok=True)
    dst = target / src.name
    original = digest(src)
    if dst.exists():
        if digest(dst) != original:
            raise FileExistsError("已有其他版本的同名成品，保留原文件")
    else:
        with tempfile.NamedTemporaryFile(
            dir=target, suffix=".partial", delete=False
        ) as f:
            tmp = Path(f.name)
        try:
            shutil.copyfile(src, tmp)
            if original != digest(tmp) or stamp(src) != before:
                raise ValueError("导出校验未通过")
            # Atomic publication without an overwrite race if another file appears.
            if os.name == "nt":
                tmp.rename(dst)
            else:
                os.link(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
    if stamp(src) != before:
        raise ValueError("导出时源文件已变化")
    return stamp(dst)


class Batch:
    def __init__(self, home, run, delivery=None):
        self.home = Path(home).resolve()
        self.run = Path(run).resolve()
        self.delivery = Path(delivery) if delivery else None
        self.config = read(self.run / "book.json")
        self.lib = Library(self.home)
        p = self.lib.projects[self.config["slug"]]
        if self.lib.run_folder(p) != self.run:
            raise ValueError("项目已变化，请重新启动任务")
        self.titles = {
            i: clean_title(ch["title"]) for i, ch in enumerate(p["chapters"], 1)
        }
        self.accepted = {}
        self.job = dict(
            id=uuid4().hex,
            project=p["id"],
            run=self.run.name,
            title=p["title"],
            mode="全书",
            chapters=list(self.titles),
            started=time.time(),
            pid=os.getpid(),
            active=True,
            stage="准备",
            current=0,
            delivery=str(self.delivery or ""),
            failed=[],
        )
        self.stop_file = self.home / ("stop-" + self.job["id"])
        self.status_file = self.home / "production.json"
        self.log = self.run / "session.log"
        self.env = {
            **os.environ,
            "HF_HOME": self.config.get("hf_home") or self.lib.prefs["hf_home"],
            "FFMPEG_BINARY": self.config.get("ffmpeg")
            or self.lib.prefs["ffmpeg"]
            or "ffmpeg",
            "NUMBA_CACHE_DIR": str(self.home / "cache"),
            "PYTHONUTF8": "1",
            "HF_HUB_OFFLINE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for k in (
            "PYTHONPATH",
            "PYTHONHOME",
            "VIRTUAL_ENV",
            "QT_PLUGIN_PATH",
            "QML2_IMPORT_PATH",
        ):
            self.env.pop(k, None)
        if sys.platform.startswith("linux"):
            if self.env.get("LD_LIBRARY_PATH_ORIG"):
                self.env["LD_LIBRARY_PATH"] = self.env["LD_LIBRARY_PATH_ORIG"]
            else:
                self.env.pop("LD_LIBRARY_PATH", None)

    def update(self, stage):
        self.job.update(
            stage=stage, updated=time.time(), verified=sorted(self.accepted)
        )
        save(self.status_file, self.job)
        if self.delivery:
            folder = self.delivery.parent
            folder.mkdir(parents=True, exist_ok=True)
            summary = [
                self.job["title"],
                f"{stage}    已验收 {len(self.accepted)} / {len(self.titles)} 章",
                time.strftime("%Y-%m-%d %H:%M:%S"),
                "",
            ]
            for i, title in self.titles.items():
                if i in self.accepted:
                    state = "已验收"
                elif (
                    self.job["active"]
                    and self.job["current"] == i
                    and i not in self.job["failed"]
                ):
                    state = "制作中"
                else:
                    state = "待复查" if i in self.job["failed"] else "待制作"
                summary.append(f"{i:02}  {state}  {title}")
            save(folder / "制作进度.txt", "\n".join(summary) + "\n")

    def execute(self, *args):
        if self.stop_file.exists():
            raise InterruptedError("已暂停，进度已保留")
        cmd = [
            self.config["python"],
            "-B",
            "-u",
            "-X",
            "utf8",
            "-m",
            "pipeline.cli",
            "--book",
            str(self.run / "book.json"),
            *args,
        ]
        with self.log.open("ab", buffering=0) as f:
            f.write(
                (
                    "\n"
                    + time.strftime("%Y-%m-%d %H:%M:%S")
                    + "  "
                    + " ".join(args)
                    + "\n"
                ).encode()
            )
            proc = subprocess.Popen(
                cmd,
                cwd=ENGINE,
                env=self.env,
                stdout=f,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            while proc.poll() is None:
                if self.stop_file.exists():
                    if os.name == "nt":
                        subprocess.run(
                            [
                                str(
                                    Path(os.environ["SYSTEMROOT"])
                                    / "System32/taskkill.exe"
                                ),
                                "/PID",
                                str(proc.pid),
                                "/T",
                                "/F",
                            ],
                            stdout=f,
                            stderr=f,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                    else:
                        os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        if os.name != "nt":
                            os.killpg(proc.pid, signal.SIGKILL)
                        else:
                            proc.kill()
                        proc.wait(timeout=12)
                    raise InterruptedError("已暂停，进度已保留")
                time.sleep(1)
        return proc.returncode

    def check_build(self):
        """A skipped source would otherwise shift every following chapter number."""
        data = read(self.run / "build" / "chapters.json", [])
        if not isinstance(data, list) or len(data) != len(self.titles):
            raise ValueError(f"分段章数与原书不符，应有 {len(self.titles)} 章")
        project = self.lib.projects[self.job["project"]]
        for i, chapter in enumerate(data, 1):
            source = narration_text(project, project["chapters"][i - 1]["text"])
            try:
                body = "".join(
                    item["text"]
                    for section in chapter["sections"]
                    for item in section["items"]
                )
                if (
                    chapter["index"] == i
                    and chapter["title"] == self.titles[i]
                    and body.strip()
                    and "".join(body.split()) == "".join(source.split())
                ):
                    continue
            except (TypeError, KeyError):
                pass
            raise ValueError(f"第 {i} 章分段与原稿不符，请检查章节和正文")

    def reject(self, i, reason):
        # A receipt from an older run must not survive failed re-verification.
        self.accepted.pop(i, None)
        path = self.run / "verified.json"
        records = read(path, {})
        if records.pop(str(i), None) is not None:
            save(path, records)
        if i not in self.job["failed"]:
            self.job["failed"].append(i)
        with self.log.open("a", encoding="utf8") as f:
            f.write(f"\n第 {i} 章待复核 · {reason}\n")

    def produce(self, i):
        self.job["current"] = i
        if i not in exports(self.run):
            for attempt in range(3):
                self.update(
                    f"第 {i} 章 · "
                    + ("合成与质检" if not attempt else f"复检 {attempt}")
                )
                rc = self.execute("all", "--chapters", str(i))
                if rc == 0:
                    break
                if rc != 2:
                    raise RuntimeError(f"生产引擎异常退出 {rc}")
            else:
                raise ValueError("仍有需复查的片段")

        # Validate before core.certify publishes the receipt, even on resume.
        def verify(src):
            nonlocal delivered
            dest = self.delivery / src.name if self.delivery else src
            delivered = (
                src,
                dest,
                verify_copy(src, self.delivery, self.env["FFMPEG_BINARY"]),
            )

        delivered = None
        self.update(f"第 {i} 章 · 解码核验")
        certify(self.run, [i], validate=verify)
        self.accepted[i] = delivered
        if i in self.job["failed"]:
            self.job["failed"].remove(i)
        self.update(f"第 {i} 章已完成")

    def check_delivery(self):
        """Catch missing or modified files while later chapters were running."""
        current = exports(self.run)
        for i in self.job["chapters"]:
            if i in self.job["failed"]:
                continue
            try:
                src, dst, original = self.accepted[i]
                if current.get(i) == src and stamp(dst) == original:
                    continue
            except (KeyError, OSError):
                pass
            self.reject(i, "成品或交付文件缺失或已变化")
        self.job["current"] = 0
        if self.job["failed"]:
            self.job["failed"].sort()
            raise ValueError("待复核章节 " + "、".join(map(str, self.job["failed"])))

    def reuse_pronunciation(self):
        out = self.run / "output"
        receipt = out / "reuse.json"
        if not any(
            (out / f).exists()
            for f in ("manifest.jsonl", "qa.jsonl", "listened.jsonl", "reuse.json")
        ) and not any((out / "parts").glob("*.wav")):
            project = self.lib.projects[self.job["project"]]
            prior = self.lib.previous_pronunciation(project, self.run)
            if prior:
                self.update("核对上版录音与新读音")
                if self.execute("reuse", "--from-run", prior):
                    raise ValueError("复用检查未完成，请查看日志后续跑")
        n = read(receipt, {}).get("reused", 0)
        if isinstance(n, int) and n > 0:
            self.job["reused"] = n

    def work(self):
        for cmd in ("build", "pron"):
            self.update("分段" if cmd == "build" else "读音审计")
            if self.execute(cmd):
                raise ValueError("预检失败，请查看日志")
            if cmd == "build":
                self.check_build()
        self.reuse_pronunciation()
        for round_id in range(2):
            pending = self.job["failed"].copy() if round_id else self.job["chapters"]
            for i in pending:
                if self.stop_file.exists():
                    raise InterruptedError("已暂停，进度已保留")
                try:
                    self.produce(i)
                except InterruptedError:
                    raise
                except (
                    ValueError,
                    KeyError,
                    OSError,
                    RuntimeError,
                    subprocess.SubprocessError,
                ) as e:
                    self.reject(i, e)
                    self.update(f"第 {i} 章待复核")
        self.check_delivery()

    def start(self):
        with acquire(self.home):
            if sys.platform == "win32":
                import ctypes

                if getattr(sys, "frozen", False):
                    ctypes.windll.kernel32.SetDllDirectoryW(None)
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
            result = "进程已中断，可续跑"
            try:
                self.update("准备")
                record_event(self.home, dict(self.job, status="运行中"))
                self.work()
                result = "已完成"
            except Exception as e:
                result = str(e) or type(e).__name__
                raise
            finally:
                self.job["active"] = False
                try:
                    self.update(result)
                    record_event(self.home, dict(self.job, status=result))
                finally:
                    if sys.platform == "win32":
                        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


if __name__ == "__main__":
    Batch(*sys.argv[1:]).start()
