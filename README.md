# Expense Analyzer

Expense Analyzer is an Expo app for logging expenses, grouping them into categories, and reviewing spending by category and week. The browser dashboard updates as you add or delete expenses. The web and mobile apps store expenses on the device and categorize them offline. The optional Flask API runs the Skynet model.

**Live demo:** https://sokotniuk.github.io/expense-analyzer/ (the web version; expenses stay in your browser and are categorized by the offline analyzer, not by the ML model, which needs the Flask API)

## How the categorizer works

My first machine-learning model. It sorts an expense into one of **24 categories** from its text.
You can type an expense in plain words in Slovak, English or Russian, for example
"minul som 15 € na taxi včera" or "spent $8 on lunch".

- **Features:** character n-grams (`char_wb` TF-IDF), which handle typos, diacritics and short
  shop names, optionally combined with word TF-IDF.
- **Model:** a linear SVM or logistic regression, picked by validation macro-F1 in a small search,
  wrapped in `CalibratedClassifierCV` so every prediction has a probability.
- **Honest evaluation:** `StratifiedGroupKFold` keeps all spellings of one merchant in the same fold,
  so the model is tested on shops it has never seen. Models are compared by **macro-F1**, and the
  difference is checked with a group bootstrap confidence interval.
- **"Not sure" instead of guessing:** below a confidence threshold, chosen on validation data,
  the app asks the user instead of picking a category.
- **Free-text entry:** rules pull out the amount, currency and date ("včera", "yesterday", "вчера"),
  and the model picks the category of what is left.

Training data: `skynet/sample_data_sk.csv` (1 084 rows; 921 after removing duplicates, 656 merchant groups). The app also works offline on the phone
with a lighter keyword-based analyzer.

## Results

Measured by `train.py` on a held-out test set of 184 examples from 131 merchants that never appear in training:

| | |
|---|---|
| Macro-F1 | **0.43** (baseline setup: 0.41) |
| Accuracy | 0.41 |
| When the model is confident (threshold 0.41) | it answers for 23 % of expenses and is right **86 %** of the time; the rest go to "not sure" |

The numbers are modest because the test uses only shops the model has never seen, and the data set is small.
More real examples are the next step.

**Stack:** Python · scikit-learn · Flask · React Native · Expo

Run the following PowerShell commands from the repository root.

## Web

```powershell
cd .\expense-analyzer-mobile
npm.cmd ci
npm.cmd run web
```

Open the address printed by Expo, usually `http://localhost:8081`. Run `npx.cmd expo export --platform web` from the app directory to export the web build to `dist/`.

## Mobile

From `expense-analyzer-mobile`, run `npm.cmd ci` and `npm.cmd start` to start the Expo development server. To compile and run an Android development build locally with Android Studio and an emulator or connected device, run `npx.cmd expo run:android` from the same directory.

To build an installable Android APK through EAS, sign in with an Expo account that has access to the project, then run:

```powershell
cd .\expense-analyzer-mobile
npm.cmd ci
$env:EAS_NO_VCS = "1"
$env:EAS_PROJECT_ROOT = (Get-Location).Path
eas.cmd build --platform android --profile preview
```

Download the APK from the build link printed by EAS.

## Optional Flask API

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\expense-analyzer-api\requirements.txt
.\.venv\Scripts\python.exe .\expense-analyzer-api\api.py
```

Check `http://127.0.0.1:5000/api/health`. The API provides `GET /api/categories` and the POST endpoints `/api/analyze-transactions`, `/api/analyze`, `/api/parse-expense`, and `/api/feedback`. For Railway, set the service root to `expense-analyzer-api`, which contains the Procfile.

To train a model locally, run `.\.venv\Scripts\python.exe -X utf8 .\expense-analyzer-api\train.py --refit-all`. The result is saved in `skynet/private/candidate/`. To try it in the API, set `SKYNET_MODEL_PATH` to the new `model.joblib` before starting Flask.
