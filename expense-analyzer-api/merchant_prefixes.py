"""Build an abbreviation index from labelled merchant names."""

import re
from collections import defaultdict

from text_normalize import normalize_text


MIN_PREFIX_LENGTH = 4


def merchant_key(text):
    normalized = normalize_text(text).strip()
    return re.sub(r"[\s.'’\-]+", "", normalized)


def build_merchant_prefixes(examples):
    categories = defaultdict(set)
    full_descriptions = {merchant_key(example.text) for example in examples}
    for example in examples:
        if example.merchant:
            key = merchant_key(example.text)
            if key.isalnum():
                categories[key].add(example.category)

    prefixes = defaultdict(set)
    for key, labels in categories.items():
        for length in range(MIN_PREFIX_LENGTH, len(key) + 1):
            prefixes[key[:length]].update(labels)

    return {
        prefix: tuple(sorted(labels))
        for prefix, labels in sorted(prefixes.items())
        if prefix not in full_descriptions
    }
