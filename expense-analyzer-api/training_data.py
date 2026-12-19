"""Read immutable CSV inputs and build a reviewable training dataset."""

import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from category_labels import current_category
from text_normalize import normalize_text


@dataclass(frozen=True)
class Example:
    text: str
    category: str
    group: str
    merchant: str
    sources: tuple[str, ...]


def description_key(text: str) -> str:
    return " ".join(normalize_text(text).split())


def read_csv(path: Path, required: tuple[str, ...], source: str, inputs: dict):
    raw = path.read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    try:
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)) or not set(required).issubset(headers):
            raise ValueError(f"{path.name}: expected distinct columns including {', '.join(required)}")
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name}:{reader.line_num}: wrong number of CSV fields")
            rows.append((reader.line_num, {key: value.strip() for key, value in row.items()}))
    except csv.Error as exc:
        raise ValueError(f"{path.name}:{reader.line_num}: invalid CSV ({exc})") from exc
    inputs[source] = {"file": path.name, "sha256": hashlib.sha256(raw).hexdigest(), "rows": len(rows)}
    return rows


def load_mapping(paths, value_column, inputs):
    mapping = {}
    for index, path in enumerate(paths, start=1):
        source = f"{value_column}:{index}"
        for line, row in read_csv(path, ("text", value_column), source, inputs):
            key = description_key(row["text"])
            value = row[value_column]
            if not key or not value:
                raise ValueError(f"{path.name}:{line}: empty text or {value_column}")
            if key in mapping and mapping[key] != value:
                raise ValueError(f"{path.name}:{line}: conflicting {value_column} mapping")
            mapping[key] = value
    return mapping


def compact_key(key):
    compact = "".join(char for char in key if char.isalnum())
    return compact if len(compact) >= 4 else key


def merchant_groups(keys, aliases):
    # Collapse formatting and regional suffixes when the base form exists.
    # Explicit aliases also cover brand names across several expense categories.
    forms = {compact_key(key) for key in keys | aliases.keys()}
    base_forms = {}
    for key in keys | aliases.keys():
        compact = compact_key(key)
        base = re.sub(r"(?:\s+(?:sk|slovensko|slovakia)|\.(?:sk|cz|de|com))$", "", key)
        base = compact_key(base)
        base_forms[key] = base if base in forms else compact

    confirmed = {}
    for key, merchant in aliases.items():
        base = base_forms[key]
        if base in confirmed and confirmed[base] != merchant:
            raise ValueError(f"Conflicting merchant aliases for {key!r}")
        confirmed[base] = merchant
    groups = {}
    for key in keys:
        base = base_forms[key]
        merchant = confirmed.get(base, "")
        group = f"merchant:{merchant}" if merchant else f"description:{base}"
        groups[key] = (group, merchant)
    return groups


def prepare_data(base_path, extra_paths=(), corrections_paths=(), aliases_paths=(), resolved_path=None):
    inputs = {}
    base = read_csv(base_path, ("text", "category"), "base", inputs)
    categories = sorted({row["category"] for _, row in base if row["category"]})
    allowed = set(categories)
    sources = {"base": base}
    for kind, paths in (("labelled", extra_paths), ("feedback", corrections_paths)):
        for index, path in enumerate(paths, start=1):
            source = f"{kind}:{index}"
            sources[source] = read_csv(path, ("text", "category"), source, inputs)

    aliases = load_mapping(aliases_paths, "merchant", inputs)
    resolutions = load_mapping([resolved_path], "category", inputs) if resolved_path else {}
    resolutions = {key: current_category(value, allowed) for key, value in resolutions.items()}
    if set(resolutions.values()) - allowed:
        raise ValueError("Manual resolutions contain categories absent from the base CSV")

    buckets = defaultdict(list)
    variant_anchors = {}
    rejected = []
    for source, rows in sources.items():
        for line, row in rows:
            key = description_key(row["text"])
            category = current_category(row["category"], allowed)
            if not key or category not in allowed:
                reason = "empty_text_or_category" if not key or not category else "unknown_category"
                rejected.append({
                    "source": source, "line": line, "text": row["text"], "category": category,
                    "reason": reason,
                })
                continue
            buckets[key].append({
                "text": row["text"], "category": category, "source": source, "line": line,
            })
            anchor = description_key(row.get("variant_of", ""))
            if anchor and anchor != key:
                previous = variant_anchors.setdefault(key, anchor)
                if previous != anchor:
                    raise ValueError(f"Conflicting variant_of values for {row['text']!r}")

    groups = merchant_groups(set(buckets), aliases)
    # Keep a short form and its full expression on the same side of each split.
    for key, anchor in variant_anchors.items():
        if anchor not in groups or anchor in variant_anchors:
            raise ValueError(f"variant_of for {key!r} must name a full description in the input CSVs")
        original_group, merchant = groups[key]
        if merchant and original_group != groups[anchor][0]:
            raise ValueError(f"variant_of for {key!r} conflicts with a merchant alias")
        groups[key] = groups[anchor]
    examples = []
    conflicts = []
    duplicate_rows = 0
    for key, rows in sorted(buckets.items()):
        labels = {row["category"] for row in rows}
        duplicate_rows += len(rows) - len(labels)
        if len(labels) > 1:
            resolution = resolutions.get(key)
            conflicts.append({"normalized_text": key, "rows": rows, "resolution": resolution})
            if not resolution:
                continue
        else:
            resolution = rows[0]["category"]
        representative = next((row for row in rows if row["category"] == resolution), rows[0])
        group, merchant = groups[key]
        examples.append(Example(
            representative["text"], resolution, group, merchant,
            tuple(sorted({row["source"] for row in rows})),
        ))

    counts = Counter(example.category for example in examples)
    group_counts = defaultdict(set)
    for example in examples:
        group_counts[example.category].add(example.group)
    audit = {
        "inputs": inputs,
        "categories": categories,
        "source_rows": sum(len(rows) for rows in sources.values()),
        "duplicate_rows": duplicate_rows,
        "conflicts": conflicts,
        "rejected_rows": rejected,
        "unused_resolutions": sorted(resolutions.keys() - {
            conflict["normalized_text"] for conflict in conflicts
        }),
        "prepared_rows": len(examples),
        "prepared_groups": len({example.group for example in examples}),
        "confirmed_merchant_groups": len({example.merchant for example in examples if example.merchant}),
        "per_category": {
            category: {"rows": counts[category], "groups": len(group_counts[category])}
            for category in categories
        },
    }
    return examples, audit
