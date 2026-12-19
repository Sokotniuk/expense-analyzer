"""
JSON API for the mobile app (React Native).

Differences from the old app.py:
- No HTML rendering, JSON only.
- CORS is enabled so the phone or emulator can reach the server.
- Uploaded files are not kept: each one is analyzed and then deleted
  (the mobile client does not need storage on the server).

Run:
    pip install -r requirements.txt
    python api.py

By default it listens on 0.0.0.0:5000, so a phone on the same Wi-Fi network
can reach the server by the computer's IP (for example http://192.168.1.23:5000).
"""

import csv
import os
import tempfile
import traceback
from datetime import datetime

from flask import Flask, jsonify, request
from flask_cors import CORS

from analyzer import load_and_analyze, analyze_transactions
from skynet_categorizer import known_categories
from ai_assistant import parse_expense

app = Flask(__name__)
CORS(app)  # allow requests from any origin; this keeps React Native development simple

ALLOWED_EXTENSIONS = {"csv", "xlsx", "xls"}
CORRECTIONS_PATH = os.path.join(os.path.dirname(__file__), "corrections.csv")


def get_all_categories():
    """Categories that the trained model knows."""
    return known_categories()


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def format_result(result: dict) -> dict:
    by_category = [
        {"category": category, "amount": round(float(amount), 2)}
        for category, amount in result["by_category"].items()
    ]

    by_week = [
        {"week": int(week), "amount": round(float(amount), 2)}
        for week, amount in result["by_week"].items()
    ]

    top_transactions = [
        {
            "date": row["date"].strftime("%Y-%m-%d"),
            "description": row["description"],
            "amount": round(float(row["amount"]), 2),
            "category": row["category"],
            "category_source": row["category_source"],
            "category_confidence": round(float(row["category_confidence"]), 2),
        }
        for _, row in result["top_transactions"].iterrows()
    ]

    return {
        "total": round(float(result["total"]), 2),
        "by_category": by_category,
        "by_week": by_week,
        "top_transactions": top_transactions,
    }


@app.route("/api/health", methods=["GET"])
def health():
    """Simple ping so the app can check that the server is reachable."""
    return jsonify({"status": "ok"})


@app.route("/api/analyze", methods=["POST"])
def analyze():
    """
    Accepts a file (multipart/form-data, field "statement")
    and returns JSON with the analysis results.

    Example response:
    {
      "total": 12345.67,
      "by_category": [{"category": "Groceries", "amount": 4500.0}, ...],
      "by_week": [{"week": 35, "amount": 2300.5}, ...],
      "top_transactions": [
        {"date": "2026-09-01", "description": "Pyaterochka Moscow", "amount": 1250.5, "category": "Groceries"},
        ...
      ]
    }
    """
    file = request.files.get("statement")

    if not file or file.filename == "":
        return jsonify({"error": "File not found. Expected the field 'statement'."}), 400

    if not allowed_file(file.filename):
        return jsonify({"error": "Only CSV and Excel files are supported."}), 400

    file_ext = file.filename.rsplit(".", 1)[1].lower()

    # analyzer.load_and_analyze detects the file type from the path extension,
    # so the upload goes to a temporary file with the right extension instead of staying in memory.
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=f".{file_ext}")
    try:
        with os.fdopen(tmp_fd, "wb") as tmp_file:
            file.save(tmp_file)
        result = load_and_analyze(tmp_path)
    except Exception:
        traceback.print_exc()
        return jsonify({"error": "Could not process the file. Check the column names (date, description, amount)."}), 422
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    return jsonify(format_result(result))


@app.route("/api/analyze-transactions", methods=["POST"])
def analyze_transactions_endpoint():
    """
    Accepts JSON with a list of expenses entered manually in the app
    and returns the same response format as /api/analyze.

    Expected request body:
    {
      "transactions": [
        {"date": "2026-09-01", "description": "Pyaterochka", "amount": 1250.5},
        ...
      ]
    }
    """
    body = request.get_json(silent=True) or {}
    transactions = body.get("transactions")

    if not transactions or not isinstance(transactions, list):
        return jsonify({"error": "Expected a non-empty list 'transactions'."}), 400

    for tx in transactions:
        if not all(key in tx for key in ("date", "description", "amount")):
            return jsonify({"error": "Each expense must have date, description and amount."}), 400

    try:
        result = analyze_transactions(transactions)
    except Exception:
        traceback.print_exc()
        return jsonify({"error": "Could not analyze the expenses. Check the data format."}), 422

    return jsonify(format_result(result))


@app.route("/api/parse-expense", methods=["POST"])
def parse_expense_endpoint():
    """
    AI assistant: accepts free text and returns the parsed expense.

    Request body:
    {"text": "потратил 20 евро на кофе вчера"}

    Response:
    {
      "date": "2026-09-16",
      "description": "кофе",
      "amount": 20.0,
      "currency": "EUR",
      "category": "Dining",
      "category_source": "ml",
      "category_confidence": 0.81
    }
    """
    body = request.get_json(silent=True) or {}
    text = body.get("text", "").strip()

    if not text:
        return jsonify({"error": "The field 'text' must not be empty."}), 400

    try:
        result = parse_expense(text)
    except Exception:
        traceback.print_exc()
        return jsonify({"error": "Could not parse the text."}), 422

    if result["amount"] is None:
        return jsonify({"error": "Could not find an amount in the text. Enter a number, for example 20 or 20.50.", "partial": result}), 422

    return jsonify(result)


@app.route("/api/feedback", methods=["POST"])
def feedback():
    """
    Saves a category correction from the user to corrections.csv.

    For batch retraining, pass a snapshot of the log to train.py --corrections.

    Request body:
    {"description": "Kaufland Kosice", "category": "Potraviny"}
    """
    body = request.get_json(silent=True) or {}
    description = body.get("description")
    category = body.get("category")

    if not description or not category:
        return jsonify({"error": "Both fields are required: description and category."}), 400

    try:
        is_new_file = not os.path.exists(CORRECTIONS_PATH)
        with open(CORRECTIONS_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if is_new_file:
                writer.writerow(["text", "category", "corrected_at"])
            writer.writerow([description, category, datetime.now().isoformat(timespec="seconds")])
    except Exception:
        traceback.print_exc()
        return jsonify({"error": "Could not save the correction."}), 500

    return jsonify({
        "status": "ok",
        "note": "Saved to corrections.csv. Pass a snapshot of the log to train.py with --corrections.",
    })


@app.route("/api/categories", methods=["GET"])
def categories():
    """All available categories, for choosing one in the app when correcting."""
    return jsonify({"categories": get_all_categories()})


@app.errorhandler(404)
def not_found(_e):
    return jsonify({"error": "Not found"}), 404


if __name__ == "__main__":
    # Railway (and most hosts) set the port through the PORT environment
    # variable; locally it is not set, so 5000 is used as before.
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    # host="0.0.0.0" is required, otherwise the server is unreachable from outside the container or network.
    app.run(host="0.0.0.0", port=port, debug=debug, use_reloader=False)
