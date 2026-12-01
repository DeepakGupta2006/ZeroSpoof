#!/usr/bin/env python3
"""Re-fuse already-scored videos with a chosen fusion.json. This is how you do CROSS-DATASET evaluation
without re-processing any video.

    # 1) train on dataset A
    python evaluation/train_fusion.py --csv results/A.csv --out fusion_A.json
    # 2) apply those weights to dataset B's module scores
    python evaluation/apply_fusion.py --csv results/B.csv --fusion fusion_A.json --out scores_B.csv
    # 3) report APCER / BPCER / EER on B
    python evaluation/evaluate.py --scores scores_B.csv

Use --filter split=test to score only the official test split.

The same hard rules as the live system are applied on top of the logistic weights (strong attack evidence
caps the score, a PASS needs a screen/print check and a liveness cue). Use the same --min-seconds as in
tools/run_dataset.py.
"""
from __future__ import annotations

import argparse
import csv
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "inference"))

MODULES = ["rppg", "moire", "depth", "audio", "fingerprint", "stream", "challenge"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True, help="results CSV from tools/run_dataset.py")
    ap.add_argument("--fusion", help="fusion.json to use (default: the built-in hand-set weights)")
    ap.add_argument("--out", required=True, help="scores CSV for evaluate.py --scores")
    ap.add_argument("--filter", action="append", default=[], metavar="COLUMN=VALUE", help="keep only matching rows; repeatable")
    ap.add_argument("--min-seconds", type=float, default=4.0)
    a = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="zs_fusion_")
    if a.fusion:
        shutil.copy(a.fusion, Path(tmp) / "fusion.json")
    os.environ["ZS_MODELS_DIR"] = tmp  # an empty folder means: built-in default weights
    os.environ["ZS_MIN_SECONDS"] = str(a.min_seconds)

    from zerospoof import fusion  # noqa: E402
    from zerospoof.detectors import ModuleResult  # noqa: E402

    filt = []
    for item in a.filter:
        if "=" not in item:
            sys.exit(f"--filter needs COLUMN=VALUE, got: {item}")
        filt.append(tuple(item.split("=", 1)))

    rows_out = []
    with open(a.csv, newline="") as f:
        for row in csv.DictReader(f):
            if any(row.get(k, "") != v for k, v in filt):
                continue
            mods = {}
            for m in MODULES:
                s, c = row.get(m, ""), row.get(f"{m}_conf", "")
                if s != "" and c != "":
                    mods[m] = ModuleResult(m, float(s), float(c))
            if row.get("synthetic_voice") == "1" and "audio" in mods:
                mods["audio"].flag("synthetic_voice", "medium", "possible synthetic voice")
            v = fusion.decide(mods, float(row.get("elapsed_s") or 30.0), True)
            rows_out.append({"label": row["label"], "attack_type": row.get("attack_type", ""), "probability": round(v.probability, 6),
                             "verdict": v.verdict, "dataset": row.get("dataset", ""), "split": row.get("split", ""), "file": row.get("file", "")})
    if not rows_out:
        sys.exit("no rows left after filtering")
    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"wrote {len(rows_out)} rows to {a.out} using {'fusion=' + a.fusion if a.fusion else 'built-in default weights'}")


if __name__ == "__main__":
    main()
