import functools
import re

from . import soundalike


def normalize(entries):
    """Pairs of (match, replacement), with the last equivalent match taking precedence."""
    pairs = []
    for match, replacement in _pairs(entries):
        for index, (existing, _) in enumerate(pairs):
            if same(existing, match):
                pairs[index] = (match, replacement)
                break
        else:
            pairs.append((match, replacement))
    return pairs


def same(left, right):
    return re.fullmatch(_match_pattern(left), right, re.IGNORECASE) is not None


def dump(pairs):
    return [{"match": match, "replace": replacement} for match, replacement in pairs]


def vocabulary(pairs):
    """Correct spellings to look for by sound. Long text snippets are not vocabulary."""
    terms = {}
    for _, replacement in pairs:
        term = replacement.rstrip("'’")
        if term and len(term) <= 60 and len(term.split()) <= 5:
            terms.setdefault(term, None)
    return tuple(terms)[-1000:]


def apply(text, pairs):
    """Replace whole matches, then words that only sound like a dictionary term.

    The match ignores case. The replacement is written as stored."""
    if not text or not pairs:
        return text
    pattern, replacements, terms, matcher = _compiled(tuple(map(tuple, normalize(pairs))))
    if pattern is None:
        return text
    done = []
    pending = []
    position = 0
    for found in pattern.finditer(text):
        replacement = replacements[found.lastindex - 1]
        pending.append(text[position:found.start()])
        position = found.end()
        if replacement.rstrip("'’") in terms:
            pending.append(replacement)
        else:
            # Never look for similar words inside a pasted snippet.
            done += [matcher.apply("".join(pending)), replacement]
            pending = []
    pending.append(text[position:])
    return "".join(done) + matcher.apply("".join(pending))


@functools.lru_cache(maxsize=4)
def _compiled(pairs):
    if not pairs:
        return None, (), (), None
    ordered = sorted(pairs, key=lambda item: len(item[0]), reverse=True)
    alternatives = []
    for match, _ in ordered:
        # An apostrophe in the rule can mark the start of a Turkish suffix.
        end = "" if re.search(r"\w['’]$", match) else r"(?!\w)"
        alternatives.append(f"({_match_pattern(match)}){end}")
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + ")", re.IGNORECASE)
    terms = vocabulary(pairs)
    return pattern, [replacement for _, replacement in ordered], frozenset(terms), soundalike.Matcher(terms)


def _match_pattern(match):
    escaped = re.escape(match.replace("’", "'"))
    return escaped.replace(r"\ ", r"\s+").replace("'", "['’]")


def _pairs(entries):
    for item in entries or []:
        match = ""
        replacement = ""
        if isinstance(item, str):
            match = replacement = item
        elif isinstance(item, dict):
            match = str(item.get("match") or "")
            replacement = item.get("replace")
            if replacement is None:
                replacement = item.get("to") or ""
            replacement = str(replacement)
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            match = str(item[0])
            replacement = str(item[1])
        match = " ".join(match.split())
        replacement = " ".join(replacement.split())
        if match and replacement:
            yield match, replacement
