"""Индикаторы длительных операций и заставка запуска."""
import math
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QHBoxLayout, QProgressBar, QWidget


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}:{seconds:02d}"


class WorkProgress(QWidget):
    changed = Signal(int, int, int)

    def __init__(self, parent):
        super().__init__(parent)
        self.serial = 0
        self.title = QLabel()
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.setMinimumWidth(120)
        self.bar.setStyleSheet("QProgressBar {border: none; border-radius: 4px; background: #dce8e3;}"
                               "QProgressBar::chunk {background: #1b7a57; border-radius: 4px;}")
        self.detail = QLabel()
        self.detail.setStyleSheet("color: #305348; font-weight: 600")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 8, 16, 8)
        row.setSpacing(16)
        row.addWidget(self.title)
        row.addWidget(self.bar, 1)
        row.addWidget(self.detail)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.refresh)
        self.changed.connect(self.update_count)
        self.hide()

    def begin(self, title, *, show_count=True):
        self.serial += 1
        self.show_count = show_count
        self.title.setText(title)
        self.started = self.stage = time.monotonic()
        self.total = self.done = 0
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.refresh()
        self.clock.start(500)
        self.show()
        return self.serial

    def update_count(self, serial, done, total):
        if serial != self.serial or not self.clock.isActive():
            return
        if total != self.total:
            self.stage = time.monotonic()
        self.done, self.total = done, total
        if total:
            self.bar.setValue(round(1000 * done / total))
        self.refresh()

    def refresh(self):
        now = time.monotonic()
        text = duration(now - self.started)
        if self.total:
            text = f"{self.done * 100 // self.total}%  ·  {text}"
            if self.show_count:
                text = f"{self.done} из {self.total}  ·  {text}"
            if self.done >= 2 and self.done < self.total and now - self.stage > 1:
                remaining = (now - self.stage) * (self.total - self.done) / self.done
                text += f"  ·  осталось ≈ {duration(math.ceil(remaining))}"
        else:
            text = f"В работе  ·  {text}"
        self.detail.setText(text)

    def finish(self, serial):
        if serial == self.serial:
            self.clock.stop()
            self.hide()


class InkSplash(QWidget):
    reveal_seconds = 1.15
    def __init__(self):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(460, 228)
        font_id = QFontDatabase.addApplicationFont(str(Path(__file__).parent / "assets" / "Caveat.ttf"))
        families = QFontDatabase.applicationFontFamilies(font_id)
        self.script = QFont(families[0] if families else "Segoe UI")
        self.script.setPixelSize(48)
        self.start = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(16)

    def paintEvent(self, event):
        elapsed = time.monotonic() - self.start
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#fbfcf9"))
        p.drawRoundedRect(self.rect(), 18, 18)
        reveal = min(1., elapsed / self.reveal_seconds)
        sweep = 460 * (1 - (1 - reveal) ** 2)
        p.save()
        p.setClipRect(QRectF(0, 0, sweep, 175))
        p.setPen(QColor("#e1ecec"))
        for y in range(30, 180, 20):
            p.drawLine(18, y, 442, y)
        p.setPen(QColor("#efc2b8"))
        p.drawLine(46, 14, 46, 174)
        p.setPen(QColor("#17374a"))
        p.setFont(self.script)
        p.drawText(QRectF(40, 42, 390, 78), Qt.AlignCenter, "Конспекты от руки")
        p.restore()
        stroke = QPainterPath()
        stroke.moveTo(84, 132)
        stroke.cubicTo(169, 119, 388, 120, 382, 128)
        stroke.cubicTo(375, 133, 218, 131, 156, 145)
        p.save()
        p.setPen(QPen(QColor("#1b7a57"), 3, Qt.SolidLine, Qt.RoundCap))
        length = stroke.length()
        fraction = min(1., max(0., (reveal - .22) / .64))
        path = QPainterPath(stroke.pointAtPercent(0))
        for i in range(1, int(120 * fraction) + 1):
            path.lineTo(stroke.pointAtPercent(stroke.percentAtLength(length * i / 120)))
        p.drawPath(path)
        if 0 < fraction < 1:
            tip = path.currentPosition()
            p.setPen(Qt.NoPen)
            for i in range(5):
                p.setBrush(QColor(27, 122, 87, 190 - i * 32))
                p.drawEllipse(tip.x() - 3 - i * 7, tip.y() - 2 + math.sin(elapsed * 9 + i) * (4 + i), 4, 4)
        p.restore()
        if reveal >= 1:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(27, 122, 87, round(85 + 50 * math.sin(elapsed * 5))))
            p.drawEllipse(149, 141, 7, 7)
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(0, 175, 460, 32), Qt.AlignCenter, "Открываю рабочее окно…")
        p.end()
