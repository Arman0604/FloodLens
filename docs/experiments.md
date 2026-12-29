# Phase 9 · Nagaon robustness and failure replay

Planning simulation • road closures are assumptions

## Using the comparison

Open [Stress tests](http://127.0.0.1:8000/#experiments). Select a saved report, radar view and input variant. Select a detector to inspect the counts behind the scores, including false flags, missed water, coverage and access uncertainty. **Report JSON** downloads the detailed results.

- **Run comparison** queues an experiment using the most recent successful baseline runs for `India_285297` and `Nagaon_20160812`. Prepare both in Radar and install the [six model checkpoints](models.md) first. The demo includes a local worker. The page can be closed while it runs.
- **Replay imagery** uses the selected report's original scene IDs, input checksums and seed. It runs all seven detectors again and compares each result to its predecessor. The report records model changes, mask equality, road score equality, access outcomes, recurring errors, introduced errors and fixes.
- **Replay routing** uses the saved road states, without running a model. It verifies the reference outcome and checks both the original and reduced substitutions against the same origin and hospital.
- With the demo stopped, run `python manage.py stress` for an offline comparison or `python manage.py regression` to repeat the latest report. The regression command exits with an error on changed masks, road scores, access states or a failed routing replay. Reports live next to the local database in `experiments/`. Each report ID is the SHA-256 of the archived JSON. The original radar files and prepared graph must remain available for image replay.

## Development results

The first run used seed 42, one Assam event on 12 August 2016, two radar views, seven detectors and four input conditions. The views share 218,587 labelled cells. Pooling them would double-count that footprint.

The worker replayed all 56 combinations from the archived imagery. All 56 produced matching water and validity masks, road comparison records and hospital access states. Checkpoints were unchanged. Matching unknown states establish repeatability only. The independent routing replay reproduced the synthetic error with both the original and reduced sets. Local copies are in `data/exports/nagaon-stress.json` and `data/exports/nagaon-regression.json`.

### Water IoU on the terrain-corrected scene

The table gives percentages on each input's valid labelled cells. The app calculates changes against clean predictions restricted to exactly the same support. The one-pixel shift excluded one labelled cell. The masked rectangle fell outside the labelled portion on this view.

| Detector | Original | Mask | Half resolution | East shift | Road F1, original | Road F1, shift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| VV/VH baseline | 33.45 | 33.45 | 33.61 | 31.69 | 30.77 | 26.67 |
| U-Net 8 v1 | 35.04 | 35.04 | 35.12 | 32.93 | 80.00 | 57.14 |
| U-Net 4 v1 | 33.16 | 33.16 | 32.75 | 31.99 | 80.00 | 66.67 |
| U-Net 8 v2 | 35.70 | 35.70 | 35.69 | 33.51 | 80.00 | 57.14 |
| U-Net 4 v2 | 36.11 | 36.11 | 35.88 | 34.15 | 80.00 | 50.00 |
| Compact U-Net++ | 32.85 | 32.85 | 31.29 | 30.81 | 57.14 | 50.00 |
| Compact atrous decoder | 30.30 | 30.30 | 28.11 | 28.32 | 80.00 | 57.14 |

Only 335 of 7,527 physical segments were jointly assessable on this view. The simulated reference flagged just three. U-Net 4 v2 matched two with zero false flags on the original input. A single road error can substantially change F1. The mask made 511 more roads unknown even though water IoU stayed constant. On the other view, `India_285297`, masking excluded 22,479 labelled cells and the one-pixel shift excluded 510. No segments on that view had sufficient joint support for road F1.

### Access limits

Eight eligible origins and one hospital give eight pairs. Two origins had invalid road connections and one was excluded at the boundary. The hand labels leave all eight reference pairs uncertain. False and missed access rates are **N/A**. No real access error could be confirmed. Higher water IoU alone cannot establish better hospital access.

The [Phase 7 spatial test](india-v3.md) already used the 14 India test chips. Those chips were excluded from these experiments. The June 2022 Nagaon imagery has no independent hand-labelled water reference in the project. A separate final-event evaluation remains pending until a new labelled Indian flood and compatible road and facility coverage are available.

## Fixed comparison rules

1. Verify the saved aligned radar, hand labels and pre-event reference by checksum and grid. Inference starts from the saved, study-clipped 10 m radar. Earlier scene processing could see pixels just outside the study before clipping, so edge predictions and scores can differ slightly from the Phase 7 reports.
2. Run the clean input, then change one factor at a time. Mask one rectangle covering approximately 10% of the valid radar bounding box, or average valid 2 × 2 blocks in dB and restore the grid by nearest neighbour, or shift one pixel east with missing west padding. Preserve missing centres. Keep the grid, labels and pre-event reference fixed.
3. Compute water IoU, precision and recall on jointly valid cells. Remove usual water classes 3 and 5 for both the prediction and simulated road reference. Apply [the road-length calculation](impact.md) with 80% minimum coverage and 20% exposure. Crossings remain unresolved. Compare flags on jointly assessable physical segments. Stress deltas also require an assessable original prediction. The report preserves the counts and IDs of excluded or changed cases.
4. Route once with unresolved roads available and once with them excluded. When the answers differ, record unknown. False access divides false positive paths by determinate predictions on reference-disconnected pairs. Missed access divides missed paths by determinate predictions on reference-reachable pairs. Undefined denominators return null. Unknown outcomes cannot count as fixes.
5. Time the original aligned grid on CPU with one warm-up and three measured runs per detector. Report the median inference time including checkpoint loading, and the median from aligned input through routing. Neural models use 128-pixel inference windows at 96-pixel strides. File preparation, report serialization and upload time are outside this measurement. Machine load can affect timings.

## Failure reduction

The [reducer](../backend/floodlens/robust/failures.py) starts with the reference road states and substitutes predicted differences for a particular pair. It requires the original set to reproduce the wrong outcome, removes chunks while the same error persists, then retries individual removals until no single deletion works. A 96-check budget bounds the search. Results indicate whether the reduction completed. There is no claim of global minimality.

The labelled synthetic control closes the hospital approach and a Daccapatty road on the real Nagaon graph. Only the approach closure was needed for the selected error. A [separate test graph](../backend/tests/test_phase_nine.py) has two alternative hospital paths and requires two simultaneous errors. It also tests how the same count of road errors can produce different access outcomes.

## Local API

Use the [OpenAPI contract](../contracts/openapi.json) with the prefix `/api/v1`. GET `/experiments` lists reports and worker state. POST `/experiments` takes `{"seed":42}` or `{"previous":"<report ID>"}` and returns an asynchronous job. Poll `/jobs/{id}`. GET `/experiments/{key}` serves a verified report. POST `/experiments/{key}/failures/{index}/replay` checks the selected routing case offline.
