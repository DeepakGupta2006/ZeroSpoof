# Datasets and training: step by step (Windows PowerShell)

> New to this? Start with **docs/DATASETS.md**: it walks through recording your own clips and using a public dataset, one command at a time.

## Read this first (what can and cannot be trained)

* ZeroSpoof's **trainable** parts are: (1) the **fusion layer** (logistic regression that combines the module scores) and (2) the **audio baseline** (`audio_lr.json`). Both train in minutes on a laptop.
* rPPG, moire/glare and challenge-response are **hand-built signal-processing detectors**. They are not trained; datasets are used to *measure* them and to *tune the fusion weights*.
* Deep models (AASIST, RawNet2, a depth model) are **trained outside this repo** (GPU, their own repos) and dropped in as ONNX files (see section 6).
* Most face-attack datasets need a **signed licence or request form**. Nobody can download them for you. Check each dataset's current page for access and licence terms, and do not redistribute the data.
* Tiny datasets give unreliable weights. The scripts warn you if a class has fewer than 30 clips.

## 1. Pick datasets

| Purpose | Dataset | Access (check current page) |
|---|---|---|
| Replay / photo attacks | Replay-Attack (Idiap), OULU-NPU, CASIA-FASD | licence / request form |
| Face-swap deepfakes | FaceForensics++, Celeb-DF v2, DFDC | request form or Kaggle |
| Heartbeat (rPPG) check | UBFC-rPPG, PURE | request / download page |
| Voice clone / TTS | ASVspoof 2019 LA, WaveFake, In-the-Wild | public downloads (ASVspoof via Edinburgh DataShare) |

Strongest honest plan: **train on one dataset, test on a different one** (cross-dataset). Example: train fusion on Replay-Attack, test on OULU-NPU or CASIA-FASD.

## 2. Install the offline-scoring requirements

```powershell
cd ZeroSpoof\inference
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install "opencv-python-headless>=4.9,<5"    # OpenCV 5 breaks the face detector used offline
cd ..
```

## 3. Arrange each dataset and build a manifest

Easiest: copy or arrange videos like this (folder names matter):

```
D:\data\A\bonafide\*.mp4
D:\data\A\attack\replay\*.mp4
D:\data\A\attack\photo\*.mp4
```
Folders named `train`, `dev`, `test` anywhere in the path are recorded as the split.

```powershell
python tools\make_manifest.py D:\data\A --dataset A --out manifests\A.csv
```

If the dataset has its own naming instead, use patterns on the path (regex, first attack match wins):

```powershell
python tools\make_manifest.py D:\data\ReplayAttack --dataset replay --bonafide "real" `
   --attack "photo=photo" --attack "video=video|screen" --out manifests\replay.csv
```
**Read the printed counts.** Videos that match nothing are skipped and listed.
For audio, add `--audio-ext wav` if each video has a same-name WAV.

## 4. Score the videos (the slow step)

```powershell
python tools\run_dataset.py manifests\A.csv --out results\A.csv --workers 4
```
* Resumable: rerun the same command after an interruption.
* Failures are listed in `results\A.csv.failed.csv`.
* Quick trial first: add `--limit 20`.

## 5. Train fusion on dataset A, test on dataset B

```powershell
python tools\make_manifest.py D:\data\B --dataset B --out manifests\B.csv
python tools\run_dataset.py manifests\B.csv --out results\B.csv --workers 4

python evaluation\train_fusion.py --csv results\A.csv --filter split=train --out fusion_A.json
python evaluation\apply_fusion.py --csv results\B.csv --fusion fusion_A.json --out scores_B.csv
python evaluation\evaluate.py --scores scores_B.csv
```
(Drop `--filter split=train` if the dataset has no split folders.)

Compare against the untrained defaults: `python evaluation\apply_fusion.py --csv results\B.csv --out scores_B_default.csv`, then run `evaluate.py` on it. Only keep the trained weights if they are better on B.

To use the weights in the service: copy `fusion_A.json` to `inference\models\fusion.json` and restart uvicorn. Hard safety rules in the code stay active on top of the weights.

**Report** APCER per attack type, BPCER, ACER, EER, and say which dataset trained and which tested. Do not quote one number for "accuracy".

## 6. Audio / voice-clone detection

Baseline (spectral features + logistic regression), trained on ASVspoof:

```
data\bonafide\*.wav
data\spoof\*.wav
```
```powershell
python tools\train_audio_baseline.py data --out inference\models\audio_lr.json
```
Then test on **In-the-Wild** (a different distribution) and report the drop honestly; it is usually large.

Stronger: train AASIST or RawNet2 in their own repositories, export to ONNX, and place the file at `inference\models\audio.onnx`. Depth model: `python tools\get_models.py`. See `docs\MODELS.md` for the expected input and output shapes.

## 7. Honest limits to state in your resume/portfolio

* Offline clips have no browser fingerprint or challenge, so those two modules are absent in dataset scoring.
* Compressed deepfake videos weaken rPPG; expect rPPG to be one signal among several.
* Fusion training only re-weights the existing detectors. It does not make a new detector.
* Results on one dataset do not transfer automatically; show the cross-dataset numbers.

## 8. Verified mechanics

The scripts above were tested end to end on generated toy clips (two pseudo-datasets: manifest, scoring, train on A, apply to B, evaluate). That only proves the pipeline runs. It says nothing about real-world accuracy.
