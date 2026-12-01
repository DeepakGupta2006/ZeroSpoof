#!/usr/bin/env python3
"""Score a whole labelled dataset through the ZeroSpoof pipeline and write ONE results CSV.

    python tools/make_manifest.py D:/data/ReplayAttack --dataset replay_attack --out manifests/ra.csv ...
    python tools/run_dataset.py manifests/ra.csv --out results/replay_attack.csv

The results CSV has one row per video, with the per-module scores and the final probability, and it is
accepted directly by the other tools:

    python evaluation/evaluate.py --scores results/replay_attack.csv              # APCER / BPCER / EER
    python evaluation/train_fusion.py --csv results/replay_attack.csv             # learn fusion weights
    python evaluation/apply_fusion.py --csv results/oulu.csv --fusion fusion_A.json --out scores_B.csv

Good to know
  * It is resumable: run the same command again and finished videos are skipped. Failures go to
    <out>.failed.csv with the reason.
  * --workers N scores N videos in parallel (each video uses one CPU core).
  * Offline videos have no browser fingerprint or challenge, so those modules are unavailable here.
  * Dataset clips are often shorter than the live 8 s minimum, so --min-seconds defaults to 4 here. Use the
    same value in apply_fusion.py.
  * The `probability` column depends on the fusion weights in inference/models/fusion.json at scoring
    time. The module columns do not, so you can re-fuse later without re-scoring the videos.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "inference"))
sys.path.insert(0, str(HERE))

# Imported lazily inside the worker so ZS_MIN_SECONDS (set in main) is read by zerospoof.config.
MODULES = ["rppg", "moire", "depth", "audio", "fingerprint", "stream", "challenge"]
META = ["file", "dataset", "split", "label", "attack_type", "elapsed_s", "synthetic_voice"]
COLUMNS = META + [c for m in MODULES for c in (m, f"{m}_conf")] + ["probability", "verdict"]


def score_one(job: dict) -> dict:
    """Runs in a worker process. Never raises: returns {'error': ...} instead."""
    try:
        from video_to_session import score_video

        res, _, _ = score_video(job["path"], job.get("audio") or None, job["max_seconds"])
        row = {
            "file": job["path"], "dataset": job["dataset"], "split": job["split"], "label": job["label"],
            "attack_type": "" if job["label"] == "bonafide" else job["attack_type"],
            "elapsed_s": res["elapsed_s"],
            "synthetic_voice": int(any(f["code"] == "synthetic_voice" for f in res["flags"])),
            "probability": round(res["probability"], 6), "verdict": res["verdict"],
        }
        for m in MODULES:
            r = res["modules"].get(m)
            ok = bool(r and r["available"])
            row[m] = round(r["score"], 6) if ok else ""
            row[f"{m}_conf"] = round(r["confidence"], 6) if ok else ""
        return {"row": row}
    except BaseException as e:  # noqa: BLE001 - a bad video must not stop a 10-hour run
        return {"error": f"{type(e).__name__}: {e}", "file": job["path"]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("manifest", help="CSV from tools/make_manifest.py (path,label,attack_type,dataset,split,audio)")
    ap.add_argument("--out", required=True, help="results CSV (appended to, so reruns resume)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--max-seconds", type=float, default=30.0, help="only read the first N seconds of each video")
    ap.add_argument("--min-seconds", type=float, default=4.0, help="minimum clip length before a verdict is allowed")
    ap.add_argument("--limit", type=int, default=0, help="only score the first N videos (quick trial)")
    ap.add_argument("--split", help="only videos whose split column equals this (train / dev / test)")
    a = ap.parse_args()

    os.environ["ZS_MIN_SECONDS"] = str(a.min_seconds)  # inherited by worker processes

    with open(a.manifest, newline="") as f:
        jobs = [r for r in csv.DictReader(f)]
    if a.split:
        jobs = [r for r in jobs if r.get("split") == a.split]
    for r in jobs:
        r.setdefault("audio", "")
        r["max_seconds"] = a.max_seconds
    if a.limit:
        jobs = jobs[: a.limit]

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        with open(out, newline="") as f:
            done = {r["file"] for r in csv.DictReader(f)}
    todo = [j for j in jobs if j["path"] not in done]
    print(f"{len(jobs)} videos in manifest, {len(done)} already scored, {len(todo)} to do")
    if not todo:
        return

    fail_path = Path(str(out) + ".failed.csv")
    new_out = not out.exists()
    new_fail = not fail_path.exists()
    t0 = time.time()
    n_ok = n_bad = 0
    with open(out, "a", newline="") as fo, open(fail_path, "a", newline="") as ff:
        wo = csv.DictWriter(fo, fieldnames=COLUMNS)
        wf = csv.writer(ff)
        if new_out:
            wo.writeheader()
        if new_fail:
            wf.writerow(["file", "error"])

        def handle(res: dict) -> None:
            nonlocal n_ok, n_bad
            if "row" in res:
                wo.writerow(res["row"])
                fo.flush()
                n_ok += 1
            else:
                wf.writerow([res["file"], res["error"]])
                ff.flush()
                n_bad += 1
            k = n_ok + n_bad
            if k % 10 == 0 or k == len(todo):
                rate = k / max(1e-6, time.time() - t0)
                eta = (len(todo) - k) / max(1e-6, rate)
                print(f"  {k}/{len(todo)} done ({n_bad} failed), about {eta / 60:.1f} min left", flush=True)

        if a.workers > 1:
            import multiprocessing as mp

            with mp.Pool(a.workers) as pool:
                for res in pool.imap_unordered(score_one, todo, chunksize=1):
                    handle(res)
        else:
            for job in todo:
                handle(score_one(job))

    print(f"finished: {n_ok} scored, {n_bad} failed. results: {out}" + (f"   failures: {fail_path}" if n_bad else ""))


if __name__ == "__main__":
    main()
