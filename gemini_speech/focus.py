"""Remember the input that was active when recording started, and return to it on Windows."""

import sys
from dataclasses import dataclass

# Starting from the tray or desktop leaves no input worth returning to.
_SHELL = {
    "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
    "TopLevelWindowForXamlIslands", "Progman", "WorkerW",
}
_MASK_KEY = 0xE8  # Unassigned by Windows, so no app reacts to it.
_API = None


@dataclass(frozen=True)
class Target:
    window: int
    control: int
    thread: int


def capture():
    """The active input, or None when there is nothing to return to."""
    if sys.platform != "win32":
        return None
    user32, kernel32, info_type = _api()
    window = user32.GetForegroundWindow()
    if not window or _class_name(window) in _SHELL:
        return None
    thread, process = _owner(window)
    if process == kernel32.GetCurrentProcessId():
        return None
    return Target(window, _focused(thread), thread)


def active(target):
    """True when the target window is in front and its control has the focus."""
    user32, _, _ = _api()
    if user32.GetForegroundWindow() != target.window:
        return False
    return not _movable(target) or _focused(target.thread) == target.control


def restore(target):
    """Ask Windows to bring the input back. The switch lands shortly after, so check active()."""
    user32, kernel32, _ = _api()
    # A window handle can be reused after the window closes.
    if not user32.IsWindow(target.window) or _owner(target.window)[0] != target.thread:
        return False
    # Sharing input with a frozen app would freeze this one too.
    if user32.IsHungAppWindow(target.window):
        return False
    if active(target):
        return True
    own = kernel32.GetCurrentThreadId()
    front = user32.GetForegroundWindow()
    threads = {target.thread}
    if front and not user32.IsHungAppWindow(front):
        threads.add(_owner(front)[0])
    # Windows only lets the active app hand over the foreground. Joining its input grants that.
    joined = [t for t in threads if t and t != own and user32.AttachThreadInput(own, t, True)]
    try:
        if front != target.window:
            if user32.IsIconic(target.window):
                user32.ShowWindow(target.window, 9)
            user32.SetForegroundWindow(target.window)
        if _movable(target) and _focused(target.thread) != target.control:
            user32.SetFocus(target.control)
    finally:
        for thread in joined:
            user32.AttachThreadInput(own, thread, False)
    return True


def mask_menu_key():
    """Releasing Alt or Win alone opens a menu and takes the focus from the input.

    Windows hides the shortcut's letter from the active app, so the app sees only the
    modifier. A key without a function makes it an ordinary key combination again.
    """
    user32, _, _ = _api()
    if any(user32.GetAsyncKeyState(code) & 0x8000 for code in (0x12, 0x5B, 0x5C)):
        user32.keybd_event(_MASK_KEY, 0, 0, 0)
        user32.keybd_event(_MASK_KEY, 0, 2, 0)


def _movable(target):
    user32, _, _ = _api()
    return bool(
        target.control and target.control != target.window
        and user32.IsChild(target.window, target.control)
    )


def _focused(thread):
    import ctypes
    user32, _, info_type = _api()
    info = info_type()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetGUIThreadInfo(thread, ctypes.byref(info)):
        return 0
    return info.hwndFocus or 0


def _owner(window):
    import ctypes
    from ctypes import wintypes
    process = wintypes.DWORD()
    thread = _api()[0].GetWindowThreadProcessId(window, ctypes.byref(process))
    return thread, process.value


def _class_name(window):
    import ctypes
    name = ctypes.create_unicode_buffer(256)
    _api()[0].GetClassNameW(window, name, 256)
    return name.value


def _api():
    global _API
    if _API is not None:
        return _API
    import ctypes
    from ctypes import wintypes

    class GuiThreadInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    # Private handles, so these types do not change ctypes.windll for other modules.
    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32")
    hwnd, dword, flag = wintypes.HWND, wintypes.DWORD, wintypes.BOOL
    for name, result, arguments in (
        ("GetForegroundWindow", hwnd, []),
        ("SetForegroundWindow", flag, [hwnd]),
        ("SetFocus", hwnd, [hwnd]),
        ("ShowWindow", flag, [hwnd, ctypes.c_int]),
        ("IsWindow", flag, [hwnd]),
        ("IsIconic", flag, [hwnd]),
        ("IsHungAppWindow", flag, [hwnd]),
        ("IsChild", flag, [hwnd, hwnd]),
        ("GetClassNameW", ctypes.c_int, [hwnd, wintypes.LPWSTR, ctypes.c_int]),
        ("GetWindowThreadProcessId", dword, [hwnd, ctypes.POINTER(dword)]),
        ("GetGUIThreadInfo", flag, [dword, ctypes.POINTER(GuiThreadInfo)]),
        ("AttachThreadInput", flag, [dword, dword, flag]),
        ("GetAsyncKeyState", ctypes.c_short, [ctypes.c_int]),
        ("keybd_event", None, [wintypes.BYTE, wintypes.BYTE, dword, ctypes.c_size_t]),
    ):
        function = getattr(user32, name)
        function.restype = result
        function.argtypes = arguments
    kernel32.GetCurrentThreadId.restype = dword
    kernel32.GetCurrentProcessId.restype = dword
    _API = (user32, kernel32, GuiThreadInfo)
    return _API
