"""Forward the historical Skynet training command to the backend trainer."""

import runpy
import sys
from pathlib import Path


if __name__ == "__main__":
    api_dir = Path(__file__).resolve().parents[1] / "expense-analyzer-api"
    sys.path.insert(0, str(api_dir))
    runpy.run_path(str(api_dir / "train.py"), run_name="__main__")
