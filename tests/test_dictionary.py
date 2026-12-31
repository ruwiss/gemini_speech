import unittest

from gemini_speech import dictionary

PAIRS = [("Cloude", "Claude"), ("open code", "OpenCode"), ("open chamber", "Open Chamber"),
         ("Cloud code", "Claude Code"), ("Cloud kod", "Claude Code"), ("Cloud Sonnet", "Claude Sonnet"),
         ("Cloude Opus", "Claude Opus"), ("Cloude Haiku", "Claude Haiku"), ("Cloud'", "Claude'"),
         ("Antropik", "Anthropic"), ("Claudon", "Claude'un")]


class SoundalikeTests(unittest.TestCase):
    def check(self, cases, pairs=PAIRS):
        for text, expected in cases:
            with self.subTest(text):
                self.assertEqual(dictionary.apply(text, pairs), expected)

    def test_real_recognizer_mistakes(self):
        self.check([
            ("Open kod mu daha iyi, Cloud Sonnet mi?", "OpenCode mu daha iyi, Claude Sonnet mi?"),
            ("Load hayku hızlıydı.", "Claude Haiku hızlıydı."),
            ("Claude kodda bir hata varmış.", "Claude Code'da bir hata varmış."),
            ("Cloud kodun ayarlarını OpenCode'da da kullanalım.",
             "Claude Code'un ayarlarını OpenCode'da da kullanalım."),
            ("Bu işi OpenChamber'dan iyi yapıyor.", "Bu işi Open Chamber'dan iyi yapıyor."),
            ("Claudio ile düzeltelim. Sonra antropi belgelerine bakalım.",
             "Claude ile düzeltelim. Sonra Anthropic belgelerine bakalım."),
        ])

    def test_suffixes_and_spellings(self):
        self.check([
            ("Kloda sordum, klodun cevabı", "Claude'a sordum, Claude'un cevabı"),
            ("Cloud Opusla yazdım", "Claude Opus'la yazdım"),
            ("claude sonnete geçtim", "Claude Sonnet'e geçtim"),
            ("klod kod", "Claude Code"),
            ("Open Çembır'ı açtım", "Open Chamber'ı açtım"),
        ])

    def test_ordinary_words_stay(self):
        for text in (
            "Google Cloud hesabını açtım, cloud sunucu pahalı.",
            "Claude kod yazdı, sonra Claude kodu düzeltti.",
            "Claude kodları inceledi.",
            "Claude mode ayarı ve open mode farklı.",
            "Load code düğmesine bas.",
            "Kodu açtım, kodda hata var. Opera, sonnet ve haiku okudum.",
            "Claude, kod yazmayı sever.",
        ):
            self.check([(text, text)])

    def test_works_for_other_terms(self):
        self.check([("kubernetis ve git hub", "Kubernetes ve GitHub")],
                   [("k8s", "Kubernetes"), ("githab", "GitHub")])

    def test_snippets_are_not_searched(self):
        self.check([("imza", "klod ile çalışan ekibimizden çok selamlar size")],
                   PAIRS + [("imza", "klod ile çalışan ekibimizden çok selamlar size")])

    def test_repeating_changes_nothing(self):
        once = dictionary.apply("Cloud kodda Load hayku, Kloda", PAIRS)
        self.assertEqual(dictionary.apply(once, PAIRS), once)
