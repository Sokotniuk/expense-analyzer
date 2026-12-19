"""
AI assistant for entering expenses as free text.

The user writes however they like: "потратил 20 евро на кофе",
"minul som 15€ na taxi vcera", "spent $8 on lunch", and the assistant extracts
the date, amount, currency, a clean description and the category.

How it works:
1. Amount and currency: regular expressions (numbers next to currency symbols
   or words such as "евро"/"eur"/"$"). This is deterministic parsing, not ML:
   numbers do not need a model, and a regex is more reliable and easier to
   explain.
2. Date: the words "сегодня"/"вчера"/"dnes"/"včera"/
   "today"/"yesterday" and explicit YYYY-MM-DD dates. Also rules, not ML.
3. Category: this is where the trained ML model works
   (skynet_categorizer.categorize_smart), my own model
   trained on my own data (train.py + sample_data_sk).
4. Description: what is left of the text after removing the amount,
   currency, date and filler words ("потратил", "spent", "minul", "на"/"on"/"na").

Together these steps turn one line of text into an expense ready to save.
"""

import re
from datetime import date, timedelta
from typing import Optional

from skynet_categorizer import categorize_smart

# --- Currencies ---------------------------------------------------------

CURRENCY_PATTERNS = [
    # (currency regex, currency code)
    (r"€|eur\b|евро|euro", "EUR"),
    (r"\$|usd\b|долл(?:ар)?(?:ов|а)?|dollar", "USD"),
    (r"£|gbp\b|фунт", "GBP"),
    (r"kč|czk\b|крон", "CZK"),
    (r"₽|rub\b|руб(?:л(?:ей|я))?", "RUB"),
]

DEFAULT_CURRENCY = "EUR"  # Slovakia

# A number: "20", "20.50", "20,50", with a dot or a comma as the separator
AMOUNT_PATTERN = re.compile(r"(\d+(?:[.,]\d{1,2})?)")

# --- Dates --------------------------------------------------------------

DATE_WORDS = {
    "сегодня": 0, "dnes": 0, "today": 0,
    "вчера": -1, "včera": -1, "vcera": -1, "yesterday": -1,
    "позавчера": -2,
    "завтра": 1, "zajtra": 1, "tomorrow": 1,
}

EXPLICIT_DATE_PATTERN = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

# --- Filler words that carry no meaning for the description ------------

FILLER_WORDS = {
    "потратил", "потратила", "потратили", "заплатил", "заплатила", "купил", "купила",
    "minul", "minula", "zaplatil", "zaplatila", "kupil", "kupila",
    "spent", "paid", "bought",
    "на", "за", "na", "za", "on", "for", "v", "в",
    "som", "je", "bol", "bola",  # Slovak auxiliary verbs ("minul som" = "I spent")
}


def _extract_amount_and_currency(text: str) -> tuple[Optional[float], str, str]:
    """
    Finds the amount and currency in the text; returns (amount, currency, text_without_amount).
    If no currency is given, DEFAULT_CURRENCY is used.
    """
    currency = DEFAULT_CURRENCY
    remaining = text

    for pattern, code in CURRENCY_PATTERNS:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            currency = code
            remaining = remaining[: match.start()] + " " + remaining[match.end():]
            break

    amount_match = AMOUNT_PATTERN.search(remaining)
    if not amount_match:
        return None, currency, remaining

    amount_str = amount_match.group(1).replace(",", ".")
    amount = float(amount_str)
    remaining = remaining[: amount_match.start()] + " " + remaining[amount_match.end():]

    return amount, currency, remaining


def _extract_date(text: str) -> tuple[str, str]:
    """Returns (date as YYYY-MM-DD, text without the date words)."""
    explicit = EXPLICIT_DATE_PATTERN.search(text)
    if explicit:
        remaining = text[: explicit.start()] + " " + text[explicit.end():]
        return explicit.group(1), remaining

    lowered = text.lower()
    for word, offset in DATE_WORDS.items():
        idx = lowered.find(word)
        if idx != -1:
            remaining = text[:idx] + " " + text[idx + len(word):]
            target_date = date.today() + timedelta(days=offset)
            return target_date.isoformat(), remaining

    return date.today().isoformat(), text


def _clean_description(text: str) -> str:
    """Removes filler words and extra spaces, keeping the essence of the expense."""
    words = text.split()
    cleaned = [w for w in words if w.lower().strip(".,!?") not in FILLER_WORDS]
    description = " ".join(cleaned).strip(" .,!?-")
    return description if description else "No description"


def parse_expense(text: str) -> dict:
    """
    Main function of the assistant: turns free text into a structured expense.

    Example:
        parse_expense("потратил 20 евро на кофе вчера")
        -> {
             "date": "2026-09-16",
             "description": "кофе",
             "amount": 20.0,
             "currency": "EUR",
             "category": "Dining",
             "category_source": "ml",
             "category_confidence": 0.81,
           }
    """
    text = text.strip()

    amount, currency, text_no_amount = _extract_amount_and_currency(text)
    date_str, text_no_date = _extract_date(text_no_amount)
    description = _clean_description(text_no_date)

    category, source, confidence = categorize_smart(description)

    return {
        "date": date_str,
        "description": description,
        "amount": amount,
        "currency": currency,
        "category": category,
        "category_source": source,
        "category_confidence": round(confidence, 2),
    }


if __name__ == "__main__":
    test_cases = [
        "потратил 20 евро на кофе вчера",
        "minul som 15€ na taxi",
        "spent $8.50 on lunch today",
        "Kaufland 45.30 2026-09-01",
        "заплатил 3.50 за автобус",
    ]
    for case in test_cases:
        print(f"{case!r}\n  -> {parse_expense(case)}\n")
