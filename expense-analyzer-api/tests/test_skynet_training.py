import csv
import hashlib
import json
import unittest
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sklearn.exceptions import InconsistentVersionWarning

import skynet_categorizer
from api import app
from predict import NOT_SURE_LABEL
from train import API_DIR, DEFAULT_DATA, PRIVATE_DIR, main
from training_data import prepare_data


class TrainingDataTest(unittest.TestCase):
    def test_legacy_labels_import_into_current_taxonomy(self):
        PRIVATE_DIR.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=PRIVATE_DIR) as directory:
            feedback = Path(directory) / "old-feedback.csv"
            feedback.write_text(
                "text,category\nDr.Max,Lekaren\nManikúra,Zdravie a krasa\n"
                "Netflix,Streaming a online sluzby\n",
                encoding="utf-8",
            )
            rows, audit = prepare_data(DEFAULT_DATA, corrections_paths=[feedback])
            self.assertEqual(audit["rejected_rows"], [])
            self.assertEqual(audit["conflicts"], [])
            imported = {row.text: row.category for row in rows if "feedback:1" in row.sources}
            self.assertEqual(imported, {"Dr.Max": "Zdravie", "Manikúra": "Krasa", "Netflix": "Online sluzby"})

    def test_repeat_import_keeps_inputs_and_quarantines_conflicts(self):
        PRIVATE_DIR.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=PRIVATE_DIR) as directory:
            folder = Path(directory)
            base, extra, feedback, resolutions = [
                folder / f"{name}.csv" for name in ("base", "extra", "feedback", "resolved")
            ]
            base.write_text(
                "text,amount,category\nLidl,0,Potraviny\nTaxi,0,Doprava\n",
                encoding="utf-8-sig",
            )
            extra.write_text("text,category\nLIDL SK,Potraviny\n", encoding="utf-8")
            feedback.write_text(
                "text,category,corrected_at\nЛИДЛ,Potraviny,2026-11-01\n"
                "Taxi,Potraviny,2026-11-02\nTest,Bad label,2026-11-02\n",
                encoding="utf-8",
            )
            before = {path: path.read_bytes() for path in (base, extra, feedback)}
            args = [str(base), "--labelled", str(extra), "--corrections", str(feedback),
                    "--run-dir", str(folder / "audit"), "--audit-only"]
            self.assertEqual(main(args), 0)
            outputs = sorted((folder / "audit").iterdir())
            first = [path.read_bytes() for path in outputs]
            self.assertEqual(main(args), 0)
            self.assertEqual([path.read_bytes() for path in outputs], first)
            self.assertEqual({path: path.read_bytes() for path in before}, before)

            audit = json.loads(outputs[0].read_text(encoding="utf-8"))
            self.assertEqual(audit["duplicate_rows"], 1)
            self.assertEqual(audit["conflicts"][0]["normalized_text"], "taxi")
            self.assertEqual(audit["rejected_rows"][0]["reason"], "unknown_category")
            with outputs[1].open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual({row["text"] for row in rows}, {"Lidl", "LIDL SK"})
            self.assertEqual(len({row["group"] for row in rows}), 1)
            self.assertEqual(rows[0]["sources"], "base feedback:1")

            resolutions.write_text("text,category\nTaxi,Doprava\n", encoding="utf-8")
            examples, resolved = prepare_data(base, [extra], [feedback], resolved_path=resolutions)
            self.assertEqual(resolved["conflicts"][0]["resolution"], "Doprava")
            self.assertIn(("Taxi", "Doprava"), {(row.text, row.category) for row in examples})


class ModelApiTest(unittest.TestCase):
    def check_endpoints(self, model_path, classes, expected_threshold=None):
        with patch.object(skynet_categorizer, "MODEL_PATH", model_path), patch.object(
            skynet_categorizer, "_instance", None,
        ), app.test_client() as client:
            categories = client.get("/api/categories")
            self.assertEqual(categories.status_code, 200)
            self.assertEqual(categories.json["categories"], classes)
            categorizer = skynet_categorizer.get_categorizer()
            if expected_threshold is not None:
                self.assertEqual(categorizer.confidence_threshold, expected_threshold)
            self.assertEqual(categorizer.predict("Lidl", 1.0)["category"], NOT_SURE_LABEL)

            analyzed = client.post("/api/analyze-transactions", json={"transactions": [
                {"date": "2026-11-12", "description": text, "amount": index + 1}
                for index, text in enumerate(("Lidl", "ЛИДЛ", "qzxw qxzw"))
            ]})
            self.assertEqual(analyzed.status_code, 200)
            self.assertEqual(analyzed.json["total"], 6)
            rows = {row["description"]: row for row in analyzed.json["top_transactions"]}
            for key in ("category", "category_source", "category_confidence"):
                self.assertEqual(rows["Lidl"][key], rows["ЛИДЛ"][key])
            self.assertEqual(rows["Lidl"]["category"], "Potraviny")
            self.assertEqual(rows["qzxw qxzw"]["category"], NOT_SURE_LABEL)
            self.assertEqual(rows["qzxw qxzw"]["category_source"], "ml_low_confidence")

            parsed = client.post("/api/parse-expense", json={"text": "minul som 15€ na taxi 2026-11-12"})
            self.assertEqual(parsed.status_code, 200)
            expected = {"date": "2026-11-12", "amount": 15.0, "currency": "EUR", "description": "taxi"}
            self.assertTrue(expected.items() <= parsed.json.items())
            self.assertTrue({"category", "category_source", "category_confidence"} <= parsed.json.keys())

    def test_active_model_uses_current_taxonomy(self):
        _, audit = prepare_data(DEFAULT_DATA)
        classes = audit["categories"]
        self.assertEqual(len(classes), 24)
        self.assertTrue({"Krasa", "Zdravie", "Drogeria", "Online sluzby"} <= set(classes))
        self.assertTrue({"Zdravie a krasa", "Lekaren", "Streaming a online sluzby"}.isdisjoint(classes))
        active_model = API_DIR / "model.joblib"
        self.check_endpoints(active_model, classes)
        with patch.object(skynet_categorizer, "MODEL_PATH", active_model), patch.object(
            skynet_categorizer, "_instance", None,
        ), app.test_client() as client:
            expected = {"Dr.Max": "Zdravie", "Manikúra": "Krasa", "DM drogerie markt": "Drogeria",
                        "Netflix": "Online sluzby"}
            response = client.post("/api/analyze-transactions", json={"transactions": [
                {"date": "2026-11-12", "description": text, "amount": 10}
                for text in expected
            ]})
            self.assertEqual(response.status_code, 200)
            self.assertEqual({row["description"]: row["category"] for row in response.json["top_transactions"]}, expected)

    def test_active_model_recognizes_merchant_prefixes(self):
        with patch.object(skynet_categorizer, "MODEL_PATH", API_DIR / "model.joblib"), patch.object(
            skynet_categorizer, "_instance", None,
        ), app.test_client() as client:
            examples = {
                "Kauf": ("Potraviny", "merchant_prefix"),
                "кауф": ("Potraviny", "merchant_prefix"),
                "KAUF.": ("Potraviny", "merchant_prefix"),
                "Slovn": ("Benzin", "merchant_prefix"),
                "AlzaB": ("Posta a kurierske sluzby", "merchant_prefix"),
                "Amaz": (NOT_SURE_LABEL, "ml_low_confidence"),
                "Tesc": (NOT_SURE_LABEL, "ml_low_confidence"),
                "Tesco": ("Potraviny", "ml"),
                "маник": (NOT_SURE_LABEL, "ml_low_confidence"),
                "коф": (NOT_SURE_LABEL, "ml_low_confidence"),
                "апт": (NOT_SURE_LABEL, "ml_low_confidence"),
            }
            for description, (expected, source) in examples.items():
                with self.subTest(description=description):
                    response = client.post("/api/parse-expense", json={"text": f"{description} 12€"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json["category"], expected)
                    self.assertEqual(response.json["category_source"], source)

    def test_candidate_in_default_run_directory(self):
        folder = PRIVATE_DIR / "merchant-prefixes"
        model = folder / "model.joblib"
        if not model.is_file():
            self.skipTest("Run train.py to create the local candidate")
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(model.read_bytes()).hexdigest(), report["artifact"]["sha256"])
        with warnings.catch_warnings():
            warnings.simplefilter("error", InconsistentVersionWarning)
            self.check_endpoints(model, report["classes"], report["threshold_selection"]["selected"]["threshold"])

        with (folder / "training_data.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        development = {row["group"] for row in rows if row["partition"] == "development"}
        holdout = {row["group"] for row in rows if row["partition"] == "test"}
        self.assertTrue(development.isdisjoint(holdout))
        self.assertEqual(len(holdout), report["test_groups"])
        self.assertTrue({"апт.", "маник", "коф"}.isdisjoint(row["text"] for row in rows))
