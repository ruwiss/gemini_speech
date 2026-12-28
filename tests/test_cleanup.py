import time
import unittest
import urllib.error
from unittest.mock import patch

from gemini_speech import cleanup, dictionary, recovery, speech

RAW = "ıı yarın şey toplantı var yarın toplantı var saat üçte Ali de gelecek ama Ayşe gelmeyecek"


class FaithfulTests(unittest.TestCase):
    def test_accepts_fillers_repeats_and_punctuation(self):
        self.assertTrue(cleanup.faithful(
            RAW, "Yarın toplantı var. Saat üçte Ali de gelecek ama Ayşe gelmeyecek."))
        self.assertTrue(cleanup.faithful("ISPARTA'da herşey iyi", "Isparta’da her şey iyi."))

    def test_rejects_summary_changed_word_and_empty_answer(self):
        self.assertFalse(cleanup.faithful(RAW, "Yarın üçte toplantı var."))
        self.assertFalse(cleanup.faithful(RAW, RAW.replace("gelmeyecek", "gelecek")))
        self.assertFalse(cleanup.faithful(RAW, ""))

    def test_rejects_one_dropped_sentence_in_a_long_text(self):
        words = ["kelime%d" % n for n in range(200)]
        self.assertFalse(cleanup.faithful(" ".join(words), " ".join(words[:90] + words[96:])))


class CleanTests(unittest.TestCase):
    def test_split_keeps_every_word(self):
        text = " ".join("w%d%s" % (n, "." if n % 9 == 0 else "") for n in range(1000))
        parts = cleanup.split(text)
        self.assertGreater(len(parts), 1)
        self.assertEqual(" ".join(parts), text)

    def test_only_the_bad_part_stays_raw(self):
        text = " ".join("w%d" % n for n in range(1000))
        first, second = cleanup.split(text)
        with patch.object(cleanup, "_request", side_effect=lambda key, part, model: part + "." if part == first else "özet"):
            self.assertEqual(cleanup.clean("key", text), (first + ". " + second, False))

    def test_busy_model_uses_the_second_one(self):
        def request(key, part, model):
            if model == cleanup.MODELS[0]:
                raise urllib.error.HTTPError("", 429, "", None, None)
            return "Merhaba."
        with patch.object(cleanup, "_request", side_effect=request):
            self.assertEqual(cleanup.clean("key", "ıı merhaba"), ("Merhaba.", True))

    def test_slow_model_does_not_hold_up_the_answer(self):
        def request(key, part, model):
            if model == cleanup.MODELS[0]:
                time.sleep(1)
            return "Merhaba."
        with patch.object(cleanup, "_request", side_effect=request), patch.object(cleanup, "PATIENCE", 0.05):
            started = time.monotonic()
            self.assertEqual(cleanup.clean("key", "ıı merhaba"), ("Merhaba.", True))
            self.assertLess(time.monotonic() - started, 0.5)

    def test_network_error_keeps_raw(self):
        with patch.object(cleanup, "_request", side_effect=OSError):
            self.assertEqual(cleanup.clean("key", "ıı merhaba"), ("ıı merhaba", False))

    def test_cancel_and_time_limit_do_not_wait_for_the_request(self):
        with patch.object(cleanup, "_request", side_effect=lambda *_: time.sleep(1)):
            started = time.monotonic()
            cleanup.clean("key", "merhaba", lambda: True)
            with patch.object(cleanup, "TIMEOUT", 0.1):
                self.assertEqual(cleanup.clean("key", "merhaba"), ("merhaba", False))
            self.assertLess(time.monotonic() - started, 0.8)


class RecordingTests(unittest.TestCase):
    def finish(self, clean, error=""):
        live = speech.LiveSession("key", mode="VERBATIM", vocabulary=("Kubernetes",))
        live.text, live.error = "ıı merhaba", error
        recording = recovery.Recording(live, clean)
        with patch.object(speech.LiveSession, "open"), \
                patch.object(cleanup, "clean", return_value=("Merhaba.", True)) as cleaner:
            return recording, recording.finish(), cleaner

    def test_cleans_only_when_selected_and_complete(self):
        self.assertEqual(self.finish(True)[1], recovery.Result("Merhaba."))
        self.assertFalse(self.finish(False)[2].called)
        self.assertFalse(self.finish(True, "api key")[2].called)

    def test_manual_retry_keeps_mode_and_vocabulary(self):
        with patch.object(speech.LiveSession, "open"):
            retry = self.finish(True)[0].save().retry("key", speech.DEFAULT_DICTATION_MODEL)
        self.assertTrue(retry.clean)
        self.assertEqual(retry.live._vocabulary, ("Kubernetes",))


class VocabularyTests(unittest.TestCase):
    def test_terms_are_correct_spellings_without_snippets(self):
        pairs = [("kuber netis", "Kubernetes"), ("k8s", "Kubernetes"), ("git hap'", "GitHub'"),
                 ("imza", "Saygılarımla ve iyi çalışmalar dilerim efendim")]
        self.assertEqual(dictionary.vocabulary(pairs), ("Kubernetes", "GitHub"))

    def test_setup_sends_terms_for_dictation_only(self):
        setup = speech.LiveSession("key", vocabulary=("GitHub",))._setup_message()["setup"]
        self.assertEqual(setup["inputAudioTranscription"]["customVocabulary"], ["GitHub"])
        setup = speech.LiveSession("key", "en", vocabulary=("GitHub",))._setup_message()["setup"]
        self.assertEqual(setup["inputAudioTranscription"], {})
        self.assertNotIn("customVocabulary", speech.LiveSession("key")._setup_message()["setup"]["inputAudioTranscription"])
