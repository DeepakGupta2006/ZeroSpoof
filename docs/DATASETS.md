# Datasets: step by step for beginners (Windows PowerShell)

Goal: get real numbers (BPCER, APCER, EER) for your project page.
Two ways: **Part A** (record your own clips, works today) and **Part B** (a public dataset such as Replay-Attack, needs access).

Everything is run from the `ZeroSpoof` folder, with the backend's virtual environment active.

## Part 0: one-time setup

```powershell
cd C:\Users\deepak\OneDrive\Desktop\ZeroSpoof\inference
.\.venv\Scripts\Activate.ps1
pip install "opencv-python-headless>=4.9,<5" matplotlib
cd ..
```
Why that exact OpenCV: version 5 breaks the face detector the offline tools use. (If `pip` says a different opencv is installed, run `pip uninstall opencv-python opencv-python-headless` first, then the line above.)

## Part A: record your own dataset

### A1. What you will record

| Label | What to film | Per split |
|---|---|---|
| `bonafide` | you, live, looking at the camera | train 20, test 10 |
| `replay` | a video of you playing on a phone or monitor, held in front of the webcam | train 20, test 10 |
| `photo` | a printed photo (or a photo on a phone) of your face, held in front of the webcam | train 20, test 10 |

Make 12-second clips. Prepare before you start: (1) a short video of yourself on your phone to use as the replay source, (2) a printed photo or a photo open on a phone.

**Rules that keep the numbers honest**
* Record the `test` clips on a different day or in different lighting from the `train` clips. If train and test look identical, the numbers will look better than they really are.
* Vary light and distance between clips (window light, lamp, near, far).
* Only record yourself or people who agree. These are biometric recordings. Never upload them to GitHub or share them (the `.gitignore` already blocks `mydata\`).

### A2. Check your camera, then record

1. Open the Windows **Camera** app, check your framing, then **close it** (only one app can use the camera). Also close the ZeroSpoof browser tab.
2. Record (each command asks you to press Enter before every clip, then counts 3-2-1 with a beep):

```powershell
python tools\record_clips.py --out mydata --split train --label bonafide --count 20
python tools\record_clips.py --out mydata --split train --label replay   --count 20
python tools\record_clips.py --out mydata --split train --label photo    --count 20
```
Later (different day or lighting) the test clips:
```powershell
python tools\record_clips.py --out mydata --split test --label bonafide --count 10
python tools\record_clips.py --out mydata --split test --label replay   --count 10
python tools\record_clips.py --out mydata --split test --label photo    --count 10
```
No preview window is shown. If it cannot open the camera, close other apps that use it or add `--camera 1`.
You can stop with Ctrl+C and run the same command again. It continues numbering after the clips already saved.

Result on disk:
```
mydata\train\bonafide\clip_001.mp4 ...
mydata\train\attack\replay\clip_001.mp4 ...
mydata\train\attack\photo\clip_001.mp4 ...
mydata\test\...   (same structure)
```

### A3. Make the list of clips (manifest)

```powershell
python tools\make_manifest.py mydata --dataset mine --out manifests\mine.csv
```
It prints the counts per label and split. **Check them** (expected: 20/20/20 train, 10/10/10 test). Wrong counts mean clips are in the wrong folder.

### A4. Score every clip (the slow step)

```powershell
python tools\run_dataset.py manifests\mine.csv --out results\mine.csv --workers 2
```
Roughly a few seconds per clip. You can stop and run it again; finished clips are skipped. Failed clips are listed in `results\mine.csv.failed.csv` with the reason.

### A5. Measure with the default weights (the honest baseline)

```powershell
python evaluation\apply_fusion.py --csv results\mine.csv --filter split=test --out scores_test_default.csv
python evaluation\evaluate.py --scores scores_test_default.csv
```
Read the report:
* **BPCER**: genuine clips wrongly rejected.
* **APCER per attack type**: attacks wrongly accepted. This is the one that matters most.
* **EER**: the error rate where the two are equal. It shows how well scores separate genuine from attack, independent of the threshold.

### A6. Train the fusion weights on the train split, then test

```powershell
python evaluation\train_fusion.py --csv results\mine.csv --filter split=train --out fusion_mine.json
```
It warns if a class has fewer than 30 clips; with 20 per class that warning is expected. Keep it in mind when you report.

Pick the threshold on the **training** scores, then apply it unchanged to the **test** scores:

```powershell
python evaluation\apply_fusion.py --csv results\mine.csv --filter split=train --fusion fusion_mine.json --out scores_train.csv
python evaluation\evaluate.py --scores scores_train.csv
```
Look at the line `EER = x% at p = T` and note `T`. Then:

```powershell
python evaluation\apply_fusion.py --csv results\mine.csv --filter split=test --fusion fusion_mine.json --out scores_test.csv
python evaluation\evaluate.py --scores scores_test.csv --thr T
```
(Replace `T` with the number, for example `--thr 0.36`.) Never choose the threshold on the test clips; that would be cheating on your own exam.

Compare A5 and A6. Keep the trained weights only if they are better on the test split.

### A7. Charts for your portfolio

```powershell
python evaluation\make_charts.py --scores scores_test.csv --thr T --out evaluation\charts
```
This writes `apcer_per_attack.png` and `score_distribution.png`.

### A8. Important: do NOT copy `fusion_mine.json` into the live app

Offline clips have no head-turn challenge and no browser fingerprint. The trainer therefore learns zero weight for those modules. If you copy this file to `inference\models\fusion.json`, the live demo would stop using the challenge in its score. Use the trained weights **only for the evaluation report**. The live app keeps its built-in weights.

### A9. What to write on your project page

Use your real numbers. Example wording:

> Evaluated on a self-collected set (one person, one webcam): 20 genuine, 20 replay and 20 photo clips for training the fusion layer, and 10 + 10 + 10 held-out test clips recorded on a different day. Decision threshold chosen on the training split. Test results: BPCER x%, replay APCER y%, photo APCER z%, EER w%. Small sample and single subject, so these numbers are indicative only; cross-dataset evaluation is future work.

## Part B: a public dataset (Replay-Attack as the example)

### B1. Get access
1. Open https://zenodo.org/records/4593128 (Idiap Replay-Attack) and log in.
2. Submit the access request. It needs a signatory with a permanent position at an institution and an institutional email (Gmail is rejected). Ask a professor or your department head to apply for non-commercial research use, with your project as the purpose.
3. Wait for approval, then download. Keep the data on your PC only. Do not upload it to GitHub.

OULU-NPU works the same way (agreement page: https://sites.google.com/site/oulunpudatabase). Check the current terms on each page before you apply, because access rules change.

### B2. Put the data in a folder
Unzip into `datasets\replay_attack\`. Open the folder and look at it first. Replay-Attack has `train`, `devel` and `test` folders, each with real videos and attack videos. The names of the attack files tell the attack type (print, mobile, highdef).

### B3. Make the manifest with patterns

```powershell
python tools\make_manifest.py datasets\replay_attack --dataset replay `
   --bonafide "(train|devel|test)/real/" `
   --attack "print=attack_print" --attack "mobile=attack_mobile" --attack "highdef=attack_highdef" `
   --out manifests\replay.csv
```
The patterns are matched against the path inside the dataset folder. **Check the printed counts.** The dataset page lists: train 60 real + 300 attack, development 60 + 300, test 80 + 400. If your counts differ, or many videos are listed as "skipped", the folder or file names differ from my assumption: tell me what one real and one attack path look like and I will adjust the patterns.

### B4. Score, train on `train`, choose threshold on `dev`, report on `test`
This is the standard protocol.

```powershell
python tools\run_dataset.py manifests\replay.csv --out results\replay.csv --workers 4
python evaluation\train_fusion.py --csv results\replay.csv --filter split=train --out fusion_replay.json
python evaluation\apply_fusion.py --csv results\replay.csv --filter split=dev --fusion fusion_replay.json --out scores_dev.csv
python evaluation\evaluate.py --scores scores_dev.csv
```
Note `T` from the `EER = ... at p = T` line, then:
```powershell
python evaluation\apply_fusion.py --csv results\replay.csv --filter split=test --fusion fusion_replay.json --out scores_test.csv
python evaluation\evaluate.py --scores scores_test.csv --thr T
python evaluation\make_charts.py --scores scores_test.csv --thr T --out evaluation\charts_replay
```

### B5. The strongest result: cross-dataset
Train on one dataset, test on another (for example train on Replay-Attack, test on OULU-NPU or on your own clips). Run `run_dataset.py` for each dataset, train with `--filter dataset=replay`, then `apply_fusion.py` on the other dataset's results file. Report this number; detectors often do much worse on an unseen dataset, and saying so is what makes the report credible.

## Troubleshooting

| Problem | Fix |
|---|---|
| `could not open camera` | close the Camera app and browser tabs using the camera, or add `--camera 1` |
| `cannot import name 'score_video'` | you have an old `tools\video_to_session.py`; use the one from the latest zip |
| `unrecognized arguments: --filter` | old `evaluation\train_fusion.py`; use the one from the latest zip |
| `need both bonafide and attack rows` | the filter removed one class: check `--filter` spelling (`split=train`) |
| every clip in `failed.csv` | read the error text; most often a wrong OpenCV version (see Part 0) |
| many genuine clips end in "review" | expected offline (no challenge): judge by EER and the score chart |
| `no face found`-style odd results | the offline tool falls back to a centre crop; film with your face centred and large |
