"""OPERO's own cursor: a visible marker where OPERO clicks, moves or drags.

The real mouse is still the one that moves (pyautogui). This overlay shows the
point OPERO is acting on, so you can see what it is doing. It is transparent to
mouse input, so it never catches a click.

Thread rules: install() must run on the Qt GUI thread (ui/proxy.py does this).
notify() can be called from any thread; it hands the request to the GUI thread
through a Qt signal. Without install(), notify() does nothing.
"""
from __future__ import annotations

from core.logger import get_logger

log = get_logger(__name__)

_bridge = None
_widget = None
SHOW_MS = 1200  # how long the marker stays before fading out


def install() -> bool:
    """Create the overlay on the GUI thread. Safe to call once; returns False without Qt."""
    global _bridge, _widget
    if _bridge is not None:
        return True
    try:
        from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
        from PyQt6.QtGui import QColor, QPainter, QPen
        from PyQt6.QtWidgets import QWidget
    except ImportError:
        return False

    class _Marker(QWidget):
        def __init__(self):
            super().__init__(None, Qt.WindowType.FramelessWindowHint
                             | Qt.WindowType.WindowStaysOnTopHint
                             | Qt.WindowType.Tool
                             | Qt.WindowType.WindowTransparentForInput)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.resize(44, 44)
            self._label = ""
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self.hide)

        def show_at(self, x: int, y: int, label: str) -> None:
            self._label = label
            self.move(x - 22, y - 22)
            self.show()
            self.raise_()
            self._timer.start(SHOW_MS)
            self.update()

        def paintEvent(self, _event):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor(0, 212, 255, 230), 3))
            p.setBrush(QColor(0, 212, 255, 60))
            p.drawEllipse(6, 6, 32, 32)
            p.setPen(QPen(QColor(0, 212, 255, 230), 2))
            p.drawLine(22, 0, 22, 44)
            p.drawLine(0, 22, 44, 22)

    class _Bridge(QObject):
        request = pyqtSignal(int, int, str)

    _widget = _Marker()
    _bridge = _Bridge()
    _bridge.request.connect(_widget.show_at)
    return True


def notify(x: int, y: int, label: str = "OPERO") -> None:
    """Show the agent marker at screen point (x, y). Safe from any thread; no-op if not installed."""
    if _bridge is None:
        return
    try:
        _bridge.request.emit(int(x), int(y), str(label))
    except Exception as e:
        log.debug("agent cursor not shown: %s", e)
