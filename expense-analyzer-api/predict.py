"""
Uses the trained model to categorize a new expense.

As a script:
    python3 predict.py model.joblib "такси до аэропорта"

As a module in your app:
    from predict import Categorizer
    cat = Categorizer("model.joblib")
    result = cat.predict("такси до аэропорта")
    # {'category': 'Doprava', 'confidence': 0.87, 'alternatives': [...]}

IMPORTANT: text_normalize.py must sit next to this file (and model.joblib).
The model is trained with preprocessor=normalize_text inside TfidfVectorizer; this
function is saved as part of the pipeline, and joblib.load() must be able to
import it when loading, otherwise it fails with ModuleNotFoundError.
"""

import sys
import joblib

from merchant_prefixes import merchant_key

DEFAULT_CONFIDENCE_THRESHOLD = 0.4
NOT_SURE_LABEL = "Не уверен / Прочее"


class Categorizer:
    def __init__(self, model_path: str):
        self.pipeline = joblib.load(model_path)
        self.confidence_threshold = getattr(
            self.pipeline, "confidence_threshold_", DEFAULT_CONFIDENCE_THRESHOLD
        )
        self.merchant_prefixes = getattr(self.pipeline, "merchant_prefixes_", {})

    def predict(self, text: str, confidence_threshold: float | None = None) -> dict:
        if confidence_threshold is None:
            confidence_threshold = self.confidence_threshold
        labels = self.merchant_prefixes.get(merchant_key(text), ())
        if len(labels) == 1:
            return {"category": labels[0], "confidence": 1.0, "alternatives": []}
        if labels:
            return {"category": NOT_SURE_LABEL, "confidence": 0.0, "alternatives": []}

        proba = self.pipeline.predict_proba([text])[0]
        classes = self.pipeline.classes_

        # sort categories by probability
        ranked = sorted(zip(classes, proba), key=lambda x: -x[1])
        top_category, top_confidence = ranked[0]
        return {
            "category": top_category if top_confidence >= confidence_threshold else NOT_SURE_LABEL,
            "confidence": round(float(top_confidence), 3),
            "alternatives": [
                {"category": c, "confidence": round(float(p), 3)}
                for c, p in ranked[1:4]  # 3 more options in case the model is wrong
            ],
        }


if __name__ == "__main__":
    model_path = sys.argv[1] if len(sys.argv) > 1 else "model.joblib"
    text = sys.argv[2] if len(sys.argv) > 2 else "кофе с собой"

    cat = Categorizer(model_path)
    result = cat.predict(text)

    print(f"Expense: \"{text}\"")
    print(f"Category: {result['category']} (confidence: {result['confidence']:.0%})")
    print("Other options:")
    for alt in result["alternatives"]:
        print(f"  - {alt['category']}: {alt['confidence']:.0%}")
