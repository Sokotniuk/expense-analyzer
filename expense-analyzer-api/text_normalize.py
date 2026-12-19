"""
Text normalization for matching shop names across languages.

It is plugged in as the preprocessor of TfidfVectorizer (see train.py), so it
runs automatically, and in the same way, during training and prediction.
So if the training data has "Lidl" and the user
writes "ЛИДЛ", both strings become "lidl" after normalization and
the model sees them as the same text.

Nothing has to be called by hand: pass this function once
to TfidfVectorizer(preprocessor=normalize_text); from then on it is part of the
pipeline and is saved together with the model in model.joblib.
"""

import unicodedata

_CYRILLIC_TO_LATIN = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def cyrillic_to_latin(text: str) -> str:
    """Phonetic transliteration of Cyrillic to Latin: 'Лидл' -> 'Lidl'."""
    result = []
    for ch in text:
        lower = ch.lower()
        if lower in _CYRILLIC_TO_LATIN:
            replacement = _CYRILLIC_TO_LATIN[lower]
            result.append(replacement.upper() if ch.isupper() and replacement else replacement)
        else:
            result.append(ch)
    return "".join(result)


def strip_diacritics(text: str) -> str:
    """Removes diacritics: 'ČSOB' -> 'CSOB', 'Stredoslovenská' -> 'Stredoslovenska'."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_text(text: str) -> str:
    """
    Full normalization: Cyrillic transliteration + diacritics removal +
    lowercase. This is the function passed to TfidfVectorizer
    as the preprocessor.

    normalize_text("ЛИДЛ") == normalize_text("Lidl") == "lidl"
    """
    return strip_diacritics(cyrillic_to_latin(text)).lower()
