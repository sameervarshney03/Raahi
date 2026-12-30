"""Evaluate an authorized anonymized history CSV locally; no model is activated."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raahi.history_intake import HISTORY_COLUMNS, HistoryValidationError, evaluate_history_csv, evaluate_history_file


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, nargs="?")
    parser.add_argument("--synthetic-demo", action="store_true", help="Generate the known synthetic history in memory.")
    parser.add_argument("--provenance", required=True, choices=["synthetic", "anonymized_operational"])
    parser.add_argument("--threshold", type=float, default=.40)
    args = parser.parse_args()
    if args.synthetic_demo:
        if args.csv is not None or args.provenance != "synthetic":
            parser.error("--synthetic-demo requires synthetic provenance and no CSV path.")
        from raahi.fixtures import generate_historical_attempts
        raw = generate_historical_attempts().loc[:, list(HISTORY_COLUMNS)].to_csv(index=False).encode("utf-8")
    elif args.csv is None:
        parser.error("Provide a history CSV or --synthetic-demo.")
    try:
        if args.synthetic_demo:
            report = evaluate_history_csv(raw, provenance=args.provenance, review_threshold=args.threshold)
        else:
            report = evaluate_history_file(args.csv, provenance=args.provenance, review_threshold=args.threshold)
    except (HistoryValidationError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except OSError:
        print("Could not read history CSV.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["model_available"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
