"""AdPause Studio: окно программы (PySide6). Запуск: python app.py"""
from __future__ import annotations

import os
import random
import re
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# Голый `python app.py` берёт системный python без yt-dlp: если рядом есть .venv, перезапускаемся в нём.
if not getattr(sys, "frozen", False) and sys.prefix == sys.base_prefix:
    _venv = Path(__file__).parent / ".venv"
    _py = next((p for p in (_venv / "bin" / "python", _venv / "Scripts" / "python.exe") if p.exists()), None)
    if _py:
        os.execv(str(_py), [str(_py), *sys.argv])

from PySide6.QtCore import QObject, QRunnable, QSettings, QStandardPaths, QThreadPool, Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

import core
import theme

ROLE = Qt.ItemDataRole.UserRole
VIDEO_FILTER = "Видео (" + " ".join("*" + e for e in sorted(core.VIDEO_EXT)) + ")"


def is_url(s: str) -> bool:
    return bool(re.match(r"^https?://", s.strip(), re.I))


def app_dirs() -> dict:
    env = os.environ.get("ADPAUSE_HOME")
    base = Path(env) if env else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
    d = {"ads": base / "library" / "ads", "hold": base / "library" / "hold",
         "output": base / "output", "tmp": base / "tmp"}
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ библиотека
class DropList(QListWidget):
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            e.acceptProposedAction()


class Library(theme.Card):
    """Папка с роликами внутри программы: закидываешь файлы, выбираешь конкретный или случайный."""

    def __init__(self, title: str, folder: Path):
        super().__init__(title, "Перетащи видео в список или нажми «Добавить»")
        self.folder = folder
        self._dur: dict = {}
        self.list = DropList()
        self.list.files_dropped.connect(self.add_files)
        add, rm, op = QPushButton("＋  Добавить"), QPushButton("Удалить"), QPushButton("Папка")
        rm.setObjectName("ghost")
        op.setObjectName("ghost")
        add.clicked.connect(self.pick_files)
        rm.clicked.connect(self.remove_selected)
        op.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        row = QHBoxLayout()
        row.addWidget(add)
        row.addStretch(1)
        row.addWidget(rm)
        row.addWidget(op)
        self.body.addWidget(self.list, 1)
        self.body.addLayout(row)
        self.refresh()

    def files(self) -> list[Path]:
        return sorted(p for p in self.folder.iterdir() if p.suffix.lower() in core.VIDEO_EXT)

    def _duration(self, p: Path) -> float:
        try:
            key = (str(p), p.stat().st_mtime)
            if key not in self._dur:
                self._dur[key] = core.probe(p).duration
            return self._dur[key]
        except Exception:
            return 0.0

    def picked(self) -> Optional[Path]:
        it = self.list.currentItem()
        v = it.data(ROLE) if it else None
        return Path(v) if v else None

    def refresh(self):
        keep = self.picked()
        self.list.clear()
        sel = QListWidgetItem("Случайный из библиотеки")
        self.list.addItem(sel)
        for p in self.files():
            d = self._duration(p)
            it = QListWidgetItem(f"{p.name}   ·   {d:.1f} с" if d else p.name)
            it.setData(ROLE, str(p))
            self.list.addItem(it)
            if keep and p == keep:
                sel = it
        self.list.setCurrentItem(sel)

    def choose(self) -> Optional[Path]:
        p = self.picked()
        if p and p.exists():
            return p
        fs = self.files()
        return random.choice(fs) if fs else None

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Выбери видео", "", VIDEO_FILTER)
        if paths:
            self.add_files(paths)

    def add_files(self, paths):
        for s in paths:
            p = Path(s)
            if p.is_file() and p.suffix.lower() in core.VIDEO_EXT:
                shutil.copy2(p, core.unique_path(self.folder / p.name))
        self.refresh()

    def remove_selected(self):
        p = self.picked()
        if p and QMessageBox.question(self, "Удалить", f"Удалить {p.name} из библиотеки?") == QMessageBox.StandardButton.Yes:
            p.unlink(missing_ok=True)
            self.refresh()


# ------------------------------------------------------------------ задачи
@dataclass
class Job:
    id: int
    source: str
    ad: Path
    hold: Path
    params: core.Params
    ctl: core.Ctl
    runner: Optional[QRunnable] = None
    out: Optional[Path] = None
    finished: bool = False


class Signals(QObject):
    progress = Signal(int, float)
    status = Signal(int, str)
    done = Signal(int, str, str)   # id, путь результата, ошибка ("cancel" = отмена)


class Runner(QRunnable):
    _lock = threading.Lock()

    def __init__(self, job: Job, sig: Signals, tmp_root: Path, out_root: Path):
        super().__init__()
        self.job, self.sig, self.tmp_root, self.out_root = job, sig, tmp_root, out_root
        self.setAutoDelete(False)

    def run(self):
        j, s = self.job, self.sig
        tmp: Optional[Path] = None
        out: Optional[Path] = None
        try:
            if j.ctl.cancelled:
                raise core.Cancelled()
            tmp = Path(tempfile.mkdtemp(prefix=f"job{j.id}_", dir=self.tmp_root))
            base = 0.0
            if is_url(j.source):
                s.status.emit(j.id, "Скачиваю…")
                src = core.download(j.source.strip(), tmp, j.ctl, lambda p: s.progress.emit(j.id, p * 0.25))
                base = 0.25
            else:
                src = Path(j.source)
                if not src.is_file():
                    raise FileNotFoundError(f"Нет файла: {src}")
            with Runner._lock:   # имя результата резервируем, чтобы параллельные задачи не столкнулись
                out = core.unique_path(self.out_root / f"{src.stem}_ad.mp4")
                out.touch()
            s.status.emit(j.id, "Обрабатываю…")
            core.process(src, j.ad, j.hold, out, j.params, tmp, j.ctl,
                         progress=lambda p: s.progress.emit(j.id, base + p * (1 - base)),
                         on_plan=lambda T, D: s.status.emit(j.id, f"Пауза на {T:.1f} с · вставка {D:.1f} с"))
            s.done.emit(j.id, str(out), "")
        except core.Cancelled:
            if out:
                out.unlink(missing_ok=True)
            s.done.emit(j.id, "", "cancel")
        except Exception as e:
            if out:
                out.unlink(missing_ok=True)
            s.done.emit(j.id, "", str(e) or repr(e))
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ окно
HEADERS = ["Видео", "Вставка", "Hold", "Прогресс", "Статус"]


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AdPause Studio")
        self.resize(1200, 740)
        self.setAcceptDrops(True)
        self.dirs = app_dirs()
        self.pool = QThreadPool()
        self.jobs: dict[int, Job] = {}
        self.next_id = 1
        self.sig = Signals()
        self.sig.progress.connect(self.on_progress)
        self.sig.status.connect(self.on_status)
        self.sig.done.connect(self.on_done)
        self.cfg = QSettings()
        self._build()
        self._load_settings()

    # --- интерфейс
    def _build(self):
        title = QLabel("AdPause Studio")
        title.setObjectName("h1")
        sub = QLabel("Рекламная пауза и hold-видео для вертикальных роликов")
        sub.setObjectName("sub")
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(title)
        head.addWidget(sub)

        # --- источник
        self.line = QLineEdit()
        self.line.setPlaceholderText("Вставь ссылку или путь к файлу")
        self.line.returnPressed.connect(self.add_from_line)
        b_file, b_add = QPushButton("Файл…"), QPushButton("В очередь")
        b_add.setObjectName("primary")
        b_file.clicked.connect(self.pick_sources)
        b_add.clicked.connect(self.add_from_line)
        src = theme.Card("Добавить видео", "Ссылка (TikTok и др.), файл или несколько файлов. Файлы можно просто перетащить в окно.")
        r = QHBoxLayout()
        r.setSpacing(10)
        r.addWidget(self.line, 1)
        r.addWidget(b_file)
        r.addWidget(b_add)
        src.body.addLayout(r)

        # --- очередь
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 130)

        b_cancel, b_clear = QPushButton("Отменить"), QPushButton("Очистить завершённые")
        b_open, b_dl = QPushButton("Открыть output"), QPushButton("Скачать в Загрузки")
        b_cancel.setObjectName("ghost")
        b_clear.setObjectName("ghost")
        b_cancel.clicked.connect(self.cancel_selected)
        b_clear.clicked.connect(self.clear_finished)
        b_open.clicked.connect(self.open_output)
        b_dl.clicked.connect(self.copy_to_downloads)
        btns = QHBoxLayout()
        btns.addWidget(b_cancel)
        btns.addWidget(b_clear)
        btns.addStretch(1)
        btns.addWidget(b_open)
        btns.addWidget(b_dl)
        queue = theme.Card("Очередь")
        queue.body.addWidget(self.table, 1)
        queue.body.addLayout(btns)

        left = QVBoxLayout()
        left.setSpacing(16)
        left.addWidget(src)
        left.addWidget(queue, 1)

        # --- настройки
        self.p_min, self.p_max = QDoubleSpinBox(), QDoubleSpinBox()
        for sp, v in ((self.p_min, 3.0), (self.p_max, 7.0)):
            sp.setRange(0.5, 120)
            sp.setSingleStep(0.5)
            sp.setValue(v)
            sp.setSuffix(" с")
        pr = QHBoxLayout()
        pr.setSpacing(8)
        pr.addWidget(self.p_min)
        pr.addWidget(QLabel("—"))
        pr.addWidget(self.p_max)
        self.s_jobs = QSpinBox()
        self.s_jobs.setRange(1, 8)
        self.s_jobs.setValue(2)
        self.s_jobs.valueChanged.connect(self.pool.setMaxThreadCount)
        self.pool.setMaxThreadCount(2)
        self.s_hold = QSpinBox()
        self.s_hold.setRange(20, 60)
        self.s_hold.setValue(38)
        self.s_hold.setSuffix(" %")
        self.s_blend = QSpinBox()
        self.s_blend.setRange(60, 400)
        self.s_blend.setSingleStep(20)
        self.s_blend.setValue(200)
        self.s_blend.setSuffix(" px")
        self.c_run = QCheckBox("Hold идёт во время паузы")
        self.c_run.setChecked(True)
        st = theme.Card("Настройки")
        f = QFormLayout()
        f.setHorizontalSpacing(16)
        f.setVerticalSpacing(10)
        f.addRow("Пауза в момент (случайно)", pr)
        f.addRow("Задач одновременно", self.s_jobs)
        f.addRow("Высота hold", self.s_hold)
        f.addRow("Плавность стыка", self.s_blend)
        f.addRow(self.c_run)
        st.body.addLayout(f)

        self.ads = Library("Рекламные вставки", self.dirs["ads"])
        self.hold = Library("Hold-видео", self.dirs["hold"])

        right = QVBoxLayout()
        right.setSpacing(16)
        right.addWidget(st)
        right.addWidget(self.ads, 1)
        right.addWidget(self.hold, 1)

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addLayout(left, 3)
        body.addLayout(right, 2)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(18)
        root.addLayout(head)
        root.addLayout(body, 1)

    def _load_settings(self):
        g = self.cfg.value
        self.p_min.setValue(float(g("p_min", 3.0)))
        self.p_max.setValue(float(g("p_max", 7.0)))
        self.s_jobs.setValue(int(g("jobs", 2)))
        self.s_hold.setValue(int(g("hold_pct", 38)))
        self.s_blend.setValue(int(g("blend", 200)))
        self.c_run.setChecked(str(g("hold_runs", "true")).lower() == "true")

    def _save_settings(self):
        s = self.cfg.setValue
        s("p_min", self.p_min.value())
        s("p_max", self.p_max.value())
        s("jobs", self.s_jobs.value())
        s("hold_pct", self.s_hold.value())
        s("blend", self.s_blend.value())
        s("hold_runs", self.c_run.isChecked())

    def params(self) -> core.Params:
        return core.Params(self.p_min.value(), self.p_max.value(), self.s_hold.value() / 100,
                           self.s_blend.value(), self.c_run.isChecked())

    # --- добавление задач
    def pick_sources(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Выбери видео", "", VIDEO_FILTER)
        if paths:
            self.enqueue(paths)

    def add_from_line(self):
        t = self.line.text().strip()
        if not t:
            return
        self.enqueue(t.split() if is_url(t) else [t.strip("\"'")])
        self.line.clear()

    def dragEnterEvent(self, e):
        md = e.mimeData()
        e.acceptProposedAction() if (md.hasUrls() or md.hasText()) else e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        srcs = [u.toLocalFile() if u.isLocalFile() else u.toString() for u in md.urls()]
        if not srcs and md.hasText():
            srcs = md.text().split()
        self.enqueue(srcs)

    def enqueue(self, sources):
        if not self.ads.files() or not self.hold.files():
            QMessageBox.information(self, "Нужны ролики",
                                    "Добавь хотя бы один ролик в «Рекламные вставки» и в «Hold-видео».")
            return
        for s in sources:
            s = s.strip()
            if not s or (not is_url(s) and Path(s).suffix.lower() not in core.VIDEO_EXT):
                continue
            job = Job(self.next_id, s, self.ads.choose(), self.hold.choose(), self.params(), core.Ctl())
            self.next_id += 1
            self.jobs[job.id] = job
            self._add_row(job)
            job.runner = Runner(job, self.sig, self.dirs["tmp"], self.dirs["output"])
            self.pool.start(job.runner)

    def _add_row(self, job: Job):
        r = self.table.rowCount()
        self.table.insertRow(r)
        it = QTableWidgetItem(job.source if is_url(job.source) else Path(job.source).name)
        it.setData(ROLE, job.id)
        it.setToolTip(job.source)
        self.table.setItem(r, 0, it)
        self.table.setItem(r, 1, QTableWidgetItem(job.ad.name))
        self.table.setItem(r, 2, QTableWidgetItem(job.hold.name))
        bar = QProgressBar()
        bar.setRange(0, 100)
        cell = QWidget()
        cell.setObjectName("cell")
        lay = QHBoxLayout(cell)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.addWidget(bar)
        self.table.setCellWidget(r, 3, cell)
        self.table.setItem(r, 4, QTableWidgetItem("В очереди"))

    # --- сигналы задач
    def _row(self, jid: int) -> int:
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(ROLE) == jid:
                return r
        return -1

    def _bar(self, r: int) -> QProgressBar:
        return self.table.cellWidget(r, 3).findChild(QProgressBar)

    def on_progress(self, jid: int, frac: float):
        r = self._row(jid)
        if r >= 0:
            self._bar(r).setValue(int(frac * 100))

    def on_status(self, jid: int, text: str):
        r = self._row(jid)
        if r >= 0:
            self.table.item(r, 4).setText(text)

    def on_done(self, jid: int, out: str, err: str):
        job, r = self.jobs.get(jid), self._row(jid)
        if not job:
            return
        job.finished = True
        if r < 0:
            return
        item = self.table.item(r, 4)
        if err == "cancel":
            item.setText("Отменено")
            item.setForeground(QBrush(QColor(theme.MUTED)))
        elif err:
            item.setText("Ошибка: " + err[:160])
            item.setToolTip(err)
            item.setForeground(QBrush(QColor(theme.ERR)))
        else:
            job.out = Path(out)
            item.setText("Готово")
            item.setForeground(QBrush(QColor(theme.OK)))
            self._bar(r).setValue(100)

    # --- кнопки
    def _selected(self) -> list[Job]:
        rows = {i.row() for i in self.table.selectedIndexes()}
        return [self.jobs[self.table.item(r, 0).data(ROLE)] for r in sorted(rows)]

    def cancel_selected(self):
        for j in self._selected():
            if not j.finished:
                j.ctl.cancel()

    def copy_to_downloads(self):
        dl = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))
        dl.mkdir(parents=True, exist_ok=True)
        done = [j for j in self._selected() if j.out and j.out.exists()]
        if not done:
            QMessageBox.information(self, "Скачать", "Выбери готовые видео в списке.")
            return
        for j in done:
            shutil.copy2(j.out, core.unique_path(dl / j.out.name))
            r = self._row(j.id)
            if r >= 0:
                self.table.item(r, 4).setText("Готово · скопировано в Загрузки")

    def open_output(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.dirs["output"])))

    def clear_finished(self):
        for r in reversed(range(self.table.rowCount())):
            jid = self.table.item(r, 0).data(ROLE)
            if self.jobs[jid].finished:
                self.table.removeRow(r)
                del self.jobs[jid]

    def closeEvent(self, e):
        self._save_settings()
        for j in self.jobs.values():
            j.ctl.cancel()
        self.pool.clear()
        self.pool.waitForDone(5000)
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setOrganizationName("AdPauseStudio")
    app.setApplicationName("AdPauseStudio")
    theme.apply(app)
    w = MainWindow()
    if "--selfcheck" in sys.argv:     # проверка собранного приложения: окно, ffmpeg, yt-dlp
        try:
            import yt_dlp
            ytd = yt_dlp.version.__version__
        except Exception as e:
            ytd = f"нет ({e})"
        import subprocess
        ffv = subprocess.run([core.ffmpeg_exe(), "-version"], capture_output=True, text=True).stdout.splitlines()[:1]
        msg = f"ffmpeg: {ffv} | yt-dlp: {ytd} | данные: {w.dirs['output'].parent}"
        Path("selfcheck.txt").write_text(msg, encoding="utf-8")   # у windowed-сборки нет консоли
        try:
            print(msg)
        except Exception:             # консоль Windows (cp1252) не умеет кириллицу
            pass
        if "--shot" in sys.argv:      # скриншот окна для проверки дизайна
            w.show()
            app.processEvents()
            w.grab().save(sys.argv[sys.argv.index("--shot") + 1])
        sys.stdout.flush()
        os._exit(0)                   # жёсткий выход: фоновые потоки Qt не должны держать процесс
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
