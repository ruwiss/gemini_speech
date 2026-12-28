import json
import os
import sys

from PyQt6.QtCore import QObject, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QIcon, QPixmap, QColor
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import desktop
from . import dictionary
from . import focus
from . import hotkey
from . import indicator
from . import messages
from . import paste
from . import paths
from . import recovery
from . import speech
from .audio import Recorder, level
from .settings import DEFAULT_LANGUAGE, TRANSCRIPTION_MODES, Settings


class _Update(QThread):
    found = pyqtSignal(str)
    ready = pyqtSignal(str, str)

    def run(self):
        from . import update
        try:
            info = update.check()
            if not info:
                return
            self.found.emit(info["version"])
            path = update.download(info)
        except Exception as exc:
            update._log("failed: %s" % exc)
            return
        self.ready.emit(path, info["version"])


class _Finish(QThread):
    def __init__(self, recording, manual):
        super().__init__()
        self.recording = recording
        self.manual = manual
        self.target = paste.foreground_window()
        self.result = None

    def run(self):
        try:
            self.result = self.recording.finish()
        except Exception as exc:
            self.result = recovery.Result(error=str(exc)[:80] or messages.REQUEST_FAILED)


def _qt_log(mode, _context, message):
    from .crashlog import note
    note("qt %s: %s" % (mode, message))


TRANSCRIPTS = {mode for _, mode in TRANSCRIPTION_MODES}

_INSTANCE_NAME = "Local\\GeminiSpeechAPI.single"
_SHOW_NAME = "Local\\GeminiSpeechAPI.show"
_INSTANCE_HANDLE = None
_SHOW_HANDLE = None


def _kernel32():
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    return kernel32


def _claim_single_instance():
    global _INSTANCE_HANDLE, _SHOW_HANDLE
    if sys.platform != "win32":
        return True
    kernel32 = _kernel32()
    kernel32.SetLastError(0)
    _INSTANCE_HANDLE = kernel32.CreateMutexW(None, False, _INSTANCE_NAME)
    if kernel32.GetLastError() == 183:
        # The tray app has no window, so a second launch opens Settings in the first.
        event = kernel32.OpenEventW(0x0002, False, _SHOW_NAME)
        if event:
            kernel32.SetEvent(event)
            kernel32.CloseHandle(event)
        return False
    _SHOW_HANDLE = kernel32.CreateEventW(None, False, False, _SHOW_NAME)
    return True


def _show_requested():
    if not _SHOW_HANDLE:
        return False
    return _kernel32().WaitForSingleObject(_SHOW_HANDLE, 0) == 0


def main():
    from PyQt6.QtCore import Qt, qInstallMessageHandler
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GeminiSpeech.GeminiSpeechAPI")
    if not _claim_single_instance():
        return
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseSoftwareOpenGL)
    qInstallMessageHandler(_qt_log)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    if sys.platform.startswith("linux"):
        app.setDesktopFileName("gemini-speech-api")
    # Held here: the garbage collector otherwise frees it, taking the tray and timers.
    tray_app = GeminiSpeech()
    tray_app.start()
    app.exec()
    os._exit(0)


class GeminiSpeech(QObject):
    def __init__(self):
        super().__init__()
        self.shortcut = "Alt+Z"
        self.translate = "Alt+X"
        self.language = DEFAULT_LANGUAGE
        self.cancel = "Esc"
        self.api_key = ""
        self.dictionary = []
        self.style = "toggle"
        self.transcription = "smart"
        self.microphone = ""
        self.dictation_language = ""
        self.dictation_model = speech.DEFAULT_DICTATION_MODEL
        self.enhance_audio = True
        self._hold_shortcut = ""
        self._hold_seen = False
        self._hold_up = 0
        self._unpasted = ""
        self._target = None
        self._recording_started = 0.0
        self.recorder = Recorder()
        self.indicator = indicator.Indicator()
        self.keys = hotkey.Hotkey()
        self.keys.failed.connect(self._fail)
        self.settings = Settings(self.save_settings, self._settings_closed, self.save_dictionary)
        self._quitting = False
        self.busy = False
        self._job = None
        self._saved_audio = None
        self._live = None
        self._warm = None
        self._rewarm_at = 0.0
        self._stopping = False
        self._finish_token = 0
        self._updating = False
        self._update_job = None
        self._pending_update = None
        self._load()
        self.tray = QSystemTrayIcon(self._dot(False))
        QApplication.instance().setWindowIcon(QIcon(paths.ICON))
        self.tray.setToolTip("GeminiSpeechAPI")
        self.menu = QMenu()
        self._copy_action = QAction("Copy text", self.menu)
        self._copy_action.setVisible(False)
        self._copy_action.triggered.connect(self._copy_unpasted)
        settings = QAction("Settings", self.menu)
        settings.triggered.connect(self.show_settings)
        quit_ = QAction("Quit", self.menu)
        quit_.triggered.connect(self.quit)
        self.menu.addAction(self._copy_action)
        self._retry_action = self.menu.addAction("Retry last recording", self._retry_recording)
        self._forget_action = self.menu.addAction("Forget recording", self._forget_recording)
        self._forget_recording()
        self.menu.aboutToShow.connect(self._sync_recovery)
        self.menu.addAction(settings)
        transcript_menu = self.menu.addMenu("Transcript")
        transcript_group = QActionGroup(transcript_menu)
        self._transcript_actions = {}
        for label, mode in TRANSCRIPTION_MODES:
            action = transcript_menu.addAction(label)
            action.setCheckable(True)
            action.setData(mode)
            transcript_group.addAction(action)
            self._transcript_actions[mode] = action
        self._transcript_actions[self.transcription].setChecked(True)
        transcript_group.triggered.connect(self._select_transcription)
        self.menu.addAction(quit_)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._activated)
        self.cancel_watch = QTimer()
        self.cancel_watch.setInterval(40)
        self.cancel_watch.timeout.connect(self._watch_cancel)

    def start(self):
        desktop.start()
        self._arm_shortcut()
        from .crashlog import note
        note("tray shown")
        QTimer.singleShot(0, self.tray.show)
        self.cancel_watch.start()
        self._sync_tip()
        self._ensure_warm()
        QTimer.singleShot(4000, self._check_update)
        self._update_timer = QTimer()
        self._update_timer.setInterval(6 * 60 * 60 * 1000)
        self._update_timer.timeout.connect(self._check_update)
        self._update_timer.start()
        if not self.api_key:
            self.show_settings()

    def _check_update(self):
        if self._updating or self._quitting or self.recorder.active or self.busy:
            return
        self._updating = True
        job = _Update()
        job.found.connect(self._update_found, Qt.ConnectionType.QueuedConnection)
        job.ready.connect(self._update_ready, Qt.ConnectionType.QueuedConnection)
        job.finished.connect(self._update_finished)
        job.finished.connect(job.deleteLater)
        self._update_job = job
        job.start()

    def _update_finished(self):
        self._update_job = None
        if not self._pending_update:
            self._updating = False

    def _update_found(self, version):
        self.tray.showMessage("GeminiSpeechAPI", "Downloading version %s" % version, QSystemTrayIcon.MessageIcon.Information, 3000)

    def _update_ready(self, path, version):
        self._pending_update = (path, version)
        self._install_update()

    def _install_update(self):
        pending = self._pending_update
        if not pending or self._quitting:
            return
        if self.recorder.active or self.busy or self._stopping or self.settings.isVisible() or self._saved_audio:
            QTimer.singleShot(5000, self._install_update)
            return
        path, version = pending
        from . import update
        if sys.platform == "darwin":
            self._pending_update = None
            self._updating = False
            self.tray.showMessage("GeminiSpeechAPI", "Version %s is ready to install" % version, QSystemTrayIcon.MessageIcon.Information, 5000)
            update.launch(path)
            return
        self.tray.showMessage("GeminiSpeechAPI", "Installing version %s, the app will restart" % version, QSystemTrayIcon.MessageIcon.Information, 3000)
        QTimer.singleShot(1500, lambda: self._run_installer(path))

    def _run_installer(self, path):
        from . import update
        if self._quitting:
            return
        if self.recorder.active or self.busy or self._saved_audio:
            self._install_update()
            return
        if update.launch(path):
            self.quit()
            return
        self._pending_update = None
        self._updating = False
        self._overlay("error", "Update failed")

    def show_settings(self):
        self.keys.stop()
        self.settings.set_values(
            self.api_key, self.shortcut, self.translate, self.language, self.cancel, self.dictionary,
            self.style, self.transcription, self.microphone, self.dictation_language, self.enhance_audio,
            self.dictation_model,
        )
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _settings_closed(self):
        if self._quitting:
            return
        self._arm_shortcut()
        self._sync_tip()

    def _arm_shortcut(self):
        if self.settings.isVisible():
            self.keys.stop()
            return
        if self.shortcut or self.translate:
            self.keys.start(self.shortcut, self.translate)
        else:
            self.keys.stop()

    def save_settings(self, api_key, record, translate, language, cancel, dictionary_words,
                      style, transcription, microphone, dictation_language="", enhance_audio=True,
                      dictation_model=speech.DEFAULT_DICTATION_MODEL):
        self.api_key = api_key.strip()
        self.shortcut = record
        self.translate = translate
        self.language = language or DEFAULT_LANGUAGE
        self.cancel = cancel or "Esc"
        self.dictionary = dictionary.normalize(dictionary_words)
        self.style = style if style in ("hold", "toggle") else "toggle"
        self.transcription = transcription if transcription in TRANSCRIPTS else "smart"
        self._transcript_actions[self.transcription].setChecked(True)
        self.microphone = microphone or ""
        self.dictation_language = dictation_language
        self.dictation_model = dictation_model
        self.enhance_audio = enhance_audio
        self._store()
        self.settings.shortcut.owned = record
        self.settings.translate.owned = translate
        self.settings.cancel.owned = cancel
        self._arm_shortcut()
        self._sync_tip()
        self._ensure_warm()

    def _select_transcription(self, action):
        mode = action.data()
        if mode == self.transcription:
            return
        self.transcription = mode
        self.settings.set_transcription(mode)
        self._store()
        self._ensure_warm()

    def save_dictionary(self, pairs):
        self.dictionary = dictionary.normalize(pairs)
        self._store()
        self._ensure_warm()

    def _transcription_mode(self):
        # Temiz starts from the literal words and cleans them after the recording.
        return "SMART" if self.transcription == "smart" else "VERBATIM"

    def _warm_matches(self, warm):
        return (
            warm is not None
            and warm.fresh()
            and warm._key == self.api_key
            and not warm._language
            and warm._mode == self._transcription_mode()
            and warm._dictation_language == self.dictation_language
            and warm._dictation_model == self.dictation_model
            and warm._enhance_audio == self.enhance_audio
            and warm._vocabulary == dictionary.vocabulary(self.dictionary)
        )

    def _open_dictation(self):
        live = speech.LiveSession(
            self.api_key, mode=self._transcription_mode(),
            dictation_language=self.dictation_language, enhance_audio=self.enhance_audio,
            dictation_model=self.dictation_model,
            vocabulary=dictionary.vocabulary(self.dictionary),
        )
        live.open()
        return live

    def _ensure_warm(self):
        if self._quitting or not self.api_key or self._live is not None:
            return
        warm = self._warm
        if self._warm_matches(warm):
            return
        if warm is not None:
            warm.cancel()
        self._warm = self._open_dictation()

    def _take_live(self):
        warm = self._warm
        self._warm = None
        if not self._warm_matches(warm):
            if warm is not None:
                warm.cancel()
            warm = self._open_dictation()
        return warm

    def toggle(self, mode="record", hold=False):
        from .crashlog import note
        if self.busy or self.settings.isVisible():
            note("toggle skipped")
            return
        if self.recorder.active:
            self._clear_hold()
            self._finish()
            return
        if not self.api_key:
            note("toggle no api key")
            self._overlay("error", messages.API_KEY_MISSING)
            self.show_settings()
            return
        try:
            desktop.remember_focus()
            self._target = focus.capture()
            note("opening live session")
            if mode == "translate":
                live = speech.LiveSession(self.api_key, self.language, enhance_audio=self.enhance_audio)
                live.open()
            else:
                live = self._take_live()
            self._live = recovery.Recording(live, clean=mode != "translate" and self.transcription == "clean")
            self.recorder.on_chunk = self._live.push
            note("opening microphone")
            self.recorder.start(self.microphone)
            self._recording_started = __import__("time").monotonic()
            self._clear_hold()
            if hold:
                self._hold_shortcut = self.translate if mode == "translate" else self.shortcut
            note("microphone open")
            self._overlay("recording")
            note("indicator shown")
        except Exception as exc:
            self._drop_recording()
            self._overlay("error", str(exc)[:80])
            return
        self._sync_tray()
        note("toggle returned")

    def _clear_hold(self):
        self._hold_shortcut = ""
        self._hold_seen = False
        self._hold_up = 0

    def _watch_hold(self):
        shortcut = self._hold_shortcut
        if not shortcut or not self.recorder.active or self.busy or self._stopping:
            return
        if not self.keys.listening():
            return
        # One missed poll used to cut a hold. Wait until the keys have been up briefly.
        if hotkey.held(shortcut):
            self._hold_seen = True
            self._hold_up = 0
            return
        self._hold_up += 1
        released = (self._hold_seen and self._hold_up >= 2) or (not self._hold_seen and self._hold_up >= 3)
        if released:
            self._clear_hold()
            self._finish()

    def _refresh_preview(self):
        # The overlay cannot be shown in the same turn as QAudioSource start.
        # The first dot is deferred; text updates start on the next poll.
        live = self._live
        indicator = self.indicator
        if live is None or not self.recorder.active or self.busy:
            return
        if indicator._state != "recording" or not indicator.isVisible():
            return
        indicator.show_recording(dictionary.apply(live.preview(), self.dictionary))

    def _finish(self):
        if self._stopping or self.busy:
            return
        self._clear_hold()
        # A press that closes within two seconds is a misclick. Do not transcribe it.
        started = self._recording_started
        self._recording_started = 0.0
        if started and __import__("time").monotonic() - started < 2.0:
            self._drop_recording()
            self.busy = False
            self._sync_tray()
            self._overlay("hide")
            self._ensure_warm()
            return
        self._stopping = True
        self.busy = True
        self._overlay("busy")
        self._finish_token += 1
        token = self._finish_token
        self.recorder.mark()
        self._tail_quiet = 0
        self._tail_started = __import__("time").monotonic()
        QTimer.singleShot(40, lambda: self._watch_tail(token))

    def _watch_tail(self, token):
        if token != self._finish_token or self._quitting or not self.recorder.active:
            return
        elapsed = __import__("time").monotonic() - self._tail_started
        tail = self.recorder.since_mark()
        recent = tail[-int(0.08 * 32000):]
        if level(recent) >= 400:
            self._tail_quiet = 0
        else:
            self._tail_quiet += 40
        # The last word can still be in the driver. Keep it if it arrives, then stop at the quiet.
        if elapsed >= 0.7 or (elapsed >= 0.22 and self._tail_quiet >= 160):
            self._finish_capture(token)
            return
        QTimer.singleShot(40, lambda: self._watch_tail(token))

    def _finish_capture(self, token):
        if token != self._finish_token or self._quitting:
            return
        self.recorder.stop()
        self.recorder.on_chunk = None
        live = self._live
        self._live = None
        self._stopping = False
        self._sync_tray()
        if live is None:
            self.busy = False
            return
        self._start_job(live)

    def _start_job(self, recording, manual=False):
        job = _Finish(recording, manual)
        job.finished.connect(self._finish_ready, Qt.ConnectionType.QueuedConnection)
        job.finished.connect(job.deleteLater)
        self._job = job
        job.start()

    def _sync_recovery(self):
        for action in (self._retry_action, self._forget_action):
            action.setVisible(self._saved_audio is not None)
            action.setEnabled(not self.busy and not self.recorder.active)

    def _forget_recording(self):
        self._saved_audio = None
        self._sync_recovery()

    def _retry_recording(self):
        if self._saved_audio is None or self.busy or self.recorder.active:
            return
        if not self.api_key:
            self.show_settings()
            return
        self.busy = True
        self._overlay("busy")
        recording = self._saved_audio.retry(self.api_key, self.dictation_model)
        self._start_job(recording, manual=True)

    def _finish_ready(self):
        job = self._job
        self._job = None
        self.busy = False
        self._ensure_warm()
        if job.recording.cancelled:
            self._overlay("hide")
            return
        result = job.result
        text = dictionary.apply(result.text, self.dictionary)
        if result.error or result.used_preview:
            if not job.manual:
                self._saved_audio = job.recording.save()
        elif job.manual:
            self._forget_recording()
        self._sync_recovery()
        if not text.strip():
            self._overlay("error", result.error or messages.NO_SPEECH)
            if self._saved_audio:
                self.tray.showMessage("GeminiSpeechAPI", messages.RETRY_AVAILABLE)
        elif result.error:
            self._keep_unpasted(text, messages.INTERRUPTED)
        elif job.manual or (job.recording.switched and job.target != paste.foreground_window()):
            self._keep_unpasted(text, messages.RETRY_PREVIEW if result.used_preview else messages.RECOVERED)
        else:
            self._pasted(text, result)

    def _drop_recording(self):
        self._finish_token += 1
        self._stopping = False
        self._recording_started = 0.0
        self._clear_hold()
        self.recorder.on_chunk = None
        self.recorder.stop()
        live = self._live
        self._live = None
        if live is not None:
            live.cancel()

    def _pasted(self, text, result):
        lost = lambda: self._keep_unpasted(text, messages.FOCUS_LOST)
        if paste.paste_text(text, self._target, lost):
            self._unpasted = ""
            self._copy_action.setVisible(False)
            if result.used_preview:
                self._overlay("error", messages.SMART_UNFINISHED)
            elif result.uncleaned:
                self._overlay("error", messages.CLEANUP_SKIPPED)
            else:
                self._overlay("done")
        else:
            self._keep_unpasted(text)

    def _keep_unpasted(self, text, warning=""):
        self._unpasted = text
        self._copy_action.setVisible(True)
        if not paste.copy_text(text):
            self._overlay("error", messages.COPY_FAILED)
            return
        if warning:
            if warning == messages.RECOVERED:
                self._overlay("done")
                self.tray.showMessage("GeminiSpeechAPI", warning)
            else:
                self._overlay("error", warning)
            return
        snippet = " ".join(text.split())
        if len(snippet) > 90:
            snippet = snippet[:89] + "…"
        self._overlay("error", "%s — %s" % (messages.PASTE_FAILED, snippet))

    def _copy_unpasted(self):
        text = self._unpasted
        if not text:
            self._copy_action.setVisible(False)
            return
        if paste.copy_text(text):
            self.tray.showMessage("GeminiSpeechAPI", "Copied", QSystemTrayIcon.MessageIcon.Information, 2000)
        else:
            self._overlay("error", messages.COPY_FAILED)

    def _watch_cancel(self):
        if _show_requested() and not (self.recorder.active or self.busy):
            self.show_settings()
        error = self.keys.take_error()
        if error:
            self._fail(error)
        action = self.keys.take()
        if action:
            self.toggle(action, hold=self.style == "hold")
        self._watch_hold()
        self._refresh_preview()
        if self._job is not None:
            recording = self._job.recording
            if not recording.cancelled and hotkey.held(self.cancel, exact=False):
                recording.cancel()
            elif self._job.manual or recording.switched:
                self.indicator.show_busy(recording.progress())
            return
        if (self.recorder.active or self._stopping) and hotkey.held(self.cancel, exact=False):
            self._drop_recording()
            self.busy = False
            self._clear_hold()
            self._sync_tray()
            self._overlay("hide")
            self._ensure_warm()
            return
        if self._live is None and (self._warm is None or self._warm.done.is_set()):
            import time
            if time.monotonic() - self._rewarm_at > 2:
                self._rewarm_at = time.monotonic()
                self._ensure_warm()
        live = self._live
        if self.recorder.active and live is not None and not self.busy and live.full:
            self._finish()

    def _sync_tip(self):
        if self.api_key:
            self.tray.setToolTip("GeminiSpeechAPI is ready")
        else:
            self.tray.setToolTip("GeminiSpeechAPI: add an API key")

    def _fail(self, message):
        self._overlay("error", message[:80])

    def quit(self):
        if self._quitting:
            return
        self._quitting = True
        self.cancel_watch.stop()
        timer = getattr(self, "_update_timer", None)
        if timer is not None:
            timer.stop()
        desktop.stop()
        self.indicator.dismiss()
        self.settings.hide()
        self.tray.hide()
        self.keys.stop()
        if self._job is not None:
            self._job.recording.cancel()
        self._forget_recording()
        self._drop_recording()
        warm = self._warm
        self._warm = None
        if warm is not None:
            warm.cancel()
        from .crashlog import note
        note("quit")
        app = QApplication.instance()
        if app is not None:
            app.quit()
        # The tray and the hotkey thread otherwise keep this process alive,
        # so the next launch finds the shortcuts still taken.
        os._exit(0)

    def _activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle(hold=False)

    def _load(self):
        path = paths.config_path()
        if not os.path.exists(path):
            return
        try:
            data = json.loads(open(path, encoding="utf-8").read())
        except Exception:
            return
        if "shortcut" in data:
            self.shortcut = data.get("shortcut") or ""
        if "translate" in data:
            self.translate = data.get("translate") or ""
        elif hotkey.same_shortcut(self.shortcut, self.translate):
            self.translate = ""
        if data.get("language"):
            self.language = data["language"]
        if data.get("cancel"):
            self.cancel = data["cancel"]
        if data.get("api_key"):
            self.api_key = data["api_key"]
        if isinstance(data.get("dictionary"), list):
            self.dictionary = dictionary.normalize(data["dictionary"])
        # A config from before this option has no style. Leave the press-to-toggle default.
        if data.get("style") in ("hold", "toggle"):
            self.style = data["style"]
        if data.get("transcription") in TRANSCRIPTS:
            self.transcription = data["transcription"]
        if data.get("microphone"):
            self.microphone = data["microphone"]
        if data.get("dictation_language") == "tr-TR":
            self.dictation_language = "tr-TR"
        if data.get("dictation_model") in speech.DICTATION_MODELS:
            self.dictation_model = data["dictation_model"]
        if isinstance(data.get("enhance_audio"), bool):
            self.enhance_audio = data["enhance_audio"]

    def _store(self):
        os.makedirs(os.path.dirname(paths.config_path()), exist_ok=True)
        open(paths.config_path(), "w", encoding="utf-8").write(
            json.dumps({
                "api_key": self.api_key,
                "shortcut": self.shortcut,
                "translate": self.translate,
                "language": self.language,
                "cancel": self.cancel,
                "dictionary": dictionary.dump(self.dictionary),
                "style": self.style,
                "transcription": self.transcription,
                "microphone": self.microphone,
                "dictation_language": self.dictation_language,
                "dictation_model": self.dictation_model,
                "enhance_audio": self.enhance_audio,
            }, ensure_ascii=False)
        )

    def _overlay(self, kind, message=""):
        # Showing the overlay in the same event-loop turn as QAudioSource start/stop aborts the frozen build.
        QTimer.singleShot(0, lambda: self._show_overlay(kind, message))

    def _show_overlay(self, kind, message):
        if kind == "recording":
            self.indicator.show_recording()
        elif kind == "busy":
            self.indicator.show_busy()
        elif kind == "done":
            self.indicator.show_done()
        elif kind == "error":
            self.indicator.show_error(message)
        elif kind == "hide":
            self.indicator.dismiss()

    def _sync_tray(self):
        self.tray.setIcon(self._dot(self.recorder.active))

    def _dot(self, listening):
        from PyQt6.QtGui import QPainter
        pix = QPixmap(32, 32)
        pix.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(0, 0, 0, 0))
        painter.setBrush(QColor(240, 78, 82) if listening else QColor(154, 160, 170))
        painter.drawEllipse(8, 8, 16, 16)
        painter.end()
        return QIcon(pix)
