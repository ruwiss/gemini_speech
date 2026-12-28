"""Keep one failed recording in memory and retry dictation on the other model."""

from dataclasses import dataclass

from . import cleanup, messages, speech


@dataclass(frozen=True)
class SavedAudio:
    pcm: bytes
    language: str
    mode: str
    dictation_language: str
    enhance_audio: bool
    vocabulary: tuple = ()
    clean: bool = False

    def retry(self, key, model):
        live = speech.LiveSession(
            key, self.language, self.mode, dictation_language=self.dictation_language,
            enhance_audio=self.enhance_audio, dictation_model=model,
            vocabulary=self.vocabulary,
        )
        live.open()
        recording = Recording(live, self.clean)
        recording.push(self.pcm)
        return recording


@dataclass
class Result:
    text: str = ""
    error: str = ""
    used_preview: bool = False
    uncleaned: bool = False


class Recording:
    """Only the microphone writes until stop. The finish worker then takes over."""

    def __init__(self, live, clean=False):
        self.live = live
        self.clean = clean
        self._pcm = bytearray()
        self._previous = None
        self.cancelled = False

    @property
    def full(self):
        return len(self._pcm) >= speech.MAX_PCM

    @property
    def switched(self):
        return self._previous is not None

    def push(self, pcm):
        if self.cancelled or self.full:
            return
        pcm = pcm[:speech.MAX_PCM - len(self._pcm)]
        self._pcm.extend(pcm)
        if self.live.done.is_set():
            self._switch()
        else:
            self.live.push(pcm)

    def preview(self):
        if self.live.done.is_set() and self.live.error and not self.full:
            return "Still recording locally"
        return self.live.preview()

    def progress(self):
        live = self.live
        label = "Translation" if live._language else speech.DICTATION_MODELS[live._dictation_model]
        percent = min(100, live._sent * 100 // max(1, len(self._pcm)))
        return "Retrying · %s · %d%%" % (label, percent)

    def save(self):
        live = self.live
        return SavedAudio(bytes(self._pcm), live._language, live._mode,
                          live._dictation_language, live._enhance_audio,
                          live._vocabulary, self.clean)

    def cancel(self):
        self.cancelled = True
        self.live.cancel(wait=False)

    def _switch(self):
        old = self.live
        if self.cancelled or self.switched or old._language or old.limit_hit.is_set():
            return False
        if old.error in (messages.RECORDING_TOO_SHORT, messages.RECORDING_TOO_LONG,
                         messages.SSL_FAILED, messages.API_KEY_MISSING):
            return False
        if any(reason in old.error.lower() for reason in
               ("api key", "api_key", "permission denied", "unauthenticated", "401 ", "403 ")):
            return False
        model = next(m for m in speech.DICTATION_MODELS if m != old._dictation_model)
        self._previous = Result(old.text or old.preview(), old.error, old.used_preview)
        self.live = speech.LiveSession(
            old._key, mode=old._mode, dictation_language=old._dictation_language,
            enhance_audio=old._enhance_audio, dictation_model=model,
            vocabulary=old._vocabulary,
        )
        if self.cancelled:
            return False
        self.live.open()
        self.live.push(bytes(self._pcm))
        return True

    def finish(self):
        result = self._transcribe()
        if self.clean and result.text and not result.error and not self.cancelled:
            result.text, complete = cleanup.clean(self.live._key, result.text, lambda: self.cancelled)
            result.uncleaned = not complete
        return result

    def _transcribe(self):
        while not self.cancelled:
            try:
                text = self.live.finish()
            except RuntimeError as exc:
                text = self.live.preview()
                self.live.error = self.live.error or str(exc)
            # A Smart "delete everything" final should never restore previous speech.
            if self.live.error == messages.NO_SPEECH and self.live._smart_text == "":
                return Result()
            result = Result(text, self.live.error, self.live.used_preview)
            if not result.error and not result.used_preview:
                return result
            if self._switch():
                continue
            # Never splice two attempts together. Prefer a complete preview
            # over a disconnected prefix, then the longer of two partials.
            prior = self._previous
            if prior and result.error and (not prior.error or len(prior.text) > len(text)):
                return prior
            return result
        return Result()
