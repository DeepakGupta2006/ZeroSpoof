#!/usr/bin/env python3
"""Draw portfolio charts from a PAD run: per-attack APCER, and the score distribution of genuine vs attack.

    python evaluation/make_charts.py --n 30 --out evaluation/charts
    python evaluation/make_charts.py --scores results/B.csv --out evaluation/charts   # real dataset results

Needs matplotlib (pip install matplotlib). With no --scores it uses the synthetic generator, so the charts show
that the pipeline works, NOT real-world accuracy, and every chart says so in its title.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402

KINDS = ["genuine", "replay", "photo", "deepfake", "virtual_cam", "voice_clone"]


def collect(n: int, hard: bool):
    bona, att = [], defaultdict(list)
    for kind in KINDS:
        for i in range(n):
            p = ev.run_synthetic(kind, 1000 + i, hard)[0]
            (bona if kind == "genuine" else att[kind]).append(p)
    return np.array(bona), {k: np.array(v) for k, v in att.items()}


def from_csv(path: str):
    bona, att = [], defaultdict(list)
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            p = float(r["probability"])
            (bona if r["label"] == "bonafide" else att[r["attack_type"] or "attack"]).append(p)
    return np.array(bona), {k: np.array(v) for k, v in att.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--scores")
    ap.add_argument("--thr", type=float, default=0.70)
    ap.add_argument("--out", default="evaluation/charts")
    a = ap.parse_args()
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    src = "real dataset" if a.scores else "SYNTHETIC data (pipeline check, not real-world accuracy)"
    settings = [("easy", False), ("hard (compression-like)", True)] if not a.scores else [("dataset", False)]

    fig, ax = plt.subplots(figsize=(8, 4.2))
    width = 0.8 / len(settings)
    names = None
    for j, (label, hard) in enumerate(settings):
        bona, att = from_csv(a.scores) if a.scores else collect(a.n, hard)
        m = ev.pad_metrics(bona, att, a.thr)
        names = sorted(att)
        vals = [100 * m["per_attack"][k] for k in names]
        ax.bar(np.arange(len(names)) + j * width, vals, width, label=f"{label} (BPCER {100 * m['bpcer']:.1f}%)")
    ax.set_xticks(np.arange(len(names)) + width * (len(settings) - 1) / 2, names)
    ax.set_ylabel("APCER %  (attacks wrongly accepted, lower is better)")
    ax.set_title(f"Attack acceptance per type at p>={a.thr}\n{src}", fontsize=10)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "apcer_per_attack.png", dpi=160)

    bona, att = from_csv(a.scores) if a.scores else collect(a.n, False)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    bins = np.linspace(0, 1, 21)
    ax.hist(bona, bins, alpha=0.6, label="genuine", color="#2a9d8f")
    ax.hist(np.concatenate(list(att.values())), bins, alpha=0.6, label="attacks", color="#e76f51")
    ax.axvline(a.thr, color="k", ls="--", lw=1, label=f"accept threshold {a.thr}")
    ax.set_xlabel("liveness probability")
    ax.set_ylabel("sessions")
    ax.set_title(f"Score distribution\n{src}", fontsize=10)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "score_distribution.png", dpi=160)
    print(f"wrote {out / 'apcer_per_attack.png'} and {out / 'score_distribution.png'}")


if __name__ == "__main__":
    main()
