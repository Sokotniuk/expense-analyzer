"""Загружает модель Skynet при первом запросе и использует её до перезапуска."""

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
                f"Не найден {MODEL_PATH}. Проверь путь SKYNET_MODEL_PATH или model.joblib рядом с api.py."
            )
        _instance = Categorizer(MODEL_PATH)
    return _instance


def categorize_smart(description: str) -> Tuple[str, str, float]:
    """
    Возвращает (категория, источник, уверенность) — тот же формат, что был
    у ml_categorizer.categorize_smart(), чтобы остальной код не менять.

    источник:
    - "ml" — модель уверена (>= порога, заданного в predict.py)
    - "merchant_prefix" — сокращение совпало с одной категорией из списка мерчантов
    - "ml_low_confidence" — ML или индекс префиксов не смог выбрать категорию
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
    """Все категории, которые знает модель (для /api/categories)."""
    return sorted(get_categorizer().pipeline.classes_.tolist())


if __name__ == "__main__":
    test_cases = ["Lidl", "ЛИДЛ", "Slovnaft", "СЛОВНАФТ", "кофе с собой"]
    for case in test_cases:
        cat, source, conf = categorize_smart(case)
        print(f"{case!r:25} -> {cat} (source={source}, confidence={conf:.2f})")
