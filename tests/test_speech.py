import unittest
from unittest.mock import patch

from gemini_speech import speech


def final(text):
    return {"inputTranscription": {"text": text}}


def interim(text):
    return {"interimInputTranscription": {"text": text}}


class SmartTests(unittest.TestCase):
    def replay(self, before, after):
        """Run the actual session loop with timed server events and no network."""
        live = speech.LiveSession("test", enhance_audio=False)
        clock = 0.0
        events = iter(after)
        event = next(events, None)
        stopped = False

        def send(message):
            nonlocal stopped, clock
            if message.get("realtimeInput", {}).get("audioStreamEnd"):
                stopped = True
                clock = 0.0

        def drain(timeout):
            nonlocal clock, event
            if not stopped:
                clock += timeout
                return
            clock += timeout
            while event and event[0] <= clock:
                content = event[1]
                if isinstance(content, Exception):
                    raise content
                live._apply({"serverContent": content})
                event = next(events, None)

        with patch.object(speech, "_now", lambda: clock), patch.object(speech, "_connect", return_value=None):
            live._send = send
            live._drain = drain
            live._next_message = lambda timeout: {"setupComplete": {}}
            for content in before:
                live._apply({"serverContent": content})
            live.push(bytes(speech.MIN_PCM))
            live._queue.put(None)
            live._run()
        return live, clock

    def test_delayed_cumulative_final_after_long_turn(self):
        start = "İlk bölüm."
        tail = "Köy meydanına geldik. " * 80 + "Mavi Deniz"
        complete = start + " " + tail + " Feneri."
        live, elapsed = self.replay(
            [final(start), {"generationComplete": True}, interim(tail)],
            [(0.1, {"generationComplete": True}), (2.01, final(complete))],
        )
        self.assertEqual(live.finish(), complete)
        self.assertFalse(live.used_preview)
        self.assertLess(elapsed, 3)

    def test_fast_rewrite_does_not_append_interim_or_previous_text(self):
        live, elapsed = self.replay(
            [final("Cuma."), interim("Cumayı pazartesi yap")],
            [(0.25, final("Pazartesi.")), (0.26, {"generationComplete": True})],
        )
        self.assertEqual(live.finish(), "Pazartesi.")
        self.assertLess(elapsed, 0.6)

    def test_delete_all_is_authoritative(self):
        live, _ = self.replay(
            [final("Notlar"), interim("Hepsini sil")], [(0.2, {"inputTranscription": {}})]
        )
        self.assertEqual(live.text, "")
        self.assertFalse(live.used_preview)

    def test_timeout_keeps_latest_preview_once(self):
        live, elapsed = self.replay(
            [final("Bir."), interim("İki")], [(1.2, interim("İki üç"))]
        )
        self.assertEqual(live.finish(), "Bir. İki üç")
        self.assertTrue(live.used_preview)
        self.assertAlmostEqual(elapsed, speech.SMART_FINAL_TIMEOUT, delta=0.05)

    def test_interruption_preserves_partial_and_error(self):
        live, _ = self.replay(
            [final("Tepeler aydınlanmaya başladı."), interim(" aydınlanmaya başladı. Köye geldik.")],
            [(0.4, OSError("offline"))],
        )
        self.assertEqual(live.finish(), "Tepeler aydınlanmaya başladı. Köye geldik.")
        self.assertEqual(live.error, "offline")

    def test_pause_before_stop_does_not_wait_full_timeout(self):
        live, elapsed = self.replay([final("Bitti.")], [])
        self.assertEqual(live.finish(), "Bitti.")
        self.assertLess(elapsed, 2)

    def test_new_interim_after_stop_extends_the_wait(self):
        live, _ = self.replay(
            [final("Bir.")], [(1.1, interim("İki")), (3.0, final("Bir. İki."))]
        )
        self.assertEqual(live.finish(), "Bir. İki.")

    def test_no_final_at_all_preserves_the_full_preview(self):
        live, _ = self.replay([interim("Konuşmanın tamamı")], [])
        self.assertEqual(live.finish(), "Konuşmanın tamamı")
        self.assertTrue(live.used_preview)


class ModelTests(unittest.TestCase):
    def test_model_selection_and_language(self):
        for model in speech.DICTATION_MODELS:
            live = speech.LiveSession("test", dictation_language="tr-TR", dictation_model=model)
            setup = live._setup_message()["setup"]
            self.assertEqual(setup["model"], "models/" + model)
            self.assertEqual(setup["inputAudioTranscription"], {"mode": "SMART", "languageCodes": ["tr-TR"]})

    def test_verbatim_still_appends_segments(self):
        live = speech.LiveSession("test", mode="VERBATIM")
        for part in ("Bir.", "İki."):
            live._apply({"serverContent": final(part)})
        self.assertEqual(live.preview(), "Bir. İki.")
        self.assertEqual(live._setup_message()["setup"]["model"], "models/gemini-3.5-transcribe-live")

    def test_translation_is_independent(self):
        live = speech.LiveSession("test", language="en", dictation_model="gemini-transcribe-live-1")
        self.assertEqual(live._setup_message()["setup"]["model"], "models/gemini-3.5-live-translate-preview")
