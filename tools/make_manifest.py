#!/usr/bin/env python3
"""Build a manifest CSV (which video is genuine, which is an attack, of what type) for tools/run_dataset.py.

Every dataset lays out its files differently, so this tool offers two simple ways to describe a dataset.

1) Folder layout. Put (or symlink/copy) the videos like this and run with no patterns:

       mydata/bonafide/*.mp4                 (folder named bonafide, real, genuine or live)
       mydata/attack/replay/*.mp4            (folder named attack, spoof or fake, then the attack type)
       mydata/attack/photo/*.mp4

       python tools/make_manifest.py mydata --dataset mydata --out manifests/mydata.csv

2) Filename patterns. Match the full relative path (case-insensitive regular expressions).
   The first attack pattern that matches wins; whatever is left and matches --bonafide is genuine.

       python tools/make_manifest.py D:/data/ReplayAttack --dataset replay_attack \
           --bonafide "real" --attack "photo=photo" --attack "video=video|screen" --out manifests/ra.csv

If a path contains a folder named train, dev (or devel) or test (or val), that is recorded in the `split`
column, so you can train on the official training split and report on the test split.

Files that match nothing are skipped and counted, so nothing is silently mislabelled. Check the printed
summary before you run the (slow) scoring step.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

BONAFIDE_DIRS = {"bonafide", "real", "genuine", "live"}
ATTACK_DIRS = {"attack", "spoof", "fake"}
SPLITS = {"train": "train", "training": "train", "dev": "dev", "devel": "dev", "val": "dev", "validation": "dev", "test": "test"}


def split_of(parts: list[str]) -> str:
    for p in parts:
        if p in SPLITS:
            return SPLITS[p]
    return ""


def classify_layout(parts: list[str]) -> tuple[str, str] | None:
    """parts: lowercase folder names (no file name). Returns (label, attack_type) or None."""
    for i, p in enumerate(parts):
        if p in BONAFIDE_DIRS:
            return "bonafide", ""
        if p in ATTACK_DIRS:
            return "attack", (parts[i + 1] if i + 1 < len(parts) else "attack")
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", help="dataset folder")
    ap.add_argument("--out", required=True, help="manifest CSV to write")
    ap.add_argument("--dataset", required=True, help="short dataset name (used for train/test across datasets)")
    ap.add_argument("--ext", default="mp4,avi,mov,mkv,webm,mpg,mpeg", help="video file extensions")
    ap.add_argument("--bonafide", help="regex: paths matching this are genuine (pattern mode)")
    ap.add_argument("--attack", action="append", default=[], metavar="TYPE=REGEX", help="repeatable; pattern mode")
    ap.add_argument("--audio-ext", default="", help="if set (e.g. wav), pair each video with a same-named audio file")
    a = ap.parse_args()

    root = Path(a.root)
    if not root.is_dir():
        sys.exit(f"not a folder: {root}")
    exts = {"." + e.strip().lower().lstrip(".") for e in a.ext.split(",") if e.strip()}
    attack_pats: list[tuple[str, re.Pattern]] = []
    for item in a.attack:
        if "=" not in item:
            sys.exit(f"--attack needs TYPE=REGEX, got: {item}")
        t, rx = item.split("=", 1)
        attack_pats.append((t.strip(), re.compile(rx, re.I)))
    bona_rx = re.compile(a.bonafide, re.I) if a.bonafide else None
    pattern_mode = bool(attack_pats or bona_rx)

    rows, skipped = [], []
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in exts:
            continue
        rel = f.relative_to(root)
        rel_s = rel.as_posix()
        parts = [p.lower() for p in rel.parts[:-1]]
        if pattern_mode:
            label, atype = None, ""
            for t, rx in attack_pats:
                if rx.search(rel_s):
                    label, atype = "attack", t
                    break
            if label is None and bona_rx is not None and bona_rx.search(rel_s):
                label = "bonafide"
        else:
            c = classify_layout(parts)
            label, atype = c if c else (None, "")
        if label is None:
            skipped.append(rel_s)
            continue
        audio = ""
        if a.audio_ext:
            cand = f.with_suffix("." + a.audio_ext.lstrip("."))
            if cand.exists():
                audio = str(cand.resolve())
        rows.append({"path": str(f.resolve()), "label": label, "attack_type": atype, "dataset": a.dataset,
                     "split": split_of(parts), "audio": audio})

    if not rows:
        sys.exit("no labelled videos found. Check the folder layout or the --bonafide/--attack patterns.")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["path", "label", "attack_type", "dataset", "split", "audio"])
        w.writeheader()
        w.writerows(rows)

    print(f"wrote {len(rows)} videos to {out}")
    for (label, atype, split), n in sorted(Counter((r["label"], r["attack_type"], r["split"]) for r in rows).items()):
        print(f"  {label:9s} {atype or '-':14s} split={split or '-':6s} {n}")
    if skipped:
        print(f"skipped {len(skipped)} video(s) that matched nothing, for example:")
        for s in skipped[:5]:
            print(f"  {s}")


if __name__ == "__main__":
    main()
