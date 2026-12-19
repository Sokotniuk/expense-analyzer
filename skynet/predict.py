"""Use the backend predictor for models created by either training entry point."""

import runpy
import sys
from pathlib import Path


api_dir = Path(__file__).resolve().parents[1] / "expense-analyzer-api"
sys.path.insert(0, str(api_dir))
if __name__ == "__main__":
    runpy.run_path(str(api_dir / "predict.py"), run_name="__main__")
else:
    Categorizer = runpy.run_path(str(api_dir / "predict.py"))["Categorizer"]
