"""Find words that sound like a dictionary term, such as "Cloud kodda" for "Claude Code'da"."""

import functools
import re

_WORD = re.compile(r"\w+(?:['’]\w*)?")
_VOWELS = "aeiouöü"
_FOLD = str.maketrans("ıâîûwqğ", "iaiuvkg")
_SUFFIXES = frozenset(
    "a e ya ye na ne ı i u ü yı yi yu yü nı ni nu nü ın in un ün nın nin nun nün "
    "da de ta te dan den tan ten daki deki taki teki la le yla yle".split())
# After a complete term these can belong to an ordinary noun: "Claude kodu düzeltti".
_OBJECT_SUFFIXES = frozenset("ı i u ü ın in un ün".split())
_WRITES = re.compile(r"\s+(?:yaz|üret)", re.IGNORECASE)


class Matcher:
    def __init__(self, terms):
        self._terms = []
        for term in terms:
            # "Claude'un" is an inflected form, not a name to look for.
            words = _term_words(term)
            if words and not re.search(r"['’]", term):
                keys = tuple(_key(word) for word in words)
                if len("".join(keys)) >= 4:
                    joined = "".join(keys)
                    self._terms.append((term, words, keys, joined, _consonants(joined)))
        self._names = {term.lower() for term, *_ in self._terms}
        self._longest = max((len(item[1]) for item in self._terms), default=0) + 1
        self._find = functools.lru_cache(maxsize=20000)(self._search)

    def apply(self, text):
        if not self._terms or not text:
            return text
        tokens = list(_WORD.finditer(text))
        out = []
        position = index = 0
        while index < len(tokens):
            for size in range(min(self._longest, len(tokens) - index), 0, -1):
                window = tokens[index:index + size]
                if any(not _joined(text[a.end():b.start()]) for a, b in zip(window, window[1:])):
                    continue
                writes = bool(_WRITES.match(text, window[-1].end()))
                replacement = self._find(tuple(token.group() for token in window), writes)
                if replacement is not None:
                    out += [text[position:window[0].start()], replacement]
                    position = window[-1].end()
                    index += size
                    break
            else:
                index += 1
        return "".join(out) + text[position:]

    def _search(self, words, writes):
        """The corrected text for these words, or None."""
        if any("'" in word or "’" in word for word in words[:-1]):
            return None
        best = None
        for stem, ending, suffix in _endings(words[-1]):
            spoken = words[:-1] + (stem,)
            keys = tuple(_key(word) for word in spoken)
            heard = "".join(keys)
            sounds = _consonants(heard)
            for term, parts, term_keys, joined, term_sounds in self._terms:
                # Skip distant terms cheaply. No match allows more than one changed consonant.
                if abs(len(heard) - len(joined)) > 3 or (sounds ^ term_sounds).bit_count() > 2:
                    continue
                if stem[-1:].lower() == "e" and parts[-1][-1].lower() != "e":
                    continue  # The e is a suffix here, not a silent letter.
                cost = _cost(spoken, keys, parts, term_keys, joined)
                if cost is None:
                    continue
                if self._ordinary_noun(spoken, parts, suffix, writes):
                    continue
                # "kodda" is "kod" + "da", so the longest suffix wins.
                rank = (cost, bool(suffix), -len(suffix))
                if best is None or rank < best[0]:
                    best = (rank, term + ending)
        return best[1] if best else None

    def _ordinary_noun(self, spoken, parts, suffix, writes):
        # In "Claude kod yazdı" the name is already complete and "kod" is a common word.
        if len(spoken) < 2 or " ".join(spoken[:-1]).lower() not in self._names:
            return False
        if spoken[-1].lower() == parts[-1].lower():
            return False
        return suffix in _OBJECT_SUFFIXES or (not suffix and writes)


def _joined(gap):
    return gap.isspace() and "\n" not in gap


def _term_words(term):
    # "OpenCode" is heard as two words.
    spaced = re.sub(r"(?<=[a-zçğıöşü])(?=[A-ZÇĞİÖŞÜ])", " ", term)
    return tuple(re.findall(r"\w+", spaced))


def _endings(word):
    """Possible (stem, written ending, bare suffix) splits of the last word."""
    parts = re.split(r"(['’])", word, maxsplit=1)
    if len(parts) == 3:
        yield parts[0], parts[1] + parts[2], ""
        return
    yield word, "", ""
    lower = _lower(word)
    for length in range(1, min(4, len(word) - 3) + 1):
        if lower[-length:] in _SUFFIXES:
            yield word[:-length], "'" + word[-length:], lower[-length:]


def _cost(spoken, keys, parts, term_keys, joined):
    """How far apart the sounds are, or None when they are too far apart."""
    size = len(joined)
    if len(keys) == len(term_keys):
        limit = 0 if len(keys) == 1 and size < 6 else 0.5 if size < 8 else 1 if size < 11 else 1.5
        total = 0
        for key, term_key in zip(keys, term_keys):
            # Short words such as "code" and "mode" differ by one sound, so they must be equal.
            allowed = 0 if len(term_key) <= 3 else 1
            distance = _distance(key, term_key, min(allowed, limit) if len(keys) > 1 else limit)
            if distance is None:
                return _same_stem(spoken, parts)
            total += distance
        return total if total <= limit else None
    # The recognizer joined or split the words: "OpenChamber", "kuber netis".
    if size < 6:
        return None
    return _distance("".join(keys), joined, 0 if size < 8 else 0.5)


def _same_stem(spoken, parts):
    # "Claudio" keeps the spelling of "Claude" up to its silent e.
    if len(spoken) != 1 or len(parts) != 1:
        return None
    word, term = _lower(spoken[0]), _lower(parts[0])
    if term.endswith("e") and len(term) >= 6 and word.startswith(term[:-1]) and len(word) <= len(term) + 1:
        return 2
    return None


def _lower(word):
    return word.replace("İ", "i").replace("I", "ı" if re.search("[çğışöü]", word) else "i").lower()


@functools.lru_cache(maxsize=20000)
def _key(word):
    """A rough spelling of the sound, shared by Turkish and English spellings."""
    text = _lower(word).translate(_FOLD)
    for old, new in (("ch", "ç"), ("sh", "ş"), ("ph", "f"), ("th", "t"), ("ck", "k"),
                     ("x", "ks"), ("au", "o")):
        text = text.replace(old, new)
    text = text.replace("c", "k")
    text = re.sub(r"(?<=[aeou])y(?![aeiouöü])", "i", text)
    text = re.sub(r"(.)\1+", r"\1", text)
    if len(text) > 3 and text.endswith("e") and text[-2] not in _VOWELS:
        text = text[:-1]
    # "load" and "lod"
    return text.replace("oa", "o")


def _consonants(key):
    mask = 0
    for letter in key:
        if letter not in _VOWELS:
            mask |= 1 << (ord(letter) % 61)
    return mask


def _distance(left, right, limit):
    """Edit distance where a vowel counts half, or None above the limit."""
    if left == right:
        return 0
    if limit <= 0 or abs(len(left) - len(right)) * 0.5 > limit:
        return None
    weight = lambda letter: 0.5 if letter in _VOWELS else 1
    row = [0]
    for letter in right:
        row.append(row[-1] + weight(letter))
    for a in left:
        previous, row = row, [row[0] + weight(a)]
        for column, b in enumerate(right, 1):
            swap = 0 if a == b else 0.5 if a in _VOWELS and b in _VOWELS else 1
            row.append(min(previous[column - 1] + swap, previous[column] + weight(a), row[-1] + weight(b)))
    return row[-1] if row[-1] <= limit else None
