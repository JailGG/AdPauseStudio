"""Оформление AdPause Studio: тёмная чистая тема, карточки, иконка."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout

ACCENT = "#7C5CFF"
OK = "#3DD68C"
ERR = "#FF6B6B"
MUTED = "#8B93A7"

QSS = """
* { font-size: 13px; }
QWidget { background: #0E1014; color: #E7E9EF; }
QLabel, QCheckBox { background: transparent; }
QFrame#card { background: #15181F; border: 1px solid #222733; border-radius: 14px; }
QWidget#cell { background: transparent; }

QLabel#h1 { font-size: 24px; font-weight: 700; }
QLabel#h2 { font-size: 14px; font-weight: 600; }
QLabel#sub, QLabel#hint { color: #8B93A7; }
QLabel#hint { font-size: 12px; }

QLineEdit, QSpinBox, QDoubleSpinBox {
    background: #0F1218; border: 1px solid #262B38; border-radius: 10px;
    padding: 9px 12px; selection-background-color: #7C5CFF; }
QSpinBox, QDoubleSpinBox { padding: 6px 12px; min-height: 22px; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #7C5CFF; }
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0px; border: none; }

QPushButton { background: #1C202A; border: 1px solid #2A3040; border-radius: 10px;
    padding: 9px 16px; color: #E7E9EF; }
QPushButton:hover { background: #232938; }
QPushButton:pressed { background: #191D27; }
QPushButton:disabled { color: #5B6275; }
QPushButton#primary { background: #7C5CFF; border: none; color: #FFFFFF; font-weight: 600; }
QPushButton#primary:hover { background: #8F74FF; }
QPushButton#primary:pressed { background: #6B4BEA; }
QPushButton#ghost { background: transparent; border: none; color: #8B93A7; padding: 9px 12px; }
QPushButton#ghost:hover { color: #E7E9EF; background: #1C202A; }

QTableWidget { background: transparent; border: none; gridline-color: transparent; outline: 0; }
QTableWidget::item { padding: 4px 10px; border-bottom: 1px solid #1B1F28; }
QTableWidget::item:selected, QTableWidget::item:selected:!active { background: #262046; color: #FFFFFF; }
QHeaderView { background: transparent; }
QHeaderView::section { background: transparent; color: #8B93A7; border: none;
    border-bottom: 1px solid #222733; padding: 8px 10px; font-weight: 500; }
QTableCornerButton::section { background: transparent; border: none; }

QProgressBar { background: #232938; border: none; border-radius: 4px;
    min-height: 8px; max-height: 8px; color: transparent; }
QProgressBar::chunk { background: #7C5CFF; border-radius: 4px; }

QListWidget { background: #0F1218; border: 1px dashed #2A3040; border-radius: 12px;
    padding: 6px; outline: 0; }
QListWidget::item { padding: 9px 10px; border-radius: 8px; color: #C9CEDB; }
QListWidget::item:selected, QListWidget::item:selected:!active { background: #2B2452; color: #FFFFFF; }
QListWidget::item:hover:!selected { background: #1A1E28; }

QCheckBox { spacing: 10px; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px;
    border: 1px solid #2A3040; background: #0F1218; }
QCheckBox::indicator:checked { background: #7C5CFF; border: 1px solid #7C5CFF; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #2A3040; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { height: 0; }
QToolTip { background: #1C202A; color: #E7E9EF; border: 1px solid #2A3040;
    padding: 6px 8px; border-radius: 6px; }
"""


class Card(QFrame):
    """Карточка с заголовком; содержимое добавляется в self.body."""

    def __init__(self, title: str = "", hint: str = ""):
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 16, 18, 16)
        self.body.setSpacing(12)
        if title:
            t = QLabel(title)
            t.setObjectName("h2")
            self.body.addWidget(t)
        if hint:
            h = QLabel(hint)
            h.setObjectName("hint")
            h.setWordWrap(True)
            self.body.addWidget(h)


def make_icon_image(size: int = 512) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor("#9B7BFF"))
    g.setColorAt(1, QColor("#5636E0"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    m = size * 0.06
    p.drawRoundedRect(QRectF(m, m, size - 2 * m, size - 2 * m), size * 0.22, size * 0.22)
    p.setBrush(QColor("white"))
    bw, bh, gap = size * 0.13, size * 0.40, size * 0.10
    x0, y0 = (size - (2 * bw + gap)) / 2, (size - bh) / 2
    for i in (0, 1):
        p.drawRoundedRect(QRectF(x0 + i * (bw + gap), y0, bw, bh), bw * 0.3, bw * 0.3)
    p.end()
    return img


def app_icon() -> QIcon:
    return QIcon(QPixmap.fromImage(make_icon_image(256)))


def _check_mark() -> str:
    """Галочка для чекбокса: рисуем PNG и кладём во временную папку."""
    import tempfile
    from pathlib import Path
    from PySide6.QtGui import QPen
    img = QImage(36, 36, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("white"), 4.5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawPolyline([QPointF(9, 19), QPointF(15.5, 25.5), QPointF(27, 11)])
    p.end()
    path = Path(tempfile.gettempdir()) / "adpause_check.png"
    img.save(str(path))
    return path.as_posix()


def apply(app: QApplication):
    app.setStyle("Fusion")
    qss = QSS
    try:
        qss += "QCheckBox::indicator:checked { image: url(%s); }\n" % _check_mark()
    except Exception:
        pass
    app.setStyleSheet(qss)
    app.setWindowIcon(app_icon())
