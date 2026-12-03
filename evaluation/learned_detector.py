#!/usr/bin/env python3
"""Learned frame-texture detector for ZeroSpoof, evaluated with video-grouped cross-validation.

Why this exists: the hand-built passive detectors (pulse, moire, glare) do not separate real clips
from mask/print/cut-out attacks on the public sample (EER 65%). This script learns the difference
from the data instead, using texture, colour, sharpness, noise and specular-highlight features of the
face crop, and measures it HONESTLY:

  * Features are computed per frame (up to --frames frames per video) from the face crop.
  * A classifier is trained on frames, but evaluation is split by VIDEO (never by frame), and by
    --group so that videos which may show the same person stay in the same fold.
  * Every video is scored only by models that never saw it (out-of-fold scores).
  * The whole cross-validation is repeated with different random folds and the scores are averaged.

Usage (from the project root, venv active, after:  pip install scikit-learn):

    python evaluation/learned_detector.py --manifest manifests/hf_sample.csv --out scores_learned.csv
    python evaluation/evaluate.py --scores scores_learned.csv --thr 0.5

The manifest is the same CSV that tools/make_manifest.py writes. Features are cached in
results/learned_features.pkl, so a second run (for example with --model gb) takes seconds.

Output CSV columns: label, attack_type, probability (probability the clip is GENUINE), path, group.
"""
from __future__ import annotations

import argparse
import csv
import pickle
import sys
from pathlib import Path

import numpy as np

SIZE = 128


def _uniform_lbp_table() -> np.ndarray:
    table = np.full(256, 58, dtype=np.int32)
    idx = 0
    for code in range(256):
        bits = [(code >> i) & 1 for i in range(8)]
        transitions = sum(bits[i] != bits[(i + 1) % 8] for i in range(8))
        if transitions <= 2:
            table[code] = idx
            idx += 1
    return table


LBP_TABLE = _uniform_lbp_table()


def lbp_hist(gray: np.ndarray) -> np.ndarray:
    g = gray.astype(np.int16)
    c = g[1:-1, 1:-1]
    shifts = [(-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1)]
    code = np.zeros(c.shape, dtype=np.int32)
    h, w = g.shape
    for bit, (dy, dx) in enumerate(shifts):
        n = g[1 + dy : h - 1 + dy, 1 + dx : w - 1 + dx]
        code |= (n >= c).astype(np.int32) << bit
    hist = np.bincount(LBP_TABLE[code].ravel(), minlength=59).astype(np.float64)
    return hist / max(1.0, hist.sum())


def frame_features(bgr: np.ndarray) -> np.ndarray:
    """Feature vector for one face crop (BGR, any size)."""
    import cv2

    crop = cv2.resize(bgr, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV).astype(np.float64)
    ycc = cv2.cvtColor(crop, cv2.COLOR_BGR2YCrCb).astype(np.float64)

    feats: list[float] = []
    feats.extend(lbp_hist(gray))  # 59: micro-texture (print dots, mask material, skin)
    for img in (hsv, ycc):  # 12: colour statistics
        feats.extend(img.reshape(-1, 3).mean(axis=0) / 255.0)
        feats.extend(img.reshape(-1, 3).std(axis=0) / 255.0)

    lap = cv2.Laplacian(gray, cv2.CV_64F)
    feats.append(float(np.log1p(lap.var())))  # sharpness
    sx = cv2.Sobel(gray, cv2.CV_64F, 1, 0)
    sy = cv2.Sobel(gray, cv2.CV_64F, 0, 1)
    feats.append(float(np.log1p(np.hypot(sx, sy).mean())))  # edge strength
    resid = gray.astype(np.float64) - cv2.GaussianBlur(gray, (0, 0), 1.5).astype(np.float64)
    feats.append(float(np.log1p(resid.std())))  # sensor noise / print grain
    feats.append(float(gray.std() / 255.0))  # global contrast

    spec = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(gray.astype(np.float64) - gray.mean()))))
    yy, xx = np.indices(spec.shape)
    rad = np.hypot(yy - SIZE / 2, xx - SIZE / 2)
    edges = np.linspace(2, SIZE / 2, 9)
    bands = [spec[(rad >= a) & (rad < b)].mean() for a, b in zip(edges[:-1], edges[1:])]
    total = sum(bands) or 1.0
    feats.extend(b / total for b in bands)  # 8: where the spectrum energy sits (blur, moire, halftone)

    v, s = hsv[..., 2], hsv[..., 1]
    feats.append(float((v > 240).mean()))  # specular highlights
    feats.append(float(((s < 30) & (v > 200)).mean()))  # glare / washed-out areas
    return np.asarray(feats, dtype=np.float64)


def video_frames(path: str, n_frames: int, max_seconds: float):
    """Yield up to n_frames face crops, evenly spaced over the first max_seconds."""
    import cv2

    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    last = min(total, int(max_seconds * fps)) if total > 0 else int(max_seconds * fps)
    if last < 1:
        last = int(max_seconds * fps)
    wanted = set(int(round(i)) for i in np.linspace(0, max(0, last - 1), n_frames))
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if cascade.empty():
        print("  warning: face detector data not found; using a centre crop instead")
        cascade = None
    box = None
    crops = []
    i = 0
    while i <= max(wanted):
        ok, bgr = cap.read()
        if not ok:
            break
        if i in wanted:
            h, w = bgr.shape[:2]
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            faces = (cascade.detectMultiScale(gray, 1.2, 5, minSize=(max(40, w // 10), max(40, h // 10)))
                     if cascade is not None else [])
            if len(faces):
                box = max(faces, key=lambda f: f[2] * f[3])
            elif box is None:
                box = (w // 4, h // 6, w // 2, h * 2 // 3)
            x, y, bw, bh = [int(v) for v in box]
            pad = int(0.1 * max(bw, bh))
            x0, y0 = max(0, x - pad), max(0, y - pad)
            crop = bgr[y0 : min(h, y + bh + pad), x0 : min(w, x + bw + pad)]
            if crop.size:
                crops.append(crop)
        i += 1
    cap.release()
    return crops


def extract_all(rows, n_frames, max_seconds, cache_path: Path):
    cache = {}
    key = (n_frames, max_seconds)
    if cache_path.exists():
        try:
            with open(cache_path, "rb") as fh:
                saved = pickle.load(fh)
            if saved.get("key") == key:
                cache = saved["feats"]
        except Exception:
            cache = {}
    todo = [r for r in rows if r["path"] not in cache]
    print(f"{len(rows)} videos, {len(rows) - len(todo)} cached, {len(todo)} to process")
    for k, r in enumerate(todo, 1):
        try:
            crops = video_frames(r["path"], n_frames, max_seconds)
            if not crops:
                raise RuntimeError("no frames could be read")
            cache[r["path"]] = np.stack([frame_features(c) for c in crops])
        except Exception as e:  # keep going; failed videos are not cached, so a re-run retries them
            print(f"  FAILED {r['path']}: {e}")
        if k % 10 == 0 or k == len(todo):
            print(f"  {k}/{len(todo)} videos processed")
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with open(cache_path, "wb") as fh:
                pickle.dump({"key": key, "feats": cache}, fh)
    return cache


def group_of(row, mode: str) -> str:
    stem = Path(row["path"]).stem
    if mode == "stem":
        return stem  # same-numbered files in different folders may show the same person
    return row["path"]  # "video": every video is its own group


def make_model(kind: str):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if kind == "gb":
        return HistGradientBoostingClassifier(max_depth=3, learning_rate=0.08, max_iter=150,
                                              class_weight="balanced", random_state=0)
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.05, class_weight="balanced", max_iter=2000))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True, help="scores CSV for evaluation/evaluate.py")
    ap.add_argument("--frames", type=int, default=24, help="frames sampled per video")
    ap.add_argument("--seconds", type=float, default=10.0, help="only look at the first N seconds")
    ap.add_argument("--model", choices=["logreg", "gb"], default="logreg")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--repeats", type=int, default=5, help="repeat the cross-validation with new random folds")
    ap.add_argument("--group", choices=["stem", "video"], default="stem",
                    help="stem (default): files with the same number in different folders share a fold; "
                         "video: each video is its own group")
    ap.add_argument("--cache", default="results/learned_features.pkl")
    ap.add_argument("--filter", metavar="COLUMN=VALUE", help="only use manifest rows where COLUMN equals VALUE")
    a = ap.parse_args()

    try:
        from sklearn.metrics import roc_auc_score
        from sklearn.model_selection import StratifiedGroupKFold
    except ImportError:
        sys.exit("scikit-learn is missing. Run:  pip install scikit-learn")

    with open(a.manifest, newline="") as fh:
        rows = list(csv.DictReader(fh))
    if a.filter:
        col, _, val = a.filter.partition("=")
        rows = [r for r in rows if r.get(col, "") == val]
    if not rows:
        sys.exit("no rows in the manifest (after --filter)")

    cache = extract_all(rows, a.frames, a.seconds, Path(a.cache))
    rows = [r for r in rows if cache.get(r["path"]) is not None]
    print(f"{len(rows)} videos usable")
    if len(rows) < 10:
        sys.exit("fewer than 10 usable videos; cannot cross-validate")

    y_vid = np.array([1 if r["label"] == "bonafide" else 0 for r in rows])
    n_real, n_att = int(y_vid.sum()), int((1 - y_vid).sum())
    if n_real < 3 or n_att < 3:
        sys.exit(f"need at least 3 genuine and 3 attack videos (have {n_real}/{n_att})")
    groups_vid = np.array([group_of(r, a.group) for r in rows])
    n_groups = len(set(groups_vid))
    folds = max(2, min(a.folds, n_groups, n_real, n_att))

    X_vid = [cache[r["path"]] for r in rows]
    print(f"{len(rows)} usable videos ({n_real} genuine, {n_att} attack), {n_groups} groups, "
          f"{folds}-fold x {a.repeats} repeats, model={a.model}")

    scores = np.zeros((a.repeats, len(rows)))
    for rep in range(a.repeats):
        sgkf = StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=rep)
        # split at video level; the video label is repeated per group member
        for tr, te in sgkf.split(np.zeros(len(rows)), y_vid, groups_vid):
            if len(set(y_vid[tr])) < 2:
                scores[rep, te] = 0.5
                continue
            Xtr = np.vstack([X_vid[i] for i in tr])
            ytr = np.concatenate([[y_vid[i]] * len(X_vid[i]) for i in tr])
            model = make_model(a.model).fit(Xtr, ytr)
            for i in te:
                scores[rep, i] = float(model.predict_proba(X_vid[i])[:, 1].mean())
    final = scores.mean(axis=0)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["label", "attack_type", "probability", "path", "group"])
        for r, p, g in zip(rows, final, groups_vid):
            w.writerow([r["label"], r["attack_type"], f"{p:.4f}", r["path"], g])
    auc = roc_auc_score(y_vid, final)
    print(f"wrote {len(rows)} out-of-fold scores to {out}")
    print(f"video-level AUC = {auc:.3f}  (0.5 = chance, 1.0 = perfect)")
    for t in sorted(set(r["attack_type"] for r in rows if r["label"] == "attack")):
        idx = [i for i, r in enumerate(rows) if r["attack_type"] == t]
        sub = np.concatenate([[y_vid[i] for i in idx], y_vid[y_vid == 1]])
        sc = np.concatenate([final[idx], final[y_vid == 1]])
        print(f"  genuine vs {t:10s} AUC = {roc_auc_score(sub, sc):.3f}")
    print("Now run:  python evaluation/evaluate.py --scores", out, "--thr 0.5")


if __name__ == "__main__":
    main()