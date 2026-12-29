# Phase 7 · Assam water detectors

Open [Radar](http://127.0.0.1:8000/#radar). Under **Water detector**, choose the VV/VH threshold baseline, an original or extended U-Net, or a [v3 model trained on the expanded India split](india-v3.md). Select a scene and **Validate and run**. The baseline remains the default.

**Compare detectors** shows the latest matching results for the same source file, date, road graph, reference and coverage counts. Choose a model ID to switch maps. **View impact** opens that result under the [same road policy](impact.md). Saved results remain available if the local weights are later removed. Unavailable models are disabled for new jobs, with an explanation.

## Original model cards

Both experimental models estimate surface water from Sentinel-1 VV and VH. They have no information about road depths, bridge clearance or emergency operations. Use them for comparison and planning simulations. The limited training set and large differences between sites make them unsuitable for confirming actual flood impacts or safe travel.

| Property | Compact U-Net | Half-width U-Net |
| --- | ---: | ---: |
| Model ID | `assam-unet-8-v1` | `assam-unet-4-v1` |
| Encoder and bottleneck channels | 8, 16, 32 | 4, 8, 16 |
| Parameters | 29,849 | 7,581 |
| Tiny patch loss, first to last step | 1.163 to 0.284 | 1.160 to 0.577 |
| Best epoch / epochs run | 4 / 7 | 1 / 4 |
| Frozen sigma-zero threshold | 0.45 | 0.50 |
| Frozen RTC gamma-zero threshold | 0.55 | 0.65 |
| Mean calibration IoU, sigma-zero | 0.401 | 0.405 |
| Mean calibration IoU, gamma-zero | 0.406 | 0.404 |
| Local checkpoint | `data/models/assam-unet-8-v1.pt` | `data/models/assam-unet-4-v1.pt` |

The [training record](../manifests/assam-models.json) includes the SHA-256 and byte length of each checkpoint, source hashes, training statistics, losses, epoch selection, decision thresholds and per-tile scores. The checkpoint contains a state dictionary and preprocessing metadata. The final thresholds are versioned separately in that record under `calibration`. Both the API and worker check the local model against this inventory. Only the named architectures are accepted. A failed check cannot trigger a silent fallback.

## Partition and threshold selection

- **Training** used the 12 August 2016 Assam event. The hand-labelled region `India_773682` has sigma-zero and RTC gamma-zero views. Three additional sigma-zero training pairs have [weak optical labels](../manifests/assam-weak-train.json). These views are from four geographic areas in a single event.
- **Checkpoint selection** used the two radar views of `India_1018317`. The initial threshold sweep chose 0.95 on this water-heavy area. Development performance was poor. Runs labelled “initial” retain their original thresholds in scene history.
- **Operating policy** `assam-macro-v2` retains the selected weights. It includes three additional [calibration regions](../manifests/assam-calibration.json) with automatically generated labels. Each region and the hand-labelled validation area have equal weight. Each radiometry uses the threshold with highest mean water IoU on a 0.05 to 0.95 grid in steps of 0.05. Ties favour the value closest to 0.5. This decision is fixed before inference. Some weak-label tile scores are as low as 0.034. These are calibration scores, with no independent test claim.
- **Development comparison** uses `India_285297`, a published training tile excluded from U-Net fitting, normalisation and threshold computation. It was inspected in earlier phases and the first development results motivated recalibration. All reported development scores are exploratory. The 14 [reserved test footprints](../manifests/india-test.json) were checked for overlap using metadata only. Their labels remained closed through v2 and were opened for the [frozen v3 evaluation](india-v3.md).

## Nagaon comparisons

Each 2016 comparison below uses the same 218,587 hand-labelled cells within the study. The full RTC scene includes areas used for weak training, but the scored hand-label footprint is disjoint from those areas. Water IoU is the intersection of predicted and labelled water divided by their union.

| Input | Threshold baseline | Compact U-Net | Half-width U-Net |
| --- | ---: | ---: | ---: |
| 2016 India_285297 sigma-zero | 0.341 | 0.356 | 0.334 |
| 2016 Nagaon RTC, labelled portion | 0.335 | 0.353 | 0.335 |
| 2022 Nagaon RTC | No labels | No labels | No labels |

These previews use the same pre-event reference and open graph with the default 80% coverage and 20% exposure thresholds. Pre-event radar fallback classes remain fixed to the Phase 5.1 reference. The table counts ordinary closure candidates before manual decisions.

| Full scene | Detector | Possible new water | Flagged roads | Crossings for review |
| --- | --- | ---: | ---: | ---: |
| 2016 | Baseline | 21.0078 km² | 170 | 15 |
| 2016 | Compact | 12.7382 km² | 23 | 1 |
| 2016 | Half-width | 13.9203 km² | 55 | 0 |
| 2022 | Baseline | 24.8125 km² | 94 | 10 |
| 2022 | Compact | 19.4458 km² | 27 | 2 |
| 2022 | Half-width | 21.6441 km² | 52 | 7 |

For all six full-scene previews, eight eligible origins retained a modelled path under both unknown-road assumptions. The partial development tile had eight paths with unknown roads included and zero with them excluded. These previews created no closures. The wide range of road counts shows how much the selected detector affects the simulation. There is no independent 2022 flood label or historical road-closure record in this study.

## Extended training

Both U-Nets completed 32 additional epochs on the same Assam data. Each started from the best v1 weights with a fresh AdamW optimizer, seed 8142, weight decay 0.01 and a cosine learning rate schedule from 0.001 to 0.00005. Each epoch used 20 batches of three patches. Every four epochs, we selected a threshold per radar view using the same four calibration regions and threshold grid as v1. The best checkpoint maximized the mean of the two calibration scores, with earlier epochs winning ties.

| Checkpoint | Starting epoch | Best extra epoch | Sigma-zero cutoff | RTC cutoff | Mean calibration IoU, v1 → v2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `assam-unet-8-v2` | 4 | 12 | 0.45 | 0.70 | 0.4035 → 0.4060 |
| `assam-unet-4-v2` | 1 | 12 | 0.40 | 0.55 | 0.4043 → 0.4070 |

By extra epoch 32, the calibration scores had fallen to 0.3940 and 0.4033 respectively. The [training record](../manifests/assam-models-v2.json) contains the losses, calibration history and checkpoint hashes. Both original checkpoints remain available. The new files use the v2 IDs above under `data/models/` with a `.pt` extension.

### Development water IoU

| Detector | India_285297 sigma-zero | Nagaon_20160812 RTC |
| --- | ---: | ---: |
| VH Otsu, local implementation | 0.3090 | 0.2870 |
| FloodLens VV/VH baseline | 0.3406 | 0.3348 |
| 8-channel v1 | **0.3557** | 0.3534 |
| 8-channel v2 | 0.3539 | 0.3599 |
| 4-channel v1 | 0.3343 | 0.3354 |
| 4-channel v2 | 0.3360 | **0.3642** |

The [comparison record](../manifests/assam-extension-results.json) includes water F1 and error counts. The two views share the same 218,587 labelled cells, including 32,029 water cells. They represent one event and should be assessed separately. The extended 4-channel model made 2,901 fewer false detections and missed 680 fewer water cells than its parent on RTC. On sigma-zero, both extended models reduced false detections but missed more water.

The [Sen1Floods11 paper by Bonafilia et al.](https://www.grss-ieee.org/wp-content/uploads/earthvision2020/july_stuff/webpage/papers/Bonafilia_Sen1Floods11_A_Georeferenced_Dataset_to_Train_and_Test_Deep_Learning_CVPRW_2020_paper.pdf#page=5) uses VH Otsu thresholding as a benchmark. Our local variant uses a single 256-bin histogram of finite VH values in each study scene before masking labels. Values below the selected bin boundary predict water. The table gives local results only. The [DIRA study, supplementary Table S8](https://www.microsoft.com/en-us/research/wp-content/uploads/2026/12/dira-paper-12_14_2026.pdf#page=28) reports 0.857 pooled water IoU with multiple sensors over 14 India test chips. The sensor inputs, test areas and aggregation differ from this development comparison. The chips remained untouched through this v2 experiment. The subsequent [v3 study](india-v3.md) includes the official spatial test. These results cannot establish superiority over research models or commercial products.

## Reproduction

Start with the [India working set](../README.md#separate-phase-0-data-check) and [Phase 5.1 preparation](radar.md#reproduce-the-expanded-data). Bootstrap installs the locked CPU runtime. From the repository root, use the following PowerShell commands. The first needs network access and the original source catalogue. The second runs offline and replaces the two local checkpoints and training record. Stop active workers before retraining.

~~~powershell
backend\.venv\Scripts\python.exe tools/assam_calibration.py
python manage.py train
~~~

The [configuration](../manifests/assam-training.json) fixes seed 7142, two CPU threads, 128 × 128 training patches, batch size 3 and 20 updates per epoch. The [loader](../backend/floodlens/learning/data.py) checks chip identities and footprints, transforms continuous radar to the 10 m metric grid and uses nearest-neighbour labels. Invalid radar or label −1 is ignored. Training-only means and standard deviations are computed per band and calibration type. Normalised values are clipped to ±6 and missing input pairs set to zero. Paired flips and quarter-turns preserve alignment.

Before each full run the network fits one mixed 64 × 64 patch for 45 steps. Full training starts from fresh weights and uses masked binary cross-entropy plus soft Dice loss, AdamW, learning rate 0.003 and weight decay 0.01. Validation selects the highest average water IoU over the two radar views. Training stops after three epochs without improvement or twelve total. The earliest best checkpoint wins.

With the original v1 weights and calibration files present, run `python manage.py extend` to regenerate the v2 checkpoints and inventory using the [extension plan](../manifests/assam-extension.json). After preparing the [v3 models](india-v3.md#running-locally), run the baseline and all six model IDs in Radar on `India_285297` and `Nagaon_20160812`. Then run `python manage.py benchmark` to reproduce the development table from those saved scenes. The comparison checks input identity, grids, label masks, coverage, model hashes, thresholds and reported IoUs.

For new scene submissions, send `predictor=baseline` or set `predictor` to a listed model ID at the [scene endpoint](radar.md#local-api-and-storage). CPU inference uses evaluation mode, 128-pixel patches at 96-pixel strides and positive Hann blending weights. Padding is removed and missing radar stays unknown. The model consumes radar alone. The worker joins hand labels separately for scoring. The probability GeoTIFF retains the analysis grid and uses NaN outside valid radar. Score thresholds use greater than or equal to the frozen cutoff. The score has no independently verified probability calibration.
