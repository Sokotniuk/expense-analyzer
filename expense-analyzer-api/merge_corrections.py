"""Prepare a separate dataset from a base CSV and an immutable feedback snapshot."""

import sys

from train import main


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python merge_corrections.py BASE_CSV CORRECTIONS_CSV")
    base, corrections = sys.argv[1:]
    raise SystemExit(main([base, "--corrections", corrections, "--audit-only"]))
