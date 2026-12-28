import subprocess
import sys

from PyQt6.QtGui import QGuiApplication
from PyQt6.QtCore import QTimer

from . import focus


def foreground_window():
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.user32.GetForegroundWindow()
    return None


def paste_text(text, target=None, on_lost=None):
    """Paste into target when given. Its window is brought back first, or on_lost is called."""
    text = (text or "").strip()
    if not text:
        return False
    if sys.platform.startswith("linux"):
        from . import desktop
        return desktop.paste(text)
    if not copy_text(text):
        return False
    if target is None:
        QTimer.singleShot(40, _press)
    else:
        focus.restore(target)
        QTimer.singleShot(40, lambda: _press_in(target, on_lost, 12))
    return True


def _press_in(target, on_lost, tries):
    if focus.active(target):
        _press()
    elif tries > 0:
        QTimer.singleShot(40, lambda: _press_in(target, on_lost, tries - 1))
    elif on_lost is not None:
        on_lost()


def copy_text(text):
    """Clipboard only. Used when the keystroke paste did not land."""
    text = (text or "").strip()
    if not text:
        return False
    if sys.platform.startswith("linux"):
        from . import desktop
        return desktop.copy_text(text)
    try:
        QGuiApplication.clipboard().setText(text)
    except Exception:
        return False
    return True


def _press():
    if sys.platform == "win32":
        import ctypes
        user32 = ctypes.windll.user32
        user32.keybd_event(0x11, 0, 0, 0)
        user32.keybd_event(0x56, 0, 0, 0)
        user32.keybd_event(0x56, 0, 2, 0)
        user32.keybd_event(0x11, 0, 2, 0)
        return
    if sys.platform == "darwin":
        subprocess.Popen([
            "osascript", "-e",
            'tell application "System Events" to keystroke "v" using command down',
        ])
        return
