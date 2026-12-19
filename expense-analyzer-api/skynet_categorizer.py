"""Loads the Skynet model on the first request and keeps using it until restart."""

import os
from typing import Tuple

from merchant_prefixes import merchant_key
from predict import Categorizer, NOT_SURE_LABEL

BASE_DIR = os.path.dirname(__file__)
MODEL_PATH = os.environ.get("SKYNET_MODEL_PATH") or os.path.join(BASE_DIR, "model.joblib")

_instance = None


def get_categorizer() -> Categorizer:
    global _instance
    if _instance is None:
        if not os.path.exists(MODEL_PATH):
            raise FileNotFoundError(
                f"{MODEL_PATH} not found. Check SKYNET_MODEL_PATH or put model.joblib next to api.py."
            )
        _instance = Categorizer(MODEL_PATH)
    return _instance


def categorize_smart(description: str) -> Tuple[str, str, float]:
    """
    Returns (category, source, confidence), the same format that
    ml_categorizer.categorize_smart() had, so the rest of the code stays the same.

    source:
    - "ml": the model is confident (>= the threshold set in predict.py)
    - "merchant_prefix": the abbreviation matched exactly one category in the merchant list
    - "ml_low_confidence": neither the model nor the prefix index could pick a category
    """
    categorizer = get_categorizer()
    result = categorizer.predict(description)
    category = result["category"]
    confidence = result["confidence"]
    source = "ml_low_confidence" if category == NOT_SURE_LABEL else "ml"
    if source == "ml" and merchant_key(description) in categorizer.merchant_prefixes:
        source = "merchant_prefix"
    return category, source, confidence


def known_categories() -> list:
    """All categories the model knows (for /api/categories)."""
    return sorted(get_categorizer().pipeline.classes_.tolist())


if __name__ == "__main__":
    test_cases = ["Lidl", "ЛИДЛ", "Slovnaft", "СЛОВНАФТ", "кофе с собой"]
    for case in test_cases:
        cat, source, conf = categorize_smart(case)
        print(f"{case!r:25} -> {cat} (source={source}, confidence={conf:.2f})")
