from PyQt6.QtCore import QPointF, Qt, QSize, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QStyle, QStyleOptionButton, QVBoxLayout, QWidget,
)

from . import __version__
from . import dictionary
from . import hotkey
from . import messages
from . import paths
from .speech import DEFAULT_DICTATION_MODEL, DICTATION_MODELS

_STYLE = (
    "QDialog { background: #15171c; }"
    "QLabel, QCheckBox { color: #e7e9ee; font-size: 12px; background: transparent; }"
    "QLabel#section { color: #f2f4f8; font-size: 13px; font-weight: 600; }"
    "QLabel#caption, QLabel#hint { color: #a3aab8; }"
    "QFrame#card { background: #1d2027; border: 1px solid #2a2e38; border-radius: 10px; }"
    "QLineEdit, QComboBox, QListWidget { background: #262a33; color: #f2f4f8; font-size: 12px;"
    " border: 1px solid #363c49; border-radius: 6px; padding: 0 9px; }"
    "QLineEdit, QComboBox { min-height: 28px; max-height: 28px; }"
    "QLineEdit:hover, QComboBox:hover { border-color: #4c5466; }"
    "QLineEdit:focus, QComboBox:focus { border-color: #3b82f6; }"
    "QCheckBox { spacing: 8px; }"
    "QCheckBox::indicator { width: 16px; height: 16px; background: #262a33;"
    " border: 1px solid #5a6377; border-radius: 4px; }"
    "QCheckBox::indicator:checked { background: #3b82f6; border-color: #3b82f6; }"
    "QCheckBox:focus::indicator { border-color: #bcd4fd; }"
    "QComboBox::drop-down { border: none; width: 22px; }"
    "QComboBox::down-arrow { image: none; }"
    "QComboBox QAbstractItemView { background: #262a33; color: #f2f4f8; border: 1px solid #363c49;"
    " selection-background-color: #3b82f6; outline: none; }"
    "QListWidget { padding: 4px; }"
    "QListWidget::item { border: none; }"
    "QPushButton { background: #3b82f6; color: white; border: 1px solid #3b82f6; font-size: 12px;"
    " border-radius: 6px; padding: 0 16px; min-height: 28px; max-height: 28px; }"
    "QPushButton:hover { background: #5b97f7; }"
    "QPushButton:focus { border-color: #bcd4fd; }"
    "QPushButton#secondary { background: #262a33; color: #f2f4f8; border: 1px solid #363c49; }"
    "QPushButton#secondary:hover { background: #2e3440; }"
    "QPushButton#secondary:focus { border-color: #3b82f6; }"
    "QPushButton#remove { background: transparent; color: #a3aab8; border: none; padding: 0; font-size: 16px; }"
    "QPushButton#remove:hover { color: #ffffff; background: #363c49; }"
)


DEFAULT_LANGUAGE = "en"
LANGUAGES = (
    ("English", "en"),
    ("Turkish", "tr"),
    ("German", "de"),
    ("French", "fr"),
    ("Spanish", "es"),
    ("Italian", "it"),
    ("Portuguese", "pt"),
    ("Dutch", "nl"),
    ("Polish", "pl"),
    ("Russian", "ru"),
    ("Ukrainian", "uk"),
    ("Arabic", "ar"),
    ("Chinese", "zh"),
    ("Japanese", "ja"),
    ("Korean", "ko"),
)


TRANSCRIPTION_MODES = (
    ("Smart", "smart"),
    ("Temiz", "clean"),
    ("Doğal", "verbatim"),
)
TRANSCRIPTION_HINTS = {
    "smart": "Formats the text and follows spoken edits. May rewrite long speech.",
    "clean": "Removes only filler words and accidental repeats. Usually adds about a second.",
    "verbatim": "Writes every word as spoken, including filler words.",
}
DICTATION_LANGUAGES = (("Automatic", ""), ("Türkçe", "tr-TR"))


class _Combo(QComboBox):
    """A list with a drawn arrow, because the stylesheet replaces the native one."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#a3aab8"), 1.5))
        x, y = self.width() - 15, self.height() / 2
        painter.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])
        painter.end()


class _Check(QCheckBox):
    """A checkbox with a drawn tick, for the same reason."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        box = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        center = QPointF(box.center()) + QPointF(0.5, 0.5)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("white"), 1.8))
        painter.drawPolyline([center + QPointF(-4, 0), center + QPointF(-1, 3), center + QPointF(4, -3)])
        painter.end()


def _card(title):
    """A titled group. Returns the frame and a grid of six equal columns."""
    frame = QFrame()
    frame.setObjectName("card")
    grid = QGridLayout(frame)
    grid.setContentsMargins(14, 10, 14, 12)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    for column in range(6):
        grid.setColumnStretch(column, 1)
        grid.setColumnMinimumWidth(column, 66)
    heading = QLabel(title)
    heading.setObjectName("section")
    grid.addWidget(heading, 0, 0, 1, 6)
    return frame, grid


def _field(caption, widget):
    """A control with its name above it."""
    box = QVBoxLayout()
    box.setSpacing(4)
    label = QLabel(caption)
    label.setObjectName("caption")
    label.setBuddy(widget)
    widget.setAccessibleName(caption)
    box.addWidget(label)
    box.addWidget(widget)
    return box


class VersionLink(QLabel):
    def __init__(self):
        super().__init__("v" + __version__)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("github.com/ruwiss/gemini_speech")
        self.setStyleSheet("color: #8d95a5; font-size: 11px;")

    def mousePressEvent(self, event):
        QDesktopServices.openUrl(QUrl("https://github.com/ruwiss/gemini_speech"))
        event.accept()


class ShortcutField(QLineEdit):
    _MODS = {
        Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta,
    }

    def __init__(self, allow_bare=False):
        super().__init__()
        self._allow_bare = allow_bare
        self._capturing = False
        self._previous = ""
        self.setReadOnly(True)
        self.setPlaceholderText("Click, then press the keys")
        self.owned = ""

    def mousePressEvent(self, event):
        self._previous = self.text()
        self._capturing = True
        self.setText("")
        self.setPlaceholderText("Press the keys")
        self.setFocus()
        event.accept()

    def focusOutEvent(self, event):
        if self._capturing:
            self._capturing = False
            self.setText(self._previous)
            self.setPlaceholderText("Click, then press the keys")
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if not self._capturing:
            event.ignore()
            return
        event.accept()
        if event.key() in self._MODS:
            return
        if event.key() == Qt.Key.Key_Escape:
            self._capturing = False
            self.setText(self._previous)
            return
        combo = _combo(event, self._allow_bare)
        if not combo:
            return
        self._capturing = False
        self.setPlaceholderText("Click, then press the keys")
        reason = hotkey.windows_conflict(combo, current=self.owned or self._previous)
        if reason:
            self.setText(self._previous)
            QMessageBox.warning(self.window(), messages.SHORTCUT_TITLE, reason)
            return
        self.setText(combo)


def _combo(event, allow_bare=False):
    mods = event.modifiers()
    parts = []
    if mods & Qt.KeyboardModifier.ControlModifier:
        parts.append("Ctrl")
    if mods & Qt.KeyboardModifier.AltModifier:
        parts.append("Alt")
    if mods & Qt.KeyboardModifier.ShiftModifier:
        parts.append("Shift")
    if mods & Qt.KeyboardModifier.MetaModifier:
        parts.append("Meta")
    key = event.key()
    if Qt.Key.Key_A <= key <= Qt.Key.Key_Z or Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
        name = chr(key)
    elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F12:
        name = "F%d" % (key - Qt.Key.Key_F1 + 1)
    elif key == Qt.Key.Key_Space:
        name = "Space"
    elif key == Qt.Key.Key_Escape:
        name = "Esc"
    else:
        name = ""
    if not name or (not parts and not allow_bare):
        return ""
    return "+".join(parts + [name])


class _PairRow(QWidget):
    def __init__(self, match, replacement, on_remove):
        super().__init__()
        self.match = match
        self.replacement = replacement
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(8)
        heard = QLabel(match)
        heard.setStyleSheet("color: #b7bcc8;")
        arrow = QLabel("→")
        arrow.setStyleSheet("color: #7d8490;")
        written = QLabel(replacement)
        remove = QPushButton("×")
        remove.setObjectName("remove")
        remove.setAccessibleName("Remove " + match)
        remove.setFixedSize(28, 28)
        remove.setAutoDefault(False)
        remove.clicked.connect(lambda _checked=False: on_remove())
        layout.addWidget(heard, 1)
        layout.addWidget(arrow)
        layout.addWidget(written, 1)
        layout.addWidget(remove)


class DictionaryWindow(QDialog):
    def __init__(self, pairs, on_change, parent):
        super().__init__(parent)
        self._on_change = on_change
        self._pairs = dictionary.normalize(pairs)
        self.setWindowTitle("Dictionary")
        self.setWindowIcon(QIcon(paths.ICON))
        self.setMinimumSize(460, 390)
        self.resize(460, 390)
        self.setStyleSheet(_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        fields = QHBoxLayout()
        fields.setSpacing(10)
        match_box = QVBoxLayout()
        match_box.setSpacing(6)
        match_box.addWidget(QLabel("Match"))
        self.match = QLineEdit()
        self.match.setPlaceholderText("Word in the transcript")
        self.match.returnPressed.connect(self._add)
        match_box.addWidget(self.match)
        replace_box = QVBoxLayout()
        replace_box.setSpacing(6)
        replace_box.addWidget(QLabel("Replace"))
        self.replacement = QLineEdit()
        self.replacement.setPlaceholderText("Write this instead")
        self.replacement.returnPressed.connect(self._add)
        replace_box.addWidget(self.replacement)
        fields.addLayout(match_box, 1)
        fields.addLayout(replace_box, 1)
        layout.addLayout(fields)
        add = QPushButton("Add")
        add.setAutoDefault(False)
        add.clicked.connect(self._add)
        layout.addWidget(add)
        self.list = QListWidget()
        self.list.setSpacing(2)
        self.list.itemDoubleClicked.connect(self._load_row)
        layout.addWidget(self.list, 1)
        hint = QLabel("Match ignores case. Replace is written exactly as you type it.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #b7bcc8;")
        layout.addWidget(hint)
        self._fill()

    def set_pairs(self, pairs):
        self._pairs = dictionary.normalize(pairs)
        self._fill()

    def _add(self):
        match = " ".join(self.match.text().split())
        replacement = " ".join(self.replacement.text().split())
        if not match or not replacement:
            return
        self._pairs = dictionary.normalize(self._pairs + [(match, replacement)])
        self.match.clear()
        self.replacement.clear()
        self.match.setFocus()
        self._fill()
        self._on_change(self._pairs)

    def _remove(self, match):
        self._pairs = [pair for pair in self._pairs if not dictionary.same(pair[0], match)]
        self._fill()
        self._on_change(self._pairs)

    def _load_row(self, item):
        row = self.list.itemWidget(item)
        if row is None:
            return
        self.match.setText(row.match)
        self.replacement.setText(row.replacement)
        self.replacement.setFocus()

    def _fill(self):
        self.list.clear()
        for match, replacement in self._pairs:
            item = QListWidgetItem()
            row = _PairRow(match, replacement, lambda match=match: self._remove(match))
            item.setSizeHint(QSize(0, 36))
            self.list.addItem(item)
            self.list.setItemWidget(item, row)


class Settings(QDialog):
    def __init__(self, on_save, on_close, on_dictionary):
        super().__init__()
        self._on_save = on_save
        self._on_close = on_close
        self._on_dictionary = on_dictionary
        self._pairs = []
        self._dictionary_window = None
        self.setWindowTitle("GeminiSpeechAPI")
        self.setWindowIcon(QIcon(paths.ICON))
        self.setMinimumWidth(500)
        self.setStyleSheet(_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("AI Studio API key")
        self.shortcut = ShortcutField()
        self.translate = ShortcutField()
        self.style = _Combo()
        self.style.addItem("Press to toggle", "toggle")
        self.style.addItem("Hold to talk", "hold")
        self.language = _Combo()
        for label, code in LANGUAGES:
            self.language.addItem(label, code)
        self.transcription = _Combo()
        for label, mode in TRANSCRIPTION_MODES:
            self.transcription.addItem(label, mode)
        self.dictation_model = _Combo()
        for model, label in DICTATION_MODELS.items():
            self.dictation_model.addItem(label, model)
        self.dictation_language = _Combo()
        for label, code in DICTATION_LANGUAGES:
            self.dictation_language.addItem(label, code)
        self.microphone = _Combo()
        self.microphone.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.microphone.setMinimumContentsLength(12)
        self._microphone_id = ""
        self.enhance_audio = _Check("Improve quiet speech")
        self.enhance_audio.setChecked(True)
        self.cancel = ShortcutField(allow_bare=True)
        self._dictionary_button = QPushButton("Open")
        self._dictionary_button.setObjectName("secondary")
        self._dictionary_button.setAutoDefault(False)
        self._dictionary_button.clicked.connect(self._open_dictionary)
        self._mode_hint = QLabel()
        self._mode_hint.setObjectName("hint")
        self.transcription.currentIndexChanged.connect(self._show_mode_hint)
        self._show_mode_hint()

        card, grid = _card("Dictation")
        grid.addLayout(_field("Transcript", self.transcription), 1, 0, 1, 3)
        grid.addLayout(_field("Language", self.dictation_language), 1, 3, 1, 3)
        grid.addWidget(self._mode_hint, 2, 0, 1, 6)
        grid.addLayout(_field("Model", self.dictation_model), 3, 0, 1, 3)
        grid.addLayout(_field("Dictionary", self._dictionary_button), 3, 3, 1, 3)
        layout.addWidget(card)

        card, grid = _card("Shortcuts")
        grid.addLayout(_field("Record", self.shortcut), 1, 0, 1, 2)
        grid.addLayout(_field("Translate", self.translate), 1, 2, 1, 2)
        grid.addLayout(_field("Cancel", self.cancel), 1, 4, 1, 2)
        grid.addLayout(_field("Keys", self.style), 2, 0, 1, 3)
        grid.addLayout(_field("Translate into", self.language), 2, 3, 1, 3)
        layout.addWidget(card)

        card, grid = _card("Microphone")
        self.microphone.setAccessibleName("Microphone")
        grid.addWidget(self.microphone, 1, 0, 1, 3)
        grid.addWidget(self.enhance_audio, 1, 3, 1, 3)
        layout.addWidget(card)

        card, grid = _card("Gemini API key")
        self.api_key.setAccessibleName("Gemini API key")
        grid.addWidget(self.api_key, 1, 0, 1, 6)
        layout.addWidget(card)

        self._save_button = QPushButton("Save")
        self._save_button.setMinimumWidth(96)
        self._save_button.setAutoDefault(False)
        self._save_button.clicked.connect(self._save)
        footer = QHBoxLayout()
        footer.addWidget(VersionLink())
        footer.addStretch(1)
        footer.addWidget(self._save_button)
        layout.addLayout(footer)

    def _show_mode_hint(self):
        self._mode_hint.setText(TRANSCRIPTION_HINTS[self.transcription.currentData()])

    def set_values(self, api_key, shortcut, translate, language, cancel, dictionary_words,
                   style, transcription, microphone, dictation_language="", enhance_audio=True,
                   dictation_model=DEFAULT_DICTATION_MODEL):
        self.api_key.setText(api_key)
        self.shortcut.owned = shortcut
        self.translate.owned = translate
        self.cancel.owned = cancel
        self.shortcut.setText(shortcut)
        self.translate.setText(translate)
        self.cancel.setText(cancel)
        index = self.language.findData(language)
        self.language.setCurrentIndex(index if index >= 0 else self.language.findData(DEFAULT_LANGUAGE))
        style_index = self.style.findData(style if style in ("hold", "toggle") else "toggle")
        self.style.setCurrentIndex(style_index if style_index >= 0 else 0)
        self.set_transcription(transcription)
        self.dictation_model.setCurrentIndex(max(0, self.dictation_model.findData(dictation_model)))
        dictation_index = self.dictation_language.findData(dictation_language)
        self.dictation_language.setCurrentIndex(max(0, dictation_index))
        self.enhance_audio.setChecked(enhance_audio)
        self._microphone_id = microphone or ""
        self._fill_mics(self._microphone_id)
        self._pairs = dictionary.normalize(dictionary_words)
        self._refresh_dictionary_button()
        if self._dictionary_window is not None:
            self._dictionary_window.set_pairs(self._pairs)

    def set_transcription(self, mode):
        index = self.transcription.findData(mode)
        self.transcription.setCurrentIndex(index if index >= 0 else 0)

    def showEvent(self, event):
        self._fill_mics(self.microphone.currentData() or self._microphone_id)
        super().showEvent(event)
        QTimer.singleShot(0, self._fit)

    def _fill_mics(self, selected):
        from .audio import input_devices
        self.microphone.blockSignals(True)
        self.microphone.clear()
        self.microphone.addItem("System default", "")
        chosen = 0
        for token, label in input_devices():
            self.microphone.addItem(label, token)
            if selected and token == selected:
                chosen = self.microphone.count() - 1
        if selected and chosen == 0:
            self.microphone.addItem("Saved microphone (unplugged)", selected)
            chosen = self.microphone.count() - 1
        self.microphone.setCurrentIndex(chosen)
        self.microphone.blockSignals(False)

    def _fit(self):
        layout = self.layout()
        layout.invalidate()
        layout.activate()
        hint = layout.sizeHint()
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        height = hint.height()
        self.resize(max(self.minimumWidth(), hint.width()), height)
        self.setFixedHeight(height)

    def _save(self):
        record = self.shortcut.text().strip()
        translate = self.translate.text().strip()
        cancel = self.cancel.text().strip() or "Esc"
        key = self.api_key.text().strip()
        language = self.language.currentData() or DEFAULT_LANGUAGE
        style = self.style.currentData() or "toggle"
        if style not in ("hold", "toggle"):
            style = "toggle"
        transcription = self.transcription.currentData() or "smart"
        microphone = self.microphone.currentData() or ""
        if record and translate and hotkey.same_shortcut(record, translate):
            QMessageBox.warning(self, messages.SHORTCUT_TITLE, messages.SHORTCUT_SAME)
            return
        if record:
            reason = hotkey.windows_conflict(record, current=self.shortcut.owned)
            if reason:
                QMessageBox.warning(self, messages.SHORTCUT_TITLE, reason)
                return
        if translate:
            reason = hotkey.windows_conflict(translate, current=self.translate.owned)
            if reason:
                QMessageBox.warning(self, messages.SHORTCUT_TITLE, reason)
                return
        cancel_reason = hotkey.windows_conflict(cancel, probe=False, current=self.cancel.owned)
        if cancel_reason:
            QMessageBox.warning(self, messages.SHORTCUT_TITLE, cancel_reason)
            return
        self._microphone_id = microphone
        self._on_save(
            key, record, translate, language, cancel, self._pairs, style, transcription, microphone,
            self.dictation_language.currentData() or "", self.enhance_audio.isChecked(),
            self.dictation_model.currentData(),
        )
        self._save_button.setText("Saved")
        QTimer.singleShot(1500, lambda: self._save_button.setText("Save"))

    def closeEvent(self, event):
        if self._dictionary_window is not None:
            self._dictionary_window.close()
        super().closeEvent(event)
        self._on_close()

    def _open_dictionary(self):
        window = self._dictionary_window
        if window is None:
            window = DictionaryWindow(self._pairs, self._dictionary_changed, self)
            self._dictionary_window = window
        else:
            window.set_pairs(self._pairs)
        window.show()
        window.raise_()
        window.activateWindow()
        window.match.setFocus()

    def _dictionary_changed(self, pairs):
        self._pairs = dictionary.normalize(pairs)
        self._refresh_dictionary_button()
        self._on_dictionary(self._pairs)

    def _refresh_dictionary_button(self):
        count = len(self._pairs)
        if count == 0:
            self._dictionary_button.setText("Add words")
        elif count == 1:
            self._dictionary_button.setText("Edit · 1 word")
        else:
            self._dictionary_button.setText("Edit · %d words" % count)
