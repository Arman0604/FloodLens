# Phase 7 · Expanded India training and evaluation

## Experiment design

The [published split files and catalogue](../manifests/sources.json) contain 68 hand-labelled chips from the Assam flood of 12 August 2016. All identifiers, country codes and footprint intersections are checked before use. The [training and validation inventory](../manifests/india-v3-inputs.json) includes a direct radar URL, label URL and checksums for each pair.

| Partition | Use |
| --- | --- |
| 39 published training chips | Fit weights and compute normalization statistics. The existing training chip India_773682 also contributes its terrain-corrected radar view. |
| 1 published training chip, India_285297 | Keep the previously inspected Nagaon footprint for development comparisons only. |
| 14 published validation chips | Select learning rate, loss weighting, epoch, sigma-zero cutoff and primary architecture. |
| 14 published test chips | Evaluate once after freezing all six models and their cutoffs. |

All models take VV and VH radar values in dB. Each input uses the [Phase 7 grid, normalization and inference procedure](models.md#reproduction). Training omits missing pixels and retains fully dry chips so false positives count. The RTC cutoff uses the original four calibration regions, including three with weak labels. RTC calibration is separate from the sigma-zero ranking. Test scores apply to sigma-zero only.

## Models and selection

- **Compact U-Net++** (`assam-nested-v3`) uses a three-level encoder with dense nested skip connections.
- **Compact atrous decoder** (`assam-atrous-v3`) uses a DeepLabV3+-style design with parallel dilated convolutions, global pooling and a low-level feature skip. Both models use small custom encoders starting at eight channels, trained from scratch.

The [training plan](../manifests/india-v3-plan.json) pairs a learning rate of 0.003 with equal weights on binary cross-entropy and soft Dice, and a rate of 0.0015 with 30% cross-entropy and 70% Dice. Both start from the same seed within each architecture. AdamW uses a cosine learning rate schedule. Each epoch draws 20 batches of four 96 × 96 patches, with paired rotations and flips.

Each architecture runs both settings for eight epochs. The higher-scoring setting continues to 24 epochs. The checkpoints at epochs 8, 16 and 24 compete on pooled validation water IoU. Thresholds range from 0.05 to 0.95 in steps of 0.05. Ties favour the threshold closest to 0.50 and earlier epochs. The primary model is chosen before test scoring. See the [training history](../manifests/assam-models-v3.json).

| Model | Parameters | Selected learning rate | Dice weight | Best epoch | Sigma-zero cutoff | RTC cutoff | Validation IoU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Compact U-Net++ | 32,761 | 0.003 | 50% | 24 | 0.75 | 0.80 | 0.65987 |
| Compact atrous decoder | 28,737 | 0.0015 | 70% | 24 | 0.85 | 0.90 | 0.65977 |

The 0.00010 difference is small. The selection rule designated U-Net++ as primary. The [freeze record](../manifests/india-v3-freeze.json) identifies each candidate, checkpoint hash, threshold and test chip before the test inputs were downloaded.

## Scoring

The [evaluation code](../backend/floodlens/learning/evaluate.py) pools true positives, false positives and false negatives across chips. Water IoU is TP / (TP + FP + FN). Water F1 is 2TP / (2TP + FP + FN). Each eligible pixel counts once. A chip with no water in either mask has undefined individual IoU and contributes zero to the pooled union. The original [VH Otsu method](https://www.grss-ieee.org/wp-content/uploads/earthvision2020/july_stuff/webpage/papers/Bonafilia_Sen1Floods11_A_Georeferenced_Dataset_to_Train_and_Test_Deep_Learning_CVPRW_2020_paper.pdf#page=5) is represented by a local 256-bin histogram per chip. The other baseline is the existing 5 × 5 mean VV/VH threshold at −14.4 dB.

## Independent spatial test

All 14 [test pairs](../manifests/india-v3-test-inputs.json) were opened after freezing the comparison. The [scoring record](../manifests/india-v3-test-results.json) covers 2,873,412 labelled radar cells including 611,403 water cells (21.28%). Results below are percentages pooled across the full test area.

| Detector | Water IoU | F1 | Precision | Recall |
| --- | ---: | ---: | ---: | ---: |
| Local VH Otsu | 38.74 | 55.85 | 41.20 | 86.63 |
| VV/VH baseline | 66.31 | 79.74 | 71.15 | 90.71 |
| U-Net 8 v1 | 69.02 | 81.67 | 75.91 | 88.38 |
| U-Net 4 v1 | 70.44 | 82.66 | 78.71 | 87.02 |
| U-Net 8 v2 | 71.54 | 83.41 | 81.14 | 85.80 |
| U-Net 4 v2 | 71.94 | 83.68 | 82.63 | 84.76 |
| Compact U-Net++ v3, preselected | **72.96** | 84.37 | 85.97 | 82.82 |
| Compact atrous decoder v3 | 73.13 | 84.48 | 85.67 | 83.32 |

Compared with U-Net 4 v2, U-Net++ gained 1.02 percentage points of pooled IoU and improved IoU on 10 of 14 chips. It made 26,290 fewer false water detections but missed 11,841 more water cells. The atrous decoder gained 1.19 points in aggregate, although it improved on just three chips. Large water regions carry more weight in pooled IoU. Both models struggled on several chips with little water. For example, U-Net++ scored 0.007 IoU on India_772630. The small difference between v3 models does not justify switching the primary selection after seeing the test.

The [DIRA study, supplementary Table S8, panel B](https://www.microsoft.com/en-us/research/wp-content/uploads/2026/12/dira-paper-12_14_2026.pdf#page=28) reports 85.7% pooled water IoU on the 14 India chips using multiple sensors and averaging three seeds. FloodLens uses radar alone and one seed. Both v3 results fall below that reference. This comparison does not establish commercial performance. The test partition has now been evaluated. Further model changes informed by these scores will need fresh data for an independent assessment.

## Nagaon development check

The [separate app comparison](../manifests/india-v3-development.json) uses the same 218,587 hand-labelled cells in two radar views. Results are water IoU percentages.

| Detector | India_285297 | Nagaon 2016 RTC |
| --- | ---: | ---: |
| VV/VH baseline | 34.06 | 33.48 |
| Best earlier model per view | 35.57 (8 v1) | 36.42 (4 v2) |
| Compact U-Net++ | 28.17 | 32.96 |
| Compact atrous decoder | 27.20 | 30.38 |

Both new models regressed locally. The default stays on the threshold baseline. For the strongest observed Nagaon results, keep the earlier models available. This development area was previously inspected, so these scores are exploratory.

## Running locally

Use the [prepared India data](../README.md#separate-phase-0-data-check), original [calibration assets and checkpoints](models.md#reproduction), and the locked CPU runtime. Keep the v1 and v2 weights for the comparison. Run from the repository root with workers stopped while replacing model files.

1. `python manage.py india` downloads the extra training and validation pairs into `data/local/india-v3/` and checks the inventory.
2. `python manage.py advance` trains the two architectures offline and replaces the two v3 files under `data/models/` and the v3 training record.
3. `python manage.py evaluate` verifies the freeze and displays the recorded scores. On a first evaluation with no report, the command freezes the candidate list, thresholds and model hashes before downloading test data. A changed comparison cannot overwrite the recorded test.
4. `python manage.py demo` starts the local app. Run all seven detector choices on both `India_285297` and `Nagaon_20160812` in Radar. Use `python manage.py benchmark` to check the saved development scores.

The app retains its original default. Test imagery remains outside its scene inventory. A different flood event with independent labels would be required to evaluate performance in another year. Surface water predictions do not establish road safety.
