"""TalkingHead male face in the HUD, driven by OPERO's viseme stream.

Chromium refuses ES modules from file://, so ui/face/ is served by a tiny
localhost server started here. The face is optional: if its files or
QtWebEngine are missing, TalkingFace.available is False and the HUD keeps
its own face.
"""
from __future__ import annotations

import json
import threading
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal, QUrl
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QSizePolicy

from core.logger import get_logger

log = get_logger(__name__)

FACE_DIR = Path(__file__).resolve().parent / "face"

_server: ThreadingHTTPServer | None = None
_server_lock = threading.Lock()


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def _ensure_server() -> int:
    """Start (once) a localhost server for the face folder; return its port."""
    global _server
    with _server_lock:
        if _server is None:
            handler = partial(_Quiet, directory=str(FACE_DIR))
            _server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=_server.serve_forever, daemon=True,
                             name="face-http").start()
        return _server.server_address[1]


def _files_present() -> bool:
    return (FACE_DIR / "index.html").is_file() and (FACE_DIR / "male.glb").is_file() \
        and (FACE_DIR / "three" / "build" / "three.module.js").is_file()


try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    _WEB_OK = True
except Exception as _e:  # QtWebEngine not installed
    log.warning("[Face] QtWebEngine unavailable: %s", _e)
    _WEB_OK = False
    QWebEngineView = object  # type: ignore[misc,assignment]


class TalkingFace(QWebEngineView if _WEB_OK else QObject):  # type: ignore[misc]
    """The male avatar widget. Thread-safe entry points: viseme_frames / mouth_close."""

    _js_sig = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.available = _WEB_OK and _files_present()
        if not self.available:
            if _WEB_OK:
                log.warning("[Face] face files missing in %s; using the built-in face.", FACE_DIR)
            return
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("background: transparent;")
        self.page().setBackgroundColor(QColor(0, 0, 0, 0))
        port = _ensure_server()
        self.load(QUrl(f"http://127.0.0.1:{port}/index.html"))
        self._js_sig.connect(self._run_js)

    def _run_js(self, code: str) -> None:
        self.page().runJavaScript(code)

    def viseme_frames(self, frames, hop: float, delay: float) -> None:
        """Thread-safe: mouth frames [level, openness, width] every `hop` s, starting `delay` s from now."""
        if not self.available:
            return
        payload = json.dumps([[float(f[0]), float(f[1]), float(f[2])] for f in frames])
        self._js_sig.emit(f"window.operoVisemes && window.operoVisemes({payload}, {float(hop)}, {max(0.0, delay) * 1000.0})")

    def mouth_close(self) -> None:
        if self.available:
            self._js_sig.emit("window.operoMouthClose && window.operoMouthClose()")
