"""Train and evaluate a local Skynet candidate using grouped data splits."""

import argparse
import csv
import hashlib
import io
import json
import platform
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC
from threadpoolctl import threadpool_limits

from merchant_prefixes import build_merchant_prefixes
from predict import DEFAULT_CONFIDENCE_THRESHOLD
from text_normalize import normalize_text
from training_data import prepare_data


API_DIR = Path(__file__).resolve().parent
SKYNET_DIR = API_DIR.parent / "skynet"
PRIVATE_DIR = SKYNET_DIR / "private"
DEFAULT_DATA = SKYNET_DIR / "sample_data_sk.csv"
BASELINE = {"classifier": "svc", "ngrams": (2, 4), "min_df": 1, "C": 1.0,
            "class_weight": "balanced", "words": False}


def model_configs():
    # Single-variable comparisons against the baseline, then matched feature comparisons.
    yield BASELINE
    for change in (
        {"ngrams": (2, 5)}, {"ngrams": (3, 5)}, {"min_df": 2},
        {"C": 0.3}, {"C": 3.0}, {"class_weight": None}, {"words": True},
        {"classifier": "logistic"}, {"classifier": "logistic", "C": 3.0},
        {"classifier": "logistic", "C": 3.0, "words": True},
        {"classifier": "logistic", "class_weight": None},
    ):
        yield BASELINE | change


def build_pipeline(config, calibration_cv, seed):
    char_features = TfidfVectorizer(
        analyzer="char_wb", ngram_range=config["ngrams"], min_df=config["min_df"],
        preprocessor=normalize_text,
    )
    features = char_features
    if config["words"]:
        features = FeatureUnion([
            ("chars", char_features),
            ("words", TfidfVectorizer(
                preprocessor=normalize_text, ngram_range=(1, 2), token_pattern=r"(?u)\b\w+\b",
            )),
        ], transformer_weights={"words": 0.5})
    classifier_type = LinearSVC if config["classifier"] == "svc" else LogisticRegression
    classifier = classifier_type(
        C=config["C"], class_weight=config["class_weight"], random_state=seed, max_iter=5000,
    )
    # Keep the vectorizer inside the calibrated estimator so vocabulary and IDF
    # are fitted on the training side of each calibration split.
    estimator = Pipeline([("tfidf", features), ("clf", classifier)])
    calibrated = CalibratedClassifierCV(estimator, cv=calibration_cv, method="sigmoid")
    return Pipeline([("calibrated", calibrated)])


def group_support(labels, groups, classes):
    return {label: len(set(groups[labels == label])) for label in classes}


def assert_disjoint(groups, train, test):
    if not set(groups[train]).isdisjoint(groups[test]):
        raise ValueError("Training and evaluation groups overlap")


def grouped_splits(labels, groups, classes, sizes, seed, stage, holdout=False):
    support = group_support(labels, groups, classes)
    for count in sizes:
        minimum = 2 if holdout else count
        if min(support.values()) < minimum:
            continue
        for attempt in range(24):
            splitter = StratifiedGroupKFold(n_splits=count, shuffle=True, random_state=seed + attempt)
            splits = list(splitter.split(labels, labels, groups))
            valid = []
            for train, test in splits:
                assert_disjoint(groups, train, test)
                if set(labels[train]) != set(classes) or set(labels[test]) != set(classes):
                    continue
                if stage != "calibration" and min(group_support(labels[train], groups[train], classes).values()) < 3:
                    continue
                valid.append((train, test))
            if holdout and valid:
                return min(valid, key=lambda split: abs(len(split[1]) / len(labels) - 0.2))
            if not holdout and len(valid) == count:
                return valid
    details = ", ".join(f"{label}={count}" for label, count in sorted(support.items(), key=lambda x: x[1]))
    raise ValueError(f"Cannot build {stage} splits with all categories. Independent groups per category: {details}")


def fit_pipeline(config, texts, labels, calibration, seed):
    return build_pipeline(config, calibration, seed).fit(texts, labels)


def selective_stats(actual, predictions, confidence, threshold):
    accepted = confidence >= threshold
    correct = predictions == actual
    count = int(accepted.sum())
    return {
        "threshold": float(threshold),
        "accepted": count,
        "correct": int((accepted & correct).sum()),
        "coverage": float(accepted.mean()),
        "accepted_accuracy": float(correct[accepted].mean()) if count else None,
    }


def choose_threshold(actual, predictions, confidence, target):
    thresholds = sorted({DEFAULT_CONFIDENCE_THRESHOLD, *np.linspace(0.10, 0.90, 81)})
    curve = [selective_stats(actual, predictions, confidence, threshold) for threshold in thresholds]
    enough = [point for point in curve if point["accepted"] >= max(1, int(np.ceil(len(actual) * 0.1)))]
    eligible = [point for point in enough if point["accepted_accuracy"] >= target]
    if eligible:
        selected = max(eligible, key=lambda point: (point["coverage"], point["accepted_accuracy"]))
    else:
        selected = max(enough, key=lambda point: (point["accepted_accuracy"], point["coverage"]),
                       default=selective_stats(actual, predictions, confidence, DEFAULT_CONFIDENCE_THRESHOLD))
    return selected, bool(eligible), curve


def evaluate(actual, probabilities, classes, examples, thresholds):
    predictions = classes[probabilities.argmax(axis=1)]
    confidence = probabilities.max(axis=1)
    report = classification_report(
        actual, predictions, labels=classes, output_dict=True, zero_division=0,
    )
    pairs = Counter((truth, prediction) for truth, prediction in zip(actual, predictions) if truth != prediction)
    errors = []
    for (truth, prediction), count in pairs.most_common(10):
        mistakes = np.flatnonzero((actual == truth) & (predictions == prediction))
        errors.append({
            "actual": truth, "predicted": prediction, "count": count,
            "examples": [examples[index].text for index in mistakes[:3]],
        })
    return {
        "rows": len(actual),
        "accuracy": float((actual == predictions).mean()),
        "macro_f1": report["macro avg"]["f1-score"],
        "per_category": {label: report[label] for label in classes},
        "top_errors": errors,
        "thresholds": {
            key: selective_stats(actual, predictions, confidence, threshold)
            for key, threshold in thresholds.items()
        },
    }


def paired_macro_f1_interval(actual, baseline, candidate, groups, classes, seed):
    # Resample the same groups for both models to preserve dependence between aliases.
    indices = [np.flatnonzero(groups == group) for group in np.unique(groups)]
    matrices = [
        np.array([confusion_matrix(actual[i], prediction[i], labels=classes) for i in indices])
        for prediction in (baseline, candidate)
    ]
    rng = np.random.default_rng(seed)
    weights = rng.multinomial(len(indices), np.full(len(indices), 1 / len(indices)), size=1000)

    def macro_f1(group_matrices):
        counts = np.einsum("bg,gij->bij", weights, group_matrices)
        totals = counts.sum(axis=1) + counts.sum(axis=2)
        scores = np.divide(2 * counts.diagonal(axis1=1, axis2=2), totals,
                           out=np.zeros(totals.shape), where=totals != 0)
        return scores.mean(axis=1)

    return np.percentile(macro_f1(matrices[1]) - macro_f1(matrices[0]), [2.5, 97.5]).tolist()


def train(examples, audit, seed, refit_all=False):
    texts = np.array([example.text for example in examples])
    labels = np.array([example.category for example in examples])
    groups = np.array([example.group for example in examples])
    classes = np.array(audit["categories"])
    if len(classes) < 2:
        raise ValueError("Training requires at least two categories in the base CSV")
    development, test = grouped_splits(labels, groups, classes, (5,), seed, "test", holdout=True)
    dev_labels, dev_groups = labels[development], groups[development]
    validation = grouped_splits(dev_labels, dev_groups, classes, (4, 3, 2), seed, "validation")
    calibration = [
        grouped_splits(dev_labels[fit], dev_groups[fit], classes, (3, 2), seed, "calibration")
        for fit, _ in validation
    ]
    final_calibration = grouped_splits(dev_labels, dev_groups, classes, (3, 2), seed, "calibration")
    search = []
    validation_probabilities = []
    with threadpool_limits(limits=1):
        for config in model_configs():
            oof = np.empty((len(development), len(classes)))
            for (fit, validate), folds in zip(validation, calibration):
                model = fit_pipeline(config, texts[development[fit]], dev_labels[fit], folds, seed)
                oof[validate] = model.predict_proba(texts[development[validate]])
            prediction = classes[oof.argmax(axis=1)]
            score = f1_score(dev_labels, prediction, labels=classes, average="macro", zero_division=0)
            search.append({"config": config, "validation_macro_f1": score})
            validation_probabilities.append(oof)
            print(f"Validation macro-F1 {score:.4f}  {config}", flush=True)

        winner = max(range(len(search)), key=lambda index: search[index]["validation_macro_f1"])
        baseline_oof, selected_oof = validation_probabilities[0], validation_probabilities[winner]
        baseline_validation = selective_stats(
            dev_labels, classes[baseline_oof.argmax(axis=1)], baseline_oof.max(axis=1),
            DEFAULT_CONFIDENCE_THRESHOLD,
        )
        target = baseline_validation["accepted_accuracy"]
        if target is None:
            target = 0.90
        selected, target_met, curve = choose_threshold(
            dev_labels, classes[selected_oof.argmax(axis=1)], selected_oof.max(axis=1), target,
        )
        threshold = selected["threshold"]
        baseline = fit_pipeline(BASELINE, texts[development], dev_labels, final_calibration, seed)
        config = search[winner]["config"]
        candidate = fit_pipeline(config, texts[development], dev_labels, final_calibration, seed)
        candidate.confidence_threshold_ = threshold
        probabilities = {
            "baseline": baseline.predict_proba(texts[test]),
            "candidate": candidate.predict_proba(texts[test]),
        }

    thresholds = {"legacy": DEFAULT_CONFIDENCE_THRESHOLD, "selected": threshold}
    test_examples = [examples[index] for index in test]
    merchant_mask = np.array([bool(example.merchant) for example in test_examples])
    metrics = {}
    for name, values in probabilities.items():
        metrics[name] = evaluate(labels[test], values, classes, test_examples, thresholds)
        if merchant_mask.any():
            known = [example for example in test_examples if example.merchant]
            subset_labels = labels[test][merchant_mask]
            # Keep the full probability matrix. Macro-F1 here covers the labels
            # actually represented by the identified merchants in the holdout.
            subset = evaluate(subset_labels, values[merchant_mask], classes, known, thresholds)
            subset["groups"] = len({example.group for example in known})
            subset["categories_with_support"] = len(set(subset_labels))
            subset["macro_f1"] = float(np.mean([
                subset["per_category"][label]["f1-score"] for label in sorted(set(subset_labels))
            ]))
            metrics[name]["held_out_identified_merchants"] = subset

    interval = paired_macro_f1_interval(
        labels[test], classes[probabilities["baseline"].argmax(axis=1)],
        classes[probabilities["candidate"].argmax(axis=1)], groups[test], classes, seed,
    )
    metadata = {
        "seed": seed, "classes": classes.tolist(), "config": config,
        "versions": {"python": platform.python_version(), **{
            name: version(name) for name in ("scikit-learn", "joblib", "numpy", "scipy", "pandas", "Flask")
        }},
        "inputs": audit["inputs"],
        "development_rows": len(development), "test_rows": len(test),
        "development_groups": len(set(groups[development])), "test_groups": len(set(groups[test])),
        "validation_folds": len(validation), "calibration_folds": len(final_calibration),
        "validation_calibration_folds": [len(folds) for folds in calibration],
        "search": search,
        "threshold_selection": {
            "policy": "Maximize coverage at baseline validation precision, with at least 10% coverage. "
                      "If infeasible, maximize precision at that minimum coverage.",
            "target_accuracy": target, "target_met": target_met, "baseline": baseline_validation,
            "selected": selected, "curve": curve,
        },
        "test": metrics,
        "candidate_minus_baseline_macro_f1_approx_95pct_group_bootstrap_ci": interval,
    }
    artifact_rows = len(development)
    if refit_all:
        # Test metrics above belong to the held-out evaluation fit. Once the
        # recipe is fixed, use all reviewed examples in the deployment fit.
        folds = grouped_splits(labels, groups, classes, (3, 2), seed, "calibration")
        with threadpool_limits(limits=1):
            candidate = fit_pipeline(config, texts, labels, folds, seed)
        candidate.confidence_threshold_ = threshold
        artifact_rows = len(labels)
    index_examples = examples if refit_all else [examples[i] for i in development]
    merchant_prefixes = build_merchant_prefixes(index_examples)
    candidate.merchant_prefixes_ = merchant_prefixes
    metadata["merchant_prefixes"] = {
        "unambiguous": sum(len(labels) == 1 for labels in merchant_prefixes.values()),
        "ambiguous": sum(len(labels) > 1 for labels in merchant_prefixes.values()),
    }
    metadata["artifact_training"] = {"refit_all": refit_all, "rows": artifact_rows}
    partitions = dict.fromkeys(test, "test") | dict.fromkeys(development, "development")
    return candidate, metadata, partitions


def atomic_write(path, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        write(temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, lambda temp: temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    ))


def write_dataset(path, examples, partitions):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["text", "category", "group", "merchant", "sources", "partition"])
    for index, example in enumerate(examples):
        writer.writerow([
            example.text, example.category, example.group, example.merchant,
            " ".join(example.sources), partitions.get(index, ""),
        ])
    atomic_write(path, lambda temp: temp.write_text(output.getvalue(), encoding="utf-8", newline=""))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_csv", nargs="?", type=Path, default=DEFAULT_DATA)
    parser.add_argument("model_out", nargs="?", type=Path, help="Optional path to a candidate joblib")
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--labelled", action="append", type=Path, default=[])
    parser.add_argument("--corrections", action="append", type=Path, default=[])
    parser.add_argument("--merchant-aliases", action="append", type=Path, default=[])
    parser.add_argument("--resolved-conflicts", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--refit-all", action="store_true",
                        help="After evaluation, fit the selected recipe on the entire cleaned dataset")
    args = parser.parse_args(argv)
    if args.run_dir is None:
        args.run_dir = PRIVATE_DIR / ("audit" if args.audit_only else "candidate")
    aliases = [SKYNET_DIR / "merchant_aliases.csv", *args.merchant_aliases]
    model_path = args.model_out or args.run_dir / "model.joblib"
    audit_path = args.run_dir / "audit.json"
    dataset_path = args.run_dir / "training_data.csv"
    report_path = args.run_dir / "report.json"
    if args.audit_only and report_path.exists():
        parser.error("Use a separate audit directory to preserve the completed training run")
    outputs = [audit_path, dataset_path] if args.audit_only else [audit_path, dataset_path, report_path, model_path]
    protected = [API_DIR / "model.joblib", SKYNET_DIR / "model.joblib", args.base_csv,
                 *args.labelled, *args.corrections, *aliases]
    if args.resolved_conflicts:
        protected.append(args.resolved_conflicts)
    output_paths = {path.resolve() for path in outputs}
    if len(output_paths) != len(outputs) or output_paths.intersection(path.resolve() for path in protected):
        parser.error("Output paths must be distinct and cannot overwrite the input CSVs or active models")

    try:
        examples, audit = prepare_data(
            args.base_csv, args.labelled, args.corrections, aliases, args.resolved_conflicts,
        )
        if args.audit_only:
            write_json(audit_path, audit)
            write_dataset(dataset_path, examples, {})
            print(f"Audit: {audit_path} ({len(examples)} usable rows)")
            return 0
        candidate, report, partitions = train(examples, audit, args.seed, args.refit_all)
        atomic_write(model_path, lambda temp: joblib.dump(candidate, temp, compress=3))
        write_json(audit_path, audit)
        write_dataset(dataset_path, examples, partitions)
        report["artifact"] = {"file": model_path.name, "sha256": hashlib.sha256(model_path.read_bytes()).hexdigest()}
        report["prepared_files"] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (audit_path, dataset_path)
        }
        write_json(report_path, report)
    except (OSError, ValueError) as exc:
        print(f"Training error: {exc}", file=sys.stderr)
        return 1
    print(f"Candidate: {model_path}\nReport: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
