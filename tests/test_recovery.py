import unittest
from unittest.mock import patch

from gemini_speech import messages, recovery, speech


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sessions = []
        opened = patch.object(speech.LiveSession, "open", autospec=True, side_effect=self.sessions.append)
        opened.start()
        self.addCleanup(opened.stop)
        self.first = speech.LiveSession("key", mode="VERBATIM", dictation_language="tr-TR",
                                        enhance_audio=False, dictation_model="gemini-transcribe-live-1")
        self.recording = recovery.Recording(self.first)

    def test_disconnect_during_capture_replays_every_byte_once(self):
        self.recording.push(b"start")
        self.first.error = "high demand"
        self.first.text = "partial"
        self.first.done.set()
        self.recording.push(b"middle")
        self.recording.push(b"end")
        alternate, = self.sessions
        self.assertEqual(alternate._dictation_model, speech.DEFAULT_DICTATION_MODEL)
        self.assertEqual(alternate._dictation_language, "tr-TR")
        self.assertEqual(alternate._mode, "VERBATIM")
        self.assertFalse(alternate._enhance_audio)
        self.assertEqual(alternate._take(0), b"startmiddleend")
        alternate.text = "complete"
        self.assertEqual(self.recording.finish(), recovery.Result("complete"))

    def test_both_fail_then_manual_retry_uses_current_key_and_original_audio(self):
        self.recording.push(b"before")
        self.first.error = "offline"
        self.first.text = "longer partial"
        self.first.done.set()
        self.recording.push(b"during")
        alternate, = self.sessions
        alternate.error = "busy"
        alternate.text = "short"
        alternate.done.set()
        self.recording.push(b"after")
        result = self.recording.finish()
        self.assertEqual(result.text, "longer partial")
        self.assertTrue(result.error)
        self.assertEqual(len(self.sessions), 1)
        saved = self.recording.save()
        self.assertEqual(saved.pcm, b"beforeduringafter")
        retry = saved.retry("replacement", speech.DEFAULT_DICTATION_MODEL)
        self.assertEqual(retry.live._key, "replacement")
        self.assertEqual(retry.live._mode, "VERBATIM")
        self.assertEqual(retry.live._take(0), saved.pcm)
        retry.live.text = "recovered"
        self.assertEqual(retry.finish(), recovery.Result("recovered"))

    def test_failure_after_stop_switches_in_reverse_direction(self):
        primary = speech.LiveSession("key")
        primary.error = "503 unavailable"
        recording = recovery.Recording(primary)
        recording.push(b"audio")
        with patch.object(speech.LiveSession, "finish", side_effect=[RuntimeError(primary.error), "ok"]):
            self.assertEqual(recording.finish(), recovery.Result("ok"))
        self.assertEqual(recording.live._dictation_model, "gemini-transcribe-live-1")
        self.assertEqual(recording.live._take(0), b"audio")

    def test_preview_is_retained_when_fallback_fails(self):
        primary = speech.LiveSession("key")
        primary.used_preview = True
        primary.text = "last words"
        recording = recovery.Recording(primary)
        recording.push(b"audio")
        self.assertEqual(recording.finish(), recovery.Result("last words", used_preview=True))
        self.assertEqual(len(self.sessions), 1)

    def test_explicit_delete_does_not_retry(self):
        primary = speech.LiveSession("key")
        primary._apply({"serverContent": {"inputTranscription": {}}})
        primary.error = messages.NO_SPEECH
        self.assertEqual(recovery.Recording(primary).finish(), recovery.Result())
        self.assertFalse(self.sessions)

    def test_auth_error_does_not_switch(self):
        self.first.error = "API key not valid"
        self.assertEqual(self.recording.finish().error, self.first.error)
        self.assertFalse(self.sessions)

    def test_translation_retry_never_becomes_dictation(self):
        primary = speech.LiveSession("key", "en")
        primary.error = "disconnected"
        recording = recovery.Recording(primary)
        recording.push(b"hello")
        self.assertTrue(recording.finish().error)
        self.assertFalse(self.sessions)
        retry = recording.save().retry("key", speech.DEFAULT_DICTATION_MODEL)
        self.assertEqual(retry.live._language, "en")

    def test_length_bound_and_cancel(self):
        with patch.object(speech, "MAX_PCM", 6):
            self.recording.push(b"12345")
            self.recording.push(b"6789")
            self.assertTrue(self.recording.full)
            self.assertEqual(self.recording.save().pcm, b"123456")
        self.recording.cancel()
        self.assertEqual(self.recording.finish(), recovery.Result())
        self.assertFalse(self.sessions)

    def test_replay_paces_frames_and_drains_server_messages(self):
        live = self.first
        sent = []
        now = 100.0

        def drain(timeout):
            nonlocal now
            now += timeout

        def send(message):
            if "audio" in message.get("realtimeInput", {}):
                sent.append(now)

        live._send = send
        live._next_message = lambda timeout: {"setupComplete": {}}
        live._drain = drain
        live.push(bytes(50 * speech.CHUNK))
        live._queue.put(None)
        with patch.object(speech, "_connect", return_value=None), patch.object(speech, "_now", lambda: now):
            live._run()
        self.assertEqual(len(sent), 51)  # 50 audio frames and trailing silence
        self.assertGreaterEqual(sent[-1] - sent[0], 4.7)
