"""OPERO's agent cursor: no-op until installed, and a request from a worker thread moves the marker."""
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import core.agent_cursor as ac


def test_notify_without_install_does_nothing():
    ac._bridge = None
    ac.notify(10, 10, "click")  # must not raise


def test_marker_moves_when_requested_from_another_thread():
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError as e:  # e.g. CI Linux without libEGL: the cursor is a desktop feature
        import pytest
        pytest.skip(f"Qt is not available here: {e}")
    app = QApplication.instance() or QApplication([])
    assert ac.install() is True
    t = threading.Thread(target=lambda: ac.notify(300, 200, "click"))
    t.start()
    t.join()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        app.processEvents()
        if ac._widget.isVisible():
            break
        time.sleep(0.01)
    assert ac._widget.isVisible()
    assert ac._widget.pos().x() == 300 - 22 and ac._widget.pos().y() == 200 - 22
